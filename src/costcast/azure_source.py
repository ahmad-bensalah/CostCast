"""Optional source: Azure Cost Management Query API, grouped by tag (read-only).

Behind `[source] kind = "azure"` and the `azure` extra. Credentials come from the Azure CLI login
(`az login`) through DefaultAzureCredential; nothing is stored in the repo. The rows are written
as FOCUS-like bronze parquet, so the same dbt models read them.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pandas as pd


def pull(cfg) -> dict:
    from azure.identity import DefaultAzureCredential
    from azure.mgmt.costmanagement import CostManagementClient
    from azure.mgmt.costmanagement.models import (
        QueryAggregation,
        QueryDataset,
        QueryDefinition,
        QueryGrouping,
        QueryTimePeriod,
    )

    src = cfg["source"]
    scope = src.get("azure_scope") or os.environ.get("AZURE_COST_SCOPE", "")
    if not scope:
        raise SystemExit("set [source] azure_scope or AZURE_COST_SCOPE, e.g. /subscriptions/<id>")
    end = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=int(src.get("azure_days", 30)))
    client = CostManagementClient(DefaultAzureCredential())
    # the API allows two groupings: the service and the site tag
    groups = [
        QueryGrouping(type="Dimension", name="ServiceName"),
        QueryGrouping(type="TagKey", name=src.get("azure_tag", "site")),
    ]
    q = QueryDefinition(
        type="ActualCost",
        timeframe="Custom",
        time_period=QueryTimePeriod(from_property=start, to=end),
        dataset=QueryDataset(
            granularity="Daily", aggregation={"cost": QueryAggregation(name="Cost", function="Sum")}, grouping=groups
        ),
    )
    res = client.query.usage(scope=scope, parameters=q)
    cols = [c.name for c in res.columns]
    df = pd.DataFrame(res.rows, columns=cols)
    out = {"scope": scope, "from": str(start.date()), "to": str(end.date()), "rows": int(len(df)), "columns": cols}
    if len(df):
        df["ChargePeriodStart"] = pd.to_datetime(df["UsageDate"].astype(str), format="%Y%m%d")
        out["total_cost"] = float(df["Cost"].sum())
        out["currency"] = str(df["Currency"].iloc[0]) if "Currency" in df else None
        if "TagValue" in df and df["Cost"].sum():
            tagged = df["TagValue"].fillna("").astype(str).str.len() > 0
            out["tagged_share"] = float(df.loc[tagged, "Cost"].sum() / df["Cost"].sum())
        out["by_service"] = df.groupby("ServiceName")["Cost"].sum().round(2).sort_values(ascending=False).to_dict()
        raw = cfg.data_dir / "azure"
        raw.mkdir(parents=True, exist_ok=True)
        df.to_parquet(raw / "cost_by_resource.parquet", index=False)
    return out
