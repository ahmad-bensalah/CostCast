from costcast import estimate, savings


def test_predict_is_linear_with_interval():
    m = {
        "features": ["sensors", "users", "data_gb"],
        "coef": {"sensors": 1.0, "users": 2.0, "data_gb": 0.5},
        "intercept": 100.0,
        "ratio_lo": 0.9,
        "ratio_hi": 1.1,
        "level": 80,
    }
    r = estimate.predict(m, sensors=10, users=5, data_gb=20)
    assert r["monthly_cost"] == 130.0 and r["low"] == 117.0 and r["high"] == 143.0


def test_leave_one_site_out(cfg):
    ev = estimate.evaluate(cfg)
    assert ev["sites"] == 3 and 0 <= ev["coverage_80"] <= 100 and ev["wape"] > 0


def test_savings_rules(cfg):
    plan = savings.find(cfg)
    assert (plan["monthly_saving"] > 0).all()
    assert plan["monthly_saving"].is_monotonic_decreasing
    assert {"unattached_disk", "old_snapshot"} <= set(plan["rule"])
    out = savings.export(cfg, plan)
    assert (cfg.reports_dir / "savings_plan.md").exists() and out["findings"] == len(plan)
