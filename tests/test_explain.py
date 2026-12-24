from costcast import explain, monitor, warehouse


def test_sentence_uses_the_computed_numbers():
    b = {
        "series": "site-01/dev/data",
        "start": "2026-05-01",
        "end": "2026-05-03",
        "alert_per_day": 20.0,
        "delta_per_day": 12.6,
        "service": [{"value": "Virtual Machines", "share": 1.0, "delta_per_day": 12.6}],
        "usage_type": [{"value": "NC4as T4 v3", "share": 1.0, "delta_per_day": 12.6}],
        "resource_id": [{"value": "/x/vm-gpu-00", "share": 1.0, "delta_per_day": 12.6}],
    }
    s = explain.sentence(b)
    assert "$12.60/day" in s and "NC4as T4 v3" in s and "vm-gpu-00" in s


def test_demo_gpu_is_explained(cfg):
    inj = monitor.inject_demo(cfg, "site-01/dev/data")
    monitor.dbt_build(cfg)
    active = monitor.check(cfg, days=inj["days"])
    try:
        assert "site-01/dev/data" in set(active["unique_id"])
        e = monitor.explain_active(cfg, active[active["unique_id"] == "site-01/dev/data"])[0]
        assert e["usage_type"][0]["value"] == "NC4as T4 v3"
        assert e["usage_type"][0]["share"] > 0.9
    finally:
        (cfg.data_dir / "bronze" / "focus_costs_demo.parquet").unlink()
        monitor.dbt_build(cfg)
    assert (
        warehouse.read(cfg, "select count(*) n from silver.stg_focus_costs where resource_name = 'vm-gpu-demo'")["n"][0] == 0
    )
