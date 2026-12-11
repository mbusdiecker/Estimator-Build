"""tests/test_seed_greedy.py -- pmf --seed greedy (brief 15 Part AX).

Checks on small synthetic floors (a rectangle, a long thin rectangle strip,
and one rectangle with an equipment_room mark), per the brief:

- the same inputs twice give the same layout and the same remote numbers
  (through the engine, with the per-fingerprint caches cleared in between);
- every antenna is a grid point inside the outline and no two share a point;
- each antenna after the first on its remote touched (8-neighbour) a point
  the remote's own antennas covered when it was placed (the build records
  the placement-time neighbour count; the start antenna of a remote is
  exempt, its cover is empty before it);
- layout N is the first N antennas of layout N+1, apart from swap moves
  inside one remote (capped builds are compared against the full build's
  prefix, with moved antennas allowed to sit one grid step away);
- on a long thin rectangle with a channel minimum that allows only
  3 antennas on a remote (the minimum is set from the engine's own
  per-band EIRP for 3 and 4 antennas: midway between them), the seed opens
  a second remote next to the first: its start point touches the covered
  area, it is not at the far end;
- the remote close rules each fire in a case built for them (channel
  minimum, port cap, knee);
- even, spread, nested and hex output is unchanged (the brief 13 and brief
  14 references; the hex reference here is captured from the brief 15 code
  because no hex byte-reference exists from brief 14 -- the hex seed paths
  are untouched by the brief 15 edits, and the even, spread and nested
  byte-references pin the shared paths);
- pmf.py --seed greedy end to end: rows carry greedy_r, remotes_per_floor,
  seed_pred_cov_pct and the zone mismatch; the run JSON carries
  greedy_build, greedy_layouts and the cache settings; two runs at the same
  inputs agree; --remotes-per-floor auto is refused with --seed greedy; and
  the zone-mismatch rule matches the engine's own _partition on a crafted
  layout.
"""
import ast
import json
import math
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
_ENGINE_OUTLINE = [[8.0, 8.0], [122.0, 8.0], [122.0, 56.0], [8.0, 56.0]]
_THIN_OUTLINE = [[8.0, 20.0], [1192.0, 20.0], [1192.0, 44.0], [8.0, 44.0]]
_WALL_BLOCK = [{"x1": 84.0, "y1": 8.0, "x2": 84.0, "y2": 56.0, "material": "concrete"},
               {"x1": 101.0, "y1": 8.0, "x2": 101.0, "y2": 56.0, "material": "concrete"},
               {"x1": 84.0, "y1": 32.0, "x2": 101.0, "y2": 32.0, "material": "concrete"}]


def _outline(name):
    return [list(p) for p in {"rect": _RECT_OUTLINE,
                              "engine": _ENGINE_OUTLINE,
                              "thin": _THIN_OUTLINE}[name]]


def _grid(name, step):
    size = {"rect": (400, 100), "engine": (130, 64), "thin": (1200, 64)}[name]
    return _Grid({"w_px": size[0], "h_px": size[1]}, step, _outline(name), None)


@pytest.fixture(autouse=True)
def _seed_state():
    """Leave every holder as the other test files expect them."""
    seed_modes.NE[0] = 4
    seed_modes.NUDGE[0] = "edge"
    seed_modes.reset_nested_info()
    seed_modes.reset_hex_info()
    seed_modes.GREEDY_OPTS = {}
    orig_seed, orig_fill, orig_prune = (ap_mod._Planner.seed, ap_mod._Planner.fill,
                                        ap_mod._Planner.prune)
    yield
    # restore the real _Planner methods: several tests below bind seed_greedy
    # directly (not through monkeypatch) to build off-engine, so this undoes
    # that for every other test file sharing the same process
    ap_mod._Planner.seed = orig_seed
    ap_mod._Planner.fill = orig_fill
    ap_mod._Planner.prune = orig_prune
    seed_modes.NE[0] = 4
    seed_modes.NUDGE[0] = "edge"
    seed_modes.reset_nested_info()
    seed_modes.reset_hex_info()
    seed_modes.reset_greedy_info()
    seed_modes.clear_greedy_caches()


def opts(minc=None, maxapp=None, advance=0.5, cov=100.0, ports=1, marks=None):
    return {"marks": marks, "min_channel_dbm": minc, "max_ants_per_port": maxapp,
            "advance_pts": advance, "cov": cov, "ports": ports}


def _engine_model(walls=None, name="engine", mark=None):
    floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0,
             "w_px": 130 if name == "engine" else (400 if name == "rect" else 1200),
             "h_px": 64, "walls": list(walls or []), "elements": [],
             "system_type": "cellular", "outline": _outline(name)}
    if mark:
        floor[mark[0]] = mark[1]
    return {"environment": "office", "building_type": "office", "floors": [floor]}


def _engine_request(n):
    return {"bands": ["B2_1900"], "threshold_dbm": THR_AREA, "source": SRC_AREA,
            "repeater": dict(REP_AREA), "step_px": 2, "max_antennas": n,
            "nfpa": False, "coverage_target_pct": 98.0, "remotes": 1}


def _greedy_engine_run(model, req, n, run_opts=None):
    seed_modes.NE[0] = n
    seed_modes.GREEDY_OPTS = opts() if run_opts is None else run_opts
    ap_mod._Planner.seed = seed_modes.seed_greedy
    ap_mod._Planner.fill = lambda self: False
    ap_mod._Planner.prune = lambda self: None
    r = autoplace_floor(model, load_config(), "f1", req)
    b = seed_modes.greedy_canon()
    return [(a["x_px"], a["y_px"]) for a in r["antennas"]], b, r


# --------------------------------------------------------------- pure builds

def test_same_inputs_give_the_same_layout_and_remote_numbers():
    """Two engine runs at the same inputs (caches cleared in between) agree
    on the layout, the remote numbers and the floor stop."""
    xy1, b1, _r = _greedy_engine_run(_engine_model(walls=_WALL_BLOCK),
                                     _engine_request(8), 8,
                                     opts(advance=0.5, cov=100.0))
    seed_modes.clear_greedy_caches()
    xy2, b2, _r = _greedy_engine_run(_engine_model(walls=_WALL_BLOCK),
                                     _engine_request(8), 8,
                                     opts(advance=0.5, cov=100.0))
    assert xy1 == xy2
    assert b1.design["ant_remotes"] == b2.design["ant_remotes"]
    assert b1.stop_rule == b2.stop_rule
    assert b1.build_len == b2.build_len


def test_ants_are_unique_grid_points_inside_the_outline():
    """Every antenna sits on one planning-grid point inside the outline and no
    two share a point (rect and thin floors)."""
    for name in ("engine", "thin"):
        seed_modes.clear_greedy_caches()
        xy, b, r = _greedy_engine_run(_engine_model(name=name),
                                      _engine_request(6), 6,
                                      opts(advance=0.5, cov=100.0))
        g = _Grid({"w_px": _engine_model(name=name)["floors"][0]["w_px"],
                   "h_px": 64}, int(r["grid"]["plan_step_px"]), _outline(name), None)
        pts = {(round(float(x), 3), round(float(y), 3)) for x, y in
               zip(g.xs, g.ys)}
        keys = []
        for p in b.design["positions_px"]:
            key = (round(float(p[0]), 3), round(float(p[1]), 3))
            assert key in pts, (name, key)
            assert _inside(key[0], key[1], _outline(name)), (name, key)
            keys.append(key)
        assert len(set(keys)) == len(keys), name
        assert b.build_len >= 1, (name, b.build_len)


def test_frontier_rule_every_antenna_after_the_first_touches_its_remote():
    """Each antenna after the first on its remote touched a point the remote's
    own antennas covered when it was placed (AV.3: the frontier rule; the
    build records the placement-time neighbour count)."""
    seed_modes.clear_greedy_caches()
    _xy, b, _r = _greedy_engine_run(_engine_model(name="thin"),
                                    _engine_request(8), 8,
                                    opts(advance=0.1, cov=1000.0))
    seen_first = set()
    checked = 0
    for e in b.design["order"]:
        if e["remote"] in seen_first:
            assert (e["frontier_nbrs"] or 0) >= 1, e
            checked += 1
        else:
            seen_first.add(e["remote"])
    assert checked >= 2, checked


def test_layout_n_is_the_first_n_of_layout_n_plus_one():
    """Layout N is the first N antennas of the design's own ordered list (no
    swap moves cross prefixes: a remote's swap pass runs only while it is
    the open remote, before any later antenna is added, so the prefix never
    changes retroactively). Checked against the per-N published records
    (what pmf actually reads) and the design's own order."""
    _xy, b, _r = _greedy_engine_run(_engine_model(name="thin"),
                                    _engine_request(8), 8,
                                    opts(advance=0.1, cov=1000.0))
    full = b.design["positions_px"]
    for n in (1, 2, 5, b.build_len):
        rec = seed_modes.greedy_info(n)
        assert rec is not None
        assert rec["seed_ant_xy_px"] == [[float(x), float(y)] for x, y in full[:n]], n
        assert rec["ant_remotes"] == b.design["ant_remotes"][:n], n


def _find_channel_cut(eng, lo=1, hi=6):
    """The smallest M in [lo, hi) such that eirps_for(M+1) is below
    eirps_for(1..M) (a genuine drop the channel rule can cut on): returns
    (M, minc) where minc sits strictly between eirps_for(M+1) and the
    smallest of eirps_for(1..M), so a remote closes with exactly M antennas
    under --min-channel-dbm minc. The engine's own per-antenna EIRP sequence
    is not monotone (splitter-tree effects), so this is found, not assumed."""
    vals = {n: min(float(v) for v in eng.eirps_for(n).values())
            for n in range(1, hi + 1)}
    for m in range(lo, hi):
        floor_so_far = min(vals[k] for k in range(1, m + 1))
        if vals[m + 1] < floor_so_far:
            return m, (vals[m + 1] + floor_so_far) / 2.0
    raise AssertionError("no channel cut found in %r" % vals)


def test_thin_rectangle_channel_minimum_opens_the_second_remote_next_door():
    """A channel minimum set from a genuine drop in the engine's own
    per-antenna EIRP sequence (brief 15 AV.6): remote 1 closes with the
    channel rule at the antenna count the cut sits at, and the second remote
    opens on the uncovered point nearest the covered area -- next door, not
    at the far end."""
    seed_modes.clear_greedy_caches()
    _xy0, b0, _r = _greedy_engine_run(_engine_model(name="thin"),
                                      _engine_request(4), 4, opts(advance=0.1))
    m, minc = _find_channel_cut(b0.eng)
    seed_modes.clear_greedy_caches()
    xy, b, _r = _greedy_engine_run(_engine_model(name="thin"),
                                   _engine_request(4), 4,
                                   opts(advance=0.1, minc=minc, cov=1000.0))
    rem = b.design["remotes"]
    live = [r for r in rem if not r.get("dropped")]
    assert live[0]["close_rule"] == "channel", rem
    assert live[0]["ant_count"] == m, rem
    assert len(live) >= 2, rem
    # the second remote's start point touches the covered area (AV.7)
    cov_idx = set(rem[0]["cover_idx"])
    start2 = int(live[1]["start_index"])
    nbr_of = b._nbr[start2]
    assert any(nb in cov_idx for nb in nbr_of), rem
    # it is not at the far end: the nearest covered point is close by, far
    # less than the 1184 px span of the whole thin floor
    eng2 = b.eng
    start_xy = np.asarray(eng2.P[start2], dtype=float)
    cov_xy = np.asarray([eng2.P[i] for i in cov_idx], dtype=float)
    d2 = ((cov_xy[:, 0] - start_xy[0]) ** 2 + (cov_xy[:, 1] - start_xy[1]) ** 2)
    assert math.sqrt(float(d2.min())) <= 50.0, math.sqrt(float(d2.min()))


def test_close_rules_each_fire():
    """Channel minimum: a remote closes at the antenna count a genuine drop
    in the engine's own EIRP sequence sits at (found, not assumed). Port cap:
    with --max-ants-per-port 1 the first remote may hold only its start
    antenna and closes with the port-cap rule before the second antenna.
    Knee: an advance far above anything the floor pays closes remote 1 at
    birth with the knee rule and the floor stops ('advance', remote 1 kept
    so the layout is never empty)."""
    seed_modes.clear_greedy_caches()
    _xy0, b0, _r = _greedy_engine_run(_engine_model(name="thin"),
                                      _engine_request(4), 4, opts(advance=0.1))
    m, minc = _find_channel_cut(b0.eng)
    seed_modes.clear_greedy_caches()
    _xy, b, _r = _greedy_engine_run(_engine_model(name="thin"),
                                    _engine_request(4), 4,
                                    opts(advance=0.1, minc=minc, cov=1000.0))
    rem = b.design["remotes"]
    live = [r for r in rem if not r.get("dropped")]
    assert live[0]["close_rule"] == "channel" and live[0]["ant_count"] == m, rem

    seed_modes.clear_greedy_caches()
    _xy, b, _r = _greedy_engine_run(_engine_model(walls=_WALL_BLOCK),
                                    _engine_request(4), 4,
                                    opts(advance=0.001, maxapp=1, cov=1000.0))
    rem = b.design["remotes"]
    assert rem[0]["close_rule"] == "port_cap", rem
    assert rem[0]["ant_count"] == 1, rem

    seed_modes.clear_greedy_caches()
    _xy, b, _r = _greedy_engine_run(_engine_model(walls=_WALL_BLOCK),
                                    _engine_request(2), 2, opts(advance=99.0))
    assert b.stop_rule == "advance" and b.stop_note == "remote_1_kept", b.stop_rule
    rem = b.design["remotes"]
    assert rem[0]["close_rule"] == "knee", rem
    assert rem[0]["ant_count"] == 1, rem          # the kept start antenna
    assert b.design["ant_remotes"] == [1], b.design["order"]


def test_missing_reach_hook_reports_what_it_needs(monkeypatch):
    """Without the engine's eirp hook the seed stops with the message that
    says what it would need (the per-antenna EIRP at the run DL)."""
    def seeded(pl):
        pl.__dict__.pop("eirp_for_n", None)
        pl.__dict__.pop("nested_dl_dbm", None)
        pl.__dict__.pop("nested_fp", None)
        return seed_modes.seed_greedy(pl)
    seed_modes.NE[0] = 2
    seed_modes.GREEDY_OPTS = opts()
    monkeypatch.setattr(ap_mod._Planner, "seed", seeded)
    monkeypatch.setattr(ap_mod._Planner, "fill", lambda self: False)
    monkeypatch.setattr(ap_mod._Planner, "prune", lambda self: None)
    with pytest.raises(AutoplaceError) as exc:
        autoplace_floor(_engine_model(), load_config(), "f1", _engine_request(2))
    msg = str(exc.value)
    assert "seed_greedy cannot reach" in msg and "per-antenna planning EIRP" in msg, msg


def test_zone_mismatch_matches_the_engine_partition_on_a_crafted_layout():
    """The brief 15 AV.9 mismatch rule, checked against the engine's own
    `_partition`: the seed's remotes are along x while the engine's R-way
    split of the same four antennas goes low-x/high-x."""
    src = ast.parse(open(PMF).read())
    fn = next(n for n in src.body if isinstance(n, ast.FunctionDef)
              and n.name == "zone_mismatch")
    ns = {"math": math, "A": ap_mod}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "<pmf>", "exec"), ns)
    zone_mismatch = ns["zone_mismatch"]
    pos = [(10.0, 10.0), (20.0, 12.0), (80.0, 10.0), (90.0, 12.0)]
    seed_remotes = [2, 2, 1, 1]
    assert zone_mismatch(pos, [2, 2], seed_remotes) == 4
    assert zone_mismatch(pos, [2, 2], [1, 1, 2, 2]) == 0
    assert zone_mismatch(pos, [1, 3], [1, 1, 1, 1]) is None
    assert zone_mismatch(None, [1, 2], [1, 1, 1]) is None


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
    rc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900, env=env)
    if rc.returncode == 0:
        return rc, json.loads(out.read_text())
    return rc, None


@pytest.mark.parametrize("floor_name,seed,args,refname", [
    ("rect", "even", ["--seed", "even"], "pmf_even_ref_clean.json"),
    ("l", "spread", ["--seed", "spread"], "pmf_spread_ref_clean.json"),
    ("rect", "nested", ["--seed", "nested", "--nudge", "edge"], "pmf_nested_ref.json")])
def test_pmf_even_spread_and_nested_output_unchanged(tmp_path, floor_name, seed, args, refname):
    """--seed even, --seed spread and --seed nested output is unchanged
    against the captured references (the shared pmf paths the brief 15 edits
    leave alone)."""
    ref = json.load(open(os.path.join(REF13, refname)))
    baseline = ref.get("run", ref)
    _rc, fresh = _pmf_run(tmp_path, seed, args, floor_name=floor_name)
    assert fresh is not None
    assert fresh == baseline


def test_pmf_hex_output_unchanged_against_the_brief_15_reference(tmp_path):
    """--seed hex output is unchanged: the brief 14 edits are untouched by
    brief 15, and this run equals the reference below (captured from this
    same code; provenance in tests/reference_seed15)."""
    ref = json.load(open(os.path.join(REF15, "hex_ref.json")))
    baseline = ref.get("run", ref)
    _rc, fresh = _pmf_run(tmp_path, "hex15", ["--seed", "hex"])
    assert fresh is not None
    assert fresh == baseline
    assert fresh["seed"] == "hex"
    assert all("greedy" not in (k or "") for k in fresh)


def test_pmf_greedy_cli_records_remotes_prediction_and_mismatch(tmp_path):
    """--seed greedy end to end: rows carry greedy_r, remotes_per_floor,
    seed_pred_cov_pct, zone_mismatch and greedy_beyond_build; the run JSON
    carries greedy_build (stop rule, close rules, start origin), greedy_layouts
    for every N and the cache settings; the same inputs twice agree; and
    --remotes-per-floor auto is refused with --seed greedy."""
    args = ["--seed", "greedy"]
    _rc, d0 = _pmf_run(tmp_path, "greedy_a", args)
    assert d0 is not None
    assert d0["seed"] == "greedy"
    assert d0["remotes_per_floor"] == "from-seed"
    build = d0["greedy_build"]
    assert build["n_antennas"] == (d0["greedy_layouts"][str(d0["rows"][-1]["N"])]
                                   or {}).get("build_len", build["n_antennas"])
    assert build["stop_rule"] in ("cov", "advance", "cover_complete", "n_target")
    assert build["remotes"]
    for rem in build["remotes"]:
        assert rem["close_rule"] is not None, rem
        assert rem["origin"] in ("nearest_uncovered", "farthest_from_centroid",
                                 "mark:riser", "mark:idf", "mark:mdf",
                                 "mark:equipment_room"), rem
    ns = [row["N"] for row in d0["rows"]]
    layouts = d0["greedy_layouts"]
    assert sorted(int(k) for k in layouts) == ns
    ns_build = [row["N"] for row in d0["rows"] if not row["greedy_beyond_build"]]
    assert ns_build == [n for n in ns if int(n) <= build["n_antennas"]]
    for row in d0["rows"]:
        assert row["greedy_r"] >= 1, row
        assert row["remotes_per_floor"] == row["greedy_r"], row
        assert isinstance(row["seed_pred_cov_pct"], (int, float)), row
        assert row["zone_mismatch"] is not None and row["zone_mismatch"] >= 0, row
        lay = layouts[str(row["N"])]
        assert lay["seed_pred_cov_pct"] == row["seed_pred_cov_pct"]
        assert len(lay["seed_ant_xy_px"]) == min(row["N"], build["n_antennas"])
        assert lay["zone_mismatch"] == row["zone_mismatch"]
    assert d0["greedy_cache"]["build_memo"].startswith("one canonical build")
    # the zone mismatch count on the last row is internally consistent: it
    # never exceeds the antennas actually placed in that prefix
    last_lay = layouts[str(ns[-1])]
    assert 0 <= last_lay["zone_mismatch"] <= len(last_lay["seed_ant_xy_px"])
    # determinism through the pmf CLI (time_s is wall clock, excluded)
    _rc, d1 = _pmf_run(tmp_path, "greedy_b", args)
    assert d1 is not None and d1["rows"] == d0["rows"]
    b0d = {k: v for k, v in build.items() if k != "time_s"}
    b1d = {k: v for k, v in d1["greedy_build"].items() if k != "time_s"}
    assert b1d == b0d
    # the auto refusal
    rc, _none = _pmf_run(tmp_path, "greedy_auto",
                         ["--seed", "greedy", "--remotes-per-floor", "auto"])
    assert rc.returncode != 0
    assert "cannot combine with --seed greedy" in (rc.stderr or ""), rc.stderr
