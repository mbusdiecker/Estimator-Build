"""Physics loss mode: free-space exponent plus measured wall crossings x material loss."""

import copy
import math

import pytest

from romtool import autoplace as ap_mod
from romtool.autoplace import autoplace_floor
from romtool.clutter_map import (ClutterField, ClutterMapError, build_clutter_map,
                                 mark_core_rect, regrid)
from romtool.config import load_config
from romtool.lossmodel import LossModelError, active_loss_mode, resolve_loss_model
from romtool.physics import (material_wall_loss_db, material_wall_loss_db_cal,
                             scale_wall_loss_db)
from romtool.predict import predict_floor


def _cmap(cpm=0.25, exterior_col=None, with_cpm=True):
    rows = cols = 4
    grid = []
    for _r in range(rows):
        grid.append("".join("x" if c == exterior_col else "o" for c in range(cols)))
    m = {"cols": cols, "rows": rows, "cell_px": 30.0, "ppm": 10.0,
         "codes": {"o": "open", "x": "exterior"}, "grid": grid}
    if with_cpm:
        m["cpm"] = [[cpm] * cols for _ in range(rows)]
    return m


def _band(cfg, bid="B2_1900"):
    return [b for b in cfg["bands"] if b["id"] == bid][0]


def test_loss_mode_defaults_and_validates():
    assert active_loss_mode({}, {}) == "calibrated"
    assert active_loss_mode({"loss_mode": "physics"}, {}) == "physics"
    assert active_loss_mode({"loss_mode": "physics"}, {"loss_mode": "calibrated"}) == "calibrated"
    with pytest.raises(LossModelError):
        active_loss_mode({"loss_mode": "magic"}, {})


def test_physics_uses_material_table_not_loss_db_scaling():
    cfg = load_config()
    band = _band(cfg)
    floor = {"walls": [], "building_type": "hospital", "clutter_map": _cmap()}
    res = resolve_loss_model({"loss_mode": "physics"}, cfg, floor, band, "office")
    assert res["source"] == "physics" and res["n"] == 20.0
    # drywall carries the iBwave table plus the flat material calibration
    # (physics_loss.material_calibration_db, brief 10 AE0), so its engine value
    # is the calibrated read, not the old loss_db scaling
    want = material_wall_loss_db_cal("drywall", cfg["wall_materials"]["drywall"],
                                     band["freq_mhz"], cfg)
    assert res["physics_wall_db"] == pytest.approx(want, abs=1e-3)
    assert want != pytest.approx(scale_wall_loss_db(4.0, band["freq_mhz"]), abs=1e-3)
    # calibrated mode on the same floor still uses the building type N
    cal = resolve_loss_model({}, cfg, floor, band, "office")
    assert cal["n"] == cfg["building_types"]["hospital"]["n"] and cal["source"] == "clutter_map"


def test_drywall_table_matches_the_ibwloss_sentinel_path():
    """The engine table path and the old drywall loss_db = -1 sentinel
    (scripts/pmf/ibwloss.py) must give identical values at the pmf check
    frequencies and at the DL centres the runs use."""
    T = [(150, 1.30), (450, 1.84), (800, 2.48), (900, 2.66), (1800, 4.30),
         (2000, 4.66), (2400, 5.39), (5000, 10.11)]

    def ibw(f):
        for (f0, d0), (f1, d1) in zip(T, T[1:]):
            if f <= f1:
                t = (math.log10(f) - math.log10(f0)) / (math.log10(f1) - math.log10(f0))
                return d0 + t * (d1 - d0)
        return T[-1][1]

    cfg = load_config()
    dry = cfg["wall_materials"]["drywall"]
    for f in (707.0, 836.5, 1882.5, 1732.5,          # the pmf check frequencies
              751.0, 881.5, 1960.0, 2145.0):         # the run DL centres
        assert material_wall_loss_db(dry, f, cfg["wall_loss_ref_mhz"]) == ibw(f)
    # outside the table the engine clamps to the end values (ibwless.py only
    # clamps the top; the engine clamps both ends by design)
    assert material_wall_loss_db(dry, 100.0) == 1.30
    assert material_wall_loss_db(dry, 7000.0) == 10.11


def test_material_table_hits_points_and_keeps_loss_db_when_absent():
    cfg = load_config()
    mats = cfg["wall_materials"]
    assert material_wall_loss_db(mats["concrete"], 800.0) == 5.85
    assert material_wall_loss_db(mats["concrete"], 900.0) == 6.37
    assert material_wall_loss_db(mats["concrete"], 2400.0) == 14.16
    assert material_wall_loss_db(mats["concrete"], 150.0) == 2.47
    assert material_wall_loss_db(mats["concrete"], 5000.0) == 27.66
    assert material_wall_loss_db(mats["concrete"], 100.0) == 2.47      # clamp low
    assert material_wall_loss_db(mats["concrete"], 7000.0) == 27.66    # clamp high
    assert material_wall_loss_db(mats["drywall"], 900.0) == 2.66
    # a material without a table keeps the old loss_db scaling
    metal = {"label": "Metal", "loss_db": 30.0}
    assert material_wall_loss_db(metal, 1960.0, 2000.0) == pytest.approx(
        scale_wall_loss_db(30.0, 1960.0, 2000.0), abs=1e-12)


def test_material_calibration_db_is_a_flat_offset_brief10_ae0():
    """physics_loss.material_calibration_db.drywall is a flat offset on the
    material table at every frequency. Matt 2026-12-01 set the shipped value to
    zero (iBwave's drywall table as is), replacing the brief 10 AE0 -1.0702 dB fit
    that read 3.87 dB per wall at 2145 MHz. The offset arithmetic is still checked
    with that old fit applied by hand."""
    cfg = load_config()
    cal = cfg["physics_loss"]["material_calibration_db"]
    dry = cfg["wall_materials"]["drywall"]
    table_2145 = material_wall_loss_db(dry, 2145.0)
    table_900 = material_wall_loss_db(dry, 900.0)
    # shipped config: zero offset, the engine reads the table
    assert cal["drywall"] == 0.0
    assert material_wall_loss_db_cal("drywall", dry, 2145.0, cfg) == pytest.approx(table_2145, abs=1e-12)
    # with the old AE0 fit: 3.87 at 2145, the same offset on top of the table elsewhere
    fit = 3.87 - table_2145
    cfgf = copy.deepcopy(cfg)
    cfgf["physics_loss"] = dict(cfgf["physics_loss"], material_calibration_db={"drywall": fit})
    assert material_wall_loss_db_cal("drywall", dry, 2145.0, cfgf) == pytest.approx(3.87, abs=1e-9)
    assert material_wall_loss_db_cal("drywall", dry, 900.0, cfgf) == pytest.approx(
        table_900 + fit, abs=1e-12)
    # concrete carries no calibration entry and reads its table value
    conc = cfg["wall_materials"]["concrete"]
    assert material_wall_loss_db_cal("concrete", conc, 2145.0, cfg) == pytest.approx(
        material_wall_loss_db(conc, 2145.0), abs=1e-12)
    # without the calibration entry: the table value
    cfg2 = copy.deepcopy(cfg)
    cfg2["physics_loss"] = dict(cfg2["physics_loss"], material_calibration_db={})
    assert material_wall_loss_db_cal("drywall", dry, 2145.0, cfg2) == pytest.approx(
        table_2145, abs=1e-12)
    # a non-numeric entry is ignored rather than crashing
    cfg3 = copy.deepcopy(cfg)
    cfg3["physics_loss"] = dict(cfg3["physics_loss"],
                                material_calibration_db={"drywall": "oops"})
    assert material_wall_loss_db_cal("drywall", dry, 2145.0, cfg3) == pytest.approx(
        table_2145, abs=1e-12)
    # no physics_loss block at all reads the table value
    assert material_wall_loss_db_cal("drywall", dry, 2145.0, {}) == pytest.approx(
        table_2145, abs=1e-12)


def test_physics_returns_per_class_wall_db_and_iso_fallback_warning():
    cfg = load_config()
    band = _band(cfg)
    cmap = _cmap()
    # _cmap has only 'open' cells: with class_materials the core class is known
    # from config, so the map carries the per-class dB for classes it contains
    floor = {"walls": [], "clutter_map": cmap}
    res = resolve_loss_model({"loss_mode": "physics"}, cfg, floor, band, "office")
    by_class = res["physics_wall_db_by_class"]
    if by_class is not None:
        assert set(by_class) == {"core"}
    # no per-direction densities on this hand-made map: the result says so
    assert res["warnings"] and "cpm_x/cpm_y" in res["warnings"][0]
    # a map with the core class present carries the class material value the
    # config names (config check: the class material flows to the engine;
    # Matt's 2026-11-30 drywall-cores ruling set core to drywall)
    cmap2 = _cmap()
    cmap2["codes"]["c"] = "core"
    new_grid = [row.replace("o", "c", 1) for row in cmap2["grid"]]
    cmap2["grid"] = new_grid
    res2 = resolve_loss_model({"loss_mode": "physics"}, cfg,
                              {"walls": [], "clutter_map": cmap2}, band, "office")
    core_mat = cfg["physics_loss"]["class_materials"]["core"]
    core_db = material_wall_loss_db_cal(core_mat, cfg["wall_materials"][core_mat],
                                        band["freq_mhz"], cfg)
    assert res2["physics_wall_db_by_class"] == {"core": round(core_db, 4)}
    # an unknown class material raises instead of guessing
    bad = dict(cfg)
    bad["physics_loss"] = dict(cfg["physics_loss"], class_materials={"core": "unobtainium"})
    with pytest.raises(LossModelError):
        resolve_loss_model({"loss_mode": "physics"}, bad, floor, band, "office")


def test_physics_without_measured_map_raises():
    cfg = load_config()
    with pytest.raises(LossModelError):
        resolve_loss_model({"loss_mode": "physics"}, cfg, {"walls": []}, _band(cfg), "office")
    floor = {"walls": [], "clutter_map": _cmap(with_cpm=False)}
    with pytest.raises(LossModelError):
        resolve_loss_model({"loss_mode": "physics"}, cfg, floor, _band(cfg), "office")


def test_field_is_crossings_times_wall_db_and_exterior_is_free():
    cfg = load_config()
    f = ClutterField(_cmap(cpm=0.25, exterior_col=3), cfg, 10.0, wall_db=4.0)
    assert f.db_at(5, 5) == pytest.approx(1.0)      # 0.25 walls/m x 4 dB
    assert f.db_at(100, 5) == 0.0                    # exterior column
    # a straight 6 m line through uniform interior squares loses 6 dB
    assert f.trace(5, 15, 65, 15) == pytest.approx(6.0, abs=1e-6)
    with pytest.raises(ClutterMapError):
        ClutterField(_cmap(with_cpm=False), cfg, 10.0, wall_db=4.0)


def test_built_clutter_map_stores_measured_cpm():
    from romtool.clutter_map import build_clutter_map
    cfg = load_config()
    w = h = 120
    gray = bytearray([255]) * (w * h)
    for y in range(h):                               # vertical walls every 20 px (2 m at 10 px/m)
        for x in range(0, w, 20):
            gray[y * w + x] = 0
    cm = build_clutter_map(bytes(gray), w, h, {"w_px": w, "h_px": h, "ppm": 10.0}, cfg)
    assert len(cm["cpm"]) == cm["rows"] and len(cm["cpm"][0]) == cm["cols"]
    mid = cm["cpm"][cm["rows"] // 2][cm["cols"] // 2]
    assert 0.2 <= mid <= 0.3                         # one wall per 2 m on one axis, averaged over both


def test_built_map_stores_directional_densities():
    """Only vertical lines: travel in x must cross them, travel in y must not.
    This pins the mapping cpm_x = walls seen on horizontal scans and cpm_y =
    walls seen on vertical scans."""
    cfg = load_config()
    w = h = 120
    gray = bytearray([255]) * (w * h)
    for y in range(h):
        for x in range(0, w, 20):                    # vertical walls every 2 m
            gray[y * w + x] = 0
    cm = build_clutter_map(bytes(gray), w, h, {"w_px": w, "h_px": h, "ppm": 10.0}, cfg)
    # a wall's own column run shows up once on the vertical scans, at the run's
    # start row (a scan artifact the v1 isotropic cpm always had): allow that
    # small phantom, require everything else to be empty
    assert all(abs(v) < 0.02 for row in cm["cpm_y"] for v in row)
    for row in cm["cpm_x"]:
        assert any(v > 0.1 for v in row)
    mid = cm["cpm_x"][cm["rows"] // 2][1]
    assert abs(mid - 0.5) < 0.1                      # 1 wall per 2 m of x travel
    assert cm["cpm"][cm["rows"] // 2][1] == pytest.approx(0.5 * mid, abs=1e-3)
    assert cm["version"] == 2 and cm["floor_px"] == [w, h]


def test_field_core_cells_use_class_material():
    cfg = load_config()
    f = 1960.0
    ref = cfg["wall_loss_ref_mhz"]
    concrete = material_wall_loss_db(cfg["wall_materials"]["concrete"], f, ref)
    dry = material_wall_loss_db(cfg["wall_materials"]["drywall"], f, ref)
    cmap = {"cols": 3, "rows": 1, "cell_px": 30.0, "ppm": 10.0,
            "codes": {"o": "open", "c": "core"}, "grid": ["occ"],
            "cpm": [[0.25, 0.5, 0.5]],
            "cpm_x": [[0.4, 0.8, 0.8]], "cpm_y": [[0.1, 0.2, 0.2]]}
    fld = ClutterField(cmap, cfg, 10.0, wall_db=dry,
                       wall_db_by_class={"core": concrete})
    assert fld.aniso
    assert fld.dbx[0] == pytest.approx(0.4 * dry, abs=1e-9)
    assert fld.dby[0] == pytest.approx(0.1 * dry, abs=1e-9)
    # core cells take the concrete material per crossing, not the default drywall
    assert fld.dbx[1] == pytest.approx(0.8 * concrete, abs=1e-9)
    assert fld.dby[1] == pytest.approx(0.2 * concrete, abs=1e-9)
    # 6 m along x: 2.5 m through the open (drywall) square, 3.5 m through core
    assert fld.trace(5, 15, 65, 15) == pytest.approx(
        0.4 * dry * 2.5 + 0.8 * concrete * 3.5, abs=1e-9)


def _uniform_cmap():
    return {"cols": 4, "rows": 4, "cell_px": 30.0, "ppm": 10.0,
            "codes": {"o": "open"},
            "grid": ["oooo"] * 4,
            "cpm": [[0.25] * 4 for _ in range(4)],
            "cpm_x": [[0.25] * 4 for _ in range(4)],
            "cpm_y": [[0.25] * 4 for _ in range(4)]}


def test_uniform_map_is_exact_everywhere():
    cfg = load_config()
    band = {"freq_mhz": 1960.0, "id": "B2_1900"}
    res = resolve_loss_model({"loss_mode": "physics"}, cfg,
                             {"walls": [], "clutter_map": _uniform_cmap()}, band, "office")
    fld = ClutterField(res["clutter_map"], cfg, 10.0, wall_db=res["physics_wall_db"],
                       wall_db_by_class=res["physics_wall_db_by_class"])
    assert fld.aniso
    wd = res["physics_wall_db"] * 0.25               # dB/m per axis on the uniform map
    for ax, ay, px, py in [(3, 3, 57, 57), (0, 0, 60, 60), (5, 5, 65, 15),
                           (10, 55, 119, 5), (15, 31, 45, 89), (0, 0, 119, 119),
                           (119, 119, 1, 1), (60, 60, 0, 0)]:
        tr = fld.trace(ax, ay, px, py)
        lin = wd * (abs(px - ax) / 10.0 + abs(py - ay) / 10.0)
        assert tr == pytest.approx(lin, abs=1e-9)    # exact traversal
        ent = fld.entry(ax, ay, cache=False)
        la = fld.loss_at(ent, px, py, math.hypot(px - ax, py - ay) / 10.0)
        assert la == pytest.approx(tr, abs=1e-9)     # fast path exact too


def test_45deg_path_crosses_the_right_count_within_2pct():
    """A 45 deg path pays the walls it geometrically crosses. The grid keeps the
    two orientations in disjoint halves (vertical walls end at y=570, horizontal
    walls start at x=630), so no scan line meets a perpendicular wall and the
    measured densities stay unbiased."""
    cfg = load_config()
    w = h = 1200
    gray = bytearray([255]) * (w * h)
    # vertical walls every 3 m on the left half, full height; horizontal walls
    # every 3 m on the right half, from x=600 to the edge. The orientations
    # never share pixels, so no scan line meets a perpendicular wall and the
    # measured per-direction densities stay unbiased.
    for y in range(h):
        for x in range(15, 600, 30):
            gray[y * w + x] = 0
    for x in range(600, w):
        for y in range(15, h, 30):
            gray[y * w + x] = 0
    cm = build_clutter_map(bytes(gray), w, h, {"w_px": w, "h_px": h, "ppm": 10.0}, cfg)
    fld = ClutterField(cm, cfg, 10.0, wall_db=4.0)

    def crossing_count(x0, y0, x1, y1):
        n = int(math.hypot(x1 - x0, y1 - y0) * 2)
        hits, prev = 0, False
        for k in range(n + 1):
            x = int(round(x0 + (x1 - x0) * k / n))
            y = int(round(y0 + (y1 - y0) * k / n))
            dark = gray[y * w + x] < 128
            if dark and not prev:
                hits += 1
            prev = dark
        return hits

    geom = crossing_count(5, 5, 1195, 1195)
    assert geom >= 30                                # a real line grid, not an empty one
    traced = fld.trace(5, 5, 1195, 1195) / 4.0       # crossings, not dB
    assert traced == pytest.approx(geom, rel=0.02)
    # the mirrored diagonal pays the same walls (the window-smoothing deficits
    # of the transition cells cancel on 45 deg paths)
    geom2 = crossing_count(1195, 5, 5, 1195)
    assert fld.trace(1195, 5, 5, 1195) / 4.0 == pytest.approx(geom2, rel=0.02)


def test_directional_trace_and_iso_fallback():
    cfg = load_config()
    w = h = 300
    gray = bytearray([255]) * (w * h)
    for y in range(h):                               # walls every 9 m, both axes
        for x in range(45, w, 90):
            gray[y * w + x] = 0
    for x in range(w):
        for y in range(45, h, 90):
            gray[y * w + x] = 0
    cm = build_clutter_map(bytes(gray), w, h, {"w_px": w, "h_px": h, "ppm": 10.0}, cfg)
    fld = ClutterField(cm, cfg, 10.0, wall_db=4.0)
    assert fld.aniso
    # falling back: strip the per-direction densities, the map is isotropic again
    iso = dict(cm)
    iso.pop("cpm_x")
    iso.pop("cpm_y")
    fis = ClutterField(iso, cfg, 10.0, wall_db=4.0)
    assert not fis.aniso
    t45 = fld.trace(100, 100, 200, 200)
    t45_iso = fis.trace(100, 100, 200, 200)
    # the old mean-density model undercounts a 45 deg path by 1 - 1/sqrt(2)
    assert t45 / t45_iso == pytest.approx(math.sqrt(2), rel=0.02)
    # axis paths are unchanged by the direction correction
    assert fld.trace(100, 100, 200, 100) == pytest.approx(fis.trace(100, 100, 200, 100), rel=1e-9)
    assert fld.trace(100, 100, 100, 200) == pytest.approx(fis.trace(100, 100, 100, 200), rel=1e-9)
    # the densities agree per axis (both measured at the drawn 9 m spacing,
    # dB per metre of travel = density x wall_db)
    mid = fld.db_dir_at(150, 150)
    assert mid[0] == pytest.approx(mid[1], rel=0.01)
    assert mid[0] == pytest.approx(4.0 / 9.0, rel=0.02)
    # the fallback result says so
    res = resolve_loss_model({"loss_mode": "physics"}, cfg,
                             {"walls": [], "clutter_map": iso},
                             {"freq_mhz": 1960.0, "id": "B2_1900"}, "office")
    assert res["warnings"] and "cpm_x/cpm_y" in res["warnings"][0]


def test_double_line_walls_count_once():
    from romtool.clutter_map import build_clutter_map
    cfg = load_config()
    w = h = 120
    gray = bytearray([255]) * (w * h)
    for y in range(h):                               # each wall drawn as two faces 0.2 m apart, every 3 m
        for x in range(0, w - 2, 30):
            gray[y * w + x] = 0
            gray[y * w + x + 2] = 0
    cm = build_clutter_map(bytes(gray), w, h, {"w_px": w, "h_px": h, "ppm": 10.0}, cfg)
    mid = cm["cpm"][cm["rows"] // 2][cm["cols"] // 2]
    assert 0.13 <= mid <= 0.2                        # 1/3 wall per m on one axis -> about 0.17, not 0.33


def test_mark_core_rect_sets_class_and_geometric_density():
    cfg = load_config()
    cmap = {"version": 2, "cols": 20, "rows": 6, "cell_px": 6.0, "ppm": 2.0,
            "codes": {"o": "open", "c": "core"}, "grid": ["o" * 20] * 6,
            "auto_grid": ["o" * 20] * 6, "overrides": {},
            "cpm": [[0.3] * 20 for _ in range(6)],
            "cpm_x": [[0.4] * 20 for _ in range(6)],
            "cpm_y": [[0.2] * 20 for _ in range(6)],
            "floor_px": [115, 35]}
    out = mark_core_rect(cmap, 0.19, 0.29, 0.0, 0.45, cfg, label="stair 1")
    rec = cmap["core_overrides"][0]
    # x side = 0.10 of the floor width (5.75 m) < 45% of the depth (7.875 m)
    assert out["record"]["snap"] == "center"
    # center snapping: cell centers at 27 and 33 px sit inside x 21.85..33.35,
    # center 21 sits west of it and center 39 east of it -> cols 4..5 only
    assert rec["cells"] == 2 * 3                     # cols 4..5, rows 0..2
    assert rec["cell_cols"] == [4, 5] and rec["cell_rows"] == [0, 2]
    wx, hy = 0.10 * 115 / 2.0, 0.45 * 35 / 2.0
    short = min(wx, hy)
    assert out["record"]["x_side_m"] == pytest.approx(wx, abs=1e-3)
    assert out["record"]["y_side_m"] == pytest.approx(hy, abs=1e-3)
    assert out["record"]["short_side_m"] == pytest.approx(short, abs=1e-3)
    want = round(2.0 / short, 4)                     # isotropic: 2 walls / short side
    want_x = round(2.0 / wx, 4)                      # per axis: 2 walls over the x width
    want_y = round(2.0 / hy, 4)                      #   and over the y height
    assert rec["cpm_per_m"] == want
    assert rec["cpm_x_per_m"] == want_x and rec["cpm_y_per_m"] == want_y
    for r in range(3):
        for c in range(4, 6):
            assert cmap["grid"][r][c] == "c"         # core class applied
            assert cmap["cpm"][r][c] == want         # short side = 5.75 m (x)
            assert cmap["cpm_x"][r][c] == want_x
            assert cmap["cpm_y"][r][c] == want_y     # wider in y -> lower y density
    assert cmap["stats"]["core"] == 6 and cmap["stats"]["open"] == 114
    # a rect with y the short side flips the densities the same way
    out2 = mark_core_rect(cmap, 0.5, 1.0, 0.0, 0.1, cfg, label="shaft")
    rec2 = out2["record"]
    wx2, hy2 = 0.5 * 115 / 2.0, 0.1 * 35 / 2.0       # 28.75 m wide, 1.75 m tall
    assert rec2["short_side_m"] == pytest.approx(hy2, abs=1e-3)
    # centers at 63..111 px sit inside x 57.5..115; center 117 lies on the east
    # edge and center 57 west of it -> cols 10..18, row 0 only (center 3 < 3.5)
    assert rec2["cells"] == 9
    assert rec2["cell_cols"] == [10, 18] and rec2["cell_rows"] == [0, 0]
    assert rec2["cpm_per_m"] == round(2.0 / hy2, 4) == rec2["cpm_y_per_m"]
    assert rec2["cpm_x_per_m"] == round(2.0 / wx2, 4)
    for r, c in out2["cells"]:
        assert cmap["cpm"][r][c] == round(2.0 / hy2, 4)
        assert cmap["cpm_x"][r][c] == round(2.0 / wx2, 4)
        assert cmap["cpm_y"][r][c] == round(2.0 / hy2, 4)
    # a rectangle that covers no cell center marks nothing
    out3 = mark_core_rect(cmap, 0.205, 0.212, 0.5, 0.6, cfg, label="sliver")
    assert out3["cells"] == [] and out3["record"]["cells"] == 0
    # out-of-range fractions raise instead of guessing
    with pytest.raises(ClutterMapError):
        mark_core_rect(cmap, 0.0, 1.2, 0.0, 0.5, cfg)
    with pytest.raises(ClutterMapError):
        mark_core_rect(cmap, 0.0, 0.5, 0.1, 0.1, cfg)


def test_api_loss_mode(client):
    pid = [p for p in client.get("/projects").json()["projects"] if p["example"]][0]["id"]
    assert client.patch("/projects/%d" % pid, json={"loss_mode": "nope"}).status_code == 422
    assert client.patch("/projects/%d" % pid, json={"loss_mode": "physics"}).status_code == 200
    assert client.patch("/projects/%d" % pid, json={"loss_mode": None}).status_code == 200


# ------------------------------------------------- coverage area (Matt 11-30)

SRC_AREA = {"subtype": "direct", "injection_dbm": 15.0}
REP_AREA = {"max_dl_out_dbm": 33.0}
THR_AREA = -38.0


def test_coverage_area_config_matches_owner_ruling():
    ca = load_config()["coverage_area"]
    assert ca["exclude_classes"]["cellular"] == ["core"]
    assert ca["exclude_classes"]["public_safety"] == []
    assert "Matt 2026-11-30" in ca["ref"]
    assert "cellular" in load_config()["system_types"]
    assert "public_safety" in load_config()["system_types"]


def _core_area_map(cfg):
    """Floor 20 x 10 m at 2.5 m cells; the west-top quarter is a marked core."""
    cols, rows = 16, 4
    grid = ["o" * cols for _ in range(rows)]
    m = {"version": 2, "cols": cols, "rows": rows, "cell_m": 2.5,
         "cell_px": 25.0, "ppm": 10.0,
         "codes": {"o": "open", "c": "core"}, "grid": grid,
         "auto_grid": list(grid), "overrides": {}, "stats": {},
         "floor_px": [400, 100],
         "source": {"options": dict(cfg["clutter_map"], cell_m=2.5)}}
    out = mark_core_rect(m, 0.0, 0.25, 0.0, 0.50, cfg, label="core west top")
    assert out["record"]["cells"] == 8          # cols 0..3, rows 0..1
    return m


def _area_model(cfg, system="cellular"):
    floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0, "w_px": 400,
             "h_px": 100, "walls": [], "elements": [],
             "system_type": system, "clutter_map": _core_area_map(cfg)}
    return {"environment": "office", "building_type": "office", "floors": [floor]}


def _area_request(thr=THR_AREA, **kw):
    req = {"bands": ["B2_1900"], "threshold_dbm": thr, "source": SRC_AREA,
           "repeater": REP_AREA, "step_px": 2, "max_antennas": 3,
           "nfpa": False, "coverage_target_pct": 98.0}
    req.update(kw)
    return req


@pytest.fixture()
def fixed_layout(monkeypatch):
    """Pin the layout exactly like pmf.py does (even seed, no fill/prune), so
    the three configs below evaluate the same antennas: the coverage numbers
    then differ only by the dropped receiver points."""
    ne = [3]

    def seed_even(self):
        xs = self.grid.xs; ys = self.grid.ys
        x0, x1 = min(xs), max(xs); yc = 0.5 * (min(ys) + max(ys))
        for i in range(ne[0]):
            x, y = self._nearest_point(x0 + (i + 0.5) * (x1 - x0) / ne[0], yc)
            self.add(x, y)
        self.seed_n = ne[0]

    monkeypatch.setattr(ap_mod._Planner, "seed", seed_even)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)


def test_coverage_area_leaves_core_points_out_of_cellular_only(fixed_layout):
    cfg = load_config()
    base = autoplace_floor(_area_model(cfg), {**cfg, "coverage_area": None},
                           "f1", _area_request(system_type="cellular"))
    excl = autoplace_floor(_area_model(cfg), cfg, "f1",
                           _area_request(system_type="cellular"))
    ps = autoplace_floor(_area_model(cfg, "public_safety"), cfg, "f1",
                         _area_request(system_type="public_safety"))
    # cellular coverage is higher with the core points gone (the pinned layout
    # is identical, so only the area changed)
    assert excl["coverage_pct_by_band"]["B2_1900"] > base["coverage_pct_by_band"]["B2_1900"] > 0.0
    # public safety keeps its empty exclude list: identical percent, identical grid
    assert ps["coverage_pct_by_band"]["B2_1900"] == base["coverage_pct_by_band"]["B2_1900"]
    assert ps["grid"]["n_points"] == base["grid"]["n_points"]
    # the point count: 200 x 50 verify points, minus one full core cell block
    # (cols 0..3, rows 0..1 at 25 px cells) at step 2: 50*25 dropped points
    dropped = sum(1 for ri in range(50) for ci in range(200)
                  if (ci * 2) // 25 in (0, 1, 2, 3) and (ri * 2) // 25 in (0, 1))
    assert dropped == 1250
    assert excl["grid"]["n_points"] == 10000 - dropped
    assert base["grid"]["n_points"] == 10000
    assert excl["targets"]["coverage_area"]["applied"] is True
    assert excl["targets"]["coverage_area"]["excluded_classes"] == ["core"]
    assert excl["targets"]["coverage_area"]["system_type"] == "cellular"
    assert excl["targets"]["coverage_area"]["n_points_excluded"] == dropped
    assert ps["targets"]["coverage_area"]["applied"] is False
    assert ps["targets"]["coverage_area"]["excluded_classes"] == []


def test_predict_kpi_drops_the_same_points(fixed_layout):
    cfg = load_config()
    thr_eff = THR_AREA + (cfg["coverage_margin"]["body_loss_db"]
                          + cfg["coverage_margin"]["fast_fading_db"]
                          + cfg["coverage_margin"]["calibration_db"])
    cfg_e = {**cfg, "kpi_presets": {**cfg["kpi_presets"],
                                    "single_tier": dict(cfg["kpi_presets"]["single_tier"],
                                                        threshold_dbm=thr_eff)}}
    m_e, m_b = _area_model(cfg), _area_model(cfg)
    excl = autoplace_floor(m_e, cfg_e, "f1", _area_request(system_type="cellular"))
    base = autoplace_floor(m_b, {**cfg_e, "coverage_area": None},
                           "f1", _area_request(system_type="cellular"))
    pr_e = predict_floor(m_e, cfg_e, "f1", "B2_1900", step_px=2)
    # base: predict must see the same no-exclusion basis the autoplace run used
    pr_b = predict_floor(m_b, {**cfg_e, "coverage_area": None}, "f1", "B2_1900", step_px=2)
    single_e = pr_e["kpi"]["presets"][0]
    single_b = pr_b["kpi"]["presets"][0]
    # predict and autoplace must agree that the core points are not in the
    # area: the same kept-point set on both sides
    assert single_e["threshold_dbm"] == pytest.approx(thr_eff)
    assert single_e["covered_pct"] == pytest.approx(
        excl["coverage_pct_by_band"]["B2_1900"], abs=0.01)
    assert single_b["covered_pct"] == pytest.approx(
        base["coverage_pct_by_band"]["B2_1900"], abs=0.01)
    assert pr_e["coverage_area"]["n_points_excluded"] == 1250
    assert pr_e["coverage_area"]["excluded_classes"] == ["core"]
    assert pr_b["coverage_area"]["applied"] is False


def test_core_rect_exclusive_demotes_auto_core_outside_rects():
    cfg = load_config()
    assert cfg["clutter_map"]["core_rect_exclusive"] is True
    row0 = "".join("c" if c in (0, 6) else "o" for c in range(8))      # core at (0,0) and (0,6)
    row2 = "".join("c" if c == 5 else "o" for c in range(8))           # core at (2,5)
    cmap = {"version": 2, "cols": 8, "rows": 3, "cell_px": 10.0, "ppm": 2.0,
            "codes": {"o": "open", "c": "core", "d": "dense_rooms",
                      "l": "light_office"},
            "grid": [row0, "oooooooo", row2],
            "auto_grid": [row0, "oooooooo", row2],
            "overrides": {},
            "cpm": [[1.2, 0.6, 0.6, 0.6, 0.6, 0.6, 0.02, 0.02],
                    [0.3] * 8, [0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3]],
            "floor_px": [80, 30]}
    # rect over cols 0..1, row 0 (centers x 5, 15 px inside x 0..20 px,
    # y center 5 px inside y 0..9.9 px)
    mark_core_rect(cmap, 0.0, 0.25, 0.0, 0.33, cfg, label="given core")
    # the auto-detected core cell (0,0) sits inside the rectangle: it stays core
    assert cmap["grid"][0][0] == "c"
    # the density thresholds alone decide the two auto core cells outside the
    # rectangle: cpm 0.6 -> dense_rooms, cpm 0.02 -> open
    assert cmap["grid"][2][5] == "d"
    assert cmap["grid"][0][6] == "o"
    assert cmap["auto_grid"][2][5] == "d" and cmap["auto_grid"][0][6] == "o"
    assert cmap["stats"]["core"] == 2 and cmap["stats"]["dense_rooms"] == 1
    assert cmap["stats"]["open"] == 21
    rec = cmap["core_detection_adjust"][0]
    assert rec["rule"] == "core_rect_exclusive" and rec["from_class"] == "core"
    assert rec["cells"] == [[0, 6], [2, 5]]
    assert rec["classes"] == {"dense_rooms": 1, "open": 1}
    # idempotent: an already-adjusted map records nothing new on a re-run
    regrid(cmap, cfg)
    assert len(cmap["core_detection_adjust"]) == 1
    # a manual override to core outside the rectangle is not demoted
    cmap2 = {"version": 2, "cols": 8, "rows": 3, "cell_px": 10.0, "ppm": 2.0,
             "codes": {"o": "open", "c": "core", "d": "dense_rooms"},
             "grid": ["cooooooo", "oooooooo", "oooooooo"],
             "auto_grid": ["cooooooo", "oooooooo", "oooooooo"],
             "overrides": {"0,4": "core"},
             "cpm": [[0.6] * 8, [0.3] * 8, [0.3] * 8],
             "floor_px": [80, 30]}
    mark_core_rect(cmap2, 0.0, 0.25, 0.0, 0.33, cfg, label="given core")
    assert cmap2["grid"][0][4] == "c"            # manual override kept
    assert cmap2["overrides"]["0,4"] == "core"
    # switch off in config: nothing is demoted and nothing is recorded
    cfg_off = dict(cfg)
    cfg_off["clutter_map"] = dict(cfg["clutter_map"], core_rect_exclusive=False)
    cmap3 = {"version": 2, "cols": 8, "rows": 3, "cell_px": 10.0, "ppm": 2.0,
             "codes": {"o": "open", "c": "core", "d": "dense_rooms"},
             "grid": [row0, "oooooooo", row2],
             "auto_grid": [row0, "oooooooo", row2],
             "overrides": {},
             "cpm": [[1.2] + [0.6] * 7, [0.3] * 8, [0.3] * 8],
             "floor_px": [80, 30]}
    mark_core_rect(cmap3, 0.0, 0.25, 0.0, 0.33, cfg_off, label="given core")
    assert cmap3["grid"][2][5] == "c" and cmap3["grid"][0][6] == "c"
    assert "core_detection_adjust" not in cmap3
