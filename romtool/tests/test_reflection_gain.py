"""Reflection gain per wall crossed (propagation.reflection_gain_*, brief 7 Part U).

- the table interpolates linearly between points and holds the last value;
- zero walls take the first table value;
- the switch off builds nothing and leaves predict's grid unchanged;
- a drawn-wall path counts WallRays crossings and a clutter-map path counts the
  unit-wall density trace plus the core faces, and predict and autoplace add
  the gain for those counts to same-floor paths only.
"""
import copy
import math
from types import SimpleNamespace

import pytest

from romtool import reflgain
from romtool.clutter_map import mark_core_rect
from romtool.config import load_config
from romtool.predict import predict_floor

BAND = "B66_2100"
# the brief 10 Part AF fitted table (config as shipped)
# brief 20 step 5 (2026-12-11): the table was refit against the 0.0 drywall
# calibration (pure iBwave table); these points echo the config exactly.
PTS = [(0.0, 0.874809), (1.0, 0.846625), (2.0, 1.224621), (3.0, 1.645856),
       (4.0, 2.690664), (5.0, 3.288504), (6.0, 2.577401), (7.0, 5.279821)]


def _cfg(on):
    cfg = copy.deepcopy(load_config())
    cfg["propagation"]["reflection_gain_enabled"] = on
    return cfg


def _open_map(cols=10, rows=4):
    return {"cols": cols, "rows": rows, "cell_px": 10.0, "ppm": 10.0,
            "floor_px": [cols * 10.0, rows * 10.0],
            "codes": {"o": "open", "c": "core"}, "grid": ["o" * cols] * rows,
            "auto_grid": ["o" * cols] * rows, "overrides": {},
            "cpm": [[0.0] * cols for _ in range(rows)],
            "cpm_x": [[0.0] * cols for _ in range(rows)],
            "cpm_y": [[0.0] * cols for _ in range(rows)]}


def _wall(x, y1=0, y2=100, material="drywall"):
    return {"x1": x, "y1": y1, "x2": x, "y2": y2, "material": material}


def test_config_carries_the_table_and_default_off():
    prop = load_config()["propagation"]
    assert prop["reflection_gain_enabled"] is False
    assert [tuple(p) for p in prop["reflection_gain_db_by_walls"]] == PTS
    ref = prop["reflection_gain_ref"]
    # the measured-against-the-0.0-drywall-base ref (brief 20 step 5): the base,
    # the measuring script, the date
    assert "26-01038" in ref and "2026-12-11" in ref
    assert "gain_table.py" in ref and "4.94" in ref and "cst_nearest.json" in ref


def test_interpolation_and_clamp():
    pts = reflgain.table_points(_cfg(True))
    assert pts == PTS
    assert reflgain.interp_gain_db(pts, 0) == 0.874809
    assert reflgain.interp_gain_db(pts, 2) == 1.224621
    assert reflgain.interp_gain_db(pts, 2.5) == pytest.approx(1.4352385)
    assert reflgain.interp_gain_db(pts, 0.5) == pytest.approx(0.860717)
    assert reflgain.interp_gain_db(pts, 5) == 3.288504
    # beyond the last point the last value holds
    assert reflgain.interp_gain_db(pts, 6) == 2.577401
    assert reflgain.interp_gain_db(pts, 40) == 5.279821


def test_bad_table_is_an_error():
    cfg = _cfg(True)
    cfg["propagation"]["reflection_gain_db_by_walls"] = []
    with pytest.raises(reflgain.ReflectionGainError):
        reflgain.build(cfg, {}, 10.0)


def test_switch_off_builds_nothing():
    assert reflgain.build(_cfg(False), {}, 10.0) is None
    assert reflgain.build(load_config(), {}, 10.0) is None


def test_zero_walls_take_the_first_value():
    rg = reflgain.build(_cfg(True), {}, 10.0)
    assert rg.path_counts(None, 10.0, 50.0, [20.0, 60.0], [50.0, 50.0], 10.0) == [0.0, 0.0]
    assert rg.path_gain_db(None, 10.0, 50.0, [20.0, 60.0], [50.0, 50.0], 10.0) == [0.874809, 0.874809]


def _walled_model():
    floor = {"id": "F", "ppm": 10.0, "w_px": 100, "h_px": 100, "level": 0,
             "walls": [_wall(30), _wall(60)],
             "elements": [{"type": "antenna", "id": "A", "x": 10, "y": 50}]}
    return {"floors": [floor]}


def _solve():
    return {"bands": {BAND: {"antennas": [{"element_id": "A", "eirp_dbm": 20.0}]}}}


def test_drawn_wall_counts():
    from romtool.raycache import WallRays
    rg = reflgain.build(_cfg(True), {}, 10.0)
    walls = WallRays([_wall(30), _wall(60)])
    xs, ys = [20.0, 45.0, 80.0], [50.0, 50.0, 50.0]
    assert rg.path_counts(walls, 10.0, 50.0, xs, ys, 10.0) == [0.0, 1.0, 2.0]
    assert rg.path_gain_db(walls, 10.0, 50.0, xs, ys, 10.0) == [0.874809, 0.846625, 1.224621]


def test_predict_adds_the_gain_by_walls_crossed():
    off = predict_floor(_walled_model(), _cfg(False), "F", BAND, step_px=10, solve_result=_solve())
    on = predict_floor(_walled_model(), _cfg(True), "F", BAND, step_px=10, solve_result=_solve())
    assert "reflection_gain" not in off and on["reflection_gain"]["applied"] is True
    cols = 10
    # grid x 20 (0 walls), 40 (1 wall), 80 (2 walls) on the antenna row y 50
    for x, want in ((20, 0.874809), (40, 0.846625), (80, 1.224621)):
        i = 5 * cols + x // 10
        assert on["values_dbm"][i] - off["values_dbm"][i] == pytest.approx(want, abs=0.11)
    # the switch off is today's grid: the default config gives the same array
    default = predict_floor(_walled_model(), copy.deepcopy(load_config()), "F", BAND,
                            step_px=10, solve_result=_solve())
    assert default["values_dbm"] == off["values_dbm"]


def test_other_floor_paths_get_no_gain():
    model = _walled_model()
    other = {"id": "G", "ppm": 10.0, "w_px": 100, "h_px": 100, "level": 1, "walls": [],
             "elements": []}
    model["floors"].append(other)
    off = predict_floor(model, _cfg(False), "G", BAND, step_px=10, solve_result=_solve())
    on = predict_floor(model, _cfg(True), "G", BAND, step_px=10, solve_result=_solve())
    assert on["values_dbm"] == off["values_dbm"]


def _core_loss(cfg):
    cmap = _open_map()
    # core box from x 4 m to 6 m across the full 4 m height (10 px per m)
    mark_core_rect(cmap, 0.4, 0.6, 0.0, 1.0, cfg, ppm=10.0, label="core")
    return cmap, {"physics_wall_db": 5.0, "clutter_map": cmap}


def test_clutter_map_counts_core_faces():
    cfg = _cfg(True)
    cmap, loss = _core_loss(cfg)
    rg = reflgain.build(cfg, loss, 10.0)
    assert rg.unit_field is not None
    xs, ys = [50.0, 90.0, 25.0], [15.0, 15.0, 15.0]
    # inside the core: one face; behind it: two; short of it: none
    got = rg.path_counts(None, 10.0, 15.0, xs, ys, 10.0)
    assert got == pytest.approx([1.0, 2.0, 0.0], abs=1e-9)
    assert rg.path_gain_db(None, 10.0, 15.0, xs, ys, 10.0) == pytest.approx([0.846625, 1.224621, 0.874809])
    # no physics wall loss in the resolved model: no unit field, no map count
    assert reflgain.build(cfg, {"clutter_map": cmap}, 10.0).unit_field is None


def _stub_band(refl):
    # merge note (brief 20): the merged _Band (ours' half walls over physics-ul's
    # pattern work) always carries h_base/h_rx from zones.wall_heights(config);
    # the stub carries the same defaults (floor 4.0 m, radio 1.5 m) so the
    # _contrib stub path matches the real band contract. Assertions unchanged.
    return SimpleNamespace(ppm=10.0, k_lin=lambda eirp, extra=0.0: 1.0, expo=-2.0, dv_at=None,
                           field=None, mats={"drywall": 5.0}, clutter=0.0, refl=refl,
                           h_base=4.0, h_rx=1.5)


def test_autoplace_contrib_adds_gain_same_floor_only():
    from romtool.autoplace import _contrib
    from romtool.raycache import WallRays
    walls = WallRays([_wall(30), _wall(60)])
    grid = SimpleNamespace(xs=[20.0, 45.0, 80.0], ys=[50.0, 50.0, 50.0])
    rg = reflgain.build(_cfg(True), {}, 10.0)
    base = _contrib(grid, _stub_band(None), 10.0, 50.0, 0.0, 0.0, walls, dv=0.0)
    on = _contrib(grid, _stub_band(rg), 10.0, 50.0, 0.0, 0.0, walls, dv=0.0)
    for v0, v1, g in zip(base, on, (0.874809, 0.846625, 1.224621)):
        assert 10.0 * math.log10(v1 / v0) == pytest.approx(g, abs=1e-9)
    # a path to another floor gets none
    other = _contrib(grid, _stub_band(rg), 10.0, 50.0, 0.0, 0.0, None, dv=0.0, same_floor=False)
    none = _contrib(grid, _stub_band(None), 10.0, 50.0, 0.0, 0.0, None, dv=0.0, same_floor=False)
    assert other == none
