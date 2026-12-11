"""Datasheet parts (2026-11-30): per-band antenna gain (SureCall SC-528W),
RFS ICA12-50JPL cable and the Westell CS04-07x splitter family. Values come
from the datasheets cited in config/default.json."""

import pytest

from romtool.autoplace import AutoplaceError, _apply_splitter_family, autoplace_floor
from romtool.cascade import antenna_gain_db, cable_loss_db
from romtool.config import DEFAULT_CONFIG_PATH, load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config(DEFAULT_CONFIG_PATH)


def make_model(w_px=600, h_px=400):
    floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0, "w_px": w_px,
             "h_px": h_px, "walls": [], "elements": []}
    return {"environment": "office", "building_type": "office", "floors": [floor]}


def request(**kw):
    req = {"bands": ["B66_2100"], "threshold_dbm": -60.0,
           "source": {"subtype": "direct", "injection_dbm": 15.0},
           "repeater": {"max_dl_out_dbm": 33.0}, "step_px": 4}
    req.update(kw)
    return req


def test_sc528w_gain_by_band(cfg):
    a = cfg["antennas"]["surecall_sc528w"]
    assert antenna_gain_db(a, 634.5) == 2.0
    assert antenna_gain_db(a, 751.0) == 4.0
    assert antenna_gain_db(a, 881.5) == 4.0
    assert antenna_gain_db(a, 1960.0) == 6.0
    assert antenna_gain_db(a, 2145.0) == 6.0
    assert antenna_gain_db(a, 1300.0) is None
    assert antenna_gain_db(cfg["antennas"]["omni_das"], 2145.0) == 2.0


def test_antenna_without_rated_band_is_rejected(cfg):
    with pytest.raises(AutoplaceError, match="no datasheet gain"):
        autoplace_floor(make_model(), cfg, "f1",
                        request(bands=["N77_CBAND"], antenna_id="surecall_sc528w"))


def test_sc528w_needs_fewer_antennas_than_omni_at_aws(cfg):
    out = {}
    for aid in ("omni_das", "surecall_sc528w"):
        r = autoplace_floor(make_model(), cfg, "f1", request(antenna_id=aid))
        assert r["antenna_id"] == aid
        out[aid] = r["antenna_count"]
    # same chain and port power: 6 dBi against 2 dBi at 2145 MHz
    assert out["surecall_sc528w"] < out["omni_das"]


def test_ica12_cable_loss_matches_datasheet(cfg):
    c = cfg["cables"]["ica12_50jpl"]
    assert cable_loss_db(c, 100.0, 2000.0) == pytest.approx(11.20)
    assert cable_loss_db(c, 100.0, 2100.0) == pytest.approx(11.50)
    assert cable_loss_db(c, 100.0, 900.0) == pytest.approx(7.08)
    assert cable_loss_db(c, 100.0, 2000.0) < cable_loss_db(cfg["cables"]["coax_1_2in"], 100.0, 2000.0)


def test_splitter_family_overlay(cfg):
    c2, name = _apply_splitter_family(cfg, "westell_cs04_07x")
    assert name == "westell_cs04_07x"
    spl = c2["parts"]["splitters"]
    assert {k: v["il_db"] for k, v in spl.items()} == {"2way": 3.25, "3way": 4.9, "4way": 6.2}
    # the shipped config is not changed
    assert cfg["parts"]["splitters"]["4way"]["il_db"] == 7.5
    assert _apply_splitter_family(cfg, None) == (cfg, None)
    with pytest.raises(AutoplaceError, match="unknown splitter_family"):
        _apply_splitter_family(cfg, "nope")


def test_result_reports_parts(cfg):
    r = autoplace_floor(make_model(), cfg, "f1",
                        request(antenna_id="surecall_sc528w", branch_cable_id="ica12_50jpl",
                                splitter_family="westell_cs04_07x"))
    assert r["splitter_family"] == "westell_cs04_07x"
    assert r["branch_cable_id"] == "ica12_50jpl"
