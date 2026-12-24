"""Fail when a planned Azure resource that supports tags lacks a required tag.

Usage: tofu show -json plan.out | python scripts/check_tags.py [--required owner,team,...]
"""

from __future__ import annotations

import argparse
import json
import sys

REQUIRED = ["owner", "team", "cost_center", "site", "env"]


def missing(plan: dict, required: list[str]) -> list[tuple[str, list[str]]]:
    bad = []
    for rc in plan.get("resource_changes", []):
        if "create" not in rc["change"]["actions"] and "update" not in rc["change"]["actions"]:
            continue
        after = rc["change"].get("after") or {}
        if "tags" not in after:  # the resource type has no tags argument
            continue
        tags = after.get("tags") or {}
        gaps = [k for k in required if not str(tags.get(k, "")).strip()]
        if gaps:
            bad.append((rc["address"], gaps))
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--required", default=",".join(REQUIRED))
    a = ap.parse_args()
    plan = json.load(sys.stdin)
    bad = missing(plan, a.required.split(","))
    n = sum(1 for rc in plan.get("resource_changes", []) if "tags" in (rc["change"].get("after") or {}))
    for addr, gaps in bad:
        print(f"::error::{addr} is missing tags: {', '.join(gaps)}")
    print(f"{n} taggable resources, {len(bad)} with missing tags")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
