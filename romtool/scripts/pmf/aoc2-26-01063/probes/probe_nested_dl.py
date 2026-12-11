"""probe_nested_dl.py: the brief 13 reach probe (review fix 3).

Cause of the 0.0 m reach the earlier probe saw at a fixed -43 dBm: -43 dBm is
the pmf bisection FLOOR (port 17 - span 60), about 60 dB below the run DL pmf
gives each N. At that DL no coverage grid point meets the composite threshold
(thr -103 - offset (-30.8) + margin 6 -> composite -66.2 dBm) at the per-antenna
EIRP the chain solve delivers for N antennas, so the reach meeting set is
empty and the reach is 0 by definition; the seed then stops growing instead of
raising (the earlier circle seed raised). spread "coverage" at the same probe
was 0.2-0.7 percent, i.e. also nothing; nothing was wrong with the engine.

This probe therefore drives the engine at the DL basis pmf gives each N (the
port DL and, for contrast, one split-loss DL), not a fixed probe DL, and
prints the seed's reach stats per antenna. It writes probe_nested_dl.json
next to itself.

Usage (from this folder, ROMTOOL_CONFIG at the runs folder temp config):
  uv run --no-project --with pillow --with numpy python -I probes/probe_nested_dl.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))              # probes
AO = os.path.dirname(HERE)                                     # aoc2-26-01063
RUNS = os.path.join(AO, "runs")
PMF_DIR = os.path.dirname(AO)                                  # scripts/pmf
ROOT = os.path.dirname(PMF_DIR)                                # worktree root
for p in (ROOT, PMF_DIR, AO):
    if p not in sys.path:
        sys.path.insert(0, p)
import seed_modes
from romtool import autoplace as A
from romtool.autoplace import AutoplaceError, autoplace_floor
from romtool.config import load_config

os.environ.pop("PYTHONPATH", None)
os.environ["ROMTOOL_CONFIG"] = os.path.join(RUNS, "config.json")
cfg = load_config()
cfg["wall_materials"]["drywall"]["loss_db"] = -1
cfg.setdefault("propagation", {})
cfg["propagation"]["walls_drawn_model"] = "multiwall_free_space"
cfg["propagation"]["physics_fold_env_n"] = False
floor_src = json.load(open(os.path.join(AO, "aoc2_f2_walls.json")))
sig = json.load(open(os.path.join(RUNS, "pmf_signalmax_f2.json")))
parts = sig.get("parts") or {}
bl = sig.get("branch_losses") or {}
branch = {}
if isinstance(bl, dict):
    for k in ("connectors", "jumpers", "diplexers"):
        if bl.get(k) is not None:
            branch[k] = bl[k]
REQ = {"bands": sig["bands"], "threshold_dbm": -103.0,
       "coverage_target_pct": 95.0, "rsrp_offset_db": -30.8, "step_px": 4,
       "branch_losses": branch or True, "system_type": "cellular",
       "antenna_id": "westell_cs03_022_822",
       "remotes": {"count": 1, "max_dl_out_dbm": 17.0,
                   "dl_gain_db": 60.0, "operators": 3.0}}
if parts.get("branch_cable_id"):
    REQ["branch_cable_id"] = parts["branch_cable_id"]
if parts.get("splitter_family"):
    REQ["splitter_family"] = parts["splitter_family"]
# the DL bases: the port DL the run gives every N (17 dBm), and the split-loss
# DL the signalmax design confirms at when the port feeds more than one floor
# (port minus the k=2 splitter tree + riser, from the brief 11 signalmax run)
DL_CASES = [("port_17", 17.0), ("port_minus_split", 17.0 - 4.07), ("bisect_floor", -43.0)]
A._Planner.prune = lambda self: None
A._Planner.fill = lambda self: False
out = {}
for N in (1, 4, 12, 49):
    for tag, dl in DL_CASES:
        model = {"environment": "office", "building_type": "hotel_residential",
                 "floors": [json.loads(json.dumps(floor_src))]}
        seed_modes.NE[0] = N
        seed_modes.NUDGE[0] = "off"
        seed_modes.reset_nested_info()
        req = dict(REQ)
        req["remotes"] = dict(REQ["remotes"], max_dl_out_dbm=dl)
        A._Planner.seed = seed_modes.seed_nested
        try:
            r = autoplace_floor(model, cfg, floor_src["id"], req)
            meta = seed_modes.nested_info(N) or {}
            reach = meta.get("reach_m") or []
            out["N%d_%s" % (N, tag)] = {
                "dl_dbm": dl, "ok": True,
                "n_ants": len(r.get("antennas") or []),
                "reach_min": min(reach) if reach else None,
                "reach_med": (sorted(reach)[len(reach) // 2] if reach else None),
                "reach_max": max(reach) if reach else None,
                "seed_gap_pct": meta.get("seed_gap_pct")}
            print("N=%2d %-17s dl=%6.2f  reach min/med/max = %.2f / %.2f / %.2f  "
                  "ants=%d  gap=%.1f%%"
                  % (N, tag, dl, min(reach), sorted(reach)[len(reach) // 2],
                     max(reach), meta.get("grid_n") and len(reach),
                     meta.get("seed_gap_pct") or -1.0), flush=True)
        except AutoplaceError as exc:
            out["N%d_%s" % (N, tag)] = {"dl_dbm": dl, "ok": False, "error": str(exc)}
            print("N=%2d %-17s dl=%6.2f  AutoplaceError: %s" % (N, tag, dl, exc),
                  flush=True)
with open(os.path.join(HERE, "probe_nested_dl.json"), "w") as fh:
    json.dump({"dl_bases": {t: d for t, d in DL_CASES}, "results": out}, fh, indent=1)
print("probe_nested_dl: written probes/probe_nested_dl.json", flush=True)
