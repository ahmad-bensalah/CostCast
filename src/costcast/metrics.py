"""Forecast accuracy and interval coverage."""

from __future__ import annotations

import numpy as np
import pandas as pd


def mae(y, f) -> float:
    return float(np.mean(np.abs(y - f)))


def smape(y, f) -> float:
    """Symmetric MAPE in %, with days where both are zero counted as perfect."""
    den = np.abs(y) + np.abs(f)
    r = np.where(den == 0, 0.0, 2 * np.abs(y - f) / np.where(den == 0, 1, den))
    return float(100 * np.mean(r))


def mape(y, f) -> float:
    """MAPE in %, on days with non-zero actuals only."""
    m = y != 0
    return float(100 * np.mean(np.abs((y[m] - f[m]) / y[m]))) if m.any() else float("nan")


def wape(y, f) -> float:
    """Weighted absolute percentage error in %: sum |error| / sum |actual|."""
    return float(100 * np.sum(np.abs(y - f)) / np.sum(np.abs(y)))


def coverage(y, lo, hi) -> float:
    return float(100 * np.mean((y >= lo) & (y <= hi)))


def score(df: pd.DataFrame, levels) -> dict:
    y, f = df["y"].to_numpy(), df["yhat"].to_numpy()
    out = {"mae": mae(y, f), "mape": mape(y, f), "smape": smape(y, f), "wape": wape(y, f), "n": int(len(df))}
    for lv in levels:
        out[f"coverage_{lv}"] = coverage(y, df[f"lo_{lv}"].to_numpy(), df[f"hi_{lv}"].to_numpy())
    return out
