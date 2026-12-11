"""tests/test_seed_hex.py — pmf --seed hex (brief 14 Part AS).

Checks on small synthetic floors (one rectangle outline, one L outline, one
rectangle with a wall block), per the brief:

- the hex build is deterministic: the same inputs twice give the same layout,
  through the pure fill and through the engine (two runs at the same inputs,
  with the per-(fingerprint, DL) caches cleared in between);
- every site sits on a coverage grid point inside the outline, no two share a
  point, and the layout has exactly N sites for every N from 1 to 12;
- on an open rectangle with no walls, where every reach is equal, the cells
  fit together like a honeycomb: at the fill's spacing scale s the s * r
  circles of the sites cover every grid point (full coverage, no gaps), and
  every pair of sites placed without a dropped rule is at least
  sqrt(3) * s * r minus one grid step apart, while every such site holds a
  neighbour of its own kind within one grid step of sqrt(3) * s * r (the
  fill's fallback sites drop the setback first and, when even the spacing
  cannot be met anywhere, take the farthest free point, so pairs that carry
  a fallback site are exempt, exactly as the setback test exempts the sites
  whose setback was dropped);
- on a rectangle with a wall block in one half, the sites in the open half
  have larger reach and wider spacing than those in the walled half;
- the sites the fill placed at stage 1 sit at the setback to within one grid
  step, on both floors, unless the fill dropped the setback for that site;
- the hex reach is the brief 13 engine's, reused unchanged: the per-site
  reach values equal _NestedReach.reach(idx, N) for the same points;
- without the engine's eirp hook the seed stops with an error that says what
  it would need (the per-antenna EIRP at the run DL per antenna count);
- pmf.py --seed even, --seed spread and --seed nested output is unchanged
  (against the pre-brief-14 baselines in tests/reference_seed13, captured
  from the before-the-edit seed_modes.py and pmf.py);
- pmf.py --seed hex end to end: rows carry reach_m (list in site order),
  seed_gap_pct, hex_scale, hex_fill_sites and hex_added, the run JSON
  carries hex_layouts and the AR.2 cache settings, two runs at the same
  inputs agree, and --nudge does not change a hex run.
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


@pytest.fixture(autouse=True)
def _seed_state():
    """Leave the module holders as every other test expects them."""
    seed_modes.NE[0] = 4
    seed_modes.NUDGE[0] = "edge"
    seed_modes.reset_nested_info()
    seed_modes.reset_hex_info()
    yield
    seed_modes.NE[0] = 4
    seed_modes.NUDGE[0] = "edge"
    seed_modes.reset_nested_info()
    seed_modes.reset_hex_info()
    seed_modes.clear_nested_caches()
    seed_modes.clear_hex_caches()


# ------------------------------------------------------------- pure builds

def test_same_inputs_give_the_same_layout():
    """The pure build is deterministic on both floors and radius profiles."""
    for name in ("rect", "L"):
        for r, N in ((2.0, 12), (1.0, 18)):
            g1 = _grid(name, 5)
            g2 = _grid(name, 5)
            a = seed_modes._hex_build(g1.xs, g1.ys, 10.0, _outline(name),
                                      lambda i: r, N)
            b = seed_modes._hex_build(g2.xs, g2.ys, 10.0, _outline(name),
                                      lambda i: r, N)
            assert a["seed_ant_xy_px"] == b["seed_ant_xy_px"], (name, r, N)
            assert a["hex_scale"] == b["hex_scale"], (name, r, N)
            assert a["hex_rule"] == b["hex_rule"], (name, r, N)
            assert a["trace"] == b["trace"], (name, r, N)
            assert len(a["seed_ant_xy_px"]) == N, (name, r, N)


def test_sites_are_unique_grid_points_inside_the_outline_exactly_n():
    """Exactly N sites for N = 1 to 12, each on one grid point inside the
    outline, no two sharing a point (rect and L, equal reaches)."""
    for name in ("rect", "L"):
        g = _grid(name, 5)
        pts = np.column_stack([np.asarray(g.xs), np.asarray(g.ys)])
        pts = {(round(float(x), 6), round(float(y), 6)) for x, y in pts}
        for N in range(1, 13):
            b = seed_modes._hex_build(g.xs, g.ys, 10.0, _outline(name),
                                      lambda i: 2.5, N)
            pos = b["seed_ant_xy_px"]
            assert len(pos) == N, (name, N)
            keys = []
            for p in pos:
                key = (round(float(p[0]), 6), round(float(p[1]), 6))
                assert key in pts, (name, N, key)
                assert _inside(key[0], key[1], _outline(name)), (name, N, key)
                keys.append(key)
            assert len(set(keys)) == N, (name, N)


def _stage_classes(trace):
    """(kept, dropped): placement classes that kept the setback and spacing
    rules (stage 1 and 2) versus those that dropped one (stage 3 or added)."""
    kept, dropped = [], []
    for k, t in enumerate(trace):
        st = t.get("stage")
        if st in (1, 2):
            kept.append(k)
        else:
            dropped.append(k)
    return kept, dropped


def test_open_rectangle_honeycomb_spacing():
    """Open rectangle, equal reaches: the cells fit together like a honeycomb
    at the fill's own spacing scale s. The s * r circles cover every grid
    point (full coverage, no gaps), every pair of sites placed without a
    dropped rule sits at least sqrt(3)*s*r minus one grid step apart, and
    every such site holds a same-kind neighbour within one grid step of
    sqrt(3)*s*r. Pairs that carry a site whose rule was dropped are exempt:
    the fill only places those when no legal point exists."""
    g = _grid("rect", 5)
    ol = _outline("rect")
    ppm = 10.0
    r, s = 1.0, 1.6
    b = seed_modes._hex_fill(g.xs, g.ys, ppm, ol, lambda i: r, s)
    P = np.asarray(b["positions"], dtype=float)
    assert b["uncovered_left"] == 0, b["uncovered_left"]   # no gaps at scale s
    kept, dropped = _stage_classes(b["trace"])
    assert len(kept) >= len(P) // 2, (len(kept), len(P))
    tgt = np.sqrt(3.0) * s * r * ppm        # neighbour spacing, px
    step = 5.0                              # one grid step, px
    D = np.hypot(P[:, 0][:, None] - P[:, 0][None, :],
                 P[:, 1][:, None] - P[:, 1][None, :])
    np.fill_diagonal(D, np.inf)
    kept_arr = np.array(kept)
    DK = D[np.ix_(kept_arr, kept_arr)]
    min_pairs = DK.min(axis=1)              # nearest same-kind neighbour per kept site
    assert np.all(min_pairs >= tgt - step - 1e-9), min_pairs.min()
    assert np.all(min_pairs <= tgt + step + 1e-9), (min_pairs.max(), tgt + step)
    # the whole layout never packs tighter than one grid step inside the
    # target spacing except where a dropped-rule site is involved
    for i in range(len(P)):
        for j in range(i + 1, len(P)):
            if D[i, j] < tgt - step - 1e-9:
                assert i in dropped or j in dropped, (i, j, float(D[i, j]))


# ---------------------------------------------------------- engine-backed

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


def _hex_engine_run(model, req, n, monkeypatch):
    seed_modes.NE[0] = n
    monkeypatch.setattr(ap_mod._Planner, "seed", seed_modes.seed_hex)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)
    r = autoplace_floor(model, load_config(), "f1", req)
    meta = seed_modes.hex_info(n)
    return [(a["x_px"], a["y_px"]) for a in r["antennas"]], meta, r


def test_walls_shrink_reach_and_tighten_cells(monkeypatch):
    """Engine reaches are walls-aware (brief 14 AR.1 reuses the brief 13
    engine): on a rectangle with a concrete screen block the open-half
    antennas reach farther than the walled-half ones at the same antenna
    count and their nearest-neighbour spacing is wider (N = 12 populates
    both halves; the reaches here are about 1.6 to 2.3 m)."""
    walled, meta_w, _r = _hex_engine_run(_engine_model(_WALL_BLOCK),
                                         _engine_request(12), 12, monkeypatch)
    assert meta_w is not None and len(meta_w["reach_m"]) == len(walled) == 12
    xy = np.asarray(meta_w["seed_ant_xy_px"], dtype=float)
    reach = np.asarray(meta_w["reach_m"], dtype=float)
    open_m = xy[:, 0] < 76.0
    walled_m = ~open_m & (xy[:, 0] >= 88.0)
    assert open_m.sum() >= 2 and walled_m.sum() >= 2, (reach, xy)
    assert reach[open_m].mean() > reach[walled_m].mean() + 0.1, (reach, xy)

    def nn_span(mask):
        pts = xy[mask] * 0.1
        d = np.hypot(pts[:, 0][:, None] - pts[:, 0][None, :],
                     pts[:, 1][:, None] - pts[:, 1][None, :])
        d += np.eye(mask.sum()) * 1e9
        return float(np.median([d[k][d[k] < 1e8].min() for k in range(len(d))]))
    assert nn_span(open_m) > nn_span(walled_m), (reach, xy)


def test_engine_hex_is_deterministic_and_reuses_the_brief13_reach(monkeypatch):
    """Two engine runs at the same inputs (caches cleared in between so the
    second build is real) agree, and the reach values are the brief 13
    engine's _NestedReach values for the same grid points (AR.1: reused
    unchanged)."""
    pos1, meta1, run1 = _hex_engine_run(_engine_model(_WALL_BLOCK),
                                        _engine_request(4), 4, monkeypatch)
    seed_modes.clear_hex_caches()
    pos2, meta2, _run2 = _hex_engine_run(_engine_model(_WALL_BLOCK),
                                         _engine_request(4), 4, monkeypatch)
    assert pos1 == pos2 and len(pos1) == 4
    assert meta1["seed_ant_xy_px"] == meta2["seed_ant_xy_px"]
    assert meta1["hex_scale"] == meta2["hex_scale"]
    plan_grid_pts = _Grid({"w_px": 130, "h_px": 64}, int(run1["grid"]["plan_step_px"]),
                          _ENGINE_OUTLINE, None)
    pts = {(float(x), float(y)) for x, y in zip(plan_grid_pts.xs, plan_grid_pts.ys)}
    for p in meta1["seed_ant_xy_px"]:
        assert (round(float(p[0]), 6), round(float(p[1]), 6)) in pts
    seqs = list(seed_modes._HEX_SEQS.values())
    assert seqs, "hex engine run did not build a sequence"
    eng = seqs[-1].reach
    held = seqs[-1].builds[4]["held_idx"]
    mine = [round(eng.reach(int(i), 4), 3) for i in held]
    assert mine == [round(v, 3) for v in meta1["reach_m"]], (mine, meta1["reach_m"])


def test_hex_layout_sites_sit_at_the_setback_within_one_grid_step():
    """The sites the fill placed at stage 1 sit at the setback
    (s * sqrt(3)/2 * r) to within one grid step, on both floors; sites whose
    setback the fill dropped (stages 2 and 3, and added sites) are exempt,
    exactly as the brief's setback test words it."""
    for name, N in (("rect", 30), ("L", 30)):
        g = _grid(name, 5)
        ol = _outline(name)
        ppm = 10.0
        r = 2.0
        b = seed_modes._hex_build(g.xs, g.ys, ppm, ol, lambda i: r, N)
        depth = seed_modes._outline_depth_px(np.asarray(b["seed_ant_xy_px"],
                                                        dtype=float), ol) / ppm
        n_kept = 0
        for k, t in enumerate(b["trace"]):
            if t.get("stage") != 1:
                continue
            sb = t["setback_m"]
            assert sb > 0.0
            assert depth[k] >= sb - 1e-9, (name, k, depth[k], sb)
            assert depth[k] <= sb + 0.5 + 1e-9, (name, k, depth[k], sb)
            n_kept += 1
        assert n_kept >= 2, (name, n_kept)


def test_missing_reach_hook_reports_what_it_needs(monkeypatch):
    """Without the engine's eirp hook the seed stops with the message the
    brief asks for: what the seed would need (brief 14 AR.1)."""
    def seeded(pl):
        pl.__dict__.pop("eirp_for_n", None)
        pl.__dict__.pop("nested_dl_dbm", None)
        pl.__dict__.pop("nested_fp", None)
        return seed_modes.seed_hex(pl)
    seed_modes.NE[0] = 2
    monkeypatch.setattr(ap_mod._Planner, "seed", seeded)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)
    with pytest.raises(AutoplaceError) as exc:
        autoplace_floor(_engine_model(), load_config(), "f1", _engine_request(2))
    msg = str(exc.value)
    assert "seed_hex cannot reach" in msg and "per-antenna planning EIRP" in msg, msg


# --------------------------------------------------------- pmf CLI checks

def _pmf_run(tmp_path, tag, floor_name, extra):
    fp = tmp_path / ("%s_%s.json" % (floor_name, tag))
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


def _nested_fill_cases():
    """The pure _nested_fill cases of tests/reference_seed13/nested_fill_ref.json
    (the fixed radii sets the brief 13 tests use)."""
    return [
        ("rect", "A", [7.0, 5.6, 4.6, 3.8, 3.1, 2.6], "off"),
        ("rect", "A", [7.0, 5.6, 4.6, 3.8, 3.1, 2.6], "edge"),
        ("rect", "B", [6.0, 4.8, 4.0, 3.3, 2.7, 2.2, 1.9], "off"),
        ("L", "B", [6.0, 4.8, 4.0, 3.3, 2.7, 2.2, 1.9], "off"),
        ("rect", "invsqrt", [7.0 / (k ** 0.5) for k in range(1, 8)], "off"),
        ("rect", "C", [3.0] * 8, "off"),
        ("L", "E", [8.0, 6.5, 5.2, 4.2, 3.4, 2.8, 2.3], "edge"),
    ]


def test_nested_fill_positions_unchanged():
    """The brief 13 pure nested fill is unchanged: the current _nested_fill
    equals the pre-brief-14 captured positions for the same inputs."""
    ref = json.load(open(os.path.join(REF, "nested_fill_ref.json")))
    fills = ref["fills"]
    for name, tag, radii, nudge in _nested_fill_cases():
        g = _grid(name, 5)
        b = seed_modes._nested_fill(g.xs, g.ys, 10.0, _outline(name),
                                    lambda i, k, _r=radii: _r[k - 1],
                                    len(radii), nudge)
        key = "%s|%s|%d|%s" % (name, tag, len(radii), nudge)
        mine = [[round(float(x), 6), round(float(y), 6)] for x, y in b["positions"]]
        assert mine == fills[key], key


@pytest.mark.parametrize("floor_name,seed,args,refname", [
    ("rect", "even", ["--seed", "even"], "pmf_even_ref_clean.json"),
    ("l", "spread", ["--seed", "spread"], "pmf_spread_ref_clean.json"),
    ("rect", "nested", ["--seed", "nested", "--nudge", "edge"], "pmf_nested_ref.json")])
def test_pmf_even_spread_and_nested_output_unchanged(tmp_path, floor_name, seed, args, refname):
    """--seed even, --seed spread and --seed nested output is unchanged. The
    even and spread references were captured before the brief 13 edits; the
    nested reference was captured before the brief 14 edits (its provenance
    records the exact CLI and the md5s of the two edited files), so a rerun
    must equal them byte for byte."""
    ref = json.load(open(os.path.join(REF, refname)))
    baseline = ref.get("run", ref)
    fresh = _pmf_run(tmp_path, seed, floor_name, args)
    assert fresh == baseline


def test_pmf_hex_cli_records_reach_scale_and_gap(tmp_path):
    """--seed hex end to end: the rows carry reach_m (list, site order),
    seed_gap_pct, hex_scale, hex_fill_sites and hex_added; the run JSON
    carries hex_layouts for every N and the AR.2 cache settings; the same
    inputs twice give the same rows; --nudge does not change a hex run."""
    args = ["--seed", "hex"]
    d0 = _pmf_run(tmp_path, "hex_a", "rect", args)
    d1 = _pmf_run(tmp_path, "hex_b", "rect", args)
    assert d0["seed"] == "hex"
    assert d0["rows"] == d1["rows"]
    ns = [row["N"] for row in d0["rows"]]
    layouts = d0["hex_layouts"]
    assert sorted(int(k) for k in layouts) == ns
    cache = d0["hex_cache"]
    assert cache["hist_bin_db"] is None and cache["sub_lattice_step_px"] is None
    for row in d0["rows"]:
        assert isinstance(row["reach_m"], list) and len(row["reach_m"]) == row["N"], row
        assert all(isinstance(v, (int, float)) and v > 0 for v in row["reach_m"]), row
        assert isinstance(row["seed_gap_pct"], (int, float)) and 0 <= row["seed_gap_pct"] <= 100
        assert row["hex_scale"] is not None and row["hex_scale"] > 0, row
        assert row["hex_fill_sites"] >= 1, row
        assert isinstance(row["hex_added"], int) and row["hex_added"] >= 0, row
        lay = layouts[str(row["N"])]
        assert row["reach_m"] == lay["reach_m"]
        assert row["hex_scale"] == lay["hex_scale"]
        assert row["hex_fill_sites"] == lay["hex_fill_sites"]
        assert row["hex_added"] == lay["hex_added"]
        assert len(lay["seed_ant_xy_px"]) == row["N"], lay
        assert len(lay["ant_xy_px"]) == row["N"], lay
        assert lay["dl_dbm"] is not None
        assert lay["hex_cover_complete"] is True, lay
    nudged = _pmf_run(tmp_path, "hex_nudge_off", "rect", ["--seed", "hex", "--nudge", "off"])
    assert nudged["rows"] == d0["rows"]
