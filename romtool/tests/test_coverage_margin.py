"""Coverage margin switch (2026-11-29): body loss + fast fading added to every
coverage threshold in autoplace, single tier and NFPA tiers. Shipped off (0 dB)
because the owner's Sugar House iBwave design (AWS at 4 antennas per floor) is
matched without it. These tests switch it on with the owner's 3 + 5 dB values."""

import pytest

from romtool.autoplace import AutoplaceError, autoplace_floor
from romtool.config import DEFAULT_CONFIG_PATH, load_config
from romtool.predict import predict_floor

SRC = {"subtype": "direct", "injection_dbm": 15.0}
REP = {"max_dl_out_dbm": 33.0}
THR = -60.0


@pytest.fixture(scope="module")
def shipped():
    cfg = load_config(DEFAULT_CONFIG_PATH)
    cfg["coverage_margin"] = dict(cfg["coverage_margin"], body_loss_db=3.0, fast_fading_db=5.0, calibration_db=0.0)
    return cfg


def make_model(w_px=600, h_px=400):
    floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0, "w_px": w_px,
             "h_px": h_px, "walls": [], "elements": []}
    return {"environment": "office", "building_type": "office", "floors": [floor]}


def request(**kw):
    req = {"bands": ["B2_1900"], "threshold_dbm": THR, "source": SRC,
           "repeater": REP, "step_px": 4}
    req.update(kw)
    return req


def test_shipped_config_margin_is_body_loss_and_fading():
    cm = load_config(DEFAULT_CONFIG_PATH)["coverage_margin"]
    # Matt 2026-11-30: match iBwave, margin 6 dB = body 3 + fast fading 3
    # (iBwave uses body loss 3 dB, fast fading 3 dB and 50% cell load); the
    # earlier 4.6 dB fit (body 3 + fading 1.6) is withdrawn
    assert cm["body_loss_db"] == 3.0
    assert cm["fast_fading_db"] == 3.0
    assert cm["calibration_db"] == 0.0
    assert cm["body_loss_db"] + cm["fast_fading_db"] + cm["calibration_db"] == pytest.approx(6.0)


def test_margin_raises_the_threshold_by_8_db(shipped):
    m = make_model()
    res = autoplace_floor(m, shipped, "f1", request())
    t = res["targets"]
    assert t["coverage_margin_db"] == pytest.approx(8.0)
    assert t["coverage_margin_source"] == "config"
    assert t["coverage_margin_parts"] == {"body_loss_db": 3.0, "fast_fading_db": 5.0, "calibration_db": 0.0}
    row = res["achieved"]["B2_1900"][0]
    assert row["threshold_dbm"] == pytest.approx(THR + 8.0)
    # the reported coverage is the share of predict points at threshold + margin
    pr = predict_floor(m, shipped, "f1", "B2_1900", step_px=res["grid"]["verify_step_px"])
    vals = pr["values_dbm"]
    pct = 100.0 * sum(1 for v in vals if v is not None and v >= THR + 8.0 - 1e-9) / len(vals)
    assert pct == pytest.approx(row["covered_pct"], abs=0.01)


def test_request_zero_turns_it_off_and_margin_needs_more_antennas(shipped):
    m = make_model()
    off = autoplace_floor(m, shipped, "f1", request(coverage_margin_db=0))
    on = autoplace_floor(m, shipped, "f1", request())
    assert off["targets"]["coverage_margin_db"] == 0.0
    assert off["targets"]["coverage_margin_source"] == "request"
    assert off["achieved"]["B2_1900"][0]["threshold_dbm"] == pytest.approx(THR)
    assert on["antenna_count"] > off["antenna_count"]


def test_nfpa_tiers_get_the_margin(shipped):
    m = make_model()
    res = autoplace_floor(m, shipped, "f1", request(nfpa=True))
    tiers = shipped["kpi_presets"]["nfpa_two_tier"]
    rows = res["achieved"]["B2_1900"]
    assert [r["threshold_dbm"] for r in rows] == pytest.approx(
        [float(t["threshold_dbm"]) + 8.0 for t in tiers])


def test_negative_margin_rejected(shipped):
    with pytest.raises(AutoplaceError):
        autoplace_floor(make_model(), shipped, "f1", request(coverage_margin_db=-1))
