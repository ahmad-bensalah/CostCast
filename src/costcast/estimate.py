"""Monthly cost of a new site from its expected size.

Linear regression of monthly cost on sensors, users and data volume, fitted on full months after
each site's 30-day onboarding ramp. The interval is split-conformal on the ratio actual/predicted.

Evaluation is leave-one-site-out: each site is predicted by a model that never saw it, and its
interval comes from a nested leave-one-site-out on the remaining sites, so the reported coverage
is not computed on data the interval was tuned on.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

from . import warehouse


def months(cfg) -> pd.DataFrame:
    m = warehouse.read(cfg, "select * from gold.fct_site_month")
    m["month"] = pd.to_datetime(m["month"])
    m["onboard_date"] = pd.to_datetime(m["onboard_date"])
    full = m["days"] == m["month"].dt.days_in_month
    ramped = m["month"] >= m["onboard_date"] + pd.Timedelta(days=30)
    return m[full & ramped].reset_index(drop=True)


def _fit(d: pd.DataFrame, feats) -> LinearRegression:
    return LinearRegression(positive=True).fit(d[feats], d["cost"])


def _ratios(d: pd.DataFrame, feats) -> np.ndarray:
    """actual / predicted for each site predicted by a model fitted on the other sites."""
    out = []
    for s in d["site"].unique():
        tr, te = d[d["site"] != s], d[d["site"] == s]
        out.append(te["cost"].to_numpy() / _fit(tr, feats).predict(te[feats]))
    return np.concatenate(out)


def _band(ratios: np.ndarray, q) -> tuple[float, float]:
    """Ratio quantiles, widened to contain 1 so the point estimate always sits inside the interval."""
    lo, hi = np.quantile(ratios, q)
    return min(float(lo), 1.0), max(float(hi), 1.0)


def evaluate(cfg) -> dict:
    e = cfg["estimate"]
    feats, level = list(e["features"]), e["level"]
    d = months(cfg)
    q = ((1 - level / 100) / 2, 1 - (1 - level / 100) / 2)
    rows = []
    for s in d["site"].unique():
        tr, te = d[d["site"] != s], d[d["site"] == s]
        pred = _fit(tr, feats).predict(te[feats])
        lo_r, hi_r = _band(_ratios(tr, feats), q)
        rows.append(
            pd.DataFrame(
                {"site": s, "month": te["month"], "actual": te["cost"], "pred": pred, "lo": pred * lo_r, "hi": pred * hi_r}
            )
        )
    r = pd.concat(rows, ignore_index=True)
    err = np.abs(r["actual"] - r["pred"])
    per_site = r.groupby("site").apply(
        lambda g: float(100 * np.abs(g["actual"] - g["pred"]).sum() / g["actual"].sum()), include_groups=False
    )
    warehouse.write(cfg, "estimate_loso", r)
    return {
        "sites": int(d["site"].nunique()),
        "site_months": int(len(d)),
        "features": feats,
        "mae": float(err.mean()),
        "mape": float(100 * (err / r["actual"]).mean()),
        "wape": float(100 * err.sum() / r["actual"].sum()),
        f"coverage_{level}": float(100 * ((r["actual"] >= r["lo"]) & (r["actual"] <= r["hi"])).mean()),
        "wape_per_site": {k: round(v, 1) for k, v in per_site.items()},
    }


def fit_final(cfg) -> dict:
    """The model behind POST /estimate: fitted on every site, interval from LOSO ratios."""
    e = cfg["estimate"]
    feats, level = list(e["features"]), e["level"]
    d = months(cfg)
    m = _fit(d, feats)
    q = ((1 - level / 100) / 2, 1 - (1 - level / 100) / 2)
    lo_r, hi_r = _band(_ratios(d, feats), q)
    model = {
        "features": feats,
        "coef": dict(zip(feats, map(float, m.coef_), strict=True)),
        "intercept": float(m.intercept_),
        "ratio_lo": float(lo_r),
        "ratio_hi": float(hi_r),
        "level": level,
        "trained_on_sites": int(d["site"].nunique()),
    }
    (cfg.reports_dir).mkdir(parents=True, exist_ok=True)
    (cfg.reports_dir / "estimate_model.json").write_text(json.dumps(model, indent=2) + "\n")
    return model


def predict(model: dict, **x) -> dict:
    mid = model["intercept"] + sum(model["coef"][f] * float(x[f]) for f in model["features"])
    return {
        "monthly_cost": round(mid, 2),
        "low": round(mid * model["ratio_lo"], 2),
        "high": round(mid * model["ratio_hi"], 2),
        "level": model["level"],
        "currency": "USD",
    }
