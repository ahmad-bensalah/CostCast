"""Seeded synthetic Azure cost history in FOCUS 1.0 shape.

Every unit price comes from `seed/azure_prices.json` (Microsoft's Azure FOCUS example export and the
Azure Retail Prices API). The quantities are synthetic: one "site" per customer, three
environments, three teams, sites onboarding over time, weekly patterns, and injected anomalies
whose ground truth is written next to the data so detection can be scored.

Outputs in <data>/bronze/:
  focus_costs.parquet      daily FOCUS rows (with ~0.3% duplicated rows, as re-delivered exports have)
  resources.parquet        inventory: SKU, created date, disk attachment, lifecycle policy, snapshot age
  utilisation.parquet      daily average and max CPU per VM
  site_features.parquet    monthly sensors, users and data volume per site
  anomalies_truth.parquet  the injected anomalies
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import profile

HOURS = 24.0
MONTH_HOURS = 730.0
DAY_OF_MONTH = HOURS / MONTH_HOURS  # share of a monthly price billed per day

ENV_SCALE = {"prod": 1.0, "staging": 0.35, "dev": 0.25}
REGIONS = ["East US", "East US 2", "West Europe", "North Europe"]

# Tag spellings seen in real exports; silver normalises them.
TAG_KEYS = {
    "site": ["site", "Site", "customer_site"],
    "env": ["env", "Environment", "environment"],
    "team": ["team", "Team", "owner_team"],
}
ENV_VALUES = {
    "prod": ["prod", "Prod", "production"],
    "staging": ["staging", "Staging", "stg"],
    "dev": ["dev", "Dev", "development"],
}


@dataclass
class Resource:
    rid: str
    name: str
    rtype: str
    service: str
    category: str
    meter_cat: str
    meter: str
    unit: str
    site: str
    env: str
    team: str
    region: str
    tags: dict
    qty: np.ndarray  # consumed quantity per day
    price: float
    reserved_price: float | None = None  # if covered by a reservation
    inv: dict = field(default_factory=dict)


def _sites(rng: np.random.Generator, n: int, days: int) -> pd.DataFrame:
    rows = []
    for i in range(n):
        # the first 4 sites exist at the start; the others onboard across the first year
        onboard = 0 if i < 4 else int(rng.integers(60, min(days - 120, 420)))
        sensors = int(rng.integers(400, 12000))
        users = int(rng.integers(15, 600))
        data_gb = int(sensors * rng.uniform(0.08, 0.35))
        growth = rng.uniform(0.005, 0.03)  # monthly growth of the site's size
        rows.append(
            dict(
                site=f"site-{i + 1:02d}",
                onboard=onboard,
                sensors=sensors,
                users=users,
                data_gb=data_gb,
                growth=growth,
                region=REGIONS[i % len(REGIONS)],
                reserved_share=float(rng.choice([0.0, 0.5, 1.0])),
            )
        )
    return pd.DataFrame(rows)


def _ramp(days: int, onboard: int, ramp: int = 30) -> np.ndarray:
    t = np.arange(days)
    return np.clip((t - onboard) / ramp, 0, 1) * (t >= onboard)


def _size_curve(days: int, onboard: int, growth: float) -> np.ndarray:
    t = np.maximum(np.arange(days) - onboard, 0)
    return (1 + growth) ** (t / 30.4)


def _tags(rng, site, env, team) -> dict:
    return {
        rng.choice(TAG_KEYS["site"]): site,
        rng.choice(TAG_KEYS["env"]): rng.choice(ENV_VALUES[env]),
        rng.choice(TAG_KEYS["team"]): team,
        "app": "costcast-demo",
    }


def build(cfg) -> dict[str, pd.DataFrame]:
    g = cfg["generator"]
    rng = np.random.default_rng(g["seed"])
    days = int(g["days"])
    dates = pd.date_range(g["start"], periods=days, freq="D")
    weekday = (dates.day_of_week < 5).astype(float)
    P = profile.load()
    sites = _sites(rng, int(g["sites"]), days)
    envs = g["environments"]

    resources: list[Resource] = []
    util_rows = []

    def add(
        site_row,
        env,
        team,
        kind,
        rtype,
        service,
        category,
        meter_cat,
        meter,
        unit,
        qty,
        price,
        reserved_price=None,
        inv=None,
    ):
        n = sum(1 for r in resources if r.site == site_row.site and r.env == env and r.team == team)
        rid = (
            f"/subscriptions/{site_row.site}-{env}/resourceGroups/rg-{site_row.site}-{env}-{team}"
            f"/providers/{rtype}/{kind}-{n:02d}"
        )
        resources.append(
            Resource(
                rid=rid,
                name=f"{kind}-{site_row.site}-{env}-{team}-{n:02d}",
                rtype=rtype,
                service=service,
                category=category,
                meter_cat=meter_cat,
                meter=meter,
                unit=unit,
                site=site_row.site,
                env=env,
                team=team,
                region=site_row.region,
                tags=_tags(rng, site_row.site, env, team),
                qty=qty,
                price=price,
                reserved_price=reserved_price,
                inv=inv or {},
            )
        )
        return resources[-1]

    for s in sites.itertuples():
        live = _ramp(days, s.onboard)
        size = _size_curve(days, s.onboard, s.growth)
        for env in envs:
            k = ENV_SCALE.get(env, 0.3)
            # non-prod VMs are shut down at weekends; prod traffic dips at weekends
            vm_hours = HOURS * (np.ones(days) if env == "prod" else weekday)
            traffic = np.where(weekday > 0, 1.0, 0.72) if env == "prod" else np.where(weekday > 0, 1.0, 0.25)
            noise = lambda sd=0.06: rng.lognormal(0, sd, days)  # noqa: E731

            # --- platform team: network, cluster, logs
            add(
                s,
                env,
                "platform",
                "lb",
                "Microsoft.Network/loadBalancers",
                "Load Balancer",
                "Networking",
                "Load Balancer",
                "Standard Included LB Rules and Outbound Rules",
                "Hours",
                HOURS * live * max(1, round(3 * k)),
                P["lb_rules_hour"],
            )
            add(
                s,
                env,
                "platform",
                "pip",
                "Microsoft.Network/publicIPAddresses",
                "Virtual Network",
                "Networking",
                "Virtual Network",
                "Standard IPv4 Static Public IP",
                "Hours",
                HOURS * live * max(1, round(4 * k)),
                P["public_ip_hour"],
            )
            add(
                s,
                env,
                "platform",
                "natgw",
                "Microsoft.Network/natGateways",
                "NAT Gateway",
                "Networking",
                "NAT Gateway",
                "Standard Gateway",
                "Hours",
                HOURS * live,
                P["nat_gateway_hour"],
            )
            add(
                s,
                env,
                "platform",
                "natgw-data",
                "Microsoft.Network/natGateways",
                "NAT Gateway",
                "Networking",
                "NAT Gateway",
                "Standard Data Processed",
                "GB",
                s.sensors * 0.015 * k * size * traffic * live * noise(0.1),
                P["nat_data_gb"],
            )
            if env == "prod":
                add(
                    s,
                    env,
                    "platform",
                    "aks",
                    "Microsoft.ContainerService/managedClusters",
                    "Azure Kubernetes Service",
                    "Compute",
                    "Azure Kubernetes Service",
                    "Standard Uptime SLA",
                    "Hours",
                    HOURS * live,
                    P["aks_sla_hour"],
                )
            add(
                s,
                env,
                "platform",
                "logs",
                "Microsoft.OperationalInsights/workspaces",
                "Azure Monitor",
                "Management and Governance",
                "Log Analytics",
                "Pay-as-you-go Data Ingestion",
                "GB",
                s.sensors * 0.0006 * k * size * traffic * live * noise(0.12),
                P["log_ingest_gb"],
            )

            # --- app team: web VMs, their disks, egress
            n_web = max(1, round((1 + s.users / 120) * k))
            for _ in range(n_web):
                prod_reserved = env == "prod" and rng.random() < s.reserved_share
                cpu = rng.uniform(0.25, 0.6)
                inv = {"sku": "Standard_D2s_v3", "idle": False}
                if env != "prod" and rng.random() < 0.12:  # a forgotten, idle test VM
                    cpu, inv["idle"] = rng.uniform(0.01, 0.03), True
                vm = add(
                    s,
                    env,
                    "app",
                    "vm-web",
                    "Microsoft.Compute/virtualMachines",
                    "Virtual Machines",
                    "Compute",
                    "Virtual Machines",
                    "D2 v3/D2s v3",
                    "Hours",
                    vm_hours * live,
                    P["vm_d2s_v3"],
                    P["vm_d2s_v3_reserved"] if prod_reserved else None,
                    inv,
                )
                util_rows.append((vm.rid, cpu))
                add(
                    s,
                    env,
                    "app",
                    "disk",
                    "Microsoft.Compute/disks",
                    "Virtual Machines",
                    "Storage",
                    "Storage",
                    "P10 LRS Disk",
                    "Units/Month",
                    DAY_OF_MONTH * live * np.ones(days),
                    P["disk_p10"],
                    inv={"attached": True},
                )
            add(
                s,
                env,
                "app",
                "egress",
                "Microsoft.Network/virtualNetworks",
                "Bandwidth",
                "Networking",
                "Bandwidth",
                "Standard Data Transfer Out",
                "GB",
                s.users * 0.9 * k * size * traffic * live * noise(0.1),
                P["bandwidth_out_gb"],
            )
            add(
                s,
                env,
                "app",
                "sqldb",
                "Microsoft.Sql/servers/databases",
                "Azure SQL Database",
                "Databases",
                "SQL Database",
                "vCore",
                "Hours",
                HOURS * max(2, round(2 + s.users / 200)) * k * live,
                P["sql_gp_vcore_hour"],
            )
            if rng.random() < 0.3:  # a disk left behind after its VM was deleted
                add(
                    s,
                    env,
                    "app",
                    "disk-orphan",
                    "Microsoft.Compute/disks",
                    "Virtual Machines",
                    "Storage",
                    "Storage",
                    "P10 LRS Disk",
                    "Units/Month",
                    DAY_OF_MONTH * live * np.ones(days),
                    P["disk_p10"],
                    inv={"attached": False},
                )

            # --- data team: processing VMs, blob storage, snapshots
            n_proc = max(1, round(s.data_gb / 900 * k))
            for _ in range(n_proc):
                oversized = rng.random() < 0.35
                cpu = rng.uniform(0.06, 0.14) if oversized else rng.uniform(0.35, 0.7)
                vm = add(
                    s,
                    env,
                    "data",
                    "vm-proc",
                    "Microsoft.Compute/virtualMachines",
                    "Virtual Machines",
                    "Compute",
                    "Virtual Machines",
                    "D4 v3/D4s v3",
                    "Hours",
                    vm_hours * live,
                    P["vm_d4s_v3"],
                    None,
                    {"sku": "Standard_D4s_v3", "idle": False},
                )
                util_rows.append((vm.rid, cpu))
            blob_gb = s.data_gb * 4 * k * size * live
            add(
                s,
                env,
                "data",
                "blob",
                "Microsoft.Storage/storageAccounts",
                "Storage Accounts",
                "Storage",
                "Storage",
                "Hot LRS Data Stored",
                "GB/Month",
                blob_gb * DAY_OF_MONTH,
                P["blob_hot_lrs_gb"],
                inv={"lifecycle_policy": bool(rng.random() < 0.6), "gb": float(blob_gb[-1])},
            )
            snap_gb = s.data_gb * 0.5 * k
            add(
                s,
                env,
                "data",
                "snapshot",
                "Microsoft.Compute/snapshots",
                "Virtual Machines",
                "Storage",
                "Storage",
                "LRS Snapshots",
                "GB/Month",
                snap_gb * DAY_OF_MONTH * live * np.ones(days),
                P["snapshot_gb"],
                inv={"age_days": int(rng.integers(10, 400)), "gb": float(snap_gb)},
            )

    truth = _inject(rng, resources, sites, dates, P, add)
    return _frames(rng, resources, util_rows, sites, dates, truth)


def _inject(rng, resources, sites, dates, P, add) -> list[dict]:
    """Inject 4 kinds of anomalies, 3 of each, after a warm-up. Returns the ground truth."""
    days = len(dates)
    lo = 200
    truth = []
    live_sites = sites[sites.onboard < lo - 40].site.tolist()

    taken: list[tuple[str, str, int, int]] = []
    present_envs = {r.env for r in resources}

    def pick(length, envs_ok, team):
        """A site, env and window that do not overlap another anomaly on the same series (14-day gap)."""
        envs_ok = [e for e in envs_ok if e in present_envs] or ["prod"]
        for _ in range(200):
            site = str(rng.choice(live_sites))
            env = str(rng.choice(envs_ok))
            s0 = int(rng.integers(lo, days - length - 5))
            s1 = s0 + length
            if all(not (x[0] == site and x[1] == f"{env}/{team}" and s0 < x[3] + 14 and x[2] < s1 + 14) for x in taken):
                taken.append((site, f"{env}/{team}", s0, s1))
                return site, env, s0, s1
        raise RuntimeError("could not place anomaly")

    for _ in range(3):
        # 1. a GPU VM started for a test and forgotten, running 24/7
        site, env, s0, s1 = pick(int(rng.integers(12, 35)), ["dev", "staging"], "data")
        q = np.zeros(days)
        q[s0:s1] = HOURS
        srow = sites[sites.site == site].iloc[0]
        r = add(
            srow,
            env,
            "data",
            "vm-gpu",
            "Microsoft.Compute/virtualMachines",
            "Virtual Machines",
            "Compute",
            "Virtual Machines",
            "NC4as T4 v3",
            "Hours",
            q,
            P["vm_nc4as_t4_v3"],
            None,
            {"sku": "Standard_NC4as_T4_v3", "idle": True, "anomaly": True},
        )
        truth.append(
            dict(
                kind="forgotten_gpu",
                site=site,
                env=env,
                team="data",
                resource_id=r.rid,
                start=dates[s0],
                end=dates[s1 - 1],
                extra_per_day=HOURS * P["vm_nc4as_t4_v3"],
            )
        )

        # 2. NAT Gateway data processed spikes (a misrouted backup or a chatty client)
        site, _, s0, s1 = pick(int(rng.integers(2, 6)), ["prod"], "platform")
        r = next(x for x in resources if x.site == site and x.env == "prod" and x.name.startswith("natgw-data"))
        mult = rng.uniform(8, 14)
        before = r.qty[s0:s1].copy()
        r.qty[s0:s1] *= mult
        truth.append(
            dict(
                kind="nat_spike",
                site=site,
                env="prod",
                team="platform",
                resource_id=r.rid,
                start=dates[s0],
                end=dates[s1 - 1],
                extra_per_day=float(np.mean(r.qty[s0:s1] - before) * r.price),
            )
        )

        # 3. blob storage keeps growing: no lifecycle rule on a new log container
        site, env, s0, s1 = pick(int(rng.integers(35, 60)), ["prod"], "data")
        r = next(x for x in resources if x.site == site and x.env == env and x.name.startswith("blob-"))
        base = r.qty[s0]
        extra = np.zeros(days)
        extra[s0:s1] = base * np.linspace(0.2, 5.0, s1 - s0)  # up to 6x the normal volume
        r.qty += extra
        r.inv["lifecycle_policy"] = False
        truth.append(
            dict(
                kind="blob_growth",
                site=site,
                env=env,
                team="data",
                resource_id=r.rid,
                start=dates[s0],
                end=dates[s1 - 1],
                extra_per_day=float(np.mean(extra[s0:s1]) * r.price),
            )
        )

        # 4. resources deployed without tags (a script that skipped the tagging module)
        site, env, s0, s1 = pick(int(rng.integers(15, 40)), ["prod", "staging"], "app")
        victims = [x for x in resources if x.site == site and x.env == env and x.team == "app"]
        for v in victims:
            v.inv.setdefault("untagged", []).append((s0, s1))
        truth.append(
            dict(
                kind="untagged",
                site=site,
                env=victims[0].env,
                team="app",
                resource_id=";".join(v.rid for v in victims),
                start=dates[s0],
                end=dates[s1 - 1],
                extra_per_day=float(sum(np.mean(v.qty[s0:s1]) * v.price for v in victims)),
            )
        )
    for i, t in enumerate(truth):
        t["anomaly_id"] = f"A{i + 1:02d}"
    return truth


def _frames(rng, resources, util_rows, sites, dates, truth) -> dict[str, pd.DataFrame]:
    days = len(dates)
    parts = []
    for r in resources:
        mask = r.qty > 0
        if not mask.any():
            continue
        idx = np.nonzero(mask)[0]
        qty = r.qty[idx]
        unit = np.full(len(idx), r.reserved_price if r.reserved_price else r.price)
        cost = qty * unit
        list_cost = qty * r.price
        tags = np.full(len(idx), json.dumps(r.tags))
        for s0, s1 in r.inv.get("untagged", []):
            sel = (idx >= s0) & (idx < s1)
            tags[sel] = json.dumps({"app": "costcast-demo"})
        parts.append(
            pd.DataFrame(
                {
                    "ChargePeriodStart": dates[idx],
                    "ChargePeriodEnd": dates[idx] + pd.Timedelta(days=1),
                    "BillingCurrency": "USD",
                    "ChargeCategory": "Usage",
                    "BilledCost": cost,
                    "EffectiveCost": cost,
                    "ListCost": list_cost,
                    "ConsumedQuantity": qty,
                    "ConsumedUnit": r.unit,
                    "PricingUnit": r.unit,
                    "x_EffectiveUnitPrice": unit,
                    "CommitmentDiscountType": "Reservation" if r.reserved_price else None,
                    "ServiceName": r.service,
                    "ServiceCategory": r.category,
                    "x_SkuMeterCategory": r.meter_cat,
                    "x_SkuMeterName": r.meter,
                    "ResourceId": r.rid,
                    "ResourceName": r.name,
                    "ResourceType": r.rtype,
                    "RegionName": r.region,
                    "SubAccountName": f"{r.site}-{r.env}",
                    "ProviderName": "Microsoft",
                    "Tags": tags,
                }
            )
        )
    focus = pd.concat(parts, ignore_index=True)
    # a credit line per month per site (legitimately negative, ChargeCategory = Credit)
    credits = []
    for s in sites.itertuples():
        for m in pd.date_range(dates[0], dates[-1], freq="MS"):
            if m >= dates[0] + pd.Timedelta(days=s.onboard):
                credits.append(
                    dict(
                        ChargePeriodStart=m,
                        ChargePeriodEnd=m + pd.Timedelta(days=1),
                        BillingCurrency="USD",
                        ChargeCategory="Credit",
                        BilledCost=-round(rng.uniform(5, 25), 2),
                        ServiceName="Azure Credits",
                        ServiceCategory="Other",
                        SubAccountName=f"{s.site}-prod",
                        ProviderName="Microsoft",
                        Tags=json.dumps({"site": s.site, "env": "prod", "team": "platform"}),
                    )
                )
    cr = pd.DataFrame(credits)
    cr["EffectiveCost"] = cr["BilledCost"]
    cr["ListCost"] = 0.0
    focus = pd.concat([focus, cr], ignore_index=True)
    # re-delivered export rows
    dup = focus.sample(frac=0.003, random_state=int(rng.integers(1 << 31)))
    focus = pd.concat([focus, dup], ignore_index=True).sample(frac=1.0, random_state=1).reset_index(drop=True)
    focus["x_RowId"] = (
        focus["ResourceId"].fillna(focus["ServiceName"])
        + "|"
        + focus["ChargePeriodStart"].dt.strftime("%Y-%m-%d")
        + "|"
        + focus["x_SkuMeterName"].fillna("")
        + "|"
        + focus["ChargeCategory"]
    )

    inv = pd.DataFrame(
        [
            dict(
                resource_id=r.rid,
                resource_name=r.name,
                resource_type=r.rtype,
                site=r.site,
                env=r.env,
                team=r.team,
                region=r.region,
                sku=r.inv.get("sku", r.meter),
                meter=r.meter,
                unit_price=r.price,
                reserved=r.reserved_price is not None,
                reserved_price=r.reserved_price,
                attached=r.inv.get("attached"),
                lifecycle_policy=r.inv.get("lifecycle_policy"),
                snapshot_age_days=r.inv.get("age_days"),
                gb=r.inv.get("gb"),
                first_day=dates[int(np.argmax(r.qty > 0))] if (r.qty > 0).any() else pd.NaT,
            )
            for r in resources
        ]
    )

    util = []
    cpu_of = dict(util_rows)
    for r in resources:
        if r.rid in cpu_of or r.name.startswith("vm-gpu"):
            base = cpu_of.get(r.rid, 0.01)
            on = r.qty > 0
            avg = np.clip(rng.normal(base, 0.03, days), 0.002, 0.98) * on
            peak = np.clip(avg * rng.uniform(1.3, 1.8, days), 0, 1)
            util.append(pd.DataFrame({"resource_id": r.rid, "day": dates, "cpu_avg": avg, "cpu_max": peak})[on])
    util = pd.concat(util, ignore_index=True)

    feats = []
    for s in sites.itertuples():
        size = _size_curve(days, s.onboard, s.growth)
        for m in pd.date_range(dates[0], dates[-1], freq="MS"):
            d = (m - dates[0]).days
            if d < s.onboard:
                continue
            f = size[min(d, days - 1)]
            feats.append(
                dict(
                    site=s.site,
                    month=m,
                    sensors=int(s.sensors * f),
                    users=int(s.users * f),
                    data_gb=float(s.data_gb * f),
                    region=s.region,
                    onboard_date=dates[s.onboard],
                )
            )
    return {
        "focus_costs": focus,
        "resources": inv,
        "utilisation": util,
        "site_features": pd.DataFrame(feats),
        "anomalies_truth": pd.DataFrame(truth),
    }


def write(cfg) -> dict[str, int]:
    out = cfg.data_dir / "bronze"
    out.mkdir(parents=True, exist_ok=True)
    frames = build(cfg)
    for name, df in frames.items():
        df.to_parquet(out / f"{name}.parquet", index=False)
    return {k: len(v) for k, v in frames.items()}


def bronze_dir(cfg) -> Path:
    return cfg.data_dir / "bronze"
