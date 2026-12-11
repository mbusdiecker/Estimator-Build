"""Core rectangles as drawn faces (physics_loss.core_model) and drawn walls
paying the material loss tables (Matt 2026-11-30)."""

import copy

import pytest

from romtool.clutter_map import ClutterField, mark_core_rect
from romtool.config import load_config
from romtool.physics import material_wall_loss_db


def _open_map(cols=10, rows=4):
    return {"cols": cols, "rows": rows, "cell_px": 10.0, "ppm": 10.0,
            "floor_px": [cols * 10.0, rows * 10.0],
            "codes": {"o": "open", "c": "core"}, "grid": ["o" * cols] * rows,
            "auto_grid": ["o" * cols] * rows,
            "overrides": {}, "cpm": [[0.0] * cols for _ in range(rows)],
            "cpm_x": [[0.0] * cols for _ in range(rows)],
            "cpm_y": [[0.0] * cols for _ in range(rows)]}


def _field(core_model):
    cfg = copy.deepcopy(load_config())
    cfg["physics_loss"]["core_model"] = core_model
    cmap = _open_map()
    # core box from x 4 m to 6 m across the full 4 m height
    mark_core_rect(cmap, 0.4, 0.6, 0.0, 1.0, cfg, ppm=10.0, label="core")
    conc = material_wall_loss_db(cfg["wall_materials"]["concrete"], 2145.0, cfg["wall_loss_ref_mhz"])
    fld = ClutterField(cmap, cfg, 10.0, wall_db=1.0, wall_db_by_class={"core": conc})
    return fld, conc


def test_faces_pay_one_face_inside_and_two_behind():
    fld, conc = _field("faces")
    # antenna at x 1 m; receiver inside the core at x 5 m, behind it at x 9 m
    assert fld.trace(10, 15, 50, 15) == pytest.approx(conc, abs=1e-9)
    assert fld.trace(10, 15, 90, 15) == pytest.approx(2 * conc, abs=1e-9)
    # a diagonal path through the box still pays two faces, not a prorated density
    assert fld.trace(10, 2, 90, 38) == pytest.approx(2 * conc, abs=1e-9)
    # a path that does not reach the core pays nothing
    assert fld.trace(10, 15, 35, 15) == pytest.approx(0.0, abs=1e-9)


def test_density_model_keeps_the_prorated_core():
    fld, conc = _field("density")
    assert fld.faces == []
    # 2 m inside the 2 m core at 2 crossings per 2 m: 2 crossings x concrete
    assert fld.trace(10, 15, 90, 15) == pytest.approx(2 * conc, abs=1e-6)
    # receiver mid core pays one crossing by proration
    assert fld.trace(10, 15, 50, 15) == pytest.approx(conc, abs=1e-6)


def test_drawn_walls_use_the_material_table():
    from romtool import predict as pr
    cfg = load_config()
    dry = cfg["wall_materials"]["drywall"]
    f = 2145.0
    ref = cfg["wall_loss_ref_mhz"]
    want = material_wall_loss_db(dry, f, ref)
    # the table wins over loss_db, also with the -1 sentinel the pmf scripts set
    sent = dict(dry, loss_db=-1)
    assert material_wall_loss_db(sent, f, ref) == pytest.approx(want, abs=1e-9)
    assert want > 0
    assert pr.material_wall_loss_db is material_wall_loss_db
