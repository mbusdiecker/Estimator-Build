"""Trace AOC2 floor 2 plan PDF with UNet R3, write walls in the old traced floor's px frame.
argv: romtool_dir (publicsafety), pmf_dir (aoc2 folder in physics-ul), out_json
"""
import json, sys, os, math
ROMTOOL, PMF, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, ROMTOOL)
import numpy as np
import pymupdf
from romtool.config import load_config
from romtool import unet_walls

JOBS = r"C:\Users\MattBusdiecker\Documents\Jobs\26-01063 Comnet GM Financial AOC\AOC2"
F2 = {"file": "AOC2-02-GMF_Roten_IT.pdf", "s": 0.1893, "corner": (275.1, 114.1)}
F3 = {"s": 0.1276, "corner": (411.5, 98.2)}
OUTLINE_F3_PT = [(398.0, 83.1), (1172.9, 83.1), (1172.9, 366.0), (823.9, 366.0),
                 (823.9, 719.5), (49.2, 719.5), (49.2, 437.9), (398.0, 437.9)]

old = json.load(open(os.path.join(PMF, "aoc2_f2_walls.json")))
ppm = float(old["ppm"])
out_rel = [((x - F3["corner"][0]) * F3["s"], (y - F3["corner"][1]) * F3["s"]) for x, y in OUTLINE_F3_PT]
ox, oy = min(p[0] for p in out_rel), min(p[1] for p in out_rel)
# old floor px = (m_rel - ox - mx)*ppm ; recover mx,my from outline point 0
mx = (out_rel[0][0] - ox) - old["outline"][0][0] / ppm
my = (out_rel[0][1] - oy) - old["outline"][0][1] / ppm
chk = [[round(((x - ox) - mx) * ppm, 1), round(((y - oy) - my) * ppm, 1)] for x, y in out_rel]
print("outline frame check, max diff px:",
      max(abs(a - b) for p, q in zip(chk, old["outline"]) for a, b in zip(p, q)))

pg = pymupdf.open(os.path.join(JOBS, F2["file"]))[0]
W_pt, H_pt = pg.rect.width, pg.rect.height
zoom = 7000.0 / max(W_pt, H_pt)
pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
img = np.ascontiguousarray(np.rot90(img, 1))  # rotated pt: (x,y) -> (y, W - x)
h, w = img.shape
print("page pt %.1f x %.1f, zoom %.4f, image %d x %d" % (W_pt, H_pt, zoom, w, h))


def m_to_px(xm, ym):  # metres rel to F2 corner frame -> rotated image px
    return [(xm / F2["s"] + F2["corner"][0]) * zoom, (ym / F2["s"] + F2["corner"][1]) * zoom]


def px_to_floor(x, y):
    xm = (x / zoom - F2["corner"][0]) * F2["s"]
    ym = (y / zoom - F2["corner"][1]) * F2["s"]
    return ((xm - ox) - mx) * ppm, ((ym - oy) - my) * ppm


outline_px = [m_to_px(x, y) for x, y in out_rel]
cfg = load_config()
res = unet_walls.trace_walls(img.tobytes(), w, h, outline_px, cfg)
print("stats", json.dumps(res["stats"]))
walls = []
tot = 0.0
for wl in res["walls"]:
    x1, y1 = px_to_floor(wl["x1"], wl["y1"])
    x2, y2 = px_to_floor(wl["x2"], wl["y2"])
    tot += math.hypot(x2 - x1, y2 - y1) / ppm
    walls.append({"x1": round(x1, 2), "y1": round(y1, 2), "x2": round(x2, 2), "y2": round(y2, 2),
                  "material": "drywall", "unet_concrete": wl["concrete"]})
print("walls %d (%d concrete), %.1f m" % (len(walls), sum(w_["unet_concrete"] for w_ in walls), tot))
floor = {k: v for k, v in old.items()}
floor["walls"] = walls
floor["name"] = "AOC2 floor 2 (UNet R3 walls)"
floor["walls_ref"] = "UNet R3 trace of AOC2-02-GMF_Roten_IT.pdf, old traced floor px frame; scratch aoc2_unet_trace.py"
floor["unet_stats"] = res["stats"]
json.dump(floor, open(OUT, "w"))
# overlay
from PIL import Image, ImageDraw
k = 10.0 / ppm
im = Image.new("RGB", (int(floor["w_px"] * k) + 40, int(floor["h_px"] * k) + 40), "white")
d = ImageDraw.Draw(im)
d.line([(x * k + 20, y * k + 20) for x, y in old["outline"] + [old["outline"][0]]], fill=(0, 80, 220), width=2)
for wl in old["walls"]:
    d.line([(wl["x1"] * k + 20, wl["y1"] * k + 20), (wl["x2"] * k + 20, wl["y2"] * k + 20)], fill=(190, 190, 190), width=5)
for wl in walls:
    d.line([(wl["x1"] * k + 20, wl["y1"] * k + 20), (wl["x2"] * k + 20, wl["y2"] * k + 20)],
           fill=(120, 0, 160) if wl["unet_concrete"] else (220, 0, 0), width=2)
im.save(OUT.replace(".json", "_overlay.png"))
print("wrote", OUT)
