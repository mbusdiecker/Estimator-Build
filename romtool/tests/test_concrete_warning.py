"""Concrete-heavy warning (brief 8 Part AA): the floor's concrete share is a
review trigger, not a measured limit. Above physics_loss.concrete_warning_share
the engine warns that the drywall-core model reads warm and the design needs
an iBwave check."""

import copy
import json
import math
import os

import pytest

from romtool import autoplace as ap_mod
from romtool.autoplace import autoplace_floor
from romtool.config import load_config
from romtool.lossmodel import (core_cell_share, resolve_loss_model,
                               wall_length_share)
from romtool.predict import predict_floor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
RE = os.path.join(ROOT, "scripts", "pmf", "refl")
PME = os.path.join(ROOT, "scripts", "pmf", "sugarhouse-26-01038")

W_OVER = [{"x1": 0, "y1": 0, "x2": 100, "y2": 0, "material": "drywall"},   # 100
          {"x1": 0, "y1": 10, "x2": 0, "y2": 110, "material": "concrete"},  # 100
          {"x1": 20, "y1": 0, "x2": 20, "y2": 150, "material": "concrete"}]
# concrete 250 of 350 -> 0.714

# concrete 100 of 100 + 101 + 300 + 300 = 801 px -> share 0.125
W_UNDER = [{"x1": 0, "y1": 0, "x2": 100, "y2": 0, "material": "drywall"},
           {"x1": 0, "y1": 10, "x2": 0, "y2": 111, "material": "concrete"},
           {"x1": 30, "y1": 0, "x2": 30, "y2": 300, "material": "drywall"},
           {"x1": 60, "y1": 0, "x2": 60, "y2": 300, "material": "cmu"}]


def test_wall_length_share_and_core_cell_share():
    near = wall_length_share([{"x1": 0, "y1": 0, "x2": 0, "y2": 100, "material": "concrete"},
                              {"x1": 0, "y1": 0, "x2": 100, "y2": 0, "material": "drywall"}])
    assert near == pytest.approx(0.5)
    assert wall_length_share([]) is None
    cmap = {"cols": 4, "rows": 4, "cell_px": 30.0, "ppm": 10.0,
            "codes": {"o": "open", "c": "core", "x": "exterior"},
            "grid": ["ccco", "oooo", "ooxx", "occx"]}
    # core 5 of 13 non-exterior cells (the 3 exterior cells of the grid stay out)
    share = core_cell_share(cmap)
    assert share == pytest.approx(5 / 13)
    assert core_cell_share({"cols": 0, "rows": 0, "codes": {}, "grid": []}) is None


def test_share_helpers_follow_the_map_classes():
    cmap = {"cols": 2, "rows": 2, "cell_px": 30.0, "ppm": 10.0,
            "codes": {"o": "open", "c": "core", "x": "exterior"},
            "grid": ["cx", "ox"]}
    assert core_cell_share(cmap) == pytest.approx(0.5)   # exterior cells stay out


def _band(cfg, bid="B2_1900"):
    return [b for b in cfg["bands"] if b["id"] == bid][0]


def _physics_map(rows, cols, core_rows, core_cols):
    grid = []
    for r in range(rows):
        row = ""
        for c in range(cols):
            row += "c" if (r in core_rows and c in core_cols) else "o"
        grid.append(row)
    return {"cols": cols, "rows": rows, "cell_px": 30.0, "ppm": 10.0, "cell_m": 3.0,
            "floor_px": [cols * 30.0, rows * 30.0],
            "codes": {"o": "open", "c": "core"}, "grid": grid,
            "cpm": [[0.25] * cols for _ in range(rows)],
            "cpm_x": [[0.25] * cols for _ in range(rows)],
            "cpm_y": [[0.25] * cols for _ in range(rows)]}


def _predict_ready(model, cfg, floor_id, band_id, step=2):
    """predict_floor with a stub cascade so the test only exercises the loss
    model warnings path (one solved antenna element on the floor)."""
    floor = {fl.get("id"): fl for fl in model["floors"]}[floor_id]
    floor["elements"] = [{"type": "antenna", "id": "ant1", "x": 50, "y": 50}]
    solve = {"errors": [],
             "bands": {band_id: {"antennas": [{"element_id": "ant1", "eirp_dbm": 0.0}]}}}
    return predict_floor(model, cfg, floor_id, band_id, step_px=step, solve_result=solve)


def test_physics_map_floor_over_threshold_warns_in_loss_and_predict():
    cfg = copy.deepcopy(load_config())
    band = _band(cfg)
    # 9 core cells of 16 -> 0.5625 over the 0.25 trigger
    floor = {"id": "pf", "walls": [], "ppm": 10.0, "w_px": 120, "h_px": 120,
             "clutter_map": _physics_map(4, 4, range(1, 4), range(1, 4))}
    res = resolve_loss_model({"loss_mode": "physics"}, cfg, floor, band, "office")
    notes = [w for w in (res.get("warnings") or []) if "concrete share" in w]
    assert len(notes) == 1
    assert "iBwave check" in notes[0]
    assert "drywall" in notes[0]
    # the warning rides the existing paths into predict's model_warnings
    model = {"environment": "office", "building_type": "office", "floors": [floor]}
    pr = _predict_ready(model, cfg, "pf", band["id"])
    assert any("concrete share" in w for w in pr["model_warnings"])


def test_physics_map_floor_under_threshold_stays_quiet():
    from romtool.config import load_config
    cfg = copy.deepcopy(load_config())
    band = _band(cfg)
    # 4 core cells of 16 -> 0.25, exactly at the trigger: not above, no warning
    floor = {"walls": [], "clutter_map": _physics_map(4, 4, [0], [0, 1])}
    res = resolve_loss_model({"loss_mode": "physics"}, cfg, floor, band, "office")
    assert not any("concrete share" in w for w in (res.get("warnings") or []))
    floor2 = {"walls": [], "clutter_map": _physics_map(4, 4, [], [])}
    res2 = resolve_loss_model({"loss_mode": "physics"}, cfg, floor2, band, "office")
    assert not any("concrete share" in w for w in (res2.get("warnings") or []))


def test_drawn_wall_floor_over_threshold_warns():
    from romtool.config import load_config
    cfg = copy.deepcopy(load_config())
    band = _band(cfg)
    floor = {"id": "dw", "walls": W_OVER, "building_type": "office",
             "ppm": 10.0, "w_px": 200, "h_px": 200}
    res = resolve_loss_model({}, cfg, floor, band, "office")
    assert res["source"] == "walls_drawn"
    notes = [w for w in (res.get("warnings") or []) if "concrete share" in w]
    assert len(notes) == 1
    assert round(wall_length_share(W_OVER) * 100.0, 1) == 71.4
    assert "71.4%" in notes[0]
    model = {"environment": "office", "building_type": "office", "floors": [floor]}
    pr = _predict_ready(model, cfg, "dw", band["id"])
    assert any("concrete share" in w for w in pr["model_warnings"])


def test_drawn_wall_floor_under_threshold_stays_quiet():
    from romtool.config import load_config
    cfg = copy.deepcopy(load_config())
    floor = {"id": "dw", "walls": W_UNDER, "building_type": "office"}
    res = resolve_loss_model({}, cfg, floor, _band(cfg), "office")
    assert not (res.get("warnings") or [])


SRC_AREA = {"subtype": "direct", "injection_dbm": 15.0}
REP_AREA = {"max_dl_out_dbm": 33.0}
THR_AREA = -38.0


def _area_request(**kw):
    req = {"bands": ["B2_1900"], "threshold_dbm": THR_AREA, "source": SRC_AREA,
           "repeater": REP_AREA, "step_px": 2, "max_antennas": 3,
           "nfpa": False, "coverage_target_pct": 50.0, "system_type": "cellular"}
    req.update(kw)
    return req


def _planner_fixture(monkeypatch):
    """Pin the layout to three even antennas (same pin as test_physics_loss)."""
    ne = [3]

    def seed_even(self):
        xs = self.grid.xs
        ys = self.grid.ys
        x0, x1 = min(xs), max(xs)
        yc = 0.5 * (min(ys) + max(ys))
        for i in range(ne[0]):
            x, y = self._nearest_point(x0 + (i + 0.5) * (x1 - x0) / ne[0], yc)
            self.add(x, y)
        self.seed_n = ne[0]

    monkeypatch.setattr(ap_mod._Planner, "seed", seed_even)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)


def _map_floor(rows, cols, core_rows, core_cols, fid="f1", ppm=10.0, cell_px=30.0):
    grid = []
    for r in range(rows):
        row = ""
        for c in range(cols):
            row += "c" if (r in core_rows and c in core_cols) else "o"
        grid.append(row)
    m = {"cols": cols, "rows": rows, "cell_px": cell_px, "ppm": ppm,
         "codes": {"o": "open", "c": "core"}, "grid": grid,
         "cpm": [[0.25] * cols for _ in range(rows)],
         "cpm_x": [[0.25] * cols for _ in range(rows)],
         "cpm_y": [[0.25] * cols for _ in range(rows)]}
    floor = {"id": fid, "name": fid, "level": 0, "ppm": ppm,
             "w_px": cols * cell_px, "h_px": rows * cell_px,
             "walls": [], "elements": [], "system_type": "cellular",
             "clutter_map": m}
    return floor


def test_autoplace_reaches_the_warnings_list(monkeypatch):
    from romtool.config import load_config
    _planner_fixture(monkeypatch)
    cfg = copy.deepcopy(load_config())
    # 12 core cells of 25 -> 0.48 over the 0.25 trigger
    floor = _map_floor(5, 5, range(1, 5), range(1, 5))
    model = {"environment": "office", "building_type": "office", "floors": [floor]}
    r = autoplace_floor(model, cfg, "f1", _area_request())
    hits = [w for w in (r.get("warnings") or []) if "concrete share" in w]
    assert len(hits) == 1
    assert "iBwave check" in hits[0]
    # under the trigger: 4 core cells of 25 -> 0.16, no concrete warning
    floor2 = _map_floor(5, 5, [0], [0, 1], fid="f2")
    model2 = {"environment": "office", "building_type": "office", "floors": [floor2]}
    r2 = autoplace_floor(model2, cfg, "f2", _area_request())
    assert not any("concrete share" in w for w in (r2.get("warnings") or []))


def test_sugar_house_floor4_files_stay_under_the_trigger():
    from romtool.config import load_config
    cfg = copy.deepcopy(load_config())
    thr = float(cfg["physics_loss"]["concrete_warning_share"])
    paths = {
        "floor4_s0_85ft.json (refl, s0)": os.path.join(RE, "floor4_s0_85ft.json"),
        "floor4_dxf_85ft.json (refl, dxf as drawn)": os.path.join(RE, "floor4_dxf_85ft.json"),
        "floor4_dxf_drywall_85ft.json (refl, dxf drywall)": os.path.join(
            RE, "floor4_dxf_drywall_85ft.json"),
        "floor4_soup.json (live pmf map)": os.path.join(PME, "floor4_soup.json"),
    }
    shares = {}
    for label, p in paths.items():
        floor = json.load(open(p))
        if floor.get("walls"):
            kind = "drawn walls"
            share = wall_length_share(floor["walls"])
        else:
            kind = "clutter map"
            cmap = floor["clutter_map"]
            cmap = dict(cmap, codes=dict(cmap["codes"]),
                        grid=cmap["grid"])
            share = core_cell_share(cmap)
        shares[label] = (share, kind)
        assert share < thr, "%s share %.4f over the trigger" % (label, share)
        band = _band(cfg)
        res = resolve_loss_model(
            {"loss_mode": floor.get("loss_mode") or "physics"}
            if not floor.get("walls") else {}, cfg, floor, band, "office")
        assert not any("concrete share" in w for w in (res.get("warnings") or [])), label
    for label, (share, kind) in sorted(shares.items()):
        print("%-48s %-11s share %.4f (trigger %.2f)" % (label, kind, share, thr))
