"""90-day forecast per series with the model the backtest selected for it (AutoETS if none)."""

from __future__ import annotations

import duckdb
import pandas as pd

from . import models, warehouse


def selection(cfg) -> pd.DataFrame | None:
    try:
        return warehouse.read(cfg, "select unique_id, model from ml.model_selection")
    except duckdb.Error:
        return None


def run(cfg, log=print) -> dict:
    h = cfg["forecast"]["horizon"]
    levels = list(cfg["backtest"]["levels"])
    df = warehouse.series(cfg)
    feats = warehouse.read(cfg, "select site, month, sensors, users, data_gb from gold.fct_site_month")
    sel = selection(cfg)
    ids = df["unique_id"].unique()
    chosen = (
        sel.set_index("unique_id")["model"].reindex(ids).fillna("ets") if sel is not None else pd.Series("ets", index=ids)
    )
    out = []
    for name, group in chosen.groupby(chosen):
        part = df[df["unique_id"].isin(group.index)]
        fc = models.MODELS[name](part, h, levels, feats=feats, seed=cfg["generator"]["seed"])
        fc["model"] = name
        out.append(fc)
        log(f"{name}: {len(group)} series")
    fc = pd.concat(out, ignore_index=True)
    for c in ["yhat"] + [f"{b}_{lv}" for lv in levels for b in ("lo", "hi")]:
        fc[c] = fc[c].clip(lower=0)
    parts = fc["unique_id"].str.split("/", expand=True)
    fc["site"], fc["env"], fc["team"] = parts[0], parts[1], parts[2]
    warehouse.write(cfg, "forecast", fc)
    return {
        "horizon_days": h,
        "series": int(fc["unique_id"].nunique()),
        "models": chosen.value_counts().to_dict(),
        "next_30d_total": float(fc[fc["ds"] <= fc["ds"].min() + pd.Timedelta(days=29)]["yhat"].sum()),
    }
