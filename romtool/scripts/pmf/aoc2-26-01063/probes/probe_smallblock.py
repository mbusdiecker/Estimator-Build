"""probe_smallblock.py: find a wall-block fixture where the AO test's claim is
observable: both halves populated at the tested N, open-half reaches larger
than walled-half reaches at the same antenna count, open-half spacing wider.
Iterates N for the small floor + concrete screen."""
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
os.environ.pop("ROMTOOL_SEED_DEBUG", None)

CONCRETE = "concrete"
OUT = [[8.0, 8.0], [122.0, 8.0], [122.0, 56.0], [8.0, 56.0]]
WALLS = [{"x1": 84.0, "y1": 8.0, "x2": 84.0, "y2": 56.0, "material": CONCRETE},
         {"x1": 101.0, "y1": 8.0, "x2": 101.0, "y2": 56.0, "material": CONCRETE},
         {"x1": 84.0, "y1": 32.0, "x2": 101.0, "y2": 32.0, "material": CONCRETE}]


def run(N):
    floor = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0, "w_px": 130,
             "h_px": 64, "walls": list(WALLS), "elements": [],
             "system_type": "cellular",
             "outline": [[float(x), float(y)] for x, y in OUT]}
    model = {"environment": "office", "building_type": "office", "floors": [floor]}
    req = {"bands": ["B2_1900"], "threshold_dbm": -38.0,
           "source": {"subtype": "direct", "injection_dbm": 15.0},
           "repeater": {"max_dl_out_dbm": 30.0}, "step_px": 2, "max_antennas": N,
           "nfpa": False, "coverage_target_pct": 98.0}
    seed_modes.NE[0] = N
    seed_modes.NUDGE[0] = "off"
    seed_modes.reset_nested_info()
    A._Planner.seed = seed_modes.seed_nested
    A._Planner.fill = lambda self: False
    A._Planner.prune = lambda self: None
    r = autoplace_floor(model, load_config(), "f1", req)
    meta = seed_modes.nested_info(N) or {}
    xy = np.asarray(meta.get("seed_ant_xy_px") or [], dtype=float)
    reach = np.asarray(meta.get("reach_m") or [], dtype=float)
    open_m = xy[:, 0] < 76.0
    walled_m = ~open_m & (xy[:, 0] >= 88.0)
    mid = ~open_m & ~walled_m
    print("N=%d ants=%d" % (N, len(xy)), flush=True)
    for (x, y), rm in zip(xy, reach):
        side = "O" if x < 76 else ("W" if x >= 88 else "m")
        print("  %s (%6.1f, %5.1f) reach %.2f" % (side, x, y, rm), flush=True)
    if open_m.sum() and len(reach):
        print("  reach open %.2f..%.2f (n=%d)  walled %s (n=%d)  mid n=%d reach %.2f..%.2f"
              % (reach[open_m].min(), reach[open_m].max(), int(open_m.sum()),
                 ("%.2f..%.2f" % (reach[walled_m].min(), reach[walled_m].max()))
                 if walled_m.sum() else "none", int(walled_m.sum()), int(mid.sum()),
                 reach[mid].min() if mid.sum() else -1,
                 reach[mid].max() if mid.sum() else -1), flush=True)
    if open_m.sum() >= 2:
        pts = xy[open_m] * 0.1
        if len(pts) >= 2:
            d = np.hypot(pts[:, 0][:, None] - pts[:, 0][None, :],
                         pts[:, 1][:, None] - pts[:, 1][None, :])
            d += np.eye(len(pts)) * 1e9
            print("  open nn median %.2f m" % float(np.median(
                [d[k][d[k] < 1e8].min() for k in range(len(d))])), flush=True)


for n in (10, 12, 14, 16):
    run(n)
