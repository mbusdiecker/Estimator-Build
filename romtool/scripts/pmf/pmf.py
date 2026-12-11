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
Uplink (brief 17, Matt 2026-12-01): --uplink on adds, per row and band, the engine's uplink
coverage map on its own verify grid and the funneling system noise figure remote_nf_db +
10*log10(M) from the config uplink block (M = the row's remotes_bldg over --sectors); a row is
confirmed only when the downlink rules hold and ul_ok, and the stop rules use the lower of the
downlink and uplink coverage. --uplink off (the default) is byte-identical to the older runs.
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
ap.add_argument("--advance", choices=["on", "off"], default="on",
                help="carrier ROI advance (the owner's 2026-11-25 rule). "
                     "off: the plate stays the coverage minimum at the "
                     "search floor; public safety runs '--advance off'")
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
ap.add_argument("--seed", choices=["even", "spread", "nested", "hex", "greedy", "overlap"], default="even",
                help="antenna seed for the fixed-layout design (brief 11 Part AI, Matt 2026-11-30; "
                     "brief 13 Part AN and brief 14 Part AR, Matt 2026-12-01): even = N antennas in "
                     "one row on the floor's mid-height line (the unchanged default); spread = N "
                     "antennas over the coverage grid points inside the outline by deterministic "
                     "farthest-point sampling plus 20 Lloyd (k-means) iterations, no randomness, for "
                     "non-rectangular floors; nested = equal-circle layouts grown outward from the "
                     "building edge on a hex lattice (centers sqrt(3)*r apart, r from the engine's "
                     "link budget at the run DL per-antenna EIRP; built from 1 antenna so the layout "
                     "depends only on N, the grid, the run DL, the engine model and --nudge; recorded "
                     "in the output JSON); hex = a fresh per-N honeycomb filled from the building "
                     "edge inward (brief 14: the nested layout kept antennas chosen for the large "
                     "N=1 cells, so the wings stayed empty; hex rebuilds the packing for every N at "
                     "the reach that N's per-antenna EIRP gives, same reach engine as nested, "
                     "spacing scale bisected until the fill yields exactly N sites; rows record "
                     "hex_scale, hex_fill_sites, hex_added, reach_m and seed_gap_pct); "
                     "greedy = the brief 15 contiguous build (Matt 2026-12-01): one remote "
                     "opened at a time, each next antenna on the frontier point that "
                     "raises the floor's min-band coverage the most with the engine's "
                     "own field (walls and the summed power of the other antennas), "
                     "swap passes of at most 2 rounds, close rules channel minimum, "
                     "port cap (zone-per-port) and the knee, floor stop at --cov or "
                     "when a new remote adds less than --advance-pts in total; layout "
                     "N is the first N antennas of one ordered list, R comes from the "
                     "seed (--remotes-per-floor auto is refused); rows record "
                     "greedy_r, seed_pred_cov_pct and the zone mismatch count); "
                     "overlap = the brief 16 port-by-port build (Matt 2026-12-01): each "
                     "antenna's map is the engine's k = 1 shape at its grid point shifted by "
                     "the EIRP of the weakest antenna on the port for the port's size "
                     "(eirp_weakest_for_n, brief 16 Part BB.2), a point passes when that "
                     "antenna alone meets every requirement on the worst band, a pair's "
                     "overlap is the shared passing area over the smaller passing area, and "
                     "the next antenna sits at --overlap-target overlap with the placed "
                     "antennas without going over it; a port is rebuilt in place when it "
                     "gains an antenna (all of that port at the new EIRP, first antenna "
                     "fixed); ports close at the union peak, the port cap, the channel "
                     "minimum or the sq ft per antenna rule, group into remotes of --ports "
                     "each, and the floor stops at --cov on the seed's union or when no "
                     "free grid point meets the overlap rule; rows record the seed's state "
                     "after each placement, R comes from the seed (--remotes-per-floor auto "
                     "is refused), and pmf hands the port assignment to the engine "
                     "(antenna_zones, brief 16 Part BB) with rows stopping at the build "
                     "length (BA.10)")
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
ap.add_argument("--uplink", choices=["off", "on"], default="off", dest="uplink_mode",
                help="uplink coverage check on the same coverage map (brief 17, Matt 2026-12-01): "
                     "on adds, per N row and band, an uplink coverage map the engine computes on "
                     "its own verify grid (a point passes when the one-way path loss from it to "
                     "at least one antenna is within that antenna's uplink maximum path loss, the "
                     "engine's own limiting-report arithmetic, walls included), a row is confirmed "
                     "only when the downlink rules hold AND ul_ok (the uplink min-band coverage at "
                     "or above --cov), and the stop rules use the lower of the downlink and uplink "
                     "coverage. Each row records ul_cov_by_band, ul_cov_min, ul_max_pl_db per band "
                     "(the weakest antenna, the engine's own per-band figure), system_nf_db, nf_m, "
                     "ul_ok and limiting. Off (the default) keeps every older run unchanged.")
ap.add_argument("--sectors", type=int, default=1,
                help="sector inputs the building's remotes are split across (brief 17 CB.3, "
                     "Matt 2026-12-01): with --uplink on and funneling on, the funneling term "
                     "M for a row is the row's remotes_bldg divided over these sector inputs "
                     "(max(1, ceil(remotes_bldg / --sectors))); the default 1 combines every "
                     "building remote's uplink into one sector input (noise funneling). "
                     "Recorded in the run JSON; unused with --uplink off.")
ap.add_argument("--max-ants-per-port", type=int, default=None, dest="max_ants_per_port",
                help="most antennas one remote port may feed (Matt 2026-12-01: 4 for the Part 20 remotes, "
                     "SignalMax data sheet antennas_per_port_max 4). A port feeds its zone on k floors, so the "
                     "check is (antennas in the largest engine zone) x k <= this. A design (N, k) passes only "
                     "when it holds; k drops, and auto R adds zones. Off when not given. Recorded in the "
                     "output JSON and in each row.")
ap.add_argument("--overlap-target", type=float, default=0.1333, dest="overlap_target",
                help="pair overlap target for --seed overlap as a share of the smaller passing "
                     "area of the pair (brief 16 BA.3, Matt 2026-12-01: 0.1333 = 13.33 percent, "
                     "starting value, to be fitted; config/default.json is out of scope for the "
                     "brief, so the default lives here and in the run JSON with the ref). A "
                     "new antenna may not overlap any placed antenna more than this, and the "
                     "pick is the candidate closest to it from below.")
ap.add_argument("--port-eirp", choices=["stub", "positions"], default="stub", dest="port_eirp",
                help="brief 19 Part FB.2 (Matt 2026-12-02), --seed overlap only: stub (the "
                     "unchanged default) reads a port's weakest-antenna EIRP from the engine's "
                     "spread-out stub chain at the port's antenna count (eirp_weakest_for_n); "
                     "positions solves the real chain for the port's own tight-spaced positions "
                     "(eirp_weakest_for_positions) each time a port grows, re-placing the port "
                     "at the solved EIRP until it moves by less than --port-eirp-tol-db or 5 "
                     "rounds (brief 16 step BA.6). With stub, output is byte-identical to before "
                     "this flag existed.")
ap.add_argument("--port-eirp-tol-db", type=float, default=0.1, dest="port_eirp_tol_db",
                help="brief 19 Part FB.2: --port-eirp positions round-to-round weakest-EIRP "
                     "convergence tolerance in dB (default 0.1, read only with --port-eirp "
                     "positions).")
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
GREEDY = a.seed == "greedy"
OVL = a.seed == "overlap"
if (GREEDY or OVL) and AUTO_R:
    sys.exit("pmf: --remotes-per-floor auto cannot combine with --seed %s: "
             "R comes from the seed's own build (brief 15 Part AV.9 / brief 16 Part BA.10)"
             % ("greedy" if GREEDY else "overlap"))
if AUTO_R:
    R = 1
else:
    try: R = int(a.remotes_per_floor)
    except ValueError: sys.exit("pmf: --remotes-per-floor must be an integer >= 1 or auto")
    if R < 1: sys.exit("pmf: --remotes-per-floor must be >= 1")
if a.rmax < 1: sys.exit("pmf: --rmax must be >= 1")
# seed binding (brief 11 Part AI, brief 13 Part AN, brief 14 Part AR): even is
# the default and every pre-brief-11 behavior; spread spreads N antennas over
# the coverage grid points inside the outline (deterministic FPS + 20 Lloyd
# iterations) for non-rectangular floors; nested grows equal-circle layouts
# outward from the building edge from 1 antenna, older antennas nudged per
# --nudge; hex rebuilds the fresh per-N honeycomb of brief 14 at the reach N
# itself gives; overlap is the brief 16 port-by-port build
seed_modes.NUDGE[0] = a.nudge
A._Planner.seed = (seed_modes.seed_even if a.seed == "even"
                   else seed_modes.seed_nested if a.seed == "nested"
                   else seed_modes.seed_hex if a.seed == "hex"
                   else seed_modes.seed_greedy if GREEDY
                   else seed_modes.seed_overlap if OVL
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
HEXOUT = {}  # str(N) -> the hex seed build at the port DL (brief 14 AR.4/AR.6 recording)
class EngineFail(Exception): pass
REM = {}
CH = {}  # (N, dl, R): lowest per-channel (per-operator, per-band) EIRP over the antennas, dBm
MINC = a.min_channel_dbm
ZMAX = {}  # (N, dl, R): antennas in the largest remote zone the engine built
MAXAPP = a.max_ants_per_port
GREEDYL = {}  # str(N) -> the greedy seed record at the port DL (brief 15 Part AV/AZ)
GCOUNTS = {}  # (N, dl, R): the engine's own zone sizes, per zone, in unit order
if GREEDY:
    # brief 15 Part AV.2/AV.6: the design knobs the seed's own close rules read
    _marks = []
    for _mk in ("riser", "idf", "mdf", "equipment_room"):
        _v = floor.get(_mk)
        if isinstance(_v, dict) and "x" in _v and "y" in _v:
            _v = [_v["x"], _v["y"]]
        if isinstance(_v, (list, tuple)) and len(_v) == 2:
            _marks.append([_mk, float(_v[0]), float(_v[1])])
    seed_modes.GREEDY_OPTS = {
        "marks": _marks, "min_channel_dbm": MINC, "max_ants_per_port": MAXAPP,
        "advance_pts": float(a.advance_pts), "cov": float(a.cov),
        "ports": int(a.ports)}
OVERL = {}   # str(N) -> the overlap seed state record at the port DL (brief 16 BA/BF)
OQ = {}      # (N, dl, R): Part BC quantities from the engine call (bom.py, no prices)
CHPB = {}    # (N, dl, R): the engine's weakest per-band antenna EIRP, per band (dBm)
# ---- brief 17 Part CA: uplink funneling from the config `uplink` block -----
# The funneling switch lives in config/default.json uplink.funneling (moved
# there 2026-12-11; a run config through ROMTOOL_CONFIG can still override it).
# remote_nf_db is per OEM, so it is not in default.json: a run config may set
# uplink.remote_nf_db, else the OEM's verified uplink noise figure is read from
# ul_check.UL_SPECS[oem]["nf"] (datasheets checked 2026-11-25). Each value
# carries a ref and a grade. uplink_max_path_loss_db itself is untouched:
# the funneling term is added here, exactly where the engine's uplink params
# are built for each row (the request's system_noise_figure_db override).
ULON = a.uplink_mode == "on"
UL_CFG = (cfg.get("uplink") or {})
SNS = {"sectors": max(1, int(a.sectors))}
if a.sectors < 1:
    sys.exit("pmf: --sectors must be >= 1")
_funnel_raw = UL_CFG.get("funneling")
FUNNEL = (str(_funnel_raw).strip().lower() == "on" or _funnel_raw is True)
_remote_raw = UL_CFG.get("remote_nf_db")
REMOTE_NF = (float(_remote_raw) if _remote_raw is not None else None)
REMOTE_NF_GRADE = UL_CFG.get("remote_nf_db_grade")
REMOTE_NF_REF = UL_CFG.get("remote_nf_db_ref")
if REMOTE_NF is None:
    import ul_check
    _ul_spec = ul_check.UL_SPECS.get(a.oem) or {}
    if _ul_spec.get("nf") is not None:
        REMOTE_NF = float(_ul_spec["nf"])
        REMOTE_NF_GRADE = "B"
        REMOTE_NF_REF = ("scripts/pmf/ul_check.py UL_SPECS[%r]['nf'] (per OEM, verified "
                         "2026-11-25): %s" % (a.oem, _ul_spec.get("src")))
FUNNEL_GRADE = UL_CFG.get("funneling_grade")
FUNNEL_REF = UL_CFG.get("funneling_ref")
FIXED_NF = float(UL_CFG.get("system_noise_figure_db", 20.0))
FIXED_NF_GRADE = UL_CFG.get("system_noise_figure_db_grade")
FIXED_NF_REF = UL_CFG.get("system_noise_figure_db_ref")
if ULON and FUNNEL and REMOTE_NF is None:
    sys.exit("pmf: --uplink on with uplink.funneling on needs uplink.remote_nf_db "
             "in the config (the remote's published uplink noise figure, "
             "brief 17 Part CA.3) or a published nf in ul_check.UL_SPECS; "
             "none found for oem %s" % a.oem)
NF_STATE = {"nf": None, "m": 1}   # the pass the current engine calls belong to
WARM_M = {"m": 1, "have": False}  # last row's converged M (rows with a split)
ROW_NF = {}                       # str(N) -> the NF the recorded row used
ROW_M = {}                        # str(N) -> the row's funnel count M
ROW_SECTORS = SNS
if OVL:
    # brief 16 Part BA: the design knobs the seed's own rules read (the mark
    # scan mirrors the greedy block above; BA.4's first port uses the marks)
    _marks_ovl = []
    for _mk in ("riser", "idf", "mdf", "equipment_room"):
        _v = floor.get(_mk)
        if isinstance(_v, dict) and "x" in _v and "y" in _v:
            _v = [_v["x"], _v["y"]]
        if isinstance(_v, (list, tuple)) and len(_v) == 2:
            _marks_ovl.append([_mk, float(_v[0]), float(_v[1])])
    seed_modes.OVERLAP_OPTS = {
        "marks": _marks_ovl, "min_channel_dbm": MINC, "max_ants_per_port": MAXAPP,
        "min_sqft_per_ant": a.min_sqft_per_ant, "overlap_target": a.overlap_target,
        "cov": float(a.cov), "ports": int(a.ports),
        "port_eirp": a.port_eirp, "port_eirp_tol_db": float(a.port_eirp_tol_db),
        "overlap_target_ref": "Matt 2026-12-01, starting value, to be fitted"
                              " (brief 16 BA.3; config/default.json is out of"
                              " scope for the brief: the default lives on the"
                              " command line and in this run JSON)"}
def nf_for_m(m):
    """System noise figure for M combined remotes (brief 17 Part CA.2): the
    remote's uplink noise figure plus 10*log10(M). None with funneling off
    (the engine then keeps the config's fixed system_noise_figure_db)."""
    if not FUNNEL or REMOTE_NF is None:
        return None
    return REMOTE_NF + 10.0 * math.log10(max(1, int(m)))


def engine_quantities(r, mdl, cfg_l):
    """Part BC quantities of one engine call, per port (zone) and per remote,
    quantities only (no prices): the engine's own per-zone antenna counts,
    coax and fiber lengths from remotes.units, the splitter/tapper/coupler
    counts from elements_added, and the branch-hardware part quantities from
    romtool.bom.generate_bom (named use)."""
    try:
        from romtool.bom import generate_bom   # named quantity function (no prices)
        items = (generate_bom(mdl, cfg_l) or {}).get("items") or []
        bom_qty = [{k: it.get(k) for k in ("category", "item", "qty", "unit")}
                   for it in items
                   if it.get("category") in ("splitter", "tapper", "coupler")]
    except Exception as exc:                    # a config without a part the chain used
        bom_qty = {"error": str(exc)}
    rem = r.get("remotes") or {}
    units = []
    for u in (rem.get("units") or []):
        units.append({k: u.get(k) for k in ("label", "antennas", "coax_m",
                                            "fiber_length_m", "x_m", "y_m")})
    ea = r.get("elements_added") or {}
    return {"units": units, "fiber_m": rem.get("fiber_m"),
            "count": rem.get("count"),
            "elements_added": {k: ea.get(k) for k in
                               ("antennas", "splitters", "tappers", "couplers",
                                "cable_runs", "remotes", "fiber_runs")},
            "bom_qty": bom_qty}


def run(N, dl):
    dl = round(dl, 2)
    nf_now = NF_STATE["nf"] if ULON else None
    key = (N, dl, R, nf_now)
    if key in CACHE: return CACHE[key]
    seed_modes.NE[0] = N
    req = {"bands": BANDS, "threshold_dbm": a.thr, "coverage_target_pct": a.cov, "rsrp_offset_db": a.off,
           "step_px": a.step_px, "max_antennas": N, "branch_losses": BRANCH, "system_type": a.system, **PARTS,
           "remotes": {"count": R, "max_dl_out_dbm": dl, "dl_gain_db": a.dl_gain, "operators": a.ops}}
    if ULON:
        # brief 17 Part CA.2/CA.4: the funneling term is added exactly where
        # the engine's uplink params are built, as this row's
        # system_noise_figure_db override (uplink_max_path_loss_db itself is
        # untouched). With funneling off the empty override leaves the
        # engine's config uplink values exactly as before, and ul_map still
        # asks for the engine's uplink coverage map on its verify grid.
        req["uplink"] = {"system_noise_figure_db": nf_now} if FUNNEL else {}
        req["ul_map"] = True
    if OVL:
        # brief 16 Part BB: pmf hands the seed's port assignment to the
        # engine (one zone per antenna, matched by position in build_remotes)
        _zones = seed_modes.overlap_zones(N)
        if _zones is not None:
            req["antenna_zones"] = _zones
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
    _zu = (r.get("remotes") or {}).get("units") or []
    _zs = [u.get("antennas") for u in _zu if u.get("antennas") is not None]
    ZMAX[key] = max(_zs) if _zs else len(ants)  # antennas in the largest zone (one remote port per zone per floor)
    if GREEDY:
        GCOUNTS[key] = list(map(int, _zs))
    if OVL:
        GCOUNTS[key] = list(map(int, _zs))
        _chpb = {}
        for _ant in ants:
            for _bid, _v in (_ant.get("eirp_dbm") or {}).items():
                if _v is not None and (_bid not in _chpb or float(_v) < _chpb[_bid]):
                    _chpb[_bid] = float(_v)
        CHPB[key] = {bid: (round(_chpb[bid], 2) if bid in _chpb else None)
                     for bid in (covd or {})}
        OQ[key] = engine_quantities(r, model, cfg)
    if ULON:
        # the engine's uplink coverage map and per-band weakest-antenna
        # uplink limit ride with this call (brief 17 Part CB)
        _ulmap = (r.get("uplink_coverage") or {}).get("bands") or {}
        _limb = ((r.get("limiting") or {}).get("bands") or {})
        _ul = {
            "cov_by_band": {bid: ((_ulmap.get(bid) or {}).get("covered_pct"))
                            for bid in covd},
            "pl_by_band": {bid: ((_limb.get(bid) or {}).get("uplink_max_path_loss_db"))
                           for bid in covd},
            "map": {bid: (_ulmap.get(bid) or {"covered_pct": None}) for bid in covd},
            "nf": nf_now}
        out = (min(covd.values()), covd, len(ants), _ul)
    else:
        out = (min(covd.values()), covd, len(ants))
    CACHE[key] = out
    return out
def comp_ok(N, dl):
    """True when the weakest antenna's per-channel EIRP is at or above --min-channel-dbm (always True when off)."""
    if MINC is None: return True
    run(N, dl); c = CH.get((N, round(dl, 2), R, NF_STATE["nf"] if ULON else None))
    return c is not None and c >= MINC - 1e-9
def app_ok(N, dl, k):
    """True when one port (largest zone x k floors) feeds at most --max-ants-per-port antennas (always True when off)."""
    if MAXAPP is None: return True
    run(N, dl); z = ZMAX.get((N, round(dl, 2), R, NF_STATE["nf"] if ULON else None))
    return z is not None and z * k <= MAXAPP
def loss_db(k):
    # splitter tree from config parts + riser coax to the farthest fed floor from a middle-floor remote
    return split_db(k) + (k // 2) * fh * riser_db_m
def zone_mismatch(pos_list, unit_counts, seed_remotes):
    """How many antennas sit in a different zone from the seed's own remote
    numbers (brief 15 Part AV.9): the engine cannot take the seed's remote
    assignment (remotes has no zone option), so it splits the layout into R
    zones its own way. This rebuilds that split with the engine's own
    `_partition` (the exact split rule build_remotes uses, sorted by the
    long-axis coordinate; antenna coordinates are unique so the id tiebreak
    never applies), and counts the antennas whose engine zone differs from
    the seed's remote number."""
    if (not pos_list or not unit_counts or not seed_remotes
            or A._partition is None):
        return None
    n = len(pos_list)
    if n != len(seed_remotes) or sum(unit_counts) != n:
        return None
    rem = len(unit_counts)
    if rem <= 1:
        return 0 if all(sr == 1 for sr in seed_remotes) else sum(
            1 for sr in seed_remotes if sr != 1)
    try:
        xs = [float(p[0]) for p in pos_list]
        ys = [float(p[1]) for p in pos_list]
        ax = "x" if (max(xs) - min(xs)) >= (max(ys) - min(ys)) else "y"
        ot = "y" if ax == "x" else "x"
        items = [{"x": xs[i], "y": ys[i], "id": "a%d" % (i + 1), "_i": i}
                 for i in range(n)]
        srt = sorted(items, key=lambda it: (it[ax], it[ot], it["id"]))
        groups = A._partition(srt, rem, int(math.ceil(n / float(rem))))
        if sorted(len(g) for g in groups) != sorted(unit_counts):
            return None
        zone_of = {}
        for jx, grp in enumerate(groups):
            for it in grp:
                zone_of[it["_i"]] = jx + 1
        return sum(1 for i, sr in enumerate(seed_remotes)
                   if int(sr) != zone_of.get(i))
    except (KeyError, IndexError, ValueError):
        return None
def r1(x): return round(x, 1) if x is not None else None
def r2(x): return round(x, 2) if x is not None else None
port_mw = 10 ** (a.port_dbm / 10)
rows = []; prev_cov = None
def _min_band(rec):
    """Lowest value across a by-band dict, ignoring None entries."""
    vals = [v for v in rec.values() if v is not None]
    return (min(vals) if vals else None)
def _row_once(N, prev_cov, nf):
    """One plate row for N antennas at the current R (global), the downlink
    machinery pmf has always run. `nf` is this pass's resolved system noise
    figure (the funneling term, None with --uplink off or funneling off)."""
    _cv = run(N, a.port_dbm)
    cov_at, covd = _cv[0], _cv[1]
    ul_port = _cv[3] if ULON else None
    # brief 17 CB.5: the stop rules use the lower of the downlink and uplink
    # coverage, read at the same call (the port DL). The bisection below
    # stays a downlink metric (P_min = the lowest per-floor remote DL that
    # still hits the coverage target).
    _ul_port_cov = _min_band(ul_port["cov_by_band"]) if (ul_port is not None
                                                         and ul_port["cov_by_band"]) else None
    cov_stop = (min(cov_at, _ul_port_cov) if (ULON and _ul_port_cov is not None)
                else cov_at)
    P_min = None; at_floor = False
    if cov_at >= a.cov:
        lo, hi = a.port_dbm - a.span, a.port_dbm
        if run(N, lo)[0] >= a.cov:
            # coverage holds at the span floor, so the bisection has nothing to find: P_min is at or
            # below port - span. The old loop walked down to the floor and reported about floor + res
            # as if measured. Report the floor and flag it (ported from romtool-public-safety 120e15c;
            # public-safety also kept a cov_unbounded flag there, superseded by this recorded
            # P_min_at_span_floor field).
            P_min = round(lo, 2); at_floor = True
        else:
            while hi - lo > a.res:
                m = 0.5 * (lo + hi)
                if run(N, m)[0] >= a.cov: hi = m
                else: lo = m
            P_min = round(hi, 2)
    P_mw = 10 ** (P_min / 10) if P_min is not None else None
    gain = None if prev_cov is None else cov_stop - prev_cov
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
    base_conf = k_fit >= 1 and cov_conf is not None and cov_conf >= a.cov
    # the recorded uplink state (brief 17 CB.2/CB.4): the confirm call's
    # engine result when the split held, else the port-DL call's (the row
    # only has one layout there)
    _rec = (run(N, a.port_dbm - loss_db(k_fit)) if k_fit >= 1
            else run(N, a.port_dbm))
    _rec_covd = _rec[1]
    _rec_ul = _rec[3] if ULON else None
    row = {"N": N, "cov_at_port": r1(cov_at), "cov_by_band": {b: r1(v) for b, v in covd.items()},
           "P_min": r2(P_min), "P_min_at_span_floor": at_floor, "P_min_mw": r2(P_mw),
           "headroom_db": r2(a.port_dbm - P_min) if P_min is not None else None,
           "headroom_mw": r2(port_mw - P_mw) if P_min is not None else None,
           "sqft_per_ant": round(sqft / N), "area_ok": a.min_sqft_per_ant <= 0 or sqft / N >= a.min_sqft_per_ant,
           "gain_vs_prev": r1(gain), "five_pct_ok": five,
           "k_fit": k_fit, "loss_db": r2(loss_db(k_fit)) if k_fit else None,
           "delivered_dbm": r2(a.port_dbm - loss_db(k_fit)) if k_fit else None,
           "cov_confirmed": r1(cov_conf), "confirmed": base_conf,
           "cov_next_floor": r1(cov_next), "floors_per_remote": fpr,
           "remotes_bldg": rem_bldg, "ant_bldg": N * a.floors}
    _dl = round(a.port_dbm - loss_db(k_fit), 2) if k_fit else round(a.port_dbm, 2)
    if ULON:
        ulc = (_rec_ul or {}).get("cov_by_band") or {}
        ulpl = (_rec_ul or {}).get("pl_by_band") or {}
        _ulmin = _min_band(ulc)
        m_eff = (None if rem_bldg is None
                 else max(1, -(-rem_bldg // SNS["sectors"])))
        row.update({
            "ul_cov_by_band": ulc,
            "ul_cov_min": _ulmin,
            "ul_max_pl_db": {b: ulpl.get(b) for b in row["cov_by_band"]},
            "system_nf_db": r2(nf) if nf is not None else r2(FIXED_NF),
            "nf_m": m_eff,
            "ul_ok": (None if _ulmin is None else bool(_ulmin >= a.cov - 1e-9))})
        # brief 17 CB.4: the limiting direction on the worst band of the
        # recorded call (the band where the lower of the two coverages sits;
        # ties read downlink, because the uplink is then not the one below)
        _lo = []
        for bid in _rec_covd:
            dl_b = _rec_covd.get(bid); ul_b = ulc.get(bid)
            if dl_b is None:
                continue
            _lo.append((dl_b if ul_b is None else min(dl_b, ul_b), ul_b, dl_b, bid))
        if _lo:
            _lomin, _ulw, _dlw, _wband = min(_lo, key=lambda t: t[0])
            row["limiting"] = ("uplink" if (_ulw is not None and _ulw < _dlw)
                               else "downlink")
        else:
            row["limiting"] = None
        row["confirmed"] = bool(base_conf and row["ul_ok"] is True)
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
                            "ant_xy_px": (POS.get((N, _dl, R, nf))
                                          or POS.get((N, round(a.port_dbm, 2), R, nf)))}
    elif a.seed == "hex":
        # brief 14 Part AR: the same run-DL read for the hex build; the row
        # gains the scale, the fill site count, the number of added sites,
        # the reach list in site order and the s = 1 seed gap.
        _nd = seed_modes.hex_info_at(N, _dl) or seed_modes.hex_info(N)
        if _nd is not None:
            HEXOUT[str(N)] = {"hex_scale": _nd.get("hex_scale"),
                              "hex_fill_sites": _nd.get("hex_fill_sites"),
                              "hex_added": _nd.get("hex_added"),
                              "hex_rule": _nd.get("hex_rule"),
                              "hex_cover_complete": _nd.get("hex_cover_complete"),
                              "seed_ant_xy_px": _nd.get("seed_ant_xy_px"),
                              "reach_m": _nd.get("reach_m"),
                              "seed_gap_pct": _nd.get("seed_gap_pct"),
                              "dl_dbm": _nd.get("dl_dbm"),
                              "ant_xy_px": (POS.get((N, _dl, R, nf))
                                            or POS.get((N, round(a.port_dbm, 2), R, nf)))}
    elif a.seed == "greedy":
        # brief 15 Part AV.9/AZ: the row reads the canonical greedy build (its
        # layout for N is the first N of the design's ordered list; the record
        # is dl-independent by construction and records the build DL). The
        # engine split its own zones (it cannot take the seed's assignment),
        # so the row also carries how many antennas landed in a different
        # zone from the seed's remote numbers.
        _nd = seed_modes.greedy_info(N)
        if _nd is not None:
            _xy = POS.get((N, round(a.port_dbm, 2), R, nf))
            _zc = GCOUNTS.get((N, round(a.port_dbm, 2), R, nf))
            GREEDYL[str(N)] = {
                "r": _nd.get("r"),
                "ant_remotes": _nd.get("ant_remotes"),
                "remotes": _nd.get("remotes"),
                "seed_pred_cov_pct": _nd.get("seed_pred_cov_pct"),
                "seed_pred_cov_by_band": _nd.get("seed_pred_cov_by_band"),
                "strict_cov_pct": _nd.get("strict_cov_pct"),
                "seed_ant_xy_px": _nd.get("seed_ant_xy_px"),
                "cover_idx": _nd.get("cover_idx"),
                "beyond_build": _nd.get("beyond_build"),
                "build_len": _nd.get("build_len"),
                "dl_dbm": _nd.get("dl_dbm"),
                "ant_xy_px": _xy,
                "engine_zone_counts": _zc,
                "zone_mismatch": zone_mismatch(_xy, _zc,
                                               _nd.get("ant_remotes")),
            }
    elif OVL:
        # brief 16 Part BA.10/BF: the row reads the seed's state after the
        # Nth placement (positions and port numbers after any re-place); the
        # engine grouped the antennas by that assignment (Part BB), so the
        # zone mismatch should be zero by construction and is carried for the
        # check; Part BC quantities ride in the seed-side bc / engine-side
        # engine_bc blocks (quantities only, no prices).
        _nd = seed_modes.overlap_info(N)
        if _nd is not None:
            _xy = POS.get((N, round(a.port_dbm, 2), R, nf))
            _zc = GCOUNTS.get((N, round(a.port_dbm, 2), R, nf))
            OVERL[str(N)] = {
                "r": _nd.get("r"),
                "remotes": _nd.get("remotes"),
                "ant_ports": _nd.get("ant_ports"),
                "seed_union_cov_pct": _nd.get("seed_union_cov_pct"),
                "seed_union_passing_pct": _nd.get("seed_union_passing_pct"),
                "unions_by_band": _nd.get("unions_by_band"),
                "overlap_max_pair_pct": _nd.get("overlap_max_pair_pct"),
                "moved": _nd.get("moved"),
                "event": _nd.get("event"),
                "origin": _nd.get("origin"),
                "ports_state": _nd.get("ports_state"),
                "bc": _nd.get("bc"),
                "engine_bc": OQ.get((N, round(a.port_dbm, 2), R, nf)),
                "min_channel_dbm_by_band": CHPB.get((N, round(a.port_dbm, 2), R, nf)),
                "seed_ant_xy_px": _nd.get("seed_ant_xy_px"),
                "dl_dbm": round(a.port_dbm, 2),
                "ant_xy_px": _xy,
                "engine_zone_counts": _zc,
                "zone_mismatch": zone_mismatch(_xy, _zc,
                                               _nd.get("ant_ports")),
            }
    if MINC is not None:  # rows without the floor keep their old keys
        row["min_channel_eirp_dbm"] = r2(CH.get((N, _dl, R, nf)))
        row["channel_ok"] = k_fit >= 1
    if MAXAPP is not None:  # rows without the cap keep their old keys
        _z = ZMAX.get((N, _dl, R, nf))
        row["max_zone_ants"] = _z
        row["ants_per_port"] = (_z * k_fit) if (_z is not None and k_fit) else None
        row["ants_per_port_ok"] = k_fit >= 1
    if _nd is not None and a.seed == "nested":  # nested-only row keys (brief 13 AN.1/AN.8)
        row["circle_r_m"] = _nd.get("circle_r_m")
        row["reach_m"] = _nd.get("reach_m")
        row["nudge_max_m"] = _nd.get("nudge_max_m")
        row["seed_gap_pct"] = _nd.get("seed_gap_pct")
        row["reach_dl_dbm"] = _nd.get("dl_dbm")
    if _nd is not None and a.seed == "hex":  # brief 14 AR.4/AR.6 row keys
        row["hex_scale"] = _nd.get("hex_scale")
        row["hex_fill_sites"] = _nd.get("hex_fill_sites")
        row["hex_added"] = _nd.get("hex_added")
        row["reach_m"] = _nd.get("reach_m")
        row["seed_gap_pct"] = _nd.get("seed_gap_pct")
        row["reach_dl_dbm"] = _nd.get("dl_dbm")
    if AUTO_R: row["remotes_per_floor"] = R
    if a.seed == "greedy" and _nd is not None:  # brief 15 AV.9 row keys
        row["remotes_per_floor"] = R
        row["greedy_r"] = R
        row["greedy_build_antennas"] = _nd.get("build_len")
        row["greedy_beyond_build"] = _nd.get("beyond_build")
        row["seed_pred_cov_pct"] = _nd.get("seed_pred_cov_pct")
        row["zone_mismatch"] = (GREEDYL.get(str(N)) or {}).get("zone_mismatch")
    if OVL and _nd is not None:  # brief 16 BA.10/BF row keys
        row["remotes_per_floor"] = R
        row["overlap_r"] = R
        row["overlap_remotes"] = _nd.get("remotes")
        row["seed_union_cov_pct"] = _nd.get("seed_union_cov_pct")
        row["seed_union_passing_pct"] = _nd.get("seed_union_passing_pct")
        row["overlap_max_pair_pct"] = _nd.get("overlap_max_pair_pct")
        row["overlap_moved"] = _nd.get("moved")
        row["zone_mismatch"] = (OVERL.get(str(N)) or {}).get("zone_mismatch")
        row["min_channel_dbm_by_band"] = (OVERL.get(str(N)) or {}).get(
            "min_channel_dbm_by_band")
        row["bc_ports"] = (((OVERL.get(str(N)) or {}).get("bc") or {})
                           .get("per_port"))
        row["bc_remotes"] = (((OVERL.get(str(N)) or {}).get("bc") or {})
                             .get("per_remote"))
        row["engine_bc"] = (OVERL.get(str(N)) or {}).get("engine_bc")
    if R > 1 or AUTO_R:  # fixed R = 1 rows keep their old keys
        row["remotes_on_floor"] = REM.get((N, _dl, R, nf))
    return row, cov_stop


def eval_N(N, prev_cov):
    """One plate row for N antennas at the current R (global). With --uplink
    on the row runs again at its own funneling noise figure whenever the
    row's structure moves M (brief 17 Part CA.2: M is the row's
    remotes_bldg over --sectors, at most ceil(remotes_bldg / sectors)): the
    first pass starts at the previous recorded row's M so a stationary
    design is one pass; the loop stops when M holds, is undefined (a row
    with no confirmed split keeps the NF it ran with), repeats (a cycle) or
    the pass cap is reached (3)."""
    if not ULON:
        return _row_once(N, prev_cov, None)
    seen = set()
    m = WARM_M["m"] if WARM_M["have"] else 1
    nf = nf_for_m(m)
    passes = 0
    while True:
        passes += 1
        NF_STATE["nf"] = nf
        NF_STATE["m"] = m
        row, cov_stop = _row_once(N, prev_cov, nf)
        ROW_NF[str(N)] = nf
        ROW_M[str(N)] = row.get("nf_m")
        m_new = row.get("nf_m")
        if (m_new is None or m_new == m or m_new in seen or passes >= 3):
            break
        seen.add(m); m = m_new; nf = nf_for_m(m)
    row["nf_passes"] = passes
    if row.get("remotes_bldg") is not None and row.get("nf_m") is not None:
        WARM_M["m"] = row["nf_m"]; WARM_M["have"] = True
    return row, cov_stop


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
        elif GREEDY:
            # brief 15 Part AV.9: R comes from the seed (the number of remotes
            # among the first N antennas of its build; no auto-remote loop).
            # The very first engine call builds the seed's design, so the
            # first row may carry R = 1 from before the build existed; that
            # row is re-evaluated at the seed's own R.
            R = seed_modes.greedy_R(N)
            row, cov_at = eval_N(N, prev_cov)
            tR = seed_modes.greedy_R(N)
            if tR != R:
                R = tR
                row, cov_at = eval_N(N, prev_cov)
        elif OVL:
            # brief 16 Part BA.10: R comes from the seed (the number of ports
            # among the state-N antennas; no auto-remote loop), rows do not
            # run past the build length, and the first engine call builds the
            # seed's design, so the first row may carry R = 1 from before the
            # build existed and is re-evaluated at the seed's own R.
            _bl = seed_modes.overlap_build_len()
            if _bl and N > _bl:
                break
            R = seed_modes.overlap_R(N)
            row, cov_at = eval_N(N, prev_cov)
            tR = seed_modes.overlap_R(N)
            if tR != R:
                R = tR
                row, cov_at = eval_N(N, prev_cov)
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
        if a.seed == "hex":     # brief 14: partial hex builds for a failed run
            _out["hex_layouts"] = HEXOUT
        if GREEDY:              # brief 15: the seed build and row records of a failed run
            _out["greedy_build"] = seed_modes.greedy_design_record()
            _out["greedy_layouts"] = GREEDYL
        if OVL:                 # brief 16: partial seed states of a failed run
            _out["overlap_build"] = seed_modes.overlap_design_record()
            _out["overlap_layouts"] = OVERL
            _out["overlap_opts"] = seed_modes.OVERLAP_OPTS
            _out["overlap_cache"] = seed_modes.overlap_cache_info()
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
    if ULON and not r.get("confirmed"): continue  # brief 17 CB.5: the design's base and advance need ul_ok too
    if d is None:
        d = r  # first N with coverage and area is the base
    elif a.advance == "off":
        break  # owner 2026-11-28: the PS plate is the coverage minimum at
               # the search floor; the ROI advance is carrier behavior only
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
    _nf_d = ROW_NF.get(str(d["N"])) if ULON else None
    xy = (POS.get((d["N"], round(dl, 2), rd, _nf_d))
          or POS.get((d["N"], round(a.port_dbm, 2), rd, _nf_d)))
    _drow = next((r for r in rows if r["N"] == d["N"]), None)
    out = {"N": d["N"], "delivered_dbm": r2(dl) if d["k_fit"] else None,
           "k_fit": d["k_fit"], "ant_xy_px": xy}
    if _drow is not None and ULON:
        out.update({"ul_cov_min": _drow.get("ul_cov_min"), "system_nf_db": _drow.get("system_nf_db"),
                    "nf_m": _drow.get("nf_m"), "ul_ok": _drow.get("ul_ok"),
                    "limiting": _drow.get("limiting")})
    if R > 1 or AUTO_R or GREEDY or OVL: out["remotes_per_floor"] = rd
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
            "remotes_per_floor": ("from-seed" if (GREEDY or OVL)
                                  else ("auto" if AUTO_R else R)),
            "rmax": a.rmax, "min_channel_dbm": MINC, "max_ants_per_port": MAXAPP, "stop_rule": a.stop_rule, "sqft_source": SQFT_SRC, "design_antennas": design_antennas(),
            "rows": rows, "design_N": d["N"] if d else None, "design_k_fit": d["k_fit"] if d else None,
            "design_meets_target": bool(d["confirmed"]) if d else None}
    if ULON:  # brief 17: the uplink run's config values and how the NF is built
        outj["uplink"] = {
            "mode": "on", "sectors": SNS["sectors"], "funneling": FUNNEL,
            "remote_nf_db": REMOTE_NF, "remote_nf_db_grade": REMOTE_NF_GRADE,
            "remote_nf_db_ref": REMOTE_NF_REF,
            "funneling_grade": FUNNEL_GRADE, "funneling_ref": FUNNEL_REF,
            "system_noise_figure_db_fixed": FIXED_NF,
            "system_noise_figure_db_fixed_grade": FIXED_NF_GRADE,
            "system_noise_figure_db_fixed_ref": FIXED_NF_REF,
            "nf_basis": ("uplink.remote_nf_db + 10*log10(M) per row (brief 17 "
                         "CA.2); M = max(1, ceil(row remotes_bldg / sectors)); "
                         "rows whose machinery gives no confirmed split record "
                         "nf_m None and keep the NF they ran with"),
            "oem": a.oem}
    if a.seed == "nested":  # brief 13: the nested knobs are recorded where they apply
        outj["nudge"] = a.nudge
        outj["nested_layouts"] = NEST
    if a.seed == "hex":  # brief 14: the hex builds and the AR.2 cache settings
        outj["hex_layouts"] = HEXOUT
        outj["hex_cache"] = seed_modes.hex_cache_info()
    if GREEDY:  # brief 15: the seed design, the per-N records and the cache settings
        outj["greedy_build"] = seed_modes.greedy_design_record()
        outj["greedy_layouts"] = GREEDYL
        outj["greedy_cache"] = seed_modes.greedy_cache_info()
    if OVL:  # brief 16: the seed design, the state records, opts and cache settings
        outj["overlap_target"] = a.overlap_target
        outj["overlap_target_ref"] = seed_modes.OVERLAP_OPTS.get("overlap_target_ref")
        outj["overlap_build"] = seed_modes.overlap_design_record()
        outj["overlap_layouts"] = OVERL
        outj["overlap_opts"] = seed_modes.OVERLAP_OPTS
        outj["overlap_cache"] = seed_modes.overlap_cache_info()
    json.dump(outj, open(a.out, "w"), indent=1)
