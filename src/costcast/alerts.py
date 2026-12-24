"""Send alerts: Slack incoming webhook, and Prometheus metrics that Alertmanager rules fire on."""

from __future__ import annotations

import os

import httpx
from prometheus_client import CollectorRegistry, Gauge, generate_latest


def slack(cfg, text: str) -> bool:
    url = os.environ.get(cfg["alerts"]["slack_webhook_env"], "")
    if not url:
        return False
    r = httpx.post(url, json={"text": text}, timeout=10)
    r.raise_for_status()
    return True


def prometheus(active: list[dict]) -> bytes:
    """Gauges for the API's /metrics: one series per active alert, plus the counts."""
    reg = CollectorRegistry()
    g = Gauge(
        "costcast_anomaly_excess_usd",
        "Daily spend above the forecast upper bound",
        ["series", "site", "env", "team", "alert_id"],
        registry=reg,
    )
    n = Gauge("costcast_active_alerts", "Alerts on the latest day", registry=reg)
    for a in active:
        site, env, team = a["unique_id"].split("/")
        g.labels(a["unique_id"], site, env, team, a["alert_id"]).set(a["excess"])
    n.set(len(active))
    return generate_latest(reg)
