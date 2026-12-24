"""Build the price profile that calibrates the synthetic generator.

Sources, recorded per price in `seed/azure_prices.json`:
- "focus-export": Microsoft's Azure FOCUS 1.0 example export (FinOps toolkit, MIT licence),
  median effective unit price of the meter, split by pay-as-you-go and reservation.
- "retail-api": the public Azure Retail Prices API, for meters the export does not contain
  (GPU VMs, NAT Gateway, snapshots).

Run with `costcast profile` after `costcast download`. The JSON is committed, so the rest of the
pipeline and CI never need the 204 MB export.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import duckdb
import httpx

EXPORT_URL = (
    "https://media.githubusercontent.com/media/microsoft/finops-toolkit/dev/"
    "src/open-data/dataset-examples/EA-Cost-FOCUS_1.0.csv"
)
EXPORT_NAME = "EA-Cost-FOCUS_1.0.csv"
RETAIL_URL = "https://prices.azure.com/api/retail/prices"
SEED = Path(__file__).parent / "seed" / "azure_prices.json"

# key -> (meter category, meter name, pricing unit, commitment: None for pay-as-you-go)
EXPORT_METERS: dict[str, tuple[str, str, str, str | None]] = {
    "vm_b2s": ("Virtual Machines", "B2s", "Hours", None),
    "vm_b2s_reserved": ("Virtual Machines", "B2s", "Hours", "Reservation"),
    "vm_d2s_v3": ("Virtual Machines", "D2 v3/D2s v3", "Hours", None),
    "vm_d2s_v3_reserved": ("Virtual Machines", "D2 v3/D2s v3", "Hours", "Reservation"),
    "vm_d4s_v3_reserved": ("Virtual Machines", "D4 v3/D4s v3", "Hours", "Reservation"),
    "disk_p10": ("Storage", "P10 LRS Disk", "Units/Month", None),
    "blob_hot_lrs_gb": ("Storage", "Hot LRS Data Stored", "GB/Month", None),
    "bandwidth_out_gb": ("Bandwidth", "Standard Data Transfer Out", "GB", None),
    "lb_rules_hour": ("Load Balancer", "Standard Included LB Rules and Outbound Rules", "Hours", None),
    "public_ip_hour": ("Virtual Network", "Standard IPv4 Static Public IP", "Hours", None),
    "log_ingest_gb": ("Log Analytics", "Pay-as-you-go Data Ingestion", "GB", None),
    "sql_gp_vcore_hour": ("SQL Database", "vCore", "Hours", None),
    "aks_sla_hour": ("Azure Kubernetes Service", "Standard Uptime SLA", "Hours", None),
}

# key -> OData filter on the Retail Prices API (Linux, pay-as-you-go, East US or Global)
RETAIL_METERS: dict[str, str] = {
    "vm_d4s_v3": "serviceName eq 'Virtual Machines' and armRegionName eq 'eastus' and "
    "armSkuName eq 'Standard_D4s_v3' and priceType eq 'Consumption'",
    "vm_nc4as_t4_v3": "serviceName eq 'Virtual Machines' and armRegionName eq 'eastus' and "
    "armSkuName eq 'Standard_NC4as_T4_v3' and priceType eq 'Consumption'",
    "nat_gateway_hour": "serviceName eq 'NAT Gateway' and meterName eq 'Standard Gateway'",
    "nat_data_gb": "serviceName eq 'NAT Gateway' and meterName eq 'Standard Data Processed'",
    "blob_hot_lrs_gb_retail": "serviceName eq 'Storage' and armRegionName eq 'eastus' and "
    "productName eq 'General Block Blob v2' and meterName eq 'Hot LRS Data Stored'",
    "blob_cool_lrs_gb": "serviceName eq 'Storage' and armRegionName eq 'eastus' and "
    "productName eq 'General Block Blob v2' and meterName eq 'Cool LRS Data Stored'",
    "snapshot_gb": "serviceName eq 'Storage' and armRegionName eq 'eastus' and "
    "productName eq 'Standard HDD Managed Disks' and meterName eq 'LRS Snapshots'",
}


def download(raw_dir: Path) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    dst = raw_dir / EXPORT_NAME
    if dst.exists() and dst.stat().st_size > 100_000_000:
        return dst
    with httpx.stream("GET", EXPORT_URL, follow_redirects=True, timeout=300) as r:
        r.raise_for_status()
        with dst.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    return dst


def _export_prices(csv: Path) -> dict[str, dict]:
    con = duckdb.connect()
    con.execute(f"create view f as select * from read_csv_auto('{csv}', all_varchar=true)")
    out = {}
    for key, (cat, meter, unit, commit) in EXPORT_METERS.items():
        cond = "CommitmentDiscountType is null" if commit is None else f"CommitmentDiscountType = '{commit}'"
        row = con.execute(
            f"""select median(try_cast(x_EffectiveUnitPrice as double)), count(*)
                from f where x_SkuMeterCategory = ? and x_SkuMeterName = ? and PricingUnit = ? and {cond}
                  and try_cast(x_EffectiveUnitPrice as double) > 0""",
            [cat, meter, unit],
        ).fetchone()
        if not row or row[0] is None:
            raise ValueError(f"meter not found in export: {key}")
        out[key] = {
            "price": round(row[0], 6),
            "unit": unit,
            "source": "focus-export",
            "meter": f"{cat} / {meter}",
            "rows": row[1],
        }
    return out


def _get_retail(flt: str, tries: int = 5) -> list[dict]:
    for attempt in range(tries):
        try:
            return httpx.get(RETAIL_URL, params={"$filter": flt}, timeout=60).json()["Items"]
        except httpx.HTTPError:
            if attempt == tries - 1:
                raise
            time.sleep(2 * (attempt + 1))
    return []


def _retail_prices() -> dict[str, dict]:
    out = {}
    for key, flt in RETAIL_METERS.items():
        items = _get_retail(flt)
        items = [
            i
            for i in items
            if "Windows" not in i["productName"]
            and "Spot" not in i["skuName"]
            and "Low Priority" not in i["skuName"]
            and i["type"] == "Consumption"
            and i["retailPrice"] > 0
            and i.get("location") not in ("US Gov",)
            and "Gov" not in i.get("armRegionName", "")
        ]
        if not items:
            raise ValueError(f"no retail price for {key}")
        i = items[0]
        out[key] = {
            "price": i["retailPrice"],
            "unit": i["unitOfMeasure"],
            "source": "retail-api",
            "meter": f"{i['productName']} / {i['meterName']}",
            "region": i["armRegionName"] or "Global",
        }
    return out


def build(raw_dir: Path) -> dict:
    csv = raw_dir / EXPORT_NAME
    if not csv.exists():
        raise FileNotFoundError(f"{csv} missing: run `costcast download` first")
    prices = _export_prices(csv) | _retail_prices()
    doc = {
        "currency": "USD",
        "export": {"url": EXPORT_URL, "licence": "MIT, Copyright (c) Microsoft Corporation"},
        "retail_api": RETAIL_URL,
        "prices": dict(sorted(prices.items())),
    }
    SEED.parent.mkdir(parents=True, exist_ok=True)
    SEED.write_text(json.dumps(doc, indent=2) + "\n")
    return doc


def load() -> dict[str, float]:
    return {k: v["price"] for k, v in json.loads(SEED.read_text())["prices"].items()}
