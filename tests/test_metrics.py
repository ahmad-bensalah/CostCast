import numpy as np
import pandas as pd
import pytest

from costcast import backtest, metrics


def test_wape_smape_and_coverage():
    y = np.array([10.0, 20.0, 30.0])
    f = np.array([12.0, 18.0, 30.0])
    assert metrics.wape(y, f) == pytest.approx(100 * 4 / 60)
    assert metrics.mae(y, f) == pytest.approx(4 / 3)
    assert metrics.smape(np.array([0.0]), np.array([0.0])) == 0
    assert metrics.coverage(y, y - 1, y + 1) == 100
    assert metrics.coverage(y, y + 1, y + 2) == 0


def test_last_origin_ends_on_last_day():
    last = pd.Timestamp("2026-11-30")
    o = backtest.origins(last, horizon=28, n=3, step=28)
    assert o[-1] + pd.Timedelta(days=28) == last
    assert o[1] - o[0] == pd.Timedelta(days=28)
