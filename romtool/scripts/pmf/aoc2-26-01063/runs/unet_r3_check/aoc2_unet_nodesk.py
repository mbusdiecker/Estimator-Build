"""Erase workstation desk spines from the UNet R3 floor 2 walls (Matt 2026-12-11: his
iBwave walls have no desks), then rerun A-57 alone, reflgain off, same flags as
runs/run_ibwave_f2_a57.py. Stands in for a person erasing desks at the wall checkpoint.

Desk rule: a diagonal piece (more than 5 deg off both axes) is a desk spine. Short
orthogonal pieces (under SHORT_M) that touch an erased piece are erased too, repeated
until nothing changes, so the spine stems and end panels go with the diagonals.
argv: runs_dir"""
import json, math, os, sys, copy
RUNS = sys.argv[1]
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, RUNS)
import run_ibwave_f2_a57 as R

SHORT_M = 2.5
TOUCH_M = 0.4
u = json.load(open(os.path.join(HERE, "aoc2_f2_walls_unet.json")))
ppm = float(u["ppm"])
W = u["walls"]


def diag(w):
    a = math.degrees(math.atan2(w["y2"] - w["y1"], w["x2"] - w["x1"])) % 90
    return 5 <= a <= 85


def length_m(w):
    return math.hypot(w["x2"] - w["x1"], w["y2"] - w["y1"]) / ppm


def seg_dist(p, w):
    x, y = p
    ax, ay, bx, by = w["x1"], w["y1"], w["x2"], w["y2"]
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0 if L2 == 0 else max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / L2))
    return math.hypot(x - ax - t * dx, y - ay - t * dy) / ppm


gone = {i for i, w in enumerate(W) if diag(w)}
changed = True
while changed:
    changed = False
    for i, w in enumerate(W):
        if i in gone or length_m(w) >= SHORT_M:
            continue
        ends = [(w["x1"], w["y1"]), (w["x2"], w["y2"])]
        if any(seg_dist(e, W[j]) <= TOUCH_M for j in gone for e in ends):
            gone.add(i)
            changed = True
keep = [w for i, w in enumerate(W) if i not in gone]
f = copy.deepcopy(u)
f["walls"] = keep
f["walls_ref"] += "; desks erased by aoc2_unet_nodesk.py"
p = os.path.join(HERE, "aoc2_f2_unet_nodesk.json")
json.dump(f, open(p, "w"))
tot = sum(length_m(w) for w in keep)
print("erased %d of %d pieces, kept %d (%.1f m)" % (len(gone), len(W), len(keep), tot))

from PIL import Image, ImageDraw
k = 5.0
im = Image.new("RGB", (int(f["w_px"] * k) + 40, int(f["h_px"] * k) + 40), "white")
d = ImageDraw.Draw(im)
for i, w in enumerate(W):
    d.line([(w["x1"] * k + 20, w["y1"] * k + 20), (w["x2"] * k + 20, w["y2"] * k + 20)],
           fill=(200, 200, 200) if i in gone else (220, 0, 0), width=2)
im.save(os.path.join(HERE, "aoc2_f2_unet_nodesk_overlay.png"))

sc = json.load(open(R.SURECALL_RUN))
port = float(sc["port_dbm"])
jumper = float(R.load_config(path=R.CONFIG_OFF)["branch_hardware"]["jumper"]["loss_db"])
out = {"erased": len(gone), "kept": len(keep), "kept_m": round(tot, 1), "runs": {}}
r = R.run_one_floor(p, R.A57_OLD_PX, R.CONFIG_OFF, "unet_nodesk", "reflgain_off", port, jumper)
out["runs"]["unet_nodesk_drywall"] = r
fc = copy.deepcopy(f)
for w in fc["walls"]:
    if w.get("unet_concrete"):
        w["material"] = "concrete"
pc = os.path.join(HERE, "aoc2_f2_unet_nodesk_concrete.json")
json.dump(fc, open(pc, "w"))
out["runs"]["unet_nodesk_cores_concrete"] = R.run_one_floor(
    pc, R.A57_OLD_PX, R.CONFIG_OFF, "unet_nodesk_conc", "reflgain_off", port, jumper)
json.dump(out, open(os.path.join(HERE, "aoc2_unet_nodesk_engine.json"), "w"), indent=1)
