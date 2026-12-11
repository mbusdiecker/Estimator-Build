"""probe_nested_hist.py: outer-loop history for the low-DL probes (brief 13).

Prints autoplace's per-iteration records (e_plan, seed count, met) for the
spread and nested seeds at the bisection floor probe (port 17 - span 60 =
-43 dBm) on AOC2 f2, N = 2 and 49, so the min-radius raise the nested seed
hits can be compared with the spread run that completes. One fresh model copy
per call so no run inherits another's elements.
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
PMF_DIR = os.path.dirname(AO)
ROOT = os.path.dirname(PMF_DIR)
for p in (ROOT, PMF_DIR, AO):
    if p not in sys.path:
        sys.path.insert(0, p)
import seed_modes
from romtool import autoplace as A
from romtool.autoplace import AutoplaceError, autoplace_floor
from romtool.config import load_config

os.environ.pop("PYTHONSEED", None)
os.environ.pop("PYTHONPATH", None)
os.environ["ROMTOOL_CONFIG"] = os.path.join(HERE, "config.json")
cfg = load_config()
cfg["wall_materials"]["drywall"]["loss_db"] = -1
cfg.setdefault("propagation", {})
cfg["propagation"]["walls_drawn_model"] = "multiwall_free_space"
cfg["propagation"]["physics_fold_env_n"] = False
floor_src = json.load(open(os.path.join(AO, "aoc2_f2_walls.json")))
sig = json.load(open(os.path.join(HERE, "pmf_signalmax_f2.json")))
parts = sig.get("parts") or {}
bl = sig.get("branch_losses") or {}
branch = {}
if isinstance(bl, dict):
    for k in ("connectors", "jumpers", "diplexers"):
        if bl.get(k) is not None:
            branch[k] = bl[k]
REQ = {"bands": ["B12_700", "B5_850", "B2_1900", "B66_2100"], "threshold_dbm": -103.0,
       "coverage_target_pct": 95.0, "rsrp_offset_db": -30.8, "step_px": 4,
       "branch_losses": branch or True, "system_type": "cellular",
       "antenna_id": "westell_cs03_022_822",
       "remotes": {"count": 1, "max_dl_out_dbm": -43.0, "dl_gain_db": 60.0, "operators": 3.0}}
if parts.get("branch_cable_id"):
    REQ["branch_cable_id"] = parts["branch_cable_id"]
if parts.get("splitter_family"):
    REQ["splitter_family"] = parts["splitter_family"]
A._Planner.prune = lambda self: None
for N in (2, 49):
    for tag, fn in (("spread", seed_modes.seed_spread),
                    ("nested", seed_modes.seed_nested)):
        model = {"environment": "office", "building_type": "hotel_residential",
                 "floors": [copy.deepcopy(floor_src)]}
        seed_modes.NE[0] = N
        seed_modes.NUDGE[0] = "off"
        seed_modes.reset_nested_info()
        A._Planner.seed = fn
        try:
            r = autoplace_floor(model, cfg, floor_src["id"], dict(REQ))
            hist = (r.get("iterations") or {}).get("history") or []
            eirp = (r.get("planning_eirp_dbm") or {})
            print("N=%d %-7s OK plan_eirp=%s history=%s"
                  % (N, tag, json.dumps(eirp), json.dumps(hist)[:1400]), flush=True)
        except AutoplaceError as exc:
            print("N=%d %-7s RAISE: %s" % (N, tag, exc), flush=True)
