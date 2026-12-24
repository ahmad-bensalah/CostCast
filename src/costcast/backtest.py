"""Rolling-origin backtest of every model on every series, and model selection per series.

Origins are spaced `step` days apart; the last test window ends on the last day of history.
A series joins a fold once it has `min_train` days of history at that origin.

Selection is honest: the best model per series is chosen on all folds but the last, then the
selected models are scored on the last fold, next to each single model on the same fold.
"""

from __future__ import annotations

import time

import pandas as pd

from . import metrics, models, warehouse


def origins(last_day: pd.Timestamp, horizon: int, n: int, step: int) -> list[pd.Timestamp]:
    end_train_last = last_day - pd.Timedelta(days=horizon)
    return [end_train_last - pd.Timedelta(days=step * (n - 1 - i)) for i in range(n)]


def run(cfg, log=print) -> dict:
    b = cfg["backtest"]
    levels = list(b["levels"])
    df = warehouse.series(cfg)
    feats = warehouse.read(cfg, "select site, month, sensors, users, data_gb from gold.fct_site_month")
    first = df.groupby("unique_id")["ds"].min()
    last_day = df["ds"].max()
    folds = origins(last_day, b["horizon"], b["origins"], b["step"])

    preds, timing = [], {m: 0.0 for m in b["models"]}
    for k, o in enumerate(folds):
        eligible = first[first <= o - pd.Timedelta(days=b["min_train"])].index
        train = df[df["unique_id"].isin(eligible) & (df["ds"] <= o)]
        test = df[df["unique_id"].isin(eligible) & (df["ds"] > o) & (df["ds"] <= o + pd.Timedelta(days=b["horizon"]))]
        for name in b["models"]:
            t0 = time.perf_counter()
            fc = models.MODELS[name](train, b["horizon"], levels, feats=feats, seed=cfg["generator"]["seed"])
            timing[name] += time.perf_counter() - t0
            fc = fc.merge(test[["unique_id", "ds", "y"]], on=["unique_id", "ds"], how="inner")
            fc["model"], fc["fold"], fc["origin"] = name, k, o
            preds.append(fc)
        log(f"fold {k + 1}/{len(folds)} origin {o.date()}: {len(eligible)} series")
    P = pd.concat(preds, ignore_index=True)

    overall = {m: metrics.score(g, levels) | {"seconds": round(timing[m], 1)} for m, g in P.groupby("model")}

    last = P["fold"].max()
    sel = (
        P[P["fold"] < last]
        .groupby(["unique_id", "model"])
        .apply(lambda g: metrics.wape(g["y"].to_numpy(), g["yhat"].to_numpy()), include_groups=False)
        .rename("wape")
        .reset_index()
    )
    order = {m: i for i, m in enumerate(b["models"])}  # ties go to the simpler model, listed first
    sel["rank"] = sel["model"].map(order)
    best = sel.sort_values(["unique_id", "wape", "rank"]).drop_duplicates("unique_id")[["unique_id", "model"]]
    holdout = P[P["fold"] == last]
    chosen = holdout.merge(best, on=["unique_id", "model"])
    last_fold = {m: metrics.score(g, levels) for m, g in holdout.groupby("model")}
    last_fold["best_per_series"] = metrics.score(chosen, levels)

    warehouse.write(cfg, "backtest_predictions", P)
    warehouse.write(cfg, "model_selection", best)
    return {
        "origins": [str(o.date()) for o in folds],
        "horizon_days": b["horizon"],
        "series": int(df["unique_id"].nunique()),
        "history_days": int((last_day - df["ds"].min()).days + 1),
        "overall": overall,
        "last_fold": last_fold,
        "selected_models": best["model"].value_counts().to_dict(),
    }
