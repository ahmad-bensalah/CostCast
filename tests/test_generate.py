import pandas as pd

from costcast import generate


def test_same_seed_same_data(cfg):
    a = generate.build(cfg)["focus_costs"]["BilledCost"].sum()
    b = generate.build(cfg)["focus_costs"]["BilledCost"].sum()
    assert a == b


def test_anomalies_are_injected_and_do_not_overlap(cfg):
    t = pd.read_parquet(cfg.data_dir / "bronze" / "anomalies_truth.parquet")
    assert t["kind"].value_counts().to_dict() == {"forgotten_gpu": 3, "nat_spike": 3, "blob_growth": 3, "untagged": 3}
    t["series"] = t["site"] + t["env"] + t["team"]
    for _, g in t.groupby("series"):
        g = g.sort_values("start")
        assert (g["start"].iloc[1:].to_numpy() > g["end"].iloc[:-1].to_numpy()).all()


def test_only_credits_are_negative(cfg):
    f = pd.read_parquet(cfg.data_dir / "bronze" / "focus_costs.parquet")
    assert (f.loc[f["BilledCost"] < 0, "ChargeCategory"] == "Credit").all()


def test_export_has_duplicate_rows_for_dedup(cfg):
    f = pd.read_parquet(cfg.data_dir / "bronze" / "focus_costs.parquet")
    assert f["x_RowId"].duplicated().sum() > 0
