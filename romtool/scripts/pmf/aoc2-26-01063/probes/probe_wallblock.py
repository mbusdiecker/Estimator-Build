"""probe_wallblock.py: reproduce the wall-block AO test layout and print the
per-step choices (brief 13 review fix follow-up): candidate counts, fallbacks,
reaches and nearest-neighbour spacing by half."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
RUNS = os.path.join(AO, "runs")
PMF_DIR = os.path.dirname(AO)
ROOT = os.path.dirname(PMF_DIR)
for p in (ROOT, PMF_DIR, AO):
    if p not in sys.path:
        sys.path.insert(0, p)
import numpy as np
import seed_modes
from romtool import autoplace as A
from romtool.autoplace import autoplace_floor
from romtool.config import load_config

os.environ.pop("PYTHONPATH", None)
os.environ.pop("ROMTOOL_CONFIG", None)
os.environ["ROMTOOL_SEED_DEBUG"] = "1"

WALL_BLOCK = [{"x1": 200.0, "y1": 10.0, "x2": 200.0, "y2": 70.0, "material": "concrete"},
              {"x1": 230.0, "y1": 10.0, "x2": 230.0, "y2": 70.0, "material": "concrete"},
              {"x1": 260.0, "y1": 10.0, "x2": 260.0, "y2": 70.0, "material": "concrete"},
              {"x1": 200.0, "y1": 30.0, "x2": 260.0, "y2": 30.0, "material": "concrete"},
              {"x1": 200.0, "y1": 50.0, "x2": 260.0, "y2": 50.0, "material": "concrete"}]
ENGINE_OUTLINE = [[15.0, 8.0], [285.0, 8.0], [285.0, 72.0], [15.0, 72.0]]
floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0, "w_px": 300,
         "h_px": 80, "walls": list(WALL_BLOCK), "elements": [],
         "system_type": "cellular",
         "outline": [[float(x), float(y)] for x, y in ENGINE_OUTLINE]}
model = {"environment": "office", "building_type": "office", "floors": [floor]}
req = {"bands": ["B2_1900"], "threshold_dbm": -38.0,
       "source": {"subtype": "direct", "injection_dbm": 15.0},
       "repeater": {"max_dl_out_dbm": 30.0}, "step_px": 2, "max_antennas": 36,
       "nfpa": False, "coverage_target_pct": 98.0}
seed_modes.NE[0] = 36
seed_modes.NUDGE[0] = "off"
A._Planner.seed = seed_modes.seed_nested
A._Planner.fill = lambda self: False
A._Planner.prune = lambda self: None
r = autoplace_floor(model, load_config(), "f1", req)
meta = seed_modes.nested_info(36) or {}
xy = np.asarray(meta.get("seed_ant_xy_px"), dtype=float)
reach = np.asarray(meta.get("reach_m"), dtype=float)
print("positions/reach:", flush=True)
for (x, y), rm in zip(xy, reach):
    print("  (%7.1f, %6.1f) px  reach %.2f m" % (x, y, rm), flush=True)
seqs = list(seed_modes._SEQS.values())
if seqs:
    for tr in seqs[-1].reach and [] and []:
        pass
open_m = xy[:, 0] < 165.0
walled_m = ~open_m & (xy[:, 0] >= 195.0)


def nn_span(mask):
    pts = xy[mask] * 0.1
    if mask.sum() < 2:
        return None
    d = np.hypot(pts[:, 0][:, None] - pts[:, 0][None, :],
                 pts[:, 1][:, None] - pts[:, 1][None, :])
    d += np.eye(mask.sum()) * 1e9
    return float(np.median([d[k][d[k] < 1e8].min() for k in range(len(d))]))


print("open nn median %s m, walled nn median %s m" % (nn_span(open_m), nn_span(walled_m)),
      flush=True)
