"""Savings finder: rules on inventory, utilisation and the last 30 days of cost.

Each finding has an estimated monthly saving and an action. Savings use the same prices the
costs were billed at (see seed/azure_prices.json). The plan is ranked by monthly saving and
exported as CSV and markdown.
"""

from __future__ import annotations

import pandas as pd

from . import profile, warehouse

DAYS = 30
MONTH = 730 / 24  # days per month used by Azure monthly prices


def _recent(cfg) -> tuple[pd.DataFrame, pd.Timestamp]:
    last = pd.Timestamp(warehouse.read(cfg, "select max(day) d from gold.fct_daily_cost")["d"][0])
    cost = warehouse.read(
        cfg,
        f"""
        select resource_id, sum(cost) as cost_30d, sum(quantity) as qty_30d
        from gold.fct_daily_cost where day > '{(last - pd.Timedelta(days=DAYS)).date()}'
        group by 1""",
    )
    return cost, last


def find(cfg) -> pd.DataFrame:
    P = profile.load()
    inv = warehouse.read(cfg, "select * from silver.stg_resources")
    cost, last = _recent(cfg)
    util = warehouse.read(
        cfg,
        f"""
        select resource_id, avg(cpu_avg) as cpu_avg, max(cpu_max) as cpu_max, count(*) as days_on
        from silver.stg_utilisation where day > '{(last - pd.Timedelta(days=DAYS)).date()}' group by 1""",
    )
    r = inv.merge(cost, on="resource_id", how="inner").merge(util, on="resource_id", how="left")
    r["monthly"] = r["cost_30d"] * MONTH / DAYS
    out = []

    def add(row, rule, saving, action):
        out.append(
            dict(
                rule=rule,
                resource_id=row.resource_id,
                resource=row.resource_name,
                site=row.site,
                env=row.env,
                team=row.team,
                monthly_cost=round(row.monthly, 2),
                monthly_saving=round(saving, 2),
                action=action,
            )
        )

    vms = r[r["resource_type"] == "Microsoft.Compute/virtualMachines"]
    for row in vms.itertuples():
        if pd.notna(row.cpu_avg) and row.cpu_avg < 0.05:
            add(row, "idle_vm", row.monthly, f"Average CPU {row.cpu_avg:.1%} over {DAYS} days: deallocate or delete it.")
        elif row.sku == "Standard_D4s_v3" and pd.notna(row.cpu_max) and row.cpu_max < 0.30:
            saving = row.monthly * (1 - P["vm_d2s_v3"] / P["vm_d4s_v3"])
            add(row, "oversized_vm", saving, f"Peak CPU {row.cpu_max:.0%} over {DAYS} days: resize D4s v3 to D2s v3.")
    disks = r[(r["resource_type"] == "Microsoft.Compute/disks") & (r["attached"] == False)]  # noqa: E712
    for row in disks.itertuples():
        add(row, "unattached_disk", row.monthly, "Disk attached to no VM: snapshot it if needed, then delete it.")
    blobs = r[(r["resource_type"] == "Microsoft.Storage/storageAccounts") & (r["lifecycle_policy"] == False)]  # noqa: E712
    for row in blobs.itertuples():
        # moving data older than 30 days to Cool; assume half the volume is that old
        share_cool = 0.5
        saving = row.monthly * share_cool * (1 - P["blob_cool_lrs_gb"] / P["blob_hot_lrs_gb_retail"])
        add(
            row,
            "no_lifecycle_rule",
            saving,
            "No lifecycle rule: move blobs older than 30 days to Cool (assumes half the data is that old).",
        )
    snaps = r[(r["resource_type"] == "Microsoft.Compute/snapshots") & (r["snapshot_age_days"] > 90)]
    for row in snaps.itertuples():
        add(row, "old_snapshot", row.monthly, f"Snapshot is {int(row.snapshot_age_days)} days old: delete it.")
    steady = vms[
        (vms["sku"] == "Standard_D2s_v3")
        & (~vms["reserved"])
        & (vms["env"] == "prod")
        & (vms["days_on"] >= DAYS - 1)
        & ~(vms["cpu_avg"] < 0.05)
    ]
    for row in steady.itertuples():
        saving = row.monthly * (1 - P["vm_d2s_v3_reserved"] / P["vm_d2s_v3"])
        add(row, "no_reservation", saving, "Runs 24/7 at pay-as-you-go price: cover it with a 1-year reservation.")
    plan = pd.DataFrame(out).sort_values("monthly_saving", ascending=False).reset_index(drop=True)
    plan.insert(0, "rank", range(1, len(plan) + 1))
    return plan


def coverage(cfg) -> dict:
    """Reservation coverage of always-on prod VM hours in the last 30 days."""
    _, last = _recent(cfg)
    d = warehouse.read(
        cfg,
        f"""
        select coalesce(commitment, 'PAYG') as kind, sum(quantity) as hours
        from gold.fct_daily_cost
        where usage_type in ('D2 v3/D2s v3', 'D4 v3/D4s v3') and env = 'prod'
          and day > '{(last - pd.Timedelta(days=DAYS)).date()}'
        group by 1""",
    )
    tot = d["hours"].sum()
    res = d.loc[d["kind"] == "Reservation", "hours"].sum()
    return {"prod_vm_hours_30d": float(tot), "reserved_share": float(res / tot) if tot else 0.0}


def export(cfg, plan: pd.DataFrame) -> dict:
    rep = cfg.reports_dir
    rep.mkdir(parents=True, exist_ok=True)
    plan.to_csv(rep / "savings_plan.csv", index=False)
    by_rule = plan.groupby("rule").agg(findings=("rank", "size"), monthly_saving=("monthly_saving", "sum"))
    lines = [
        "# Savings plan",
        "",
        f"{len(plan)} findings, ${plan['monthly_saving'].sum():,.2f} per month in total. "
        "Generated by `costcast savings` on the synthetic dataset.",
        "",
        "| Rule | Findings | Monthly saving (USD) |",
        "|---|---|---|",
    ]
    lines += [
        f"| {k} | {int(v.findings)} | {v.monthly_saving:,.2f} |"
        for k, v in by_rule.sort_values("monthly_saving", ascending=False).iterrows()
    ]
    lines += ["", "## Top 15 actions", "", "| # | Resource | Site/env/team | Saving | Action |", "|---|---|---|---|---|"]
    for r in plan.head(15).itertuples():
        lines.append(f"| {r.rank} | `{r.resource}` | {r.site}/{r.env}/{r.team} | ${r.monthly_saving:,.2f} | {r.action} |")
    (rep / "savings_plan.md").write_text("\n".join(lines) + "\n")
    warehouse.write(cfg, "savings_plan", plan)
    return {
        "findings": int(len(plan)),
        "monthly_saving": float(plan["monthly_saving"].sum()),
        "by_rule": {
            k: {"findings": int(v.findings), "monthly_saving": float(v.monthly_saving)} for k, v in by_rule.iterrows()
        },
    }
