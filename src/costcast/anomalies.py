"""Spend anomalies, scored against the injected ground truth.

Three detectors on the daily series:
- "forecast_interval": a weekly monitoring loop. Every 7 days, AutoETS is fitted on the history so
  far and forecasts the next 7 days; a day is flagged when actual spend is above the upper bound of
  the `level`% interval by at least `min_excess` USD. This is what would run in production.
- "forecast_interval_28d": the same rule against the forecast made 22 to 28 days earlier. A weekly
  refit absorbs slow drifts (storage that keeps growing); a month-old forecast does not.
- "stl_zscore": a baseline. STL (period 7, robust) on the whole series; a day is flagged when the
  residual's robust z-score (median / MAD) is above `zscore` and positive. It sees the future, so
  it is a retrospective baseline, not a monitor.

One more rule watches tags: "untagged_cost" flags a subscription and day whose untagged usage cost
is above `min_excess`.

Flagged days on the same series, at most 2 days apart, form one alert. Scoring is event-based: an
alert is a true positive when it overlaps an injected window (extended by `match_window` days after
its end) on the same series; an injected anomaly is detected when at least one alert overlaps it;
the delay is the first flagged day minus the anomaly's first day.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from statsforecast import StatsForecast
from statsforecast.models import AutoETS
from statsmodels.tsa.seasonal import STL

from . import warehouse


def forecast_interval(df: pd.DataFrame, level: int, min_excess: float, warmup: int = 120, ahead: int = 7) -> pd.DataFrame:
    """Weekly refits; each day is compared with the forecast made `ahead - 6` to `ahead` days before."""
    sf = StatsForecast(models=[AutoETS(season_length=7)], freq="D", n_jobs=-1)
    parts = []
    # series of different lengths: run cross-validation on groups of equal length
    lengths = df.groupby("unique_id").size()
    for n, ids in lengths.groupby(lengths):
        w = int((n - warmup - ahead) // 7) + 1
        if w < 1:
            continue
        cv = sf.cross_validation(
            df=df[df["unique_id"].isin(ids.index)][["unique_id", "ds", "y"]],
            h=ahead,
            step_size=7,
            n_windows=w,
            level=[level],
        )
        parts.append(cv)
    cv = pd.concat(parts, ignore_index=True)
    if ahead > 7:  # keep, for each day, only the forecast made the furthest ahead
        cv["lead"] = (cv["ds"] - cv["cutoff"]).dt.days
        cv = cv[cv["lead"] > ahead - 7]
    cv = cv.rename(columns={"AutoETS": "yhat", f"AutoETS-hi-{level}": "hi", f"AutoETS-lo-{level}": "lo"})
    cv["excess"] = cv["y"] - cv["hi"]
    cv["flag"] = cv["excess"] >= min_excess
    cv["method"] = "forecast_interval" if ahead == 7 else f"forecast_interval_{ahead}d"
    return cv[["unique_id", "ds", "y", "yhat", "lo", "hi", "excess", "flag", "method"]]


def stl_zscore(df: pd.DataFrame, z: float, min_excess: float) -> pd.DataFrame:
    out = []
    for uid, g in df.groupby("unique_id"):
        if len(g) < 28:
            continue
        r = STL(g["y"].to_numpy(), period=7, robust=True).fit()
        resid = r.resid
        med = np.median(resid)
        mad = np.median(np.abs(resid - med)) * 1.4826 or 1e-9
        zz = (resid - med) / mad
        fitted = g["y"].to_numpy() - resid
        out.append(
            pd.DataFrame(
                {
                    "unique_id": uid,
                    "ds": g["ds"].to_numpy(),
                    "y": g["y"].to_numpy(),
                    "yhat": fitted,
                    "lo": np.nan,
                    "hi": fitted + z * mad + med,
                    "excess": resid - med - z * mad,
                    "flag": (zz > z) & (resid - med >= min_excess),
                }
            )
        )
    res = pd.concat(out, ignore_index=True)
    res["method"] = "stl_zscore"
    return res


def untagged(cfg, min_excess: float) -> pd.DataFrame:
    u = warehouse.read(
        cfg,
        """
        select subscription, day, sum(billed_cost) as y
        from silver.stg_focus_costs where charge_category = 'Usage' and not fully_tagged
        group by all order by 1, 2""",
    )
    u["ds"] = pd.to_datetime(u["day"])
    u["unique_id"] = u["subscription"].str.replace(r"^(site-\d+)-(\w+)$", r"\1/\2/untagged", regex=True)
    u["yhat"], u["lo"], u["hi"] = 0.0, 0.0, 0.0
    u["excess"] = u["y"]
    u["flag"] = u["y"] >= min_excess
    u["method"] = "untagged_cost"
    return u[["unique_id", "ds", "y", "yhat", "lo", "hi", "excess", "flag", "method"]]


def alerts(flags: pd.DataFrame, gap: int = 2) -> pd.DataFrame:
    rows = []
    for (method, uid), g in flags[flags["flag"]].sort_values("ds").groupby(["method", "unique_id"]):
        start = prev = None
        excess = 0.0
        for d, e in zip(g["ds"], g["excess"], strict=True):
            if start is not None and (d - prev).days > gap:
                rows.append((method, uid, start, prev, excess))
                start, excess = None, 0.0
            if start is None:
                start = d
            prev = d
            excess += e
        rows.append((method, uid, start, prev, excess))
    a = pd.DataFrame(rows, columns=["method", "unique_id", "start", "end", "excess"])
    a["alert_id"] = [f"{m[:3].upper()}-{i + 1:03d}" for i, m in enumerate(a["method"])]
    return a


def _truth_series(t: pd.DataFrame) -> pd.Series:
    team = np.where(t["kind"] == "untagged", "untagged", t["team"])
    return t["site"] + "/" + t["env"] + "/" + team


def score(al: pd.DataFrame, truth: pd.DataFrame, match_window: int) -> dict:
    t = truth.copy()
    t["unique_id"] = _truth_series(t)
    t["start"], t["end"] = pd.to_datetime(t["start"]), pd.to_datetime(t["end"])
    out = {}
    for method, a in al.groupby("method"):
        kinds = ["untagged"] if method == "untagged_cost" else ["forgotten_gpu", "nat_spike", "blob_growth"]
        tt = t[t["kind"].isin(kinds)]
        tp_alerts = 0
        grace = pd.Timedelta(days=match_window)
        for r in a.itertuples():
            hit = tt[(tt["unique_id"] == r.unique_id) & (tt["start"] <= r.end) & (tt["end"] + grace >= r.start)]
            tp_alerts += int(len(hit) > 0)
        found, delays, per_kind = 0, [], {}
        for r in tt.itertuples():
            cand = a[(a["unique_id"] == r.unique_id) & (a["end"] >= r.start) & (a["start"] <= r.end + grace)]
            k = per_kind.setdefault(r.kind, {"injected": 0, "detected": 0, "delays": []})
            k["injected"] += 1
            if len(cand):
                found += 1
                d = max(0, (cand["start"].min() - r.start).days)
                delays.append(d)
                k["detected"] += 1
                k["delays"].append(d)
        out[method] = {
            "alerts": int(len(a)),
            "precision": tp_alerts / len(a) if len(a) else float("nan"),
            "recall": found / len(tt) if len(tt) else float("nan"),
            "injected": int(len(tt)),
            "detected": found,
            "mean_delay_days": float(np.mean(delays)) if delays else float("nan"),
            "per_kind": {
                k: {
                    "injected": v["injected"],
                    "detected": v["detected"],
                    "mean_delay_days": float(np.mean(v["delays"])) if v["delays"] else None,
                }
                for k, v in per_kind.items()
            },
        }
    return out


def run(cfg, log=print) -> dict:
    a = cfg["anomaly"]
    df = warehouse.series(cfg)
    fi = forecast_interval(df, a["level"], a["min_excess"])
    log(f"forecast_interval: {int(fi['flag'].sum())} flagged days")
    f28 = forecast_interval(df, a["level"], a["min_excess"], ahead=28)
    log(f"forecast_interval_28d: {int(f28['flag'].sum())} flagged days")
    st = stl_zscore(df, a["zscore"], a["min_excess"])
    log(f"stl_zscore: {int(st['flag'].sum())} flagged days")
    ut = untagged(cfg, a["min_excess"])
    flags = pd.concat([fi, f28, st, ut], ignore_index=True)
    al = alerts(flags)
    truth = pd.read_parquet(cfg.data_dir / "bronze" / "anomalies_truth.parquet")
    sc = score(al, truth, a["match_window"])
    warehouse.write(cfg, "anomaly_flags", flags)
    warehouse.write(cfg, "alerts", al)
    warehouse.write(cfg, "anomalies_truth", truth)
    return {"detectors": sc, "settings": {k: a[k] for k in ("level", "min_excess", "zscore", "match_window")}}
