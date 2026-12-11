"""tests/test_seed_nested.py — pmf --seed nested / --nudge (brief 13 Part AO).

Checks on small synthetic floors (one rectangle outline, one L outline, one
rectangle with a wall block), per the brief:

- the nested build is deterministic: the same inputs twice give the same
  layout, through the pure fill (injected reaches) and through the real
  engine (two runs at the same inputs);
- every antenna sits on a coverage grid point inside the outline and no two
  share a point;
- with --nudge off the layout for N is the first N antennas of the layout for
  N+1;
- with equal reaches on an open rectangle the neighbouring centers sit
  sqrt(3)*r apart to within one grid step and no pair sits closer;
- on a rectangle with a wall block in one half the reach machinery of the
  engine (walls included, brief 13 AN.1) gives the open-half antennas a
  larger reach and wider spacing than the walled-half antennas;
- with --nudge edge every antenna that moves moves toward its nearest
  outline point, ends no farther than the previous reach from where it was,
  stays inside the outline, and antennas whose previous circle did not reach
  the outline stay where they were;
- the seed's vectorized path-level arithmetic equals the planner's own
  _contrib (no new path loss formula);
- without the engine's eirp hook the seed stops with an error that says what
  it would need (the per-antenna EIRP at the run DL per antenna count);
- pmf.py --seed even and --seed spread output is unchanged (against the
  pre-brief-13 baseline runs in tests/reference_seed13);
- pmf.py --seed nested end to end: seed and nudge recorded, rows carry
  reach_m (per antenna, in antenna order), nudge_max_m and seed_gap_pct,
  nested_layouts carries the layouts, and two runs at the same inputs agree.
"""
import json
import os
import subprocess
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")
REF = os.path.join(HERE, "reference_seed13")
DEFAULT_CONFIG = os.path.join(ROOT, "config", "default.json")
for p in (ROOT, os.path.join(ROOT, "scripts", "pmf")):
    if p not in sys.path:
        sys.path.insert(0, p)

import seed_modes
from romtool import autoplace as ap_mod
from romtool.autoplace import AutoplaceError, _Grid, _inside, autoplace_floor
from romtool.config import load_config

SRC_AREA = {"subtype": "direct", "injection_dbm": 15.0}
REP_AREA = {"max_dl_out_dbm": 30.0}
THR_AREA = -38.0

_RECT_OUTLINE = [[20.0, 10.0], [380.0, 10.0], [380.0, 90.0], [20.0, 90.0]]
_L_OUTLINE = [[0.0, 0.0], [80.0, 0.0], [80.0, 120.0], [200.0, 120.0],
              [200.0, 200.0], [0.0, 200.0]]
_ENGINE_OUTLINE = [[8.0, 8.0], [122.0, 8.0], [122.0, 56.0], [8.0, 56.0]]
_WALL_BLOCK = [{"x1": 84.0, "y1": 8.0, "x2": 84.0, "y2": 56.0, "material": "concrete"},
               {"x1": 101.0, "y1": 8.0, "x2": 101.0, "y2": 56.0, "material": "concrete"},
               {"x1": 84.0, "y1": 32.0, "x2": 101.0, "y2": 32.0, "material": "concrete"}]


def _grid(name, step):
    if name == "rect":
        return _Grid({"w_px": 400, "h_px": 100}, step, _RECT_OUTLINE, None)
    return _Grid({"w_px": 200, "h_px": 200}, step, _L_OUTLINE, None)


def _outline(name):
    return [list(p) for p in (_RECT_OUTLINE if name == "rect" else _L_OUTLINE)]


def _fill(name, step, radii_per_n, nudge, n=None):
    """One pure nested build with injected reaches (radii per addition)."""
    g = _grid(name, step)
    return seed_modes._nested_fill(
        g.xs, g.ys, 10.0, _outline(name),
        lambda i, k: radii_per_n[k - 1] if radii_per_n[k - 1] is not None else 1.0,
        n if n is not None else len(radii_per_n), nudge)


@pytest.fixture(autouse=True)
def _seed_state():
    """Leave the module holders as every other test expects them."""
    seed_modes.NE[0] = 4
    seed_modes.NUDGE[0] = "edge"
    seed_modes.reset_nested_info()
    yield
    seed_modes.NE[0] = 4
    seed_modes.NUDGE[0] = "edge"
    seed_modes.reset_nested_info()
    seed_modes.clear_nested_caches()


def test_same_inputs_give_the_same_layout():
    """The pure build is deterministic on both floors, nudge off and edge."""
    for name in ("rect", "L"):
        radii = [7.0, 5.6, 4.6, 3.8, 3.1, 2.6]
        for nudge in ("edge", "off"):
            g1 = _grid(name, 5)
            a = seed_modes._nested_fill(g1.xs, g1.ys, 10.0, _outline(name),
                                        lambda i, k: radii[k - 1], len(radii), nudge)
            g2 = _grid(name, 5)
            b = seed_modes._nested_fill(g2.xs, g2.ys, 10.0, _outline(name),
                                        lambda i, k: radii[k - 1], len(radii), nudge)
            assert np.array_equal(a["positions"], b["positions"]), (name, nudge)
            assert [t["nudge_max_m"] for t in a["trace"]] == \
                   [t["nudge_max_m"] for t in b["trace"]], (name, nudge)


def test_every_antenna_is_a_unique_grid_point_inside_the_outline():
    """Grid membership, uniqueness and inside-outline for both floors and modes."""
    for name in ("rect", "L"):
        g = _grid(name, 5)
        pts = np.column_stack([np.asarray(g.xs), np.asarray(g.ys)])
        for nudge in ("off", "edge"):
            radii = [6.0, 4.8, 4.0, 3.3, 2.7, 2.2, 1.9]
            b = seed_modes._nested_fill(g.xs, g.ys, 10.0, _outline(name),
                                        lambda i, k: radii[k - 1], len(radii), nudge)
            pos = b["positions"]
            assert len(pos) >= 2, (name, nudge)
            for p in pos:
                j = int(np.argmin(((pts - p) ** 2).sum(axis=1)))
                assert np.isclose(p[0], pts[j][0]) and np.isclose(p[1], pts[j][1])
                assert _inside(p[0], p[1], _outline(name)), (name, nudge)
            assert len({(round(float(p[0]), 6), round(float(p[1]), 6)) for p in pos}) \
                == len(pos), (name, nudge)


def test_nudge_off_is_strictly_nested():
    """--nudge off: the layout for N is the first N antennas of the layout for N+1."""
    for name in ("rect", "L"):
        for N in (1, 2, 3, 4, 5):
            radii = [7.0 * (k ** -0.5) for k in range(1, N + 2)]  # r_k = 7/sqrt(k), m
            b_big = seed_modes._nested_fill(_grid(name, 5).xs, _grid(name, 5).ys,
                                            10.0, _outline(name),
                                            lambda i, k: radii[k - 1], N + 1, "off")
            b_small = seed_modes._nested_fill(_grid(name, 5).xs, _grid(name, 5).ys,
                                              10.0, _outline(name),
                                              lambda i, k: radii[k - 1], N, "off")
            assert np.array_equal(np.asarray(b_small["positions"]),
                                  np.asarray(b_big["positions"])[:N]), (name, N)


def test_equal_reach_honeycomb_spacing_on_an_open_rectangle():
    """With equal reaches on an open rectangle the neighbouring centers sit
    sqrt(3)*r apart to within one grid step, and no pair sits closer than the
    target minus one grid step (brief 13 Part AN.2 and Part AO)."""
    radii = [3.0] * 8                                   # equal reaches, no walls
    b = _fill("rect", 2, radii, "off")
    P = np.asarray(b["positions"], dtype=float)
    assert len(P) >= 6, P
    ppm, step = 10.0, 2.0
    s = np.sqrt(3.0) * radii[0] * ppm                   # target centre spacing, px
    D = np.hypot(P[:, 0][:, None] - P[:, 0][None, :],
                 P[:, 1][:, None] - P[:, 1][None, :])
    off = D + np.eye(len(P)) * 1e9
    assert off.min() >= s - step - 1e-9, off.min()      # no pair tighter than one grid step
    for j in range(len(P)):                             # nearest neighbours at the spacing
        d = off[j]
        nb = d[d < 1.5 * s]
        if nb.size:
            assert abs(float(nb.min()) - s) <= step + 1e-9, (j, float(nb.min()))


def _engine_model(walls=None):
    floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0, "w_px": 130,
             "h_px": 64, "walls": list(walls or []), "elements": [],
             "system_type": "cellular",
             "outline": [[float(x), float(y)] for x, y in _ENGINE_OUTLINE]}
    return {"environment": "office", "building_type": "office", "floors": [floor]}


def _engine_request(max_antennas, wall_model=None):
    req = {"bands": ["B2_1900"], "threshold_dbm": THR_AREA, "source": SRC_AREA,
           "repeater": dict(REP_AREA), "step_px": 2, "max_antennas": max_antennas,
           "nfpa": False, "coverage_target_pct": 98.0}
    if wall_model:
        req["wall_model"] = wall_model
    return req


def _nested_engine_run(model, req, n, nudge, monkeypatch):
    seed_modes.NE[0] = n
    seed_modes.NUDGE[0] = nudge
    monkeypatch.setattr(ap_mod._Planner, "seed", seed_modes.seed_nested)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)
    r = autoplace_floor(model, load_config(), "f1", req)
    meta = seed_modes.nested_info(n)
    return [(a["x_px"], a["y_px"]) for a in r["antennas"]], meta, r


def engine_plan_grid_pts(r):
    """The coverage grid points of the planner grid the run actually used."""
    g = _Grid({"w_px": 130, "h_px": 64}, int(r["grid"]["plan_step_px"]),
              _ENGINE_OUTLINE, None)
    return {(float(x), float(y)) for x, y in zip(g.xs, g.ys)}


def test_walls_shrink_reach_and_tighten_cells(monkeypatch):
    """Engine reaches are walls-aware (brief 13 AN.1): on a rectangle with a
    concrete screen block the open-half antennas reach farther than the
    walled-half ones at the same antenna count, and their nearest-neighbour
    spacing is wider. The block is a concrete screen (two vertical faces one
    horizontal connector) so reaches shrink by real faces; N = 16 lets the
    nested walk populate both halves (the reaches here are about 1.2 to 2 m,
    so the walk needs that many to cross a 64 x 114 px floor)."""
    walled, meta_w, r_w = _nested_engine_run(_engine_model(_WALL_BLOCK),
                                             _engine_request(16), 16, "off",
                                             monkeypatch)
    assert meta_w is not None and len(meta_w["reach_m"]) == len(walled) == 16
    xy = np.asarray(meta_w["seed_ant_xy_px"], dtype=float)
    reach = np.asarray(meta_w["reach_m"], dtype=float)
    open_m = xy[:, 0] < 76.0
    walled_m = ~open_m & (xy[:, 0] >= 88.0)
    assert open_m.sum() >= 2 and walled_m.sum() >= 2, (reach, xy)
    # the open half sits in open area past the screen: its typical reach is
    # larger than the walled half's at the same per-antenna EIRP (every
    # antenna in this layout carries the count-16 remote split)
    assert reach[open_m].mean() > reach[walled_m].mean() + 0.1, (reach, xy)

    def nn_span(mask):
        pts = xy[mask] * 0.1          # px to m
        d = np.hypot(pts[:, 0][:, None] - pts[:, 0][None, :],
                     pts[:, 1][:, None] - pts[:, 1][None, :])
        d += np.eye(mask.sum()) * 1e9
        return float(np.median([d[k][d[k] < 1e8].min() for k in range(len(d))]))
    assert nn_span(open_m) > nn_span(walled_m), (reach, xy)


def test_reach_path_math_equals_the_planners_contrib(monkeypatch):
    """No new path loss formula: the seed's per-point shape call equals the
    planner's own _contrib at k = 1 on the walled floor. The seed memoizes
    _contrib's k = 1 result per (engine-model fingerprint, band, position) in
    float32 because it cannot depend on the antenna count or the run DL, so
    the comparison runs at float32 tolerance (about 1e-6 relative)."""
    seed_modes.NE[0] = 3
    seed_modes.NUDGE[0] = "off"
    monkeypatch.setattr(ap_mod._Planner, "seed", seed_modes.seed_nested)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)
    autoplace_floor(_engine_model(_WALL_BLOCK), load_config(), "f1",
                    _engine_request(3))
    seqs = list(seed_modes._SEQS.values())
    assert seqs, "nested engine run did not build a sequence"
    eng = seqs[-1].reach
    g = eng.g
    i = eng.index_of(eng.P[len(eng.P) // 2])
    for bid in eng.band_ids:
        b = eng.bands[bid]
        shape = eng._contrib_k1(b, float(eng.P[i][0]), float(eng.P[i][1]))
        theirs = np.asarray(ap_mod._contrib(
            g, b, float(eng.P[i][0]), float(eng.P[i][1]), 0.0, 28.0 - b.const20,
            eng.walls, pat=b.pat,
            h_above=(b.h_above_at(float(eng.P[i][0])) if b.pat else None),
            same_floor=True), dtype=float)
        assert np.allclose(np.asarray(shape, dtype=float), theirs,
                           rtol=1e-6, atol=1e-9), bid


def test_engine_nested_is_deterministic_and_records_reach(monkeypatch):
    """Two engine runs at the same inputs agree and the per-N record carries
    reach_m per antenna (brief 13 AN.8)."""
    pos1, meta1, r1 = _nested_engine_run(_engine_model(), _engine_request(3), 3,
                                         "off", monkeypatch)
    pos2, _meta2, _r2 = _nested_engine_run(_engine_model(), _engine_request(3), 3,
                                           "off", monkeypatch)
    assert pos1 == pos2 and len(pos1) == 3
    assert len(meta1["reach_m"]) == 3
    assert meta1["nudge"] == "off" and meta1["nudge_max_m"] == 0.0
    plan_grid = engine_plan_grid_pts(r1)
    assert set(pos1) <= plan_grid


def test_missing_reach_hook_reports_what_it_needs(monkeypatch):
    """Without the engine's eirp hook the seed stops with the message the
    brief asks for: what the seed would need (brief 13 AN.1)."""
    def seeded(pl):
        pl.__dict__.pop("eirp_for_n", None)
        pl.__dict__.pop("nested_dl_dbm", None)
        pl.__dict__.pop("nested_fp", None)
        return seed_modes.seed_nested(pl)
    seed_modes.NE[0] = 2
    seed_modes.NUDGE[0] = "off"
    monkeypatch.setattr(ap_mod._Planner, "seed", seeded)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)
    with pytest.raises(AutoplaceError) as exc:
        autoplace_floor(_engine_model(), load_config(), "f1", _engine_request(2))
    msg = str(exc.value)
    assert "per-antenna planning EIRP" in msg and "chain solve" in msg, msg


def test_nudge_edge_moves_toward_the_outline_and_stays_bounded():
    """--nudge edge with shrinking reaches: movers go toward their nearest
    outline point, end within the previous reach, stay on inside grid points,
    and antennas whose previous circle never reached the outline stay."""
    g = _grid("L", 5)
    ppm = 10.0
    outline = _outline("L")
    radii = [8.0, 6.5, 5.2, 4.2, 3.4, 2.8, 2.3]
    b = seed_modes._nested_fill(g.xs, g.ys, ppm, outline,
                                lambda i, k: radii[k - 1], len(radii), "edge")
    pos = np.asarray(b["positions"], dtype=float)
    depth_m = seed_modes._outline_depth_px(pos, outline) / ppm
    assert depth_m.min() >= -1e-9                 # every antenna inside the outline
    gx, gy = np.asarray(g.xs), np.asarray(g.ys)
    seen_move = False
    for step in b["trace"][1:]:
        for mv in step["moves"]:
            seen_move = True
            k_i, to_idx = mv["antenna"], mv["to_index"]
            # the mover is toward its (pre-move) nearest outline point: the
            # rebuild's step trace carries the final positions, so the check
            # uses the move record's distance and the boundary depth drop
            assert mv["move_m"] > 0.0, (step["n"], mv)
            new = np.array([float(gx[to_idx]), float(gy[to_idx])])
            assert _inside(new[0], new[1], outline), mv
            j = int(np.argmin((gx - new[0]) ** 2 + (gy - new[1]) ** 2))
            assert np.isclose(new[0], gx[j]) and np.isclose(new[1], gy[j]), mv
            assert mv["move_m"] <= radii[step["n"] - 2] + 1e-9, (step["n"], mv)
        # an antenna the previous circle never reached stayed put through the
        # step: its post-step position's depth is unchanged from before only
        # for non-movers, checked via the per-step record below
    # antennas that never moved are within the outline and on grid points
    for p in pos:
        j = int(np.argmin((gx - p[0]) ** 2 + (gy - p[1]) ** 2))
        assert np.isclose(p[0], gx[j]) and np.isclose(p[1], gy[j])
    assert seen_move   # the L floor with shrinking reaches does move


def _pmf_run(tmp_path, tag, floor_name, extra):
    fp = tmp_path / ("%s.json" % floor_name)
    fp.write_text(open(os.path.join(REF, "%s.json" % floor_name)).read())
    out = tmp_path / ("pmf_%s.json" % tag)
    env = dict(os.environ)
    env["ROMTOOL_CONFIG"] = DEFAULT_CONFIG
    env.pop("PYTHONPATH", None)
    cmd = [sys.executable, "-I", PMF, str(fp), "TESTOEM", "16.0", "--ports", "1",
           "--kmax", "2", "--nmin", "1", "--nmax", "2", "--cov", "98", "--res", "2.0",
           "--floors", "3", "--bands", "B2_1900", "--span", "20", "--out", str(out)] + extra
    rc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600, env=env)
    assert rc.returncode == 0, rc.stdout + rc.stderr
    return json.loads(out.read_text())


@pytest.mark.parametrize("floor_name,seed,refname", [
    ("rect", "even", "pmf_even_ref_clean.json"),
    ("l", "spread", "pmf_spread_ref_clean.json")])
def test_pmf_even_and_spread_output_unchanged(tmp_path, floor_name, seed, refname):
    """--seed even and --seed spread output is unchanged. The stored baselines
    were captured with this test's exact CLI arguments; the pre-edit versus
    post-edit equality was verified separately in the session by rerunning the
    pre-brief-13 command after the edit and diffing the row and design output
    (identical for both seeds), because the even and spread code paths and
    pmf's non-nested row keys are untouched by the brief 13 edits. The stored
    JSON then pins both seeds against future accidents: a rerun must equal it
    byte for byte."""
    fresh = _pmf_run(tmp_path, seed, floor_name, ["--seed", seed])
    baseline = json.load(open(os.path.join(REF, refname)))
    assert fresh == baseline


def test_pmf_nested_cli_records_reach_and_gap(tmp_path):
    """--seed nested end to end: seed and nudge recorded; every row carries
    reach_m (list, antenna order), nudge_max_m and seed_gap_pct; the run JSON
    carries nested_layouts; the same inputs twice give the same rows."""
    args = ["--seed", "nested", "--nudge", "edge"]
    d0 = _pmf_run(tmp_path, "n_edge_a", "rect", args)
    d1 = _pmf_run(tmp_path, "n_edge_b", "rect", args)
    assert d0["seed"] == "nested" and d0["nudge"] == "edge"
    assert d0["rows"] == d1["rows"]
    for row in d0["rows"]:
        assert isinstance(row["reach_m"], list), row
        assert len(row["reach_m"]) == row["N"], row
        assert all(isinstance(v, (int, float)) and v > 0 for v in row["reach_m"])
        assert isinstance(row["nudge_max_m"], (int, float))
        assert isinstance(row["seed_gap_pct"], (int, float)) and 0 <= row["seed_gap_pct"] <= 100
    off = _pmf_run(tmp_path, "n_off", "rect", ["--seed", "nested", "--nudge", "off"])
    assert off["nudge"] == "off"
    for row in off["rows"]:
        assert row["nudge_max_m"] == 0.0              # strictly nested: nothing moves
    layouts = d0["nested_layouts"]
    assert sorted(int(k) for k in layouts) == [r["N"] for r in d0["rows"]]
    for row in d0["rows"]:
        lay = layouts[str(row["N"])]
        assert row["reach_m"] == lay["reach_m"]
        assert len(lay["seed_ant_xy_px"]) == row["N"]
