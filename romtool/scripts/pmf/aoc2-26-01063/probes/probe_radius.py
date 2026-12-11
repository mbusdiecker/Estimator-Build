"""probe_radius.py: print the planner's own radius at the first seed call for
the (N, -43 dBm) floor probe on AOC2 f2 (brief 13 exposure diagnosis)."""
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
from romtool.autoplace import autoplace_floor
from romtool.config import load_config

os.environ.pop("PYTHONPATH", None)
os.environ["ROMTOOL_CONFIG"] = os.path.join(HERE, "config.json")
cfg = load_config()
cfg["wall_materials"]["drywall"]["loss_db"] = -1
cfg.setdefault("propagation", {})
cfg["propagation"]["walls_drawn_model"] = "multiwall_free_space"
cfg["propagation"]["physics_fold_env_n"] = False
floor_src = json.load(open(os.path.join(AO, "aoc2_f2_walls.json")))
sig = json.load(open(os.path.join(HERE, "pmf_signalmax_f2.json")))
REQ = {"bands": ["B12_700", "B5_850", "B2_1900", "B66_2100"], "threshold_dbm": -103.0,
       "coverage_target_pct": 95.0, "rsrp_offset_db": -30.8, "step_px": 4,
       "max_antennas": 49, "branch_losses": True, "system_type": "cellular",
       "antenna_id": "westell_cs03_022_822",
       "remotes": {"count": 1, "max_dl_out_dbm": -43.0, "dl_gain_db": 60.0, "operators": 3.0}}

orig = A._Planner.seed_spread if hasattr(A._Planner, "seed_spread") else None


def probe_seed(self):
    print("PLANNER: radius_m=%r min_radius_m=%r dv=%r" % (
        self.radius_m, self.min_radius_m,
        {bid: getattr(b, "dv_max", None) for bid, b in self.bands.items()}), flush=True)
    print("PLANNER: eirp=%r thr=%r n=%r clutter=%r" % (
        json.dumps(self.eirp),
        {r.band: round(r.thr_dbm, 3) for r in self.reqs},
        {bid: b.n for bid, b in self.bands.items()},
        {bid: b.clutter for bid, b in self.bands.items()}), flush=True)
    b66 = self.bands["B66_2100"]
    e = self.eirp["B66_2100"]
    thr = [r.thr_dbm for r in self.reqs if r.band == "B66_2100"][0]
    print("PLANNER: B66 radius at eirp: %r (radius_m(68...))" % b66.radius_m(e, thr, dv=b66.dv_max))
    print("PLANNER: B66 level(d): at 0.01: %.3f, 1 m: %.3f, 10 m: %.3f" % (
        b66.const20 * 0 if False else b66.radius_m(e, thr, dv=b66.dv_max), 0.0, 0.0))
    import seed_modes as sm
    return sm.seed_spread(self)


A._Planner.seed = probe_seed
A._Planner.prune = lambda self: None
model = {"environment": "office", "building_type": "hotel_residential",
         "floors": [copy.deepcopy(floor_src)]}
try:
    r = autoplace_floor(model, cfg, floor_src["id"], dict(REQ))
    print("probe_radius: completed; antennas=%d" % (r.get("antenna_count") or 0), flush=True)
    b66 = None
    for a in (r.get("antennas") or [])[:3]:
        print("ant eirp example:", a.get("eirp_dbm"), flush=True)
except Exception as exc:  # noqa: BLE001
    print("probe_radius: %s: %s" % (type(exc).__name__, exc), flush=True)
