from fastapi.testclient import TestClient

from costcast import estimate, forecast


def test_api(cfg):
    forecast.run(cfg, log=lambda *_: None)
    estimate.fit_final(cfg)
    from costcast import api  # imported after the fixture set COSTCAST_CONFIG

    c = TestClient(api.app)
    assert c.get("/health").json()["status"] == "ok"
    sites = c.get("/sites").json()
    assert len(sites) == 3
    s = c.get(f"/sites/{sites[0]['site']}").json()
    assert s["total_last_days"] > 0 and s["forecast_90d"]
    assert c.get("/sites/nope").status_code == 404
    fc = c.get("/forecast", params={"site": sites[0]["site"], "daily": True}).json()
    assert len(fc) == 30 and all(r["lo_80"] <= r["yhat"] <= r["hi_80"] for r in fc)
    e = c.post("/estimate", json={"sensors": 3000, "users": 100, "data_gb": 500}).json()
    assert e["low"] <= e["monthly_cost"] <= e["high"]
    assert c.post("/estimate", json={"sensors": -1, "users": 1, "data_gb": 1}).status_code == 422
    assert "costcast_active_alerts" in c.get("/metrics").text
