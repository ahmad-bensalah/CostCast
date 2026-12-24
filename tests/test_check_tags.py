import importlib.util

from costcast import ROOT

spec = importlib.util.spec_from_file_location("check_tags", ROOT / "scripts" / "check_tags.py")
check_tags = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_tags)

TAGS = {"owner": "data-team", "team": "data", "cost_center": "cc-1", "site": "site-01", "env": "dev"}


def _plan(*changes):
    return {"resource_changes": [{"address": a, "change": {"actions": ["create"], "after": after}} for a, after in changes]}


def test_fully_tagged_plan_passes():
    plan = _plan(
        ("azurerm_resource_group.this", {"tags": TAGS}), ("azurerm_storage_management_policy.data", {"rule": []})
    )  # no tags argument
    assert check_tags.missing(plan, check_tags.REQUIRED) == []


def test_missing_owner_fails(monkeypatch, capsys):
    tags = {k: v for k, v in TAGS.items() if k != "owner"}
    plan = _plan(("azurerm_storage_account.data", {"tags": tags}), ("azurerm_resource_group.x", {"tags": None}))
    bad = dict(check_tags.missing(plan, check_tags.REQUIRED))
    assert bad["azurerm_storage_account.data"] == ["owner"]
    assert len(bad["azurerm_resource_group.x"]) == 5
    import io
    import json
    import sys

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(plan)))
    monkeypatch.setattr(sys, "argv", ["check_tags.py"])
    assert check_tags.main() == 1
    assert "missing tags: owner" in capsys.readouterr().out
