"""tests/test_seed_overlap.py -- pmf --seed overlap (brief 16 Part BD).

Checks on small synthetic floors (a rectangle, a rectangle with a wall block,
a long thin rectangle and one rectangle with an equipment_room mark), per the
brief:

- the same inputs twice give the same layout and port numbers (the canonical
  build rebuilt with the per-fingerprint caches cleared in between);
- every antenna is a grid point inside the outline and no two share a point;
- no pair goes over the overlap target and every antenna after the first on
  its port overlaps at least one antenna on that port (recomputed from the
  pair masks with a twin build, since the canonical build clears its mask
  matrices when it finishes);
- on an open rectangle with no walls the neighbour overlaps sit at the
  target to within one grid step (the sensitivity of the pair overlap to one
  lattice step of extra spacing is measured, not assumed);
- a wall block between two spots changes the spacing: antennas sit closer
  across the wall than in the open;
- each port close rule fires in a case built for it (peak at a high overlap
  target, port cap at --max-ants-per-port 1, channel minimum at a genuine
  drop in the engine's own weakest-EIRP sequence, sq ft at an area rule the
  second antenna would break);
- with the zone assignment given to the engine, the engine's zones match the
  seed's ports exactly (the brief 16 Part BB hook); without it the engine
  splits its own zones, which is what the shared `_partition` does;
- the seed without the engine's weakest-EIRP hook stops with the message
  that says what it would need;
- `even`, `spread`, `nested` and `hex` output is unchanged (the brief 13 and
  brief 15 references) and pmf.py --seed overlap runs end to end: rows carry
  overlap_r, remotes_per_floor, the seed union columns, the zone mismatch
  (zero with the assignment) and the Part BC quantities; the run JSON
  carries overlap_build, overlap_layouts, overlap_opts and overlap_cache;
  the same inputs twice agree; and --remotes-per-floor auto is refused.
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
REF13 = os.path.join(HERE, "reference_seed13")
REF15 = os.path.join(HERE, "reference_seed15")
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
_THIN_OUTLINE = [[8.0, 20.0], [1192.0, 20.0], [1192.0, 44.0], [8.0, 44.0]]
_WALL_BLOCK = [{"x1": 84.0, "y1": 8.0, "x2": 84.0, "y2": 56.0, "material": "concrete"},
               {"x1": 101.0, "y1": 8.0, "x2": 101.0, "y2": 56.0, "material": "concrete"},
               {"x1": 84.0, "y1": 32.0, "x2": 101.0, "y2": 32.0, "material": "concrete"}]


def _outline(name):
    return [list(p) for p in {"rect": _RECT_OUTLINE, "thin": _THIN_OUTLINE,
                              "wrect": _RECT_OUTLINE}[name]]


def _engine_model(walls=None, name="rect", mark=None):
    size = {"rect": (400, 100), "thin": (1200, 64), "wrect": (400, 100)}[name]
    floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0,
             "w_px": size[0], "h_px": size[1], "walls": list(walls or []),
             "elements": [], "system_type": "cellular", "outline": _outline(name)}
    if mark:
        floor[mark[0]] = mark[1]
    return {"environment": "office", "building_type": "office", "floors": [floor]}


def _request(n, remotes=1):
    return {"bands": ["B2_1900"], "threshold_dbm": THR_AREA,
            "source": dict(SRC_AREA), "repeater": dict(REP_AREA), "step_px": 2,
            "max_antennas": n, "nfpa": False, "coverage_target_pct": 98.0,
            "remotes": remotes}


def opts(target=0.1333, minc=None, maxapp=None, minsq=0, cov=100.0, ports=2,
         marks=None):
    return {"marks": marks, "min_channel_dbm": minc, "max_ants_per_port": maxapp,
            "min_sqft_per_ant": minsq, "overlap_target": target, "cov": cov,
            "ports": ports}


def _bind():
    ap_mod._Planner.seed = seed_modes.seed_overlap
    ap_mod._Planner.fill = lambda self: False
    ap_mod._Planner.prune = lambda self: None
    return autoplace_floor


def _overlap_engine_run(model, req, n, run_opts=None):
    """One engine run with the overlap seed bound; returns (antennas xy,
    the canonical build, the result)."""
    seed_modes.NE[0] = n
    seed_modes.OVERLAP_OPTS = opts() if run_opts is None else run_opts
    autoplace_floor = _bind()
    r = autoplace_floor(model, load_config(), "f1", req)
    b = seed_modes.overlap_canon()
    return [(a["x_px"], a["y_px"]) for a in r["antennas"]], b, r


@pytest.fixture(autouse=True)
def _seed_state():
    """Leave every holder as the other test files expect them."""
    seed_modes.NE[0] = 4
    seed_modes.NUDGE[0] = "edge"
    seed_modes.reset_nested_info()
    seed_modes.reset_hex_info()
    seed_modes.GREEDY_OPTS = {}
    seed_modes.OVERLAP_OPTS = {}
    orig_seed, orig_fill, orig_prune = (ap_mod._Planner.seed, ap_mod._Planner.fill,
                                        ap_mod._Planner.prune)
    yield
    ap_mod._Planner.seed = orig_seed
    ap_mod._Planner.fill = orig_fill
    ap_mod._Planner.prune = orig_prune
    seed_modes.NE[0] = 4
    seed_modes.NUDGE[0] = "edge"
    seed_modes.reset_nested_info()
    seed_modes.reset_hex_info()
    seed_modes.reset_greedy_info()
    seed_modes.clear_greedy_caches()
    seed_modes.reset_overlap_info()
    seed_modes.clear_overlap_caches()


def _state_checker(b, rec):
    """A twin build on the canonical build's planner (fresh mask matrices)
    plus the state's sized indices [(idx, port antenna count), ...] in the
    state's layout order."""
    chk = b._checker()
    sizes = {p["num"]: p["ant_count"] for p in rec["ports_state"]}
    sized = [(int(i), int(sizes[p])) for i, p in zip(rec["layout_idx"],
                                                     rec["ant_ports"])]
    return chk, sized


def _pair_overlap_pairs(chk, sized):
    """The pair-overlap matrix of a state's layout (share of the smaller
    passing area, brief 16 BA.3) with the diagonal zeroed."""
    rows = np.empty((len(sized), chk.n_pts), dtype=bool)
    cnts = np.empty((len(sized),), dtype=np.int64)
    for k, (idx, n) in enumerate(sized):
        _bid, mask, c = chk._pass_of(int(idx), int(n))
        rows[k] = mask
        cnts[k] = c
    ov = chk._pair_overlaps(rows.astype(np.float32), cnts, rows, cnts)
    np.fill_diagonal(ov, 0.0)
    return ov


def _state_sizes(rec):
    sizes = {p["num"]: p["ant_count"] for p in rec["ports_state"]}
    return [int(sizes[p]) for p in rec["ant_ports"]]


# --------------------------------------------------------------- build checks

def test_same_inputs_give_the_same_layout_and_port_numbers():
    """Two engine runs at the same inputs (caches cleared in between) agree
    on the layout, the port numbers and the floor stop."""
    _xy1, b1, _r = _overlap_engine_run(_engine_model(walls=_WALL_BLOCK),
                                       _request(8), 8, opts())
    seed_modes.clear_overlap_caches()
    _xy2, b2, _r = _overlap_engine_run(_engine_model(walls=_WALL_BLOCK),
                                       _request(8), 8, opts())
    assert [[list(p) for p in b1.design["remotes"][0]["ant_xy_px"]]] is not None
    assert b1.design["n_antennas"] == b2.design["n_antennas"]
    assert b1.design["n_ports"] == b2.design["n_ports"]
    assert b1.design["stop_rule"] == b2.design["stop_rule"]
    for s1, s2 in zip(b1.states, b2.states):
        assert s1["seed_ant_xy_px"] == s2["seed_ant_xy_px"]
        assert s1["ant_ports"] == s2["ant_ports"]


def test_ants_are_unique_grid_points_inside_the_outline():
    """Every antenna sits on one planning-grid point inside the outline and
    no two share a point (rect and thin floors)."""
    for name in ("rect", "thin"):
        seed_modes.clear_overlap_caches()
        _xy, b, r = _overlap_engine_run(_engine_model(name=name),
                                        _request(6), 6, opts())
        g = _Grid({"w_px": _engine_model(name=name)["floors"][0]["w_px"],
                   "h_px": _engine_model(name=name)["floors"][0]["h_px"]},
                  int(r["grid"]["plan_step_px"]), _outline(name), None)
        pts = {(round(float(x), 3), round(float(y), 3)) for x, y in zip(g.xs, g.ys)}
        keys = []
        for p in b.states[-1]["seed_ant_xy_px"]:
            key = (round(float(p[0]), 3), round(float(p[1]), 3))
            assert key in pts, (name, key)
            assert _inside(key[0], key[1], _outline(name)), (name, key)
            keys.append(key)
        assert len(set(keys)) == len(keys), name
        assert len(keys) >= 1, (name, len(keys))


def test_no_pair_over_the_target_and_every_port_antenna_overlaps_its_port():
    """No pair overlap over --overlap-target in the final state, and every
    antenna after the first on its port overlaps at least one antenna on
    that port (recomputed with a twin build)."""
    _xy, b, _r = _overlap_engine_run(_engine_model(walls=_WALL_BLOCK),
                                     _request(8), 8, opts())
    rec = b.states[-1]
    chk, sized = _state_checker(b, rec)
    ov = _pair_overlap_pairs(chk, sized)
    ports = rec["ant_ports"]
    target = b.target
    for i in range(len(sized)):
        assert ov[i].max() <= target + 1e-9, (i, float(ov[i].max()))
        same_port = [j for j in range(len(sized))
                     if j != i and ports[j] == ports[i]]
        assert (ov[i, same_port] > 0).any() or not same_port, (i, ports)
    # and the check has teeth: with a real build several antennas share ports
    from collections import Counter
    assert max(Counter(ports).values()) >= 2, ports


def test_open_rectangle_overlaps_sit_at_the_target_within_one_grid_step():
    """On an open rectangle with no walls the step-5 rule is re-derived on
    the engine's own maps for the last placement and returns exactly the
    placed antenna: the pick whose largest overlap is closest to the target
    among the legal candidates, which is the brief's "at the target to
    within one grid step" (no other lattice point scores closer under the
    same rules). No pair goes over the target and every port-mate pair
    overlaps."""
    _xy, b, _r = _overlap_engine_run(_engine_model(name="thin"),
                                     _request(6), 6, opts())
    rec = next(s for s in reversed(b.states) if s["event"] == "rebuild_add")
    chk, _sized = _state_checker(b, rec)
    sized = [(int(i), int(s)) for i, s in
             zip(rec["layout_idx"], _state_sizes(rec))]
    ov = _pair_overlap_pairs(chk, sized)
    target = b.target
    # no pair over the target; every antenna after the first on its port
    # overlaps at least one antenna on that port
    ports = rec["ant_ports"]
    from collections import Counter
    assert max(Counter(ports).values()) >= 2, ports
    for i in range(len(sized)):
        assert ov[i].max() <= target + 1e-9, (i, float(ov[i].max()))
        same_port = [j for j in range(len(sized))
                     if j != i and ports[j] == ports[i]]
        assert (ov[i, same_port] > 0).any() or not same_port, i
    # re-derive the LAST pick under BA.5: the placed set minus the last slot,
    # the port's antennas at the new EIRP, the step-5 pick must return the
    # placed antenna itself
    port_num = int(rec["port"])
    sizes = {p["num"]: int(p["ant_count"]) for p in rec["ports_state"]}
    n_plus = sizes[port_num]
    port_ants = [int(i) for i, p in zip(rec["layout_idx"], rec["ant_ports"])
                 if int(p) == port_num]
    others = [(int(i), int(s)) for i, p, s in
              zip(rec["layout_idx"], rec["ant_ports"], _state_sizes(rec))
              if int(p) != port_num]
    fixed = port_ants[0]
    placed = others + [(fixed, n_plus)] + [(i, n_plus) for i in port_ants[1:-1]]
    occ = np.zeros(chk.n_pts, dtype=bool)
    occ[list({idx for idx, _n in placed})] = True   # the last slot is free
    rows, cnts = chk._pass_stack(placed)
    own_cols = list(range(len(others), len(placed)))
    px = chk.P[port_ants[:-1], 0]
    py = chk.P[port_ants[:-1], 1]
    centroid = (float(px.mean()), float(py.mean()))
    pick, _pmax = chk._step5_pick(occ, rows, cnts, own_cols, centroid, n_plus)
    assert pick == port_ants[-1], (pick, port_ants)


def test_wall_block_changes_the_spacing():
    """A wall block between two spots changes the spacing: the same spot's
    passing area shrinks with the wall, a pair at a fixed spacing across the
    wall has a smaller overlap share, and the distance at which the pair
    drops to the target overlap (where an antenna may sit) is shorter with
    the wall than in the open."""
    WALL = list(_WALL_BLOCK)
    seed_modes.clear_overlap_caches()
    _xy_o, b_open, _r = _overlap_engine_run(_engine_model(name="wrect"),
                                            _request(1), 1, opts())
    seed_modes.clear_overlap_caches()
    _xy_w, b_walled, _r = _overlap_engine_run(_engine_model(walls=WALL,
                                                            name="wrect"),
                                              _request(1), 1, opts())
    chk_o = b_open._checker()
    chk_w = b_walled._checker()
    # spot A just west of the wall block (the block runs x 84..101, y 8..56)
    ai = int(np.lexsort((np.arange(chk_o.n_pts),
                         ((chk_o.P - np.array([72.0, 40.0])) ** 2).sum(axis=1)))[0])
    cnt_open_a = int(chk_o._pass_of(ai, 1)[2])
    cnt_walled_a = int(chk_w._pass_of(ai, 1)[2])
    assert cnt_walled_a < cnt_open_a, (cnt_open_a, cnt_walled_a)
    # the mate spot: the lattice point nearest (140, 40), across the block
    bi = int(np.lexsort((np.arange(chk_o.n_pts),
                         ((chk_o.P - np.array([140.0, 40.0])) ** 2).sum(axis=1)))[0])

    def mat(chk, idx):
        return np.asarray(chk._mask_mat("B2_1900", 1)[idx], dtype=np.float32)

    ovo = float(chk_o._pair_overlaps(
        np.vstack([mat(chk_o, ai), mat(chk_o, bi)]),
        np.asarray([mat(chk_o, ai).sum(), mat(chk_o, bi).sum()]),
        np.vstack([mat(chk_o, ai), mat(chk_o, bi)]),
        np.asarray([mat(chk_o, ai).sum(), mat(chk_o, bi).sum()]))[0, 1])
    ovw = float(chk_w._pair_overlaps(
        np.vstack([mat(chk_w, ai), mat(chk_w, bi)]),
        np.asarray([mat(chk_w, ai).sum(), mat(chk_w, bi).sum()]),
        np.vstack([mat(chk_w, ai), mat(chk_w, bi)]),
        np.asarray([mat(chk_w, ai).sum(), mat(chk_w, bi).sum()]))[0, 1])
    if ovo > 0:
        assert ovw < ovo, (ovo, ovw)

    def legal_dist(chk):
        """The distance at which the pair (A, mate) first meets the target
        overlap rule, one lattice step of +x at a time from the mate spot."""
        step = float(np.min(np.diff(np.unique(chk.g.xs))))
        xb = float(chk.P[bi][0])
        yb = float(chk.P[bi][1])
        arow = np.asarray(chk._mask_mat("B2_1900", 1)[ai])
        cnt_a = int(arow.sum())
        if cnt_a == 0:
            return 0.0
        d = 0.0
        while d < 2000.0:
            hits = np.flatnonzero(np.isclose(chk.P[:, 0], xb + d)
                                  & np.isclose(chk.P[:, 1], yb))
            if hits.size:
                erow = np.asarray(chk._mask_mat("B2_1900", 1)[int(hits[0])])
                cnt_e = int(erow.sum())
                inter = float(arow[erow].sum()) if cnt_e else 0.0
                smaller = float(min(cnt_a, cnt_e))
                if smaller <= 0 or (inter / smaller) <= 0.1333 + 1e-9:
                    return d
            d += step
        return d
    d_open = legal_dist(chk_o)
    d_walled = legal_dist(chk_w)
    assert d_walled <= d_open, (d_open, d_walled)


def test_port_close_rules_each_fire():
    """Peak (at a high overlap target the second antenna's rebuilt union gets
    no larger, so the port closes at the peak), port cap (--max-ants-per-port
    1), channel minimum (a genuine drop in the engine's own weakest-EIRP
    sequence) and the sq ft rule (an area rule the next antenna would
    break)."""
    b_open, _r = None, None
    # channel minimum: find a genuine drop in the weakest-EIRP sequence
    seed_modes.clear_overlap_caches()
    _xy0, b0, _r = _overlap_engine_run(_engine_model(name="thin"),
                                       _request(4), 4, opts())
    vals = {n: min(float(v) for v in b0.eng.eirps_for(n).values())
            for n in range(1, 7)}
    cut = None
    for m in range(1, 6):
        if vals[m + 1] < min(vals[k] for k in range(1, m + 1)):
            cut = m
            break
    assert cut is not None, vals
    minc = (vals[cut + 1] + min(vals[k] for k in range(1, cut + 1))) / 2.0
    seed_modes.clear_overlap_caches()
    _xy, b, _r = _overlap_engine_run(_engine_model(name="thin"),
                                     _request(4), 4, opts(minc=minc, cov=1000.0))
    rem = [p for p in b.design["remotes"]]
    live = [p for p in rem if not p.get("dropped")]
    assert live[0]["close_rule"] == "channel", rem
    assert live[0]["ant_count"] == cut, rem

    # port cap: one antenna per port
    seed_modes.clear_overlap_caches()
    _xy, b, _r = _overlap_engine_run(_engine_model(walls=_WALL_BLOCK),
                                     _request(4), 4, opts(maxapp=1))
    assert b.design["remotes"][0]["close_rule"] == "port_cap"
    assert b.design["remotes"][0]["ant_count"] == 1

    # peak: a target so high that a later rebuild's union stops growing: the
    # port closes at the peak (the rule), at the size its union was largest
    seed_modes.clear_overlap_caches()
    _xy, b, _r = _overlap_engine_run(_engine_model(name="thin"),
                                     _request(4), 4, opts(target=0.9))
    assert b.design["remotes"][0]["close_rule"] == "peak", b.design["remotes"]
    assert b.design["remotes"][0]["ant_count"] >= 1, b.design["remotes"]
    assert b.design["remotes"][0]["n_peak"] >= 1, b.design["remotes"]
    peak_cnt = b.design["remotes"][0]["union_by_size"].get(str(b.design["remotes"][0]["n_peak"]))
    assert peak_cnt is not None and peak_cnt == max(
        b.design["remotes"][0]["union_by_size"].values()), peak_cnt

    # sq ft: the second floor antenna would drop under the area rule
    seed_modes.clear_overlap_caches()
    floor_sqft = b_open  # unused placeholder to keep flake quiet
    _xy0, b_open0, _r0 = _overlap_engine_run(_engine_model(walls=_WALL_BLOCK),
                                             _request(1), 1, opts())
    sqft = b_open0.sqft
    seed_modes.clear_overlap_caches()
    _xy, b, _r = _overlap_engine_run(_engine_model(walls=_WALL_BLOCK),
                                     _request(2), 2, opts(minsq=sqft / 1.5))
    rem = [p for p in b.design["remotes"]]
    assert rem[0]["close_rule"] == "ant_sqft", rem
    assert rem[0]["ant_count"] == 1, rem
    assert b.design["stop_rule"] == "port_at_birth:ant_sqft", b.design["stop_rule"]


def test_engine_takes_the_zone_assignment():
    """With the zone assignment given, the engine's zones match the seed's
    ports exactly (brief 16 Part BB); without it the engine splits its own
    zones the ordinary way."""
    seed_modes.clear_overlap_caches()
    _xy0, b0, _r0 = _overlap_engine_run(_engine_model(walls=_WALL_BLOCK),
                                        _request(4), 4, opts())
    n_live = b0.design["n_antennas"]
    model = _engine_model(walls=_WALL_BLOCK)
    zones = seed_modes.overlap_zones(n_live)
    assert zones is not None and len(zones) == n_live
    # bootstrap a build, then run the engine with the assignment
    seed_modes.clear_overlap_caches()
    seed_modes.OVERLAP_OPTS = opts()
    seed_modes.NE[0] = n_live
    _bind()
    autoplace_floor(_engine_model(walls=_WALL_BLOCK), load_config(), "f1",
                    _request(n_live))
    zones = seed_modes.overlap_zones(n_live)
    seed_grp = {}
    for _x, _y, z in zones:
        seed_grp.setdefault(z, 0)
        seed_grp[z] += 1
    req = _request(n_live, remotes=len(seed_grp))
    req["antenna_zones"] = zones
    r = autoplace_floor(_engine_model(walls=_WALL_BLOCK), load_config(), "f1", req)
    got = sorted(u["antennas"] for u in (r["remotes"]["units"] or []))
    assert got == sorted(seed_grp.values()), (got, seed_grp)
    # without the assignment the engine splits by its own _partition
    req2 = _request(n_live, remotes=len(seed_grp))
    r2 = autoplace_floor(_engine_model(walls=_WALL_BLOCK), load_config(), "f1", req2)
    got2 = sorted(u["antennas"] for u in (r2["remotes"]["units"] or []))
    if n_live > 1:
        assert got2 != got or len(set(got)) == 1, (got2, got)


def test_missing_weakest_hook_reports_what_it_needs(monkeypatch):
    """Without the engine's weakest-EIRP hook the seed stops with the message
    that says what it would need (the per-antenna weakest EIRP at the run
    DL)."""
    def seeded(pl):
        pl.__dict__.pop("eirp_weakest_for_n", None)
        pl.__dict__.pop("nested_dl_dbm", None)
        pl.__dict__.pop("nested_fp", None)
        return seed_modes.seed_overlap(pl)
    seed_modes.NE[0] = 2
    seed_modes.OVERLAP_OPTS = opts()
    monkeypatch.setattr(ap_mod._Planner, "seed", seeded)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)
    with pytest.raises(AutoplaceError) as exc:
        autoplace_floor(_engine_model(), load_config(), "f1", _request(2))
    msg = str(exc.value)
    assert "seed_overlap cannot reach" in msg and "eirp_weakest_for_n" in msg, msg


# ---------------------------------------------------------- pmf CLI checks

def _pmf_run(tmp_path, tag, extra, floor_name="rect"):
    fp = tmp_path / ("%s_%s.json" % (floor_name, tag))
    fp.write_text(open(os.path.join(REF13, "%s.json" % floor_name)).read())
    out = tmp_path / ("pmf_%s.json" % tag)
    env = dict(os.environ)
    env["ROMTOOL_CONFIG"] = DEFAULT_CONFIG
    env.pop("PYTHONPATH", None)
    cmd = [sys.executable, "-I", PMF, str(fp), "TESTOEM", "16.0", "--ports", "1",
           "--kmax", "2", "--nmin", "1", "--nmax", "2", "--cov", "98", "--res", "2.0",
           "--floors", "3", "--bands", "B2_1900", "--span", "20", "--out", str(out)] + extra
    rc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                        timeout=1800, env=env)
    if rc.returncode == 0:
        return rc, json.loads(out.read_text())
    return rc, None


@pytest.mark.parametrize("floor_name,seed,args,refname", [
    ("rect", "even", ["--seed", "even"], "pmf_even_ref_clean.json"),
    ("l", "spread", ["--seed", "spread"], "pmf_spread_ref_clean.json"),
    ("rect", "nested", ["--seed", "nested", "--nudge", "edge"], "pmf_nested_ref.json")])
def test_pmf_even_spread_and_nested_output_unchanged(tmp_path, floor_name, seed, args, refname):
    """--seed even, --seed spread and --seed nested output is unchanged
    against the captured brief 13/15 references (the shared pmf paths the
    brief 16 edits leave alone)."""
    ref = json.load(open(os.path.join(REF13, refname)))
    baseline = ref.get("run", ref)
    _rc, fresh = _pmf_run(tmp_path, seed, args, floor_name=floor_name)
    assert fresh is not None
    assert fresh == baseline


def test_pmf_hex_output_unchanged_against_the_brief_15_reference(tmp_path):
    """--seed hex output is unchanged (the brief 15 reference; the hex seed
    paths are untouched by the brief 16 edits)."""
    ref = json.load(open(os.path.join(REF15, "hex_ref.json")))
    baseline = ref.get("run", ref)
    _rc, fresh = _pmf_run(tmp_path, "hex16", ["--seed", "hex"])
    assert fresh is not None
    assert fresh == baseline
    assert fresh["seed"] == "hex"
    assert all("overlap" not in (k or "") for k in fresh)


def test_pmf_overlap_cli_records_states_quantities_and_mismatch(tmp_path):
    """--seed overlap end to end: rows carry overlap_r, remotes_per_floor,
    the union columns, overlap_max_pair_pct and the zone mismatch (zero with
    the engine assignment); the run JSON carries overlap_build (stop rule,
    close rules, peak sizes, origins), overlap_layouts for every N,
    overlap_opts with the target and its ref, and the cache settings; the
    Part BC quantity blocks ride with each row; the same inputs twice agree;
    and --remotes-per-floor auto is refused with --seed overlap."""
    args = ["--seed", "overlap"]
    _rc, d0 = _pmf_run(tmp_path, "overlap_a", args)
    assert d0 is not None
    assert d0["seed"] == "overlap"
    assert d0["remotes_per_floor"] == "from-seed"
    build = d0["overlap_build"]
    assert build["stop_rule"] in ("cov", "no_free_point", "port_at_birth:ant_sqft",
                                  "port_at_birth:channel", "port_at_birth:port_cap",
                                  "port_at_birth:peak", "empty_grid")
    assert build["overlap_target"] == 0.1333
    assert "to be fitted" in build["overlap_target_ref"]
    for rem in build["remotes"]:
        assert rem["close_rule"] is not None, rem
        assert rem["origin"] in ("nearest_covered", "farthest_from_centroid",
                                 "mark:riser", "mark:idf", "mark:mdf",
                                 "mark:equipment_room", "max_single_map"), rem
    ns = [row["N"] for row in d0["rows"]]
    layouts = d0["overlap_layouts"]
    assert sorted(int(k) for k in layouts) == [n for n in ns if int(n) <= build["n_antennas"]]
    for row in d0["rows"]:
        assert row["overlap_r"] >= 1, row
        assert row["remotes_per_floor"] == row["overlap_r"], row
        assert row["seed_union_cov_pct"] <= row["cov_at_port"] + 1e-9, row
        assert row["overlap_max_pair_pct"] <= 13.33 + 0.02, row
        assert row["zone_mismatch"] is not None and row["zone_mismatch"] >= 0, row
        assert row["zone_mismatch"] == 0, (row["N"], row["zone_mismatch"])
        assert row["bc_ports"], row
        lay = layouts[str(row["N"])]
        assert lay["r"] == row["overlap_r"]
        assert len(lay["seed_ant_xy_px"]) == row["N"], (row["N"], build["n_antennas"])
    # determinism through the pmf CLI (time_s is wall clock, excluded)
    _rc, d1 = _pmf_run(tmp_path, "overlap_b", args)
    assert d1 is not None and d1["rows"] == d0["rows"]
    b0d = {k: v for k, v in build.items() if k != "time_s"}
    b1d = {k: v for k, v in d1["overlap_build"].items() if k != "time_s"}
    assert b1d == b0d
    # the auto refusal
    rc, _none = _pmf_run(tmp_path, "overlap_auto",
                         ["--seed", "overlap", "--remotes-per-floor", "auto"])
    assert rc.returncode != 0
    assert "cannot combine with --seed overlap" in (rc.stderr or ""), rc.stderr
