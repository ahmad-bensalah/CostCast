import json

from costcast import profile


def test_every_price_is_positive_and_sourced():
    doc = json.loads(profile.SEED.read_text())
    assert doc["currency"] == "USD"
    for key, p in doc["prices"].items():
        assert p["price"] > 0, key
        assert p["source"] in {"focus-export", "retail-api"}, key


def test_reservations_are_cheaper_than_pay_as_you_go():
    P = profile.load()
    assert P["vm_d2s_v3_reserved"] < P["vm_d2s_v3"]
    assert P["vm_b2s_reserved"] < P["vm_b2s"]
    assert P["blob_cool_lrs_gb"] < P["blob_hot_lrs_gb_retail"]
