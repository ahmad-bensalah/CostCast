"""Read gold tables and write ML outputs to the DuckDB warehouse."""

from __future__ import annotations

import duckdb
import pandas as pd


def read(cfg, sql: str) -> pd.DataFrame:
    with duckdb.connect(str(cfg.warehouse), read_only=True) as con:
        return con.execute(sql).df()


def series(cfg) -> pd.DataFrame:
    """Daily cost per series, as StatsForecast wants it: unique_id, ds, y (+ site, env, team)."""
    df = read(cfg, "select series_id, site, env, team, day, cost from gold.fct_series_daily order by 1, 5")
    df = df.rename(columns={"series_id": "unique_id", "day": "ds", "cost": "y"})
    df["ds"] = pd.to_datetime(df["ds"])
    return df


def write(cfg, table: str, df: pd.DataFrame, schema: str = "ml") -> None:
    with duckdb.connect(str(cfg.warehouse)) as con:
        con.execute(f"create schema if not exists {schema}")
        con.register("df", df)
        con.execute(f"create or replace table {schema}.{table} as select * from df")
