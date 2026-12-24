"""Latest-days check and the live demo.

`check` fits AutoETS on each series up to `days` days ago and flags the last `days` days, the same
rule as the forecast_interval detector. `inject_demo` appends a forgotten GPU VM to one series for
the next 3 days, as new FOCUS rows in bronze, so `make demo` shows a real alert end to end.
"""

from __future__ import annotations

import json
import subprocess

import pandas as pd
from statsforecast import StatsForecast
from statsforecast.models import AutoETS

from . import ROOT, explain, profile, warehouse


def check(cfg, days: int = 3) -> pd.DataFrame:
    a = cfg["anomaly"]
    df = warehouse.series(cfg)
    cut = df["ds"].max() - pd.Timedelta(days=days)
    train, test = df[df["ds"] <= cut], df[df["ds"] > cut]
    sf = StatsForecast(models=[AutoETS(season_length=7)], freq="D", n_jobs=-1)
    fc = sf.forecast(df=train[["unique_id", "ds", "y"]], h=days, level=[a["level"]])
    fc = fc.rename(columns={"AutoETS": "yhat", f"AutoETS-hi-{a['level']}": "hi"})
    r = test.merge(fc[["unique_id", "ds", "yhat", "hi"]], on=["unique_id", "ds"])
    r["excess"] = r["y"] - r["hi"]
    flagged = r[r["excess"] >= a["min_excess"]]
    out = (
        flagged.groupby("unique_id")
        .agg(start=("ds", "min"), end=("ds", "max"), excess=("excess", "sum"), days=("ds", "size"))
        .reset_index()
    )
    out["alert_id"] = [f"LIVE-{i + 1:03d}" for i in range(len(out))]
    warehouse.write(cfg, "active_alerts", out)
    return out


def inject_demo(cfg, series: str | None = None, days: int = 3) -> dict:
    """Append `days` new days of normal spend for every resource, plus a GPU VM on one series."""
    bronze = cfg.data_dir / "bronze"
    f = pd.read_parquet(bronze / "focus_costs.parquet")
    f = f[f["ChargeCategory"] == "Usage"]
    last = f["ChargePeriodStart"].max()
    base = f[f["ChargePeriodStart"] > last - pd.Timedelta(days=7)]
    if series is None:
        series = "site-01/dev/data"
    site, env, team = series.split("/")
    rows = []
    for d in range(1, days + 1):
        day = last + pd.Timedelta(days=d)
        same_dow = base[base["ChargePeriodStart"].dt.day_of_week == day.day_of_week].copy()
        same_dow["ChargePeriodStart"] = day
        same_dow["ChargePeriodEnd"] = day + pd.Timedelta(days=1)
        rows.append(same_dow)
        price = profile.load()["vm_nc4as_t4_v3"]
        rid = (
            f"/subscriptions/{site}-{env}/resourceGroups/rg-{site}-{env}-{team}"
            "/providers/Microsoft.Compute/virtualMachines/vm-gpu-demo"
        )
        rows.append(
            pd.DataFrame(
                [
                    {
                        "ChargePeriodStart": day,
                        "ChargePeriodEnd": day + pd.Timedelta(days=1),
                        "BillingCurrency": "USD",
                        "ChargeCategory": "Usage",
                        "BilledCost": 24 * price,
                        "EffectiveCost": 24 * price,
                        "ListCost": 24 * price,
                        "ConsumedQuantity": 24.0,
                        "ConsumedUnit": "Hours",
                        "PricingUnit": "Hours",
                        "x_EffectiveUnitPrice": price,
                        "CommitmentDiscountType": None,
                        "ServiceName": "Virtual Machines",
                        "ServiceCategory": "Compute",
                        "x_SkuMeterCategory": "Virtual Machines",
                        "x_SkuMeterName": "NC4as T4 v3",
                        "ResourceId": rid,
                        "ResourceName": "vm-gpu-demo",
                        "ResourceType": "Microsoft.Compute/virtualMachines",
                        "RegionName": "East US",
                        "SubAccountName": f"{site}-{env}",
                        "ProviderName": "Microsoft",
                        "Tags": json.dumps({"site": site, "env": env, "team": team}),
                    }
                ]
            )
        )
    new = pd.concat(rows, ignore_index=True)
    new["x_RowId"] = (
        new["ResourceId"].fillna(new["ServiceName"])
        + "|"
        + new["ChargePeriodStart"].dt.strftime("%Y-%m-%d")
        + "|"
        + new["x_SkuMeterName"].fillna("")
        + "|"
        + new["ChargeCategory"]
    )
    new.to_parquet(bronze / "focus_costs_demo.parquet", index=False)
    return {"series": series, "days": days, "rows": int(len(new)), "gpu_cost_per_day": round(24 * price, 2)}


def dbt_build(cfg) -> None:
    env = {"COSTCAST_BRONZE": str(cfg.data_dir / "bronze"), "COSTCAST_WAREHOUSE": str(cfg.warehouse)}
    import os

    subprocess.run(
        [
            str(ROOT / ".venv" / "bin" / "dbt") if (ROOT / ".venv").exists() else "dbt",
            "build",
            "--project-dir",
            str(ROOT / "dbt"),
            "--profiles-dir",
            str(ROOT / "dbt"),
            "--quiet",
        ],
        check=True,
        env=os.environ | env,
    )


def explain_active(cfg, active: pd.DataFrame) -> list[dict]:
    return [explain.breakdown(cfg, r.unique_id, r.start, r.end) | {"alert_id": r.alert_id} for r in active.itertuples()]
