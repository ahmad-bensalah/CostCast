"""Deterministic explanation of an alert.

The change is the alert's mean daily cost minus the mean daily cost of the 28 days before it,
per dimension (service, usage type, resource, tags). The top contributors and their share of
the change are computed here, in SQL and pandas. An optional LLM (LiteLLM) may rewrite the
computed breakdown into one sentence; it receives the numbers and never computes them.
"""

from __future__ import annotations

import os

import pandas as pd

from . import warehouse

DIMENSIONS = ("service", "usage_type", "resource_id")


def breakdown(cfg, unique_id: str, start, end, baseline_days: int = 28, top: int = 3) -> dict:
    site, env, team = unique_id.split("/")
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    b0 = start - pd.Timedelta(days=baseline_days)
    where = (
        f"site = '{site}' and env = '{env}'"
        if team != "untagged"
        else f"site = 'untagged' and resource_id like '%/{site}-{env}/%'"
    )
    if team != "untagged":
        where += f" and team = '{team}'"
    d = warehouse.read(
        cfg,
        f"""
        select day, service, usage_type, resource_id, cost from gold.fct_daily_cost
        where {where} and day >= '{b0.date()}' and day <= '{end.date()}'""",
    )
    d["day"] = pd.to_datetime(d["day"])
    cur = d[d["day"] >= start]
    base = d[d["day"] < start]
    n_cur = max(1, (end - start).days + 1)
    n_base = baseline_days
    out = {
        "series": unique_id,
        "start": str(start.date()),
        "end": str(end.date()),
        "baseline_per_day": round(base["cost"].sum() / n_base, 2),
        "alert_per_day": round(cur["cost"].sum() / n_cur, 2),
    }
    out["delta_per_day"] = round(out["alert_per_day"] - out["baseline_per_day"], 2)
    for dim in DIMENSIONS:
        c = cur.groupby(dim)["cost"].sum() / n_cur
        b = base.groupby(dim)["cost"].sum() / n_base
        delta = c.sub(b, fill_value=0).sort_values(ascending=False)
        total = delta[delta > 0].sum() or 1.0
        out[dim] = [
            {"value": k, "delta_per_day": round(float(v), 2), "share": round(float(v / total), 3)}
            for k, v in delta.head(top).items()
            if v > 0
        ]
    out["text"] = sentence(out)
    return out


def sentence(b: dict) -> str:
    """A plain template; the numbers come straight from the breakdown."""
    if not b.get("service"):
        return f"{b['series']}: no cost increase against the previous 28 days."
    s, u, r = b["service"][0], (b["usage_type"] or [{}])[0], (b["resource_id"] or [{}])[0]
    res = r.get("value", "").rsplit("/", 1)[-1]
    return (
        f"{b['series']} spent ${b['alert_per_day']:.2f}/day from {b['start']} to {b['end']}, "
        f"${b['delta_per_day']:.2f}/day above the previous 28 days. "
        f"{s['share']:.0%} of the increase is {s['value']}"
        + (f" ({u.get('value')})" if u else "")
        + (f", mostly from {res} (+${r['delta_per_day']:.2f}/day)." if res else ".")
    )


def llm_rewrite(b: dict) -> str | None:
    """Optional: ask an LLM to reword the computed breakdown. Off unless COSTCAST_LLM_MODEL is set."""
    model = os.environ.get("COSTCAST_LLM_MODEL")
    if not model:
        return None
    try:
        import litellm
    except ImportError:
        return None
    facts = {
        k: b[k]
        for k in (
            "series",
            "start",
            "end",
            "baseline_per_day",
            "alert_per_day",
            "delta_per_day",
            "service",
            "usage_type",
            "resource_id",
        )
    }
    msg = (
        "Rewrite these cost facts as one short sentence for an engineer. Use only these numbers, "
        f"do not compute new ones:\n{facts}"
    )
    r = litellm.completion(model=model, messages=[{"role": "user", "content": msg}], max_tokens=120)
    return r.choices[0].message.content.strip()
