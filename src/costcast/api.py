"""FastAPI app: forecasts, sites, anomalies, savings, the new-site estimate and Prometheus metrics."""

from __future__ import annotations

import json
import logging

import duckdb
from fastapi import FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from . import alerts, config, estimate, warehouse

log = logging.getLogger("costcast.api")
CFG = config.load()
app = FastAPI(
    title="CostCast",
    version="0.1.0",
    description="Azure cost forecasts, anomalies and savings per site, environment and team.",
)
RECEIVED: list[dict] = []  # Alertmanager notifications, kept in memory for the demo


def q(sql: str, params: list | None = None) -> list[dict]:
    try:
        with duckdb.connect(str(CFG.warehouse), read_only=True) as con:
            df = con.execute(sql, params or []).df()
    except duckdb.Error as e:
        raise HTTPException(503, f"warehouse not ready: {e}") from e
    for c in df.columns:
        if str(df[c].dtype).startswith("datetime"):
            df[c] = df[c].dt.strftime("%Y-%m-%d")
    return json.loads(df.to_json(orient="records"))


@app.get("/health")
def health():
    return {"status": "ok", "warehouse": CFG.warehouse.exists()}


@app.get("/sites")
def sites():
    return q("""select site, max(month) as latest_month, last(sensors order by month) as sensors,
                       last(users order by month) as users, last(data_gb order by month) as data_gb,
                       last(cost order by month) as last_month_cost
                from gold.fct_site_month group by site order by site""")


@app.get("/sites/{site_id}")
def site(site_id: str, days: int = Query(30, ge=1, le=365)):
    rows = q(
        """select env, team, sum(cost) as cost from gold.fct_series_daily
                where site = ? and day > (select max(day) from gold.fct_series_daily) - ?::int
                group by all order by cost desc""",
        [site_id, days],
    )
    if not rows:
        raise HTTPException(404, f"unknown site {site_id}")
    fc = q(
        """select env, team, sum(yhat) as forecast_90d, sum(lo_80) as lo_80, sum(hi_80) as hi_80
              from ml.forecast where site = ? group by all order by forecast_90d desc""",
        [site_id],
    )
    return {
        "site": site_id,
        "last_days": days,
        "cost_by_env_team": rows,
        "forecast_90d": fc,
        "total_last_days": round(sum(r["cost"] for r in rows), 2),
    }


@app.get("/forecast")
def forecast(site: str | None = None, env: str | None = None, team: str | None = None, daily: bool = False):
    where, params = [], []
    for col, val in (("site", site), ("env", env), ("team", team)):
        if val:
            where.append(f"{col} = ?")
            params.append(val)
    w = ("where " + " and ".join(where)) if where else ""
    if daily:
        return q(
            f"""select ds, sum(yhat) as yhat, sum(lo_80) as lo_80, sum(hi_80) as hi_80,
                            sum(lo_95) as lo_95, sum(hi_95) as hi_95
                     from ml.forecast {w} group by ds order by ds""",
            params,
        )
    return q(
        f"""select unique_id as series, model, min(ds) as start, max(ds) as end, sum(yhat) as total,
                        sum(lo_80) as lo_80, sum(hi_80) as hi_80
                 from ml.forecast {w} group by all order by total desc""",
        params,
    )


@app.get("/anomalies")
def anomalies(method: str = "forecast_interval", limit: int = Query(50, le=500)):
    return q(
        """select a.alert_id, a.unique_id as series, a.start, a.end, a.excess, e.text
                from ml.alerts a left join ml.explanations e using (alert_id)
                where a.method = ? order by a.start desc limit ?""",
        [method, limit],
    )


@app.get("/savings")
def savings(limit: int = Query(20, le=500)):
    return q("select * from ml.savings_plan order by rank limit ?", [limit])


class SiteSize(BaseModel):
    sensors: float = Field(ge=0)
    users: float = Field(ge=0)
    data_gb: float = Field(ge=0)


@app.post("/estimate")
def post_estimate(body: SiteSize):
    p = CFG.reports_dir / "estimate_model.json"
    if not p.exists():
        raise HTTPException(503, "run `costcast estimate` first")
    return estimate.predict(json.loads(p.read_text()), **body.model_dump())


@app.get("/metrics")
def metrics():
    try:
        active = warehouse.read(CFG, "select * from ml.active_alerts").to_dict("records")
    except duckdb.Error:
        active = []
    return Response(alerts.prometheus(active), media_type="text/plain; version=0.0.4")


@app.post("/alertmanager")
async def alertmanager(req: Request):
    """Webhook receiver for Alertmanager, so the demo shows the full path without Slack."""
    body = await req.json()
    for a in body.get("alerts", []):
        RECEIVED.append({"status": a.get("status"), "labels": a.get("labels"), "startsAt": a.get("startsAt")})
        log.warning("alertmanager: %s %s", a.get("status"), a.get("labels"))
    return {"received": len(body.get("alerts", []))}


@app.get("/alertmanager")
def alertmanager_log():
    return RECEIVED[-50:]
