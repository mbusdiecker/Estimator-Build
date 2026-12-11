"""Brief 5 Part O: the vertical antenna pattern.

- the 3GPP TR 38.901 Table 7.3-1 form in physics.vertical_pattern_db: 0 dB at
  the horizon, the full 12 ((theta-90-tilt)/v_bw)^2 cut directly below, the
  SLA clamp, the downtilt subtraction;
- predict applies it per spec: an antenna with v_bw_3db_deg gives the same
  level at the horizon (receiver plane at the antenna's ceiling) and less
  directly below; an antenna without v_bw_3db_deg gives today's numbers;
- config carries the blocks (vertical_pattern, propagation, the SC-528W spec
  fields) with their refs;
- the propagation.walls_drawn_model switch: default p1238_plus_walls keeps
  today's numbers on drawn-wall floors and loss_mode physics floors;
  multiwall_free_space puts the free-space exponent under the traced walls on
  drawn-wall floors; a run-level fold (physics_fold_env_n, the --wall-model
  p1238_plus_walls override) folds the environment N in on physics floors too.
"""
import copy
import math

import pytest

from romtool.config import load_config
from romtool.lossmodel import resolve_loss_model
from romtool.physics import (antenna_height_above_plane_m, vertical_pattern_db,
                             vertical_pattern_for, element_pattern_spec)
from romtool.predict import predict_floor

BAND = "B66_2100"
EIRP = 20.0


def _cmap(cpm=0.25):
    rows = cols = 4
    grid = ["".join("o" for _c in range(cols)) for _r in range(rows)]
    return {"cols": cols, "rows": rows, "cell_px": 30.0, "ppm": 10.0,
            "codes": {"o": "open", "x": "exterior"}, "grid": grid,
            "cpm": [[cpm] * cols for _ in range(rows)],
            "cpm_x": [[cpm] * cols for _ in range(rows)],
            "cpm_y": [[cpm] * cols for _ in range(rows)]}


def _cfg():
    return load_config()


def _solve(eirp=EIRP, aid="A"):
    return {"bands": {BAND: {"antennas": [{"element_id": aid, "eirp_dbm": eirp}]}}}


def _predict(cfg, element, floor_level=0.0, ppm=10.0):
    floor = {"id": "F", "ppm": ppm, "w_px": 100, "h_px": 100, "level": floor_level,
             "walls": []}
    model = {"floors": [dict(floor, elements=[element])]}
    return predict_floor(model, cfg, "F", BAND, step_px=10, solve_result=_solve())


def test_config_carries_the_pattern_blocks():
    cfg = _cfg()
    vp = cfg.get("vertical_pattern") or {}
    assert float(vp.get("sla_db")) == 30.0
    assert float(vp.get("receiver_height_m")) == 1.5
    assert "38.901" in (vp.get("ref") or "")
    assert "1.5 m above the floor" in (vp.get("receiver_height_ref") or "")
    prop = cfg.get("propagation") or {}
    assert prop.get("walls_drawn_model") == "p1238_plus_walls"
    sc = (cfg.get("antennas") or {}).get("surecall_sc528w") or {}
    assert float(sc.get("v_bw_3db_deg")) == 80.0
    assert float(sc.get("downtilt_deg")) == 0.0


def test_pattern_math_horizon_below_clamp_tilt():
    assert vertical_pattern_db(0.0, 80.0) == 0.0
    # theta = 90 directly below: 12*(90/80)^2 = 15.1875 dB, under SLA 30
    want = -12.0 * (90.0 / 80.0) ** 2
    assert vertical_pattern_db(90.0, 80.0) == pytest.approx(want)
    # sidelobe clamp: far off-axis holds at -30
    assert vertical_pattern_db(179.0, 30.0) == pytest.approx(-30.0)
    # downtilt: a ray on the tilted beam axis keeps the peak gain
    assert vertical_pattern_db(10.0, 80.0, 10.0) == 0.0
    # a ray above the horizon pays the same magnitude form
    assert vertical_pattern_db(-40.0, 80.0, 0.0) == pytest.approx(-12.0 * (40.0 / 80.0) ** 2)
    with pytest.raises(ValueError):
        vertical_pattern_db(5.0, 0.0)


def test_antenna_height_above_plane_and_spec_lookup():
    cfg = _cfg()
    vp = cfg.setdefault("vertical_pattern", {})
    vp["receiver_height_m"] = 1.5
    floor = {"ceiling_height_m": 3.0}
    assert antenna_height_above_plane_m(floor, cfg) == pytest.approx(1.5)
    # no ceiling on the floor: the engine default mount height applies
    assert antenna_height_above_plane_m({}, cfg) == pytest.approx(4.0 - 1.5)
    # a zone ceiling rides over the same model
    cfg["autoplace"]["floor_height_m"] = 4.0
    assert antenna_height_above_plane_m({}, cfg, dv_m=1.0) == pytest.approx(3.5)
    # spec lookup: the SC-528W entry, element fields win over it, none absent
    pat = vertical_pattern_for(cfg, cfg["antennas"]["surecall_sc528w"])
    assert pat == (80.0, 0.0, 30.0)
    assert element_pattern_spec(None, {"v_bw_3db_deg": 60}) is None
    assert element_pattern_spec(cfg, {}) is None
    el = antenna_gain_spec = {"antenna_id": "surecall_sc528w"}
    assert element_pattern_spec(cfg, el) == (80.0, 0.0)
    assert element_pattern_spec(cfg, {"v_bw_3db_deg": 60}) == (60.0, 0.0)


def test_predict_same_level_at_horizon_less_directly_below():
    # the horizon case: the receiver plane sits at the antenna's ceiling, so
    # every ray is at phi 0 and the pattern must not move any level
    cfg = _cfg()
    el = {"type": "antenna", "id": "A", "x": 50.0, "y": 50.0,
          "v_bw_3db_deg": 80.0, "downtilt_deg": 0.0}
    flat = copy.deepcopy(cfg)
    flat["autoplace"]["floor_height_m"] = 2.0
    flat.setdefault("vertical_pattern", {})["receiver_height_m"] = 2.0
    with_pat = _predict(flat, el)
    without = _predict(flat, {"type": "antenna", "id": "A", "x": 50.0, "y": 50.0})
    assert with_pat["values_dbm"] == without["values_dbm"]
    assert with_pat["vertical_pattern"]["applied"] is True
    assert with_pat["vertical_pattern"]["n_antennas_with_pattern"] == 1
    assert without["vertical_pattern"]["applied"] is False

    # directly below: the antenna's own grid point sits at phi - 90 and loses
    # exactly 12*(90/80)^2 dB against the no-pattern run
    tall = copy.deepcopy(cfg)
    tall["autoplace"]["floor_height_m"] = 10.0
    with_pat = _predict(tall, el)
    without = _predict(tall, {"type": "antenna", "id": "A", "x": 50.0, "y": 50.0})
    i_own = 5 * 10 + 5  # step 10 on a 100 x 100 grid: the (50, 50) point
    diff = with_pat["values_dbm"][i_own] - without["values_dbm"][i_own]
    assert diff == pytest.approx(-12.0 * (90.0 / 80.0) ** 2, abs=0.25)
    # a same-level far point keeps more of its level (still cut, less than below)
    i_far = 1 * 10 + 5  # the (50, 10) point, 4 m due south
    phi_far = math.degrees(math.atan2(8.5, 4.0))
    want = -min(12.0 * (phi_far / 80.0) ** 2, 30.0)
    assert (with_pat["values_dbm"][i_far] - without["values_dbm"][i_far]
            ) == pytest.approx(want, abs=0.25)


def test_predict_without_pattern_gives_todays_numbers():
    cfg = _cfg()
    el = {"type": "antenna", "id": "A", "x": 50.0, "y": 50.0}
    res = _predict(cfg, el)
    ppm = 10.0
    band = [b for b in cfg["bands"] if b["id"] == BAND][0]
    const20 = 20.0 * math.log10(float(band["freq_mhz"]))
    n_exp = float(cfg["environments"]["office"]["n"])
    for idx, (px, py) in ((15, (50.0, 10.0)), (77, (70.0, 70.0))):
        d_m = math.hypot(px - 50.0, py - 50.0) / ppm
        pl = const20 + n_exp * math.log10(max(d_m, 0.01)) - 28.0
        want = round(EIRP - pl, 1)
        assert res["values_dbm"][idx] == pytest.approx(want, abs=0.05)


def test_predict_pattern_reaches_the_config_antenna_spec():
    # an element that names the config antenna gets the SC-528W pattern
    cfg = _cfg()
    el = {"type": "antenna", "id": "A", "x": 50.0, "y": 50.0,
          "antenna_id": "surecall_sc528w"}
    without = _predict(cfg, {"type": "antenna", "id": "A", "x": 50.0, "y": 50.0})
    with_pat = _predict(cfg, el)
    h_above = antenna_height_above_plane_m({}, cfg)  # 4.0 default - 1.5
    i_own = 5 * 10 + 5
    diff = with_pat["values_dbm"][i_own] - without["values_dbm"][i_own]
    assert diff == pytest.approx(-12.0 * (90.0 / 80.0) ** 2, abs=0.25)
    assert with_pat["vertical_pattern"]["receiver_height_m"] == 1.5
    assert h_above == pytest.approx(2.5)


# ------------------------------------------------------- wall model switch

def test_wall_model_default_keeps_todays_numbers():
    cfg = _cfg()
    band = [b for b in cfg["bands"] if b["id"] == BAND][0]
    drawn = {"id": "F", "walls": [{"material": "drywall"}]}
    res = resolve_loss_model({}, cfg, drawn, band, "office")
    assert res["source"] == "walls_drawn"
    assert res["n"] == float(cfg["environments"]["office"]["n"])
    assert res["wall_model"] == {"model": "p1238_plus_walls", "physics_fold_env_n": False}
    phys_floor = {"loss_mode": "physics", "clutter_map": _cmap(), "walls": []}
    res = resolve_loss_model({}, cfg, phys_floor, band, "office")
    assert res["n"] == float(cfg["physics_loss"]["n"])
    assert res["wall_model"] == {"model": "p1238_plus_walls", "physics_fold_env_n": False}


def test_wall_model_multiwall_switches_drawn_floors():
    cfg = _cfg()
    cfg.setdefault("propagation", {})["walls_drawn_model"] = "multiwall_free_space"
    band = [b for b in cfg["bands"] if b["id"] == BAND][0]
    drawn = {"id": "F", "walls": [{"material": "drywall"}]}
    res = resolve_loss_model({}, cfg, drawn, band, "office")
    assert res["n"] == float(cfg["physics_loss"]["n"])
    assert res["n_source"] == "walls_drawn_model_multiwall"
    # physics floors are multiwall free space by definition already: no change
    phys_floor = {"loss_mode": "physics", "clutter_map": _cmap(), "walls": []}
    res = resolve_loss_model({}, cfg, phys_floor, band, "office")
    assert res["n"] == float(cfg["physics_loss"]["n"])
    assert res["wall_model"]["physics_fold_env_n"] is False


def test_wall_model_run_flag_folds_p1238_n_into_physics_floors():
    cfg = _cfg()
    cfg.setdefault("propagation", {})
    cfg["propagation"]["walls_drawn_model"] = "p1238_plus_walls"
    cfg["propagation"]["physics_fold_env_n"] = True
    band = [b for b in cfg["bands"] if b["id"] == BAND][0]
    phys_floor = {"loss_mode": "physics", "clutter_map": _cmap(), "walls": []}
    res = resolve_loss_model({}, cfg, phys_floor, band, "office")
    assert res["n"] == float(cfg["environments"]["office"]["n"])
    assert res["n_source"] == "physics_fold_env_n"
    assert res["wall_model"] == {"model": "p1238_plus_walls", "physics_fold_env_n": True}
    # a per-band override still wins over the folded environment N
    cfg["bands"][cfg["bands"].index(band)]["n_exponent_overrides"] = {"office": 32.0}
    res = resolve_loss_model({}, cfg, phys_floor, band, "office")
    assert res["n"] == 32.0


def test_wall_model_unknown_value_raises():
    cfg = _cfg()
    cfg.setdefault("propagation", {})["walls_drawn_model"] = "magic"
    band = [b for b in cfg["bands"] if b["id"] == BAND][0]
    drawn = {"id": "F", "walls": [{"material": "drywall"}]}
    with pytest.raises(Exception):
        resolve_loss_model({}, cfg, drawn, band, "office")
