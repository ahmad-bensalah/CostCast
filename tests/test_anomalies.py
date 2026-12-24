import pandas as pd

from costcast import anomalies


def _flags(days, uid="s/prod/app", method="forecast_interval"):
    ds = pd.to_datetime(days)
    return pd.DataFrame({"unique_id": uid, "ds": ds, "excess": 5.0, "flag": True, "method": method})


def test_close_flags_merge_into_one_alert():
    a = anomalies.alerts(_flags(["2026-01-01", "2026-01-02", "2026-01-04", "2026-01-20"]))
    assert len(a) == 2
    assert a["start"].iloc[0] == pd.Timestamp("2026-01-01") and a["end"].iloc[0] == pd.Timestamp("2026-01-04")


def test_event_scoring():
    al = anomalies.alerts(_flags(["2026-01-03", "2026-03-01"]))
    truth = pd.DataFrame(
        [
            {"kind": "nat_spike", "site": "s", "env": "prod", "team": "app", "start": "2026-01-01", "end": "2026-01-05"},
            {"kind": "forgotten_gpu", "site": "s", "env": "prod", "team": "app", "start": "2026-02-01", "end": "2026-02-05"},
        ]
    )
    s = anomalies.score(al, truth, match_window=7)["forecast_interval"]
    assert s["alerts"] == 2 and s["precision"] == 0.5
    assert s["recall"] == 0.5 and s["mean_delay_days"] == 2


def test_detectors_run_and_score(cfg):
    r = anomalies.run(cfg, log=lambda *_: None)
    d = r["detectors"]
    assert {"forecast_interval", "forecast_interval_28d", "stl_zscore", "untagged_cost"} <= set(d)
    assert d["untagged_cost"]["injected"] == 3
