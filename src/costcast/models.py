"""The forecasting models, behind one interface.

Each model takes the training history (unique_id, ds, y [+ features]) and a horizon, and returns
a frame with unique_id, ds, yhat and lo/hi bounds for each requested level.
"""

from __future__ import annotations

import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from statsforecast import StatsForecast
from statsforecast.models import AutoARIMA, AutoETS, SeasonalNaive
from statsmodels.tsa.statespace.sarimax import SARIMAX

SEASON = 7


def _sf(model, name, train, h, levels):
    sf = StatsForecast(models=[model], freq="D", n_jobs=-1)
    fc = sf.forecast(df=train[["unique_id", "ds", "y"]], h=h, level=levels)
    out = fc.rename(columns={name: "yhat"})
    for lv in levels:
        out = out.rename(columns={f"{name}-lo-{lv}": f"lo_{lv}", f"{name}-hi-{lv}": f"hi_{lv}"})
    return out[["unique_id", "ds", "yhat"] + [f"{b}_{lv}" for lv in levels for b in ("lo", "hi")]]


def seasonal_naive(train, h, levels, **_):
    return _sf(SeasonalNaive(season_length=SEASON), "SeasonalNaive", train, h, levels)


def ets(train, h, levels, **_):
    return _sf(AutoETS(season_length=SEASON), "AutoETS", train, h, levels)


def autoarima(train, h, levels, **_):
    return _sf(AutoARIMA(season_length=SEASON), "AutoARIMA", train, h, levels)


def _sarimax_one(uid, g, h, levels):
    y = g["y"].to_numpy()
    ds = g["ds"]
    future = pd.date_range(ds.iloc[-1] + pd.Timedelta(days=1), periods=h, freq="D")
    x = (ds.dt.day_of_week < 5).astype(float).to_numpy()[:, None]
    xf = np.asarray(future.day_of_week < 5, dtype=float)[:, None]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            res = SARIMAX(
                y,
                exog=x,
                order=(1, 1, 1),
                seasonal_order=(1, 0, 1, SEASON),
                enforce_stationarity=False,
                enforce_invertibility=False,
            ).fit(disp=False, maxiter=60)
            pred = res.get_forecast(h, exog=xf)
            mean = pred.predicted_mean
            bands = {lv: pred.conf_int(alpha=1 - lv / 100) for lv in levels}
        except Exception:  # fall back to the last week repeated, with no width
            mean = np.resize(y[-SEASON:], h)
            bands = {lv: np.c_[mean, mean] for lv in levels}
    d = {"unique_id": uid, "ds": future, "yhat": mean}
    for lv in levels:
        d[f"lo_{lv}"], d[f"hi_{lv}"] = bands[lv][:, 0], bands[lv][:, 1]
    return pd.DataFrame(d)


def sarimax(train, h, levels, **_):
    """SARIMA(1,1,1)(1,0,1,7) with a weekday regressor, fitted per series with statsmodels."""
    rows = Parallel(n_jobs=-1)(delayed(_sarimax_one)(uid, g, h, levels) for uid, g in train.groupby("unique_id", sort=False))
    return pd.concat(rows, ignore_index=True)


# ---------------------------------------------------------------- LightGBM, global, direct
LAGS = (0, 7, 14, 21)  # added to the horizon offset: lag = h_min + LAGS, so no recursion is needed


def _features(df: pd.DataFrame, feats: pd.DataFrame | None, lag0: int) -> pd.DataFrame:
    df = df.sort_values(["unique_id", "ds"]).copy()
    g = df.groupby("unique_id")["y"]
    for k in LAGS:
        df[f"lag_{k}"] = g.shift(lag0 + k)
    df["roll_mean_28"] = g.transform(lambda s: s.shift(lag0).rolling(28, min_periods=7).mean())
    df["roll_std_28"] = g.transform(lambda s: s.shift(lag0).rolling(28, min_periods=7).std())
    df["dow"] = df["ds"].dt.day_of_week
    df["dom"] = df["ds"].dt.day
    df["month"] = df["ds"].dt.month
    df["age"] = df.groupby("unique_id").cumcount()
    for c in ("env", "team"):
        df[c] = df[c].astype("category")
    if feats is not None and len(feats):
        f = feats.copy()
        f["ym"] = pd.to_datetime(f["month"]).dt.to_period("M")
        df["ym"] = df["ds"].dt.to_period("M")
        df = df.merge(f[["site", "ym", "sensors", "users", "data_gb"]], on=["site", "ym"], how="left")
        df = df.drop(columns="ym")
    return df


FEATURES = [f"lag_{k}" for k in LAGS] + [
    "roll_mean_28",
    "roll_std_28",
    "dow",
    "dom",
    "month",
    "age",
    "env",
    "team",
    "sensors",
    "users",
    "data_gb",
]


def lightgbm(train, h, levels, feats=None, seed=0, **_):
    """One global model per quantile. Lags start at the horizon, so a single fit covers all h days."""
    meta = train.drop_duplicates("unique_id")[["unique_id", "site", "env", "team"]]
    last = train.groupby("unique_id")["ds"].max()
    fut = []
    for uid, d in last.items():
        fut.append(pd.DataFrame({"unique_id": uid, "ds": pd.date_range(d + pd.Timedelta(days=1), periods=h)}))
    fut = pd.concat(fut).merge(meta, on="unique_id")
    fut["y"] = np.nan
    full = _features(pd.concat([train, fut], ignore_index=True), feats, lag0=h)
    is_fut = full["y"].isna()
    tr = full[~is_fut].dropna(subset=[f"lag_{LAGS[-1]}"])
    te = full[is_fut]
    cols = [c for c in FEATURES if c in full.columns]
    qs = {"yhat": 0.5}
    for lv in levels:
        qs[f"lo_{lv}"] = (1 - lv / 100) / 2
        qs[f"hi_{lv}"] = 1 - (1 - lv / 100) / 2
    out = te[["unique_id", "ds"]].copy()
    for name, q in qs.items():
        m = lgb.LGBMRegressor(
            objective="quantile",
            alpha=q,
            n_estimators=300,
            learning_rate=0.05,
            num_leaves=31,
            min_child_samples=20,
            subsample=0.8,
            subsample_freq=1,
            colsample_bytree=0.8,
            random_state=seed,
            verbose=-1,
        )
        m.fit(tr[cols], tr["y"])
        out[name] = m.predict(te[cols])
    # quantile crossing guard
    for lv in levels:
        out[f"lo_{lv}"] = np.minimum(out[f"lo_{lv}"], out["yhat"])
        out[f"hi_{lv}"] = np.maximum(out[f"hi_{lv}"], out["yhat"])
    return out.reset_index(drop=True)


MODELS = {"seasonal_naive": seasonal_naive, "ets": ets, "sarimax": sarimax, "autoarima": autoarima, "lightgbm": lightgbm}
