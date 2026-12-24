"""Copy the tables Grafana reads from DuckDB to PostgreSQL (Grafana has a built-in Postgres source)."""

from __future__ import annotations

import io

import psycopg

from . import warehouse

TABLES = {
    "gold.fct_series_daily": "series_daily",
    "gold.rpt_tag_coverage": "tag_coverage",
    "gold.rpt_untagged_resources": "untagged_resources",
    "ml.forecast": "forecast",
    "ml.alerts": "alerts",
    "ml.explanations": "explanations",
    "ml.savings_plan": "savings_plan",
    "ml.anomalies_truth": "anomalies_truth",
}
SERVICE_SQL = """select day, site, env, team, service, sum(cost) as cost
                 from gold.fct_daily_cost group by all"""


def _pg_type(dtype) -> str:
    k = dtype.kind
    return {"i": "bigint", "u": "bigint", "f": "double precision", "b": "boolean", "M": "timestamp"}.get(k, "text")


def _copy(conn, name, df) -> int:
    cols = ", ".join(f'"{c}" {_pg_type(df[c].dtype)}' for c in df.columns)
    with conn.cursor() as cur:
        cur.execute(f'drop table if exists "{name}"')
        cur.execute(f'create table "{name}" ({cols})')
        buf = io.StringIO()
        df.to_csv(buf, index=False, header=False)
        buf.seek(0)
        with cur.copy(f'copy "{name}" from stdin with (format csv)') as cp:
            cp.write(buf.read())
    return len(df)


def load(cfg, dsn: str) -> dict:
    out = {}
    with psycopg.connect(dsn, autocommit=True) as conn:
        for src, dst in TABLES.items():
            try:
                df = warehouse.read(cfg, f"select * from {src}")
            except Exception:  # table not built yet (e.g. no backtest run): skip it
                continue
            for c in df.columns:
                if df[c].dtype == object:
                    df[c] = df[c].astype(str)
            out[dst] = _copy(conn, dst, df)
        out["service_daily"] = _copy(conn, "service_daily", warehouse.read(cfg, SERVICE_SQL))
    return out
