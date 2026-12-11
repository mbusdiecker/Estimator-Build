"""pmf.py: port power margin & floors-per-port. How many identical floors one DAS remote port can
feed, from a milliwatt power budget, then confirm by re-running autoplace at the delivered DL.
usage: pmf.py FLOOR_JSON OEM PORT_DBM --ports P [--nmin 1] [--nmax 8] [--kmax 4] [--floors 45]
       [--cov 98] [--thr -103] [--off -30.8] [--ops 3] [--res 0.25] [--span 20] [--out OUT.json]
       [--system cellular|public_safety] [--antenna ID] [--branch-cable ID] [--splitter-family ID]
       [--branch-connectors N] [--branch-jumpers N] [--branch-diplexers N]
Parts: pass the antenna, horizontal cable, splitter family and branch hardware counts from the
design's equipment list (datasheet values live in config). Omitted parts use the engine defaults.
Step 1: P_min(N) = lowest per-floor remote DL still hitting the coverage target (bisection on the
min band coverage, resolution --res; coverage assumed monotone in DL). Step 2: one port feeds k
floors if P_min_mw * 10**(loss/10) <= port_mw, loss = lowest-loss splitter tree with >= k legs
built from the config splitter parts (il_db) + riser coax for a middle-floor remote
((k//2) * floor_height_m of --riser-cable, interpolated at the highest band frequency in the run).
Step 3: re-run at the delivered DL to confirm, plus the next-floor DL. Design N starts at the first
N with coverage and area (--min-sqft-per-ant), and advances while the next N buys --advance-pts
coverage points or one more floor per port, and
stops once one design feeds all --floors (2026-11-25 refinement: credit the one-floor-per-port gain). Config estimates (grade E), not measured.
Drywall loss_db = -1 always -> iBwave table via ibwloss.
An engine error (AutoplaceError) stops the run with exit 2 and status ENGINE_ERROR; it is never
recorded as 0% coverage. Every design knob is written to the output JSON.
"""
import argparse, json, math, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")))
from romtool.config import load_config
from romtool.autoplace import AutoplaceError, autoplace_floor
from romtool.cascade import cable_loss_db
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import ibwloss
import seed_modes  # seed_even / seed_spread + the NE antenna-count holder (brief 11 Part AI)
from romtool import autoplace as A
A._Planner.prune = lambda self: None  # fixed-layout design: the even seed IS the design; prune would drop antennas below N at generous DL

BANDS = ["B12_700", "B5_850", "B2_1900", "B66_2100"]
ap = argparse.ArgumentParser()
ap.add_argument("floor"); ap.add_argument("oem"); ap.add_argument("port_dbm", type=float)
ap.add_argument("--ports", type=int, default=1); ap.add_argument("--nmin", type=int, default=1,
                   help="plate search floor: 1 (owner rule 2026-11-28: the "
                        "physics decides the count; never hard-code a "
                        "minimum to make results feel right)")
ap.add_argument("--nmax", type=int, default=8); ap.add_argument("--kmax", type=int, default=4)
ap.add_argument("--floors", type=int, default=45); ap.add_argument("--cov", type=float, default=98.0)
ap.add_argument("--thr", type=float, default=-103.0); ap.add_argument("--off", type=float, default=-30.8)
ap.add_argument("--ops", type=float, default=3.0); ap.add_argument("--res", type=float, default=0.25); ap.add_argument("--span", type=float, default=20.0)
ap.add_argument("--out"); ap.add_argument("--bands")
# design-rule knobs: each is an explicit, logged input (owner rule: no silent constants)
ap.add_argument("--min-sqft-per-ant", type=float, default=1000.0,
                help="area rule: a plate is allowed only while sq ft per antenna >= this (0 turns it off)")
ap.add_argument("--advance-pts", type=float, default=5.0,
                help="carrier ROI advance: the next N must buy at least this many coverage points (owner 2026-11-25)")
ap.add_argument("--stop-rule", choices=["target", "knee"], default="target", dest="stop_rule",
                help="how the design N is picked. target (unchanged default, Sugar House report 10): start at "
                     "the first N that meets --cov and advance while the next N buys --advance-pts points or "
                     "one more floor per port. knee (Matt 2026-12-01): start at the first N and advance while "
                     "the next N buys --advance-pts points of the coverage actually reached at the port DL, "
                     "whether or not --cov is met; e.g. 20, 35, 45, 50, 52 percent gives N = 4. The JSON "
                     "records design_meets_target.")
ap.add_argument("--step-px", type=int, default=2, help="coverage grid step in floor-plan pixels")
ap.add_argument("--dl-gain", type=float, default=60.0, help="remote DL gain passed to the engine (dB)")
ap.add_argument("--no-branch-losses", action="store_true",
                help="leave out connector/jumper/diplexer loss (config branch_hardware); on by default")
ap.add_argument("--riser-cable", default="coax_1_2in", help="riser cable id in config cables (owner: always 1/2 in)")
ap.add_argument("--system", choices=["cellular", "public_safety"], default="cellular",
                help="coverage-area system type (Matt 2026-11-30): cellular excludes the classes in "
                     "config coverage_area.exclude_classes.cellular (stair/elevator cores) from the "
                     "coverage area; public_safety keeps its exclude list empty and covers the cores")
ap.add_argument("--seed", choices=["even", "spread", "nested"], default="even",
                help="antenna seed for the fixed-layout design (brief 11 Part AI, Matt 2026-11-30; "
                     "brief 13 Part AN, Matt 2026-12-01): even = N antennas in one row on the floor's "
                     "mid-height line (the unchanged default); spread = N antennas over the coverage "
                     "grid points inside the outline by deterministic farthest-point sampling plus 20 "
                     "Lloyd (k-means) iterations, no randomness, for non-rectangular floors; nested = "
                     "equal-circle layouts grown outward from the building edge on a hex lattice "
                     "(centers sqrt(3)*r apart, r from the engine's link budget at the run DL "
                     "per-antenna EIRP; built from 1 antenna so the layout depends only on N, the "
                     "grid, the run DL, the engine model and --nudge; recorded in the output JSON)")
ap.add_argument("--nudge", choices=["edge", "off"], default="edge", dest="nudge",
                help="nested-seed nudge (brief 13 Part AN, Matt 2026-12-01, only read by --seed "
                     "nested): edge (the default) nudges the older antennas toward the building "
                     "edge as their circles shrink, each along its line to the nearest outline "
                     "point until the distance to the outline is sqrt(3)/2 times the new radius "
                     "(the same setback as antenna 1), never farther from the old position than "
                     "the previous radius and always onto a free grid point inside the outline; "
                     "off is strictly nested: no antenna ever moves. Each row of a nested run "
                     "records circle_r_m and nudge_max_m, and the run JSON carries nudge.")
ap.add_argument("--min-channel-dbm", type=float, default=None, dest="min_channel_dbm",
                help="minimum power per channel per antenna in dBm (Matt 2026-12-01, AOC2: +5). The value "
                     "checked is the engine's per-band antenna EIRP, which is already per operator (the "
                     "remote cap is rated - 10*log10(--ops)); the weakest antenna on the worst band must "
                     "reach it. A design (N, k) passes only when coverage AND this floor hold, so k drops "
                     "(or N fails at this R) when the split leaves an antenna below it. Off when not "
                     "given. Recorded in the output JSON and in each row.")
ap.add_argument("--remotes-per-floor", default="1", dest="remotes_per_floor",
                help="remote zones per floor (Matt 2026-11-30/12-01, AOC2): an integer R or auto. The engine "
                     "splits the floor's antennas into R spatially compact zones, each fed by its own "
                     "remote port at the run DL (autoplace remotes.count). 1 = one port feeds the whole "
                     "floor (the unchanged default). auto: for each N, R = 1, 2, ... up to --rmax (and "
                     "never above N) until the design confirms (coverage plus --min-channel-dbm); the "
                     "search for N starts at the R chosen for N-1, because more antennas on the same "
                     "zones only lower the power per antenna. A port that feeds k floors feeds the same "
                     "zone on each of them, so one unit with --ports P serves k*P zone-floors: "
                     "floors_per_remote = k*P/R and remotes_bldg = ceil(floors*R/(k*P)). Recorded in "
                     "the output JSON and, for auto, in each row.")
ap.add_argument("--rmax", type=int, default=8, help="largest R the auto remote search tries (--remotes-per-floor auto); "
                "the --max-ants-per-port start ceil(N/A) is tried even when it is above this")
ap.add_argument("--max-ants-per-port", type=int, default=None, dest="max_ants_per_port",
                help="most antennas one remote port may feed (Matt 2026-12-01: 4 for the Part 20 remotes, "
                     "SignalMax data sheet antennas_per_port_max 4). A port feeds its zone on k floors, so the "
                     "check is (antennas in the largest engine zone) x k <= this. A design (N, k) passes only "
                     "when it holds; k drops, and auto R adds zones. Off when not given. Recorded in the "
                     "output JSON and in each row.")
ap.add_argument("--wall-model", choices=["p1238_plus_walls", "multiwall_free_space"],
                default=None, help="override config propagation.walls_drawn_model for this run "
                "(brief 5, Matt 2026-11-30): p1238_plus_walls folds the project environment P.1238 N "
                "in on top of the traced walls of loss_mode physics floors as well (the double count "
                "the diagnosis describes: P.1238 N already includes average wall loss); "
                "multiwall_free_space is the free-space slope N 20 plus the traced walls, which is "
                "what loss_mode physics floors already run. Recorded in the output JSON.")
# parts: datasheet parts from the design's equipment list; omitted = the engine's generic defaults
ap.add_argument("--antenna", help="config antennas id (e.g. surecall_sc528w); default: engine default omni_das")
ap.add_argument("--branch-cable", help="config cables id for horizontal runs (e.g. ica12_50jpl); default: engine default")
ap.add_argument("--splitter-family", help="config parts.splitter_families id (e.g. westell_cs04_07x); default: parts.splitters")
ap.add_argument("--branch-connectors", type=int, help="connectors per antenna branch; default: config branch_hardware")
ap.add_argument("--branch-jumpers", type=int, help="jumpers per antenna branch; default: config branch_hardware")
ap.add_argument("--branch-diplexers", type=int, help="diplexers per antenna branch; default: config branch_hardware")
a = ap.parse_args()
AUTO_R = str(a.remotes_per_floor).strip().lower() == "auto"
if AUTO_R:
    R = 1
else:
    try: R = int(a.remotes_per_floor)
    except ValueError: sys.exit("pmf: --remotes-per-floor must be an integer >= 1 or auto")
    if R < 1: sys.exit("pmf: --remotes-per-floor must be >= 1")
if a.rmax < 1: sys.exit("pmf: --rmax must be >= 1")
# seed binding (brief 11 Part AI, brief 13 Part AN): even is the default and
# every pre-brief-11 behavior; spread spreads N antennas over the coverage grid
# points inside the outline (deterministic FPS + 20 Lloyd iterations) for
# non-rectangular floors; nested grows equal-circle layouts outward from the
# building edge from 1 antenna, older antennas nudged per --nudge
seed_modes.NUDGE[0] = a.nudge
A._Planner.seed = (seed_modes.seed_even if a.seed == "even"
                   else seed_modes.seed_nested if a.seed == "nested"
                   else seed_modes.seed_spread)
if a.bands: BANDS = a.bands.split(",")
cfg = load_config()
cfg["wall_materials"]["drywall"]["loss_db"] = -1  # iBwave drywall table via ibwloss
_wall_default = ((cfg.get("propagation") or {}).get("walls_drawn_model") or "p1238_plus_walls")
if a.wall_model:
    cfg.setdefault("propagation", {})
    cfg["propagation"]["walls_drawn_model"] = a.wall_model
    cfg["propagation"]["physics_fold_env_n"] = (a.wall_model == "p1238_plus_walls")
_ant_cfg = (cfg.get("antennas") or {}).get(a.antenna) if a.antenna else None
WALL_OUT = {"flag": a.wall_model, "config_default": _wall_default,
            "resolved": (a.wall_model or _wall_default),
            "physics_fold_env_n": bool((cfg.get("propagation") or {}).get("physics_fold_env_n")),
            "vertical_pattern": {"antenna_id": a.antenna,
                                 "v_bw_3db_deg": (_ant_cfg or {}).get("v_bw_3db_deg"),
                                 "downtilt_deg": (_ant_cfg or {}).get("downtilt_deg"),
                                 "ref": "config vertical_pattern; antennas without v_bw_3db_deg keep the peak gain in every direction"}}
fh = float(cfg["autoplace"]["floor_height_m"]) if "autoplace" in cfg and "floor_height_m" in cfg["autoplace"] else 4.0
# riser loss at the highest DL frequency in this run (worst band), interpolated by the engine's own cable model
band_f = {b["id"]: float(b["freq_mhz"]) for b in cfg["bands"]}
missing = [b for b in BANDS if b not in band_f]
if missing: sys.exit("pmf: unknown band id(s) %s" % missing)
f_worst = max(band_f[b] for b in BANDS)
riser_db_m = cable_loss_db(cfg["cables"][a.riser_cable], 1.0, f_worst)
if a.splitter_family:
    fams = cfg["parts"].get("splitter_families") or {}
    if a.splitter_family not in fams: sys.exit("pmf: unknown splitter family %s" % a.splitter_family)
    SPL = {int(k.replace("way", "")): float(v["il_db"]) for k, v in fams[a.splitter_family]["ways"].items()}
else:
    SPL = {int(k.replace("way", "")): float(v["il_db"]) for k, v in cfg["parts"]["splitters"].items()}
BRANCH = False
if not a.no_branch_losses:
    BRANCH = {k: v for k, v in (("connectors", a.branch_connectors), ("jumpers", a.branch_jumpers),
                                ("diplexers", a.branch_diplexers)) if v is not None} or True
PARTS = {k: v for k, v in (("antenna_id", a.antenna), ("branch_cable_id", a.branch_cable),
                           ("splitter_family", a.splitter_family)) if v}

def split_db(k):
    """Insertion loss of the lowest-loss splitter tree with >= k outputs, from the config splitter parts
    (unused outputs terminated). Uses each part's published il_db, so excess loss is not a fixed 0.5 dB."""
    best = {1: 0.0}
    for n in range(2, k + 1):
        best[n] = min(il + best[-(-n // w)] for w, il in SPL.items())  # first stage w-way, then ceil(n/w) per leg
    return best[k]
floor = json.load(open(a.floor))
def _outline_sqft(fl):
    """Floor area from the outline polygon (shoelace), in sq ft; None without an outline."""
    o = fl.get("outline") or []
    pts = [(q["x"], q["y"]) if isinstance(q, dict) else (q[0], q[1]) for q in o]
    if len(pts) < 3: return None
    a2 = abs(sum(pts[i][0] * pts[i - 1][1] - pts[i - 1][0] * pts[i][1] for i in range(len(pts))))
    return a2 / 2 / fl["ppm"] ** 2 * 10.7639
# floor area for sq ft per antenna: the outline when the floor has one (AOC2 is a Z, its bbox is 125k SF
# against 82k inside the outline), else the canvas bbox as before
sqft = _outline_sqft(floor)
SQFT_SRC = "outline" if sqft else "bbox"
if not sqft: sqft = floor["w_px"] * floor["h_px"] / floor["ppm"] ** 2 * 10.7639
model = {"environment": "office", "building_type": "hotel_residential", "floors": [floor]}
CACHE = {}; POS = {}; ERRORS = []
NEST = {}  # str(N) -> the nested seed build at the port DL (brief 13 AN.1/AN.5 recording)
class EngineFail(Exception): pass
REM = {}
CH = {}  # (N, dl, R): lowest per-channel (per-operator, per-band) EIRP over the antennas, dBm
MINC = a.min_channel_dbm
ZMAX = {}  # (N, dl, R): antennas in the largest remote zone the engine built
MAXAPP = a.max_ants_per_port
def run(N, dl):
    dl = round(dl, 2); key = (N, dl, R)
    if key in CACHE: return CACHE[key]
    seed_modes.NE[0] = N
    req = {"bands": BANDS, "threshold_dbm": a.thr, "coverage_target_pct": a.cov, "rsrp_offset_db": a.off,
           "step_px": a.step_px, "max_antennas": N, "branch_losses": BRANCH, "system_type": a.system, **PARTS,
           "remotes": {"count": R, "max_dl_out_dbm": dl, "dl_gain_db": a.dl_gain, "operators": a.ops}}
    try:
        r = autoplace_floor(model, cfg, floor["id"], req)
    except AutoplaceError as e:
        # fail loudly: an engine error is not 0% coverage. Record it and stop the run (exit 2).
        ERRORS.append({"N": N, "dl_dbm": dl, "error": str(e)})
        print("pmf: engine error at N=%d dl=%.2f: %s" % (N, dl, e), file=sys.stderr)
        raise EngineFail()
    covd = r.get("coverage_pct_by_band") or {}
    if not covd:
        ERRORS.append({"N": N, "dl_dbm": dl, "error": "engine returned no coverage_pct_by_band"})
        raise EngineFail()
    ants = r.get("antennas") or []
    POS[key] = [[ant.get("x_px"), ant.get("y_px")] for ant in ants]
    chans = [v for ant in ants for v in (ant.get("eirp_dbm") or {}).values() if v is not None]
    CH[key] = min(chans) if chans else None
    REM[key] = (r.get("remotes") or {}).get("count")  # zones the engine built (fewer than R when N < R)
    _zs = [u.get("antennas") for u in ((r.get("remotes") or {}).get("units") or []) if u.get("antennas") is not None]
    ZMAX[key] = max(_zs) if _zs else len(ants)  # antennas in the largest zone (one remote port per zone per floor)
    out = (min(covd.values()), covd, len(ants))
    CACHE[key] = out
    return out
def comp_ok(N, dl):
    """True when the weakest antenna's per-channel EIRP is at or above --min-channel-dbm (always True when off)."""
    if MINC is None: return True
    run(N, dl); c = CH.get((N, round(dl, 2), R))
    return c is not None and c >= MINC - 1e-9
def app_ok(N, dl, k):
    """True when one port (largest zone x k floors) feeds at most --max-ants-per-port antennas (always True when off)."""
    if MAXAPP is None: return True
    run(N, dl); z = ZMAX.get((N, round(dl, 2), R))
    return z is not None and z * k <= MAXAPP
def loss_db(k):
    # splitter tree from config parts + riser coax to the farthest fed floor from a middle-floor remote
    return split_db(k) + (k // 2) * fh * riser_db_m
def r1(x): return round(x, 1) if x is not None else None
def r2(x): return round(x, 2) if x is not None else None
port_mw = 10 ** (a.port_dbm / 10)
rows = []; prev_cov = None
def eval_N(N, prev_cov):
    """One plate row for N antennas at the current R (global)."""
    cov_at, covd = run(N, a.port_dbm)[:2]
    P_min = None; at_floor = False
    if cov_at >= a.cov:
        lo, hi = a.port_dbm - a.span, a.port_dbm
        if run(N, lo)[0] >= a.cov:
            # coverage holds at the span floor, so the bisection has nothing to find: P_min is at or
            # below port - span. The old loop walked down to the floor and reported about floor + res
            # as if measured. Report the floor and flag it (ported from romtool-public-safety 120e15c).
            P_min = round(lo, 2); at_floor = True
        else:
            while hi - lo > a.res:
                m = 0.5 * (lo + hi)
                if run(N, m)[0] >= a.cov: hi = m
                else: lo = m
            P_min = round(hi, 2)
    P_mw = 10 ** (P_min / 10) if P_min is not None else None
    gain = None if prev_cov is None else cov_at - prev_cov
    five = prev_cov is None or gain >= a.advance_pts or prev_cov < a.cov
    k_fit = 0
    if P_min is not None:
        for k in range(1, a.kmax + 1):
            if P_mw * 10 ** (loss_db(k) / 10) <= port_mw: k_fit = k  # split loss already in loss_db; no extra k factor
            else: break
    k = k_fit; cov_conf = None
    while k >= 1:
        cov_conf = run(N, a.port_dbm - loss_db(k))[0]
        if cov_conf >= a.cov and comp_ok(N, a.port_dbm - loss_db(k)) and app_ok(N, a.port_dbm - loss_db(k), k): break
        k -= 1
    k_fit = k
    cov_next = run(N, a.port_dbm - loss_db(k_fit + 1))[0] if k_fit >= 1 else None
    # one unit serves k_fit * ports zone-floors; a floor has R zones (R = 1: unchanged integer math)
    fpr = k_fit * a.ports if R == 1 else round(k_fit * a.ports / R, 2)
    rem_bldg = (math.ceil(a.floors * R / (k_fit * a.ports)) if k_fit else None)
    row = {"N": N, "cov_at_port": r1(cov_at), "cov_by_band": {b: r1(v) for b, v in covd.items()},
           "P_min": r2(P_min), "P_min_at_span_floor": at_floor, "P_min_mw": r2(P_mw),
           "headroom_db": r2(a.port_dbm - P_min) if P_min is not None else None,
           "headroom_mw": r2(port_mw - P_mw) if P_min is not None else None,
           "sqft_per_ant": round(sqft / N), "area_ok": a.min_sqft_per_ant <= 0 or sqft / N >= a.min_sqft_per_ant,
           "gain_vs_prev": r1(gain), "five_pct_ok": five,
           "k_fit": k_fit, "loss_db": r2(loss_db(k_fit)) if k_fit else None,
           "delivered_dbm": r2(a.port_dbm - loss_db(k_fit)) if k_fit else None,
           "cov_confirmed": r1(cov_conf), "confirmed": k_fit >= 1 and cov_conf is not None and cov_conf >= a.cov,
           "cov_next_floor": r1(cov_next), "floors_per_remote": fpr,
           "remotes_bldg": rem_bldg, "ant_bldg": N * a.floors}
    _dl = round(a.port_dbm - loss_db(k_fit), 2) if k_fit else round(a.port_dbm, 2)
    _nd = None
    if a.seed == "nested":
        # review fix: the row's reach, nudge and gap read the seed layout the
        # engine built at the run DL pmf gives this N (the port DL minus the
        # split loss; the port DL when the port itself feeds the floor). The
        # confirm call at that DL built it; reach_dl_dbm records the DL used.
        _nd = seed_modes.nested_info_at(N, _dl) or seed_modes.nested_info(N)
        if _nd is not None:
            NEST[str(N)] = {"circle_r_m": _nd.get("circle_r_m"),
                            "nudge_max_m": _nd.get("nudge_max_m"), "nudge": _nd.get("nudge"),
                            "seed_ant_xy_px": _nd.get("seed_ant_xy_px"),
                            "radii_m": _nd.get("radii_m"),
                            "reach_m": _nd.get("reach_m"),
                            "seed_gap_pct": _nd.get("seed_gap_pct"),
                            "dl_dbm": _nd.get("dl_dbm"),
                            "ant_xy_px": (POS.get((N, _dl, R))
                                          or POS.get((N, round(a.port_dbm, 2), R)))}
    if MINC is not None:  # rows without the floor keep their old keys
        row["min_channel_eirp_dbm"] = r2(CH.get((N, _dl, R)))
        row["channel_ok"] = k_fit >= 1
    if MAXAPP is not None:  # rows without the cap keep their old keys
        _z = ZMAX.get((N, _dl, R))
        row["max_zone_ants"] = _z
        row["ants_per_port"] = (_z * k_fit) if (_z is not None and k_fit) else None
        row["ants_per_port_ok"] = k_fit >= 1
    if _nd is not None:  # nested-only row keys: reach, gap, nudge (brief 13 AN.1/AN.8)
        row["circle_r_m"] = _nd.get("circle_r_m")
        row["reach_m"] = _nd.get("reach_m")
        row["nudge_max_m"] = _nd.get("nudge_max_m")
        row["seed_gap_pct"] = _nd.get("seed_gap_pct")
        row["reach_dl_dbm"] = _nd.get("dl_dbm")
    if AUTO_R: row["remotes_per_floor"] = R
    if R > 1 or AUTO_R:  # fixed R = 1 rows keep their old keys
        row["remotes_on_floor"] = REM.get((N, _dl, R))
    return row, cov_at


R_START = 1
try:
    for N in range(a.nmin, a.nmax + 1):
        if AUTO_R:
            # smallest R (from the R chosen for N-1) whose design confirms; the last R tried when none does
            # with --max-ants-per-port A the floor needs at least ceil(N/A) zones even at k = 1; that
            # start may sit above --rmax, which then limits only the remotes added for coverage or power
            r_need = -(-N // MAXAPP) if MAXAPP else 1
            R = min(max(R_START, r_need), N)
            r_top = min(max(a.rmax, R), N)
            while True:
                row, cov_at = eval_N(N, prev_cov)
                if row["confirmed"] or R >= r_top: break
                R += 1
            if row["confirmed"]: R_START = R
        else:
            row, cov_at = eval_N(N, prev_cov)
        rows.append(row); print(json.dumps(row), flush=True)
        prev_cov = cov_at
except EngineFail:
    # no design from a run with an engine error: write what we have, flagged, and exit nonzero
    if a.out:
        _out = {"oem": a.oem, "port_dbm": a.port_dbm, "system": a.system, "status": "ENGINE_ERROR",
                "wall_model": WALL_OUT, "seed": a.seed,
                "remotes_per_floor": ("auto" if AUTO_R else R), "rmax": a.rmax, "min_channel_dbm": MINC, "max_ants_per_port": MAXAPP, "stop_rule": a.stop_rule, "sqft_source": SQFT_SRC, "engine_errors": ERRORS,
                "rows": rows, "design_N": None, "design_k_fit": None}
        if a.seed == "nested":  # brief 13: the nested knobs are recorded where they apply
            _out["nudge"] = a.nudge
        json.dump(_out, open(a.out, "w"), indent=1)
    sys.exit(2)
d = None
if a.stop_rule == "knee":
    # Matt 2026-12-01: diminishing returns on the coverage the floor actually gets, met target or not.
    # Start at the first N within the area rule and add antennas while each step buys at least
    # --advance-pts points of min-band coverage at the port DL (20, 35, 45, 50, 52 -> N = 4).
    for r in rows:
        if not r["area_ok"]: break  # more antennas only lower sq ft per antenna further
        if d is None or (r["gain_vs_prev"] is not None and r["gain_vs_prev"] >= a.advance_pts): d = r
        else: break
rows_target = rows if a.stop_rule == "target" else []
for r in rows_target:
    if r["P_min"] is None or not r["area_ok"]: continue
    if (MINC is not None or MAXAPP is not None or AUTO_R) and r["k_fit"] < 1: continue  # no split depth meets coverage and the channel floor
    if d is None:
        d = r  # first N with coverage and area is the base
    elif (r["gain_vs_prev"] is not None and r["gain_vs_prev"] >= a.advance_pts) or (r["k_fit"] >= d["k_fit"] + 1):
        d = r  # the next N buys 5+ coverage points or one more floor per port
        if d["floors_per_remote"] >= a.floors: break  # a design that feeds the whole building needs no more antennas
    else:
        break  # stop at the first unjustified step
print("\nsummary: " + " ".join(f"{c:>9}" for c in ["N", "P_min", "head_dB", "head_mW", "area", "5pct", "k_fit", "cov_conf", "cov_next", "f/rem", "rem_bldg", "ant_bldg"]))
for r in rows:
    print(" ".join(f"{v!s:>9}" for v in [r["N"], r["P_min"], r["headroom_db"], r["headroom_mw"], r["area_ok"], r["five_pct_ok"], r["k_fit"], r["cov_confirmed"], r["cov_next_floor"], r["floors_per_remote"], r["remotes_bldg"], r["ant_bldg"]]))
print("design_N: " + (f"N={d['N']} k_fit={d['k_fit']} cov_confirmed={d['cov_confirmed']} floors_per_remote={d['floors_per_remote']} remotes_bldg={d['remotes_bldg']} ant_bldg={d['ant_bldg']}" if d else "none (no N with P_min and area_ok)"))
def design_antennas():
    """Antenna positions of the confirmed design layout (brief 11: the run JSON
    records the seed mode and the design layout so reports can draw it)."""
    if d is None: return None
    dl = (a.port_dbm - loss_db(d["k_fit"])) if d["k_fit"] else a.port_dbm
    rd = d.get("remotes_per_floor", R)
    xy = POS.get((d["N"], round(dl, 2), rd)) or POS.get((d["N"], round(a.port_dbm, 2), rd))
    out = {"N": d["N"], "delivered_dbm": r2(dl) if d["k_fit"] else None,
           "k_fit": d["k_fit"], "ant_xy_px": xy}
    if R > 1 or AUTO_R: out["remotes_per_floor"] = rd
    return out
if a.out:
    outj = {"oem": a.oem, "port_dbm": a.port_dbm, "ports": a.ports, "system": a.system,
            "cov_target": a.cov, "thr": a.thr,
            "off": a.off, "ops": a.ops, "floor_height_m": fh, "riser_db_m": riser_db_m, "floors": a.floors,
            "sqft_floor": round(sqft), "nmin": a.nmin, "nmax": a.nmax, "kmax": a.kmax, "res_db": a.res, "span_db": a.span,
            "bands": BANDS, "riser_cable": a.riser_cable, "riser_f_mhz": f_worst, "splitter_il_db": SPL,
            "step_px": a.step_px, "dl_gain_db": a.dl_gain, "min_sqft_per_ant": a.min_sqft_per_ant,
            "advance_pts": a.advance_pts, "branch_losses": BRANCH, "parts": PARTS,
            "coverage_margin": cfg.get("coverage_margin"), "engine_errors": ERRORS,
            "wall_model": WALL_OUT, "seed": a.seed,
            "remotes_per_floor": ("auto" if AUTO_R else R), "rmax": a.rmax, "min_channel_dbm": MINC, "max_ants_per_port": MAXAPP, "stop_rule": a.stop_rule, "sqft_source": SQFT_SRC, "design_antennas": design_antennas(),
            "rows": rows, "design_N": d["N"] if d else None, "design_k_fit": d["k_fit"] if d else None,
            "design_meets_target": bool(d["confirmed"]) if d else None}
    if a.seed == "nested":  # brief 13: the nested knobs are recorded where they apply
        outj["nudge"] = a.nudge
        outj["nested_layouts"] = NEST
    json.dump(outj, open(a.out, "w"), indent=1)
