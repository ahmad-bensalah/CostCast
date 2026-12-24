from costcast import warehouse


def test_silver_is_deduplicated(cfg):
    n = warehouse.read(
        cfg,
        "select count(*) - count(distinct resource_id || day || usage_type || charge_category) d "
        "from silver.stg_focus_costs where resource_id is not null",
    )["d"][0]
    assert n == 0


def test_tags_are_normalised(cfg):
    envs = set(
        warehouse.read(cfg, "select distinct tag_env from silver.stg_focus_costs where tag_env is not null")["tag_env"]
    )
    assert envs <= {"prod", "staging", "dev"}


def test_series_are_zero_filled(cfg):
    df = warehouse.series(cfg)
    span = df.groupby("unique_id")["ds"].agg(["min", "max", "size"])
    assert ((span["max"] - span["min"]).dt.days + 1 == span["size"]).all()


def test_untagged_cost_is_reported(cfg):
    top = warehouse.read(cfg, "select * from gold.rpt_untagged_resources")
    assert len(top) > 0 and (top["untagged_cost"] > 0).all()
