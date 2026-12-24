"""costcast command line. Each step writes its section of reports/metrics.json."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
from datetime import UTC, datetime

from . import config as config_mod


def _metrics_path(cfg):
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    return cfg.reports_dir / "metrics.json"


def update(cfg, section: str, value) -> None:
    p = _metrics_path(cfg)
    doc = json.loads(p.read_text()) if p.exists() else {}
    doc[section] = value
    doc["run"] = {
        "config": cfg.path.name,
        "seed": cfg["generator"]["seed"],
        "updated": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "python": platform.python_version(),
        "cpus": os.cpu_count(),
    }
    p.write_text(json.dumps(doc, indent=2, default=str) + "\n")


def _timed(cfg, name, fn):
    t0 = time.perf_counter()
    out = fn()
    secs = round(time.perf_counter() - t0, 1)
    if isinstance(out, dict):
        out["seconds"] = secs
    update(cfg, name, out)
    print(f"[{name}] {secs}s")
    return out


def cmd_download(cfg, a):
    from . import profile

    print(profile.download(cfg.data_dir / "raw"))


def cmd_profile(cfg, a):
    from . import profile

    doc = profile.build(cfg.data_dir / "raw")
    print(f"{len(doc['prices'])} prices -> {profile.SEED}")


def cmd_generate(cfg, a):
    from . import generate

    _timed(
        cfg,
        "data",
        lambda: {"source": "synthetic, calibrated on Azure FOCUS 1.0 example export", "rows": generate.write(cfg)},
    )


def cmd_build(cfg, a):
    from . import monitor, warehouse

    def go():
        monitor.dbt_build(cfg)
        s = (
            warehouse.read(
                cfg,
                """
            select count(*) as n_rows, count(distinct day) as n_days, round(sum(billed_cost), 2) as total_cost,
                   min(day) as first_day, max(day) as last_day from silver.stg_focus_costs""",
            )
            .iloc[0]
            .to_dict()
        )
        tc = warehouse.read(cfg, "select month, coverage from gold.rpt_tag_coverage order by month")
        top = warehouse.read(cfg, "select * from gold.rpt_untagged_resources limit 5")
        n = warehouse.read(cfg, "select count(distinct series_id) n from gold.fct_series_daily")["n"][0]
        return {
            "silver": s,
            "series": int(n),
            "tag_coverage": {
                "overall": float((tc["coverage"] * 1).mean()),
                "min_month": str(tc.loc[tc["coverage"].idxmin(), "month"])[:7],
                "min": float(tc["coverage"].min()),
            },
            "top_untagged": top[["resource_name", "untagged_cost"]].round(2).to_dict("records"),
        }

    _timed(cfg, "warehouse", go)


def cmd_backtest(cfg, a):
    from . import backtest

    _timed(cfg, "backtest", lambda: backtest.run(cfg))


def cmd_forecast(cfg, a):
    from . import forecast

    _timed(cfg, "forecast", lambda: forecast.run(cfg))


def cmd_detect(cfg, a):
    from . import anomalies, explain, warehouse

    def go():
        r = anomalies.run(cfg)
        al = warehouse.read(cfg, "select * from ml.alerts where method = 'forecast_interval' order by excess desc")
        ex = [
            explain.breakdown(cfg, x.unique_id, x.start, x.end) | {"alert_id": x.alert_id}
            for x in al.head(int(a.explain)).itertuples()
        ]
        warehouse.write(
            cfg,
            "explanations",
            __import__("pandas").DataFrame(
                [
                    {
                        "alert_id": e["alert_id"],
                        "series": e["series"],
                        "start": e["start"],
                        "end": e["end"],
                        "delta_per_day": e["delta_per_day"],
                        "text": e["text"],
                    }
                    for e in ex
                ]
            ),
        )
        r["examples"] = [{k: e[k] for k in ("alert_id", "series", "start", "end", "delta_per_day", "text")} for e in ex[:5]]
        return r

    _timed(cfg, "anomalies", go)


def cmd_estimate(cfg, a):
    from . import estimate

    def go():
        ev = estimate.evaluate(cfg)
        m = estimate.fit_final(cfg)
        ev["example"] = {
            "input": {"sensors": 5000, "users": 200, "data_gb": 900},
            "output": estimate.predict(m, sensors=5000, users=200, data_gb=900),
        }
        return ev

    _timed(cfg, "estimate", go)


def cmd_savings(cfg, a):
    from . import savings

    _timed(cfg, "savings", lambda: savings.export(cfg, savings.find(cfg)) | {"reservations": savings.coverage(cfg)})


def cmd_run(cfg, a):
    a.explain = 20
    steps = [cmd_generate, cmd_build, cmd_backtest, cmd_forecast, cmd_detect, cmd_estimate, cmd_savings]
    if a.skip_backtest:  # the forecast then uses AutoETS for every series
        steps.remove(cmd_backtest)
    for step in steps:
        step(cfg, a)


def cmd_demo(cfg, a):
    from . import alerts, monitor

    inj = monitor.inject_demo(cfg, a.series)
    print(f"injected a GPU VM on {inj['series']} for {inj['days']} days (${inj['gpu_cost_per_day']}/day)")
    monitor.dbt_build(cfg)
    active = monitor.check(cfg, days=inj["days"])
    if active.empty:
        print("no alert")
        return
    for e in monitor.explain_active(cfg, active):
        print(f"ALERT {e['alert_id']}: {e['text']}")
        sent = alerts.slack(cfg, f":rotating_light: {e['text']}")
        print("  slack:", "sent" if sent else f"skipped (set {cfg['alerts']['slack_webhook_env']})")
    update(cfg, "demo", {"injected": inj, "alerts": active.astype(str).to_dict("records")})


def cmd_reset_demo(cfg, a):
    import pandas as pd

    from . import monitor, warehouse

    p = cfg.data_dir / "bronze" / "focus_costs_demo.parquet"
    p.unlink(missing_ok=True)
    monitor.dbt_build(cfg)
    # clear the live alerts too, so /metrics stops exporting the demo alert
    empty = pd.DataFrame(
        {
            "unique_id": pd.Series(dtype=str),
            "start": pd.Series(dtype="datetime64[ns]"),
            "end": pd.Series(dtype="datetime64[ns]"),
            "excess": pd.Series(dtype=float),
            "days": pd.Series(dtype=int),
            "alert_id": pd.Series(dtype=str),
        }
    )
    warehouse.write(cfg, "active_alerts", empty)
    print("demo rows and live alerts removed")


def cmd_serve(cfg, a):
    import uvicorn

    uvicorn.run("costcast.api:app", host=a.host, port=a.port)


def cmd_load_pg(cfg, a):
    from . import pgload

    print(pgload.load(cfg, os.environ.get("COSTCAST_PG_DSN", "postgresql://costcast:costcast@localhost:5432/costcast")))


def cmd_azure(cfg, a):
    from . import azure_source

    print(json.dumps(azure_source.pull(cfg), indent=2, default=str))


def cmd_opencost_values(cfg, a):
    from . import opencost

    print(opencost.values_yaml(), end="")


def cmd_k8s_export(cfg, a):
    from . import opencost

    _timed(cfg, "k8s_allocation", lambda: opencost.export(cfg, a.url, a.window))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="costcast")
    ap.add_argument("--config", default=None, help="TOML settings (default config.toml or $COSTCAST_CONFIG)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn, help_ in [
        ("download", cmd_download, "download Microsoft's Azure FOCUS example export (204 MB, not committed)"),
        ("profile", cmd_profile, "rebuild seed/azure_prices.json from the export and the Retail Prices API"),
        ("generate", cmd_generate, "write the synthetic bronze parquet files"),
        ("build", cmd_build, "dbt build: silver, gold and data tests"),
        ("backtest", cmd_backtest, "rolling-origin backtest and model selection"),
        ("forecast", cmd_forecast, "90-day forecast per series"),
        ("detect", cmd_detect, "anomaly detection, scoring and explanations"),
        ("estimate", cmd_estimate, "new-site estimate, leave-one-site-out"),
        ("savings", cmd_savings, "savings plan (CSV + markdown)"),
        ("run", cmd_run, "generate, build, backtest, forecast, detect, estimate, savings"),
        ("demo", cmd_demo, "inject a forgotten GPU VM and show the alert and its explanation"),
        ("reset-demo", cmd_reset_demo, "remove the demo rows"),
        ("serve", cmd_serve, "FastAPI app"),
        ("load-pg", cmd_load_pg, "copy gold and ml tables to PostgreSQL for Grafana"),
        ("opencost-values", cmd_opencost_values, "print the OpenCost Helm values with Azure prices"),
        ("k8s-export", cmd_k8s_export, "export the OpenCost allocation to gold.k8s_allocation"),
        ("azure", cmd_azure, "pull cost by tag from Azure Cost Management (read-only, needs az login)"),
    ]:
        p = sub.add_parser(name, help=help_)
        p.set_defaults(fn=fn)
        if name == "run":
            p.add_argument("--skip-backtest", action="store_true", help="skip the ~10 min backtest")
        if name == "detect":
            p.add_argument("--explain", default=20, help="explain the N largest alerts")
        if name == "demo":
            p.add_argument("--series", default=None)
        if name == "k8s-export":
            p.add_argument("--url", default="http://localhost:9003")
            p.add_argument("--window", default="1h")
        if name == "serve":
            p.add_argument("--host", default="0.0.0.0")
            p.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    cfg = config_mod.load(a.config)
    a.fn(cfg, a)


if __name__ == "__main__":
    sys.exit(main())
