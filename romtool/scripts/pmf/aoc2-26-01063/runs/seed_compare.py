"""seed_compare.py: even seed vs spread seed at N=12 on aoc2_f2_walls.json.
Draws runs/seed_compare_f2.png: even-seed antennas (cyan) sit on the floor's
mid-height line and snap to the outline edge where the line leaves the Z;
spread antennas (ANS orange) cover both wings and the connector."""
import os, sys, json
HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(AO)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "scripts", "pmf"))
os.environ.setdefault("ROMTOOL_CONFIG", os.path.join(HERE, "config.json"))
import seed_modes
from romtool.autoplace import _Planner, autoplace_floor
from romtool.config import load_config
from PIL import Image, ImageDraw

cfg = load_config()
cfg["wall_materials"]["drywall"]["loss_db"] = -1
cfg.setdefault("propagation", {})["walls_drawn_model"] = "multiwall_free_space"
cfg["propagation"]["physics_fold_env_n"] = False
floor = json.load(open(os.path.join(AO, "aoc2_f2_walls.json")))
model = {"environment": "office", "building_type": "hotel_residential", "floors": [floor]}
req = {"bands": ["B66_2100"], "threshold_dbm": -103.0, "coverage_target_pct": 95.0,
       "rsrp_offset_db": -30.8, "step_px": 4, "max_antennas": 12, "system_type": "cellular",
       "antenna_id": "westell_cs03_022_822",
       "remotes": {"count": 1, "max_dl_out_dbm": 16.0, "dl_gain_db": 60.0, "operators": 3}}
_Planner.prune = lambda self: None
_Planner.fill = lambda self: False

def run(seed, N):
    seed_modes.NE[0] = N
    _Planner.seed = seed
    r = autoplace_floor(model, cfg, floor["id"], dict(req, max_antennas=N))
    return [(a["x_px"], a["y_px"]) for a in r["antennas"]]

even = run(seed_modes.seed_even, 12)
spread = run(seed_modes.seed_spread, 12)
S = 4; W, H = int(floor["w_px"]), int(floor["h_px"])
img = Image.new("RGB", (W*S+16, H*S+16), "white")
d = ImageDraw.Draw(img)
ox = oy = 8
d.line([(ox+p[0]*S, oy+p[1]*S) for p in floor["outline"]], fill=(60,60,60), width=3)
for w in floor["walls"]:
    d.line([ox+w["x1"]*S, oy+w["y1"]*S, ox+w["x2"]*S, oy+w["y2"]*S], fill=(150,150,150), width=1)
for x, y in even:
    cx, cy = ox+x*S, oy+y*S; r = 6
    d.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(5,205,251), outline=(10,110,140), width=2)  # ANS cyan
for x, y in spread:
    cx, cy = ox+x*S, oy+y*S; r = 6
    d.ellipse([cx-10, cy-10, cx+2, cy+2], fill=(243,125,40), outline=(170,70,10), width=2)  # ANS orange
d.text((ox, H*S+14), "cyan = seed even (N=12, one mid-height row); orange = seed spread (N=12); circles offset for visibility", fill=(20,20,20))
img.save(os.path.join(HERE, "seed_compare_f2.png"))
print("even:", even)
print("spread:", spread)
print("written runs/seed_compare_f2.png")
