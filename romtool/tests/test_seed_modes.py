"""tests/test_seed_modes.py — pmf seed placements (brief 11 Part AI).

- seed_even keeps the pre-brief-11 pmf.py placements byte for byte: one run
  driven with the verbatim legacy seed and one with seed_modes.seed_even must
  return identical antennas, and both must sit on the mid-height row formula.
- pmf.py --seed even and pmf.py with no --seed flag (its default) produce the
  same run output through the real pmf.py wiring: same rows, same design, same
  design antenna positions, seed "even" recorded in the run JSON.
- seed_spread spreads N antennas over the coverage grid points inside an
  L-shaped outline: an antenna count on the grid, antennas in both legs, and
  the identical layout on a repeat run (no randomness).
"""
import copy
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")
for p in (ROOT, os.path.join(ROOT, "scripts", "pmf")):
    if p not in sys.path:
        sys.path.insert(0, p)

import seed_modes
from romtool import autoplace as ap_mod
from romtool.autoplace import autoplace_floor
from romtool.config import load_config

SRC_AREA = {"subtype": "direct", "injection_dbm": 15.0}
REP_AREA = {"max_dl_out_dbm": 33.0}
THR_AREA = -38.0


def _area_request(**kw):
    req = {"bands": ["B2_1900"], "threshold_dbm": THR_AREA, "source": SRC_AREA,
           "repeater": REP_AREA, "step_px": 2, "max_antennas": 3,
           "nfpa": False, "coverage_target_pct": 98.0}
    req.update(kw)
    return req


def _rect_model():
    """Small rectangle canvas floor: 400 x 100 px at ppm 10 (40 x 10 m)."""
    floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0, "w_px": 400,
             "h_px": 100, "walls": [], "elements": [], "system_type": "cellular"}
    return {"environment": "office", "building_type": "office", "floors": [floor]}


def _leg_positions(ants):
    return [(a["x_px"], a["y_px"]) for a in ants]


def _legacy_even(planner, ne):
    """The pmf.py seed placement as it existed before brief 11 (verbatim)."""
    xs = planner.grid.xs
    ys = planner.grid.ys
    x0, x1 = min(xs), max(xs)
    yc = 0.5 * (min(ys) + max(ys))
    for i in range(ne[0]):
        x, y = planner._nearest_point(x0 + (i + 0.5) * (x1 - x0) / ne[0], yc)
        planner.add(x, y)
    planner.seed_n = ne[0]


def _mid_row(N, step, w_px=400, h_px=100):
    """Even-seed expected positions on the planner grid: multiples of `step`
    over the canvas, row-major, nearest-point snapping with strict < (first
    tie wins), exactly what _Planner._nearest_point returns."""
    pts = [(float(x), float(y))
           for y in range(0, h_px, step) for x in range(0, w_px, step)]

    def nearest(px, py):
        best, bpt = None, pts[0]
        for p in pts:
            d = (p[0] - px) ** 2 + (p[1] - py) ** 2
            if best is None or d < best:
                best, bpt = d, p
        return bpt

    x0, x1 = pts[0][0], max(p[0] for p in pts)
    yc = 0.5 * (min(p[1] for p in pts) + max(p[1] for p in pts))
    return {nearest(x0 + (i + 0.5) * (x1 - x0) / N, yc) for i in range(N)}


def _run_with(monkeypatch, binder, ne):
    seed_modes.NE[0] = ne
    monkeypatch.setattr(ap_mod._Planner, "seed", binder)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)
    cfg = load_config()
    r = autoplace_floor(_rect_model(), cfg, "f1", _area_request(max_antennas=ne))
    seed_modes.NE[0] = 4
    return _leg_positions(r["antennas"]), int(r["grid"]["plan_step_px"])


def test_seed_even_matches_the_legacy_pmf_placements(monkeypatch):
    """--seed even must give the same antennas as today: the verbatim old
    placement and seed_modes.seed_even drive identical runs."""
    pos_legacy, plan_step = _run_with(monkeypatch, lambda self: _legacy_even(self, [3]), 3)
    pos_new, _ = _run_with(monkeypatch, seed_modes.seed_even, 3)
    assert pos_legacy == pos_new
    assert len(pos_new) == 3
    assert set(pos_new) == _mid_row(3, plan_step)


def test_pmf_seed_even_default_and_flag_agree(tmp_path):
    """pmf.py without --seed and pmf.py --seed even: identical run output."""
    floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0, "w_px": 400,
             "h_px": 100, "walls": [], "elements": [], "system_type": "cellular"}
    fp = tmp_path / "rect.json"
    fp.write_text(json.dumps(floor))
    outs = {}
    for tag, extra in (("default", []), ("flag", ["--seed", "even"])):
        out = tmp_path / ("pmf_%s.json" % tag)
        cmd = [sys.executable, "-I", PMF, str(fp), "TESTOEM", "16.0", "--ports", "1",
               "--kmax", "2", "--nmin", "1", "--nmax", "2", "--cov", "50", "--res", "2.0",
               "--floors", "3", "--bands", "B2_1900", "--span", "20", "--out", str(out)]
        if extra:
            cmd += extra
        rc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600)
        assert rc.returncode == 0, rc.stdout + rc.stderr
        outs[tag] = json.loads(out.read_text())
    a, b = outs["default"], outs["flag"]
    assert a["seed"] == "even" and b["seed"] == "even"
    assert a["rows"] == b["rows"]
    assert a["design_N"] == b["design_N"] and a["design_k_fit"] == b["design_k_fit"]
    assert a["design_antennas"] == b["design_antennas"]
    da = a["design_antennas"]
    assert da["ant_xy_px"] is not None
    assert len(da["ant_xy_px"]) == da["N"] == a["design_N"]
    assert all(isinstance(x, (int, float)) and isinstance(y, (int, float))
               for x, y in da["ant_xy_px"])


def test_seed_spread_covers_an_l_shaped_floor(monkeypatch):
    """spread on an L-shaped floor: antennas inside, in both legs, repeatable."""
    poly = [(0.0, 0.0), (80.0, 0.0), (80.0, 120.0), (200.0, 120.0),
            (200.0, 200.0), (0.0, 200.0)]
    floor = {"id": "fl", "name": "FL", "level": 0, "ppm": 10.0, "w_px": 200,
             "h_px": 200, "walls": [], "elements": [], "system_type": "cellular",
             "outline": [[float(x), float(y)] for x, y in poly]}
    model = {"environment": "office", "building_type": "office", "floors": [floor]}
    cfg = load_config()
    req = dict(_area_request(max_antennas=6), coverage_target_pct=50.0)
    seed_modes.NE[0] = 6
    monkeypatch.setattr(ap_mod._Planner, "seed", seed_modes.seed_spread)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)
    r1 = _leg_positions(autoplace_floor(model, cfg, "fl", req)["antennas"])
    r2 = _leg_positions(autoplace_floor(model, cfg, "fl", req)["antennas"])
    seed_modes.NE[0] = 4
    assert r1 == r2                                # deterministic (no randomness)
    west = [p for p in r1 if p[0] < 70.0]          # west leg: x 0..80 px
    south = [p for p in r1 if p[0] > 90.0 and p[1] > 130.0]  # south leg
    assert len(r1) == 6
    assert len(west) >= 2, r1
    assert len(south) >= 1, r1
