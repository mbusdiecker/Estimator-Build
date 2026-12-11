"""make_signalmax_auto_layout.py: brief 12 Part AM layout PNG.

Draws the confirmed design antennas of runs/pmf_signalmax_f2_auto.json over the
drawn AOC2 f2 walls (runs/signalmax_f2_auto_layout.png). The run JSON gives the
design antenna xy (floor pixels) and the remotes_per_floor count; if it also
gave per-antenna zone membership the antennas would be colored by zone, and
otherwise the report says so (ANS orange, one color, 1-based labels). Modeled
on make_layouts.py (that file is untouched).

Usage (from this folder):
  ROMTOOL_CONFIG=config.json uv run --no-project --with pillow python -I make_signalmax_auto_layout.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)

RUN_JSON = os.path.join(HERE, "pmf_signalmax_f2_auto.json")
FLOOR_FILE = os.path.join(AO, "aoc2_f2_walls.json")
OUT_PNG = os.path.join(HERE, "signalmax_f2_auto_layout.png")

WALL_RGB = (120, 120, 120)
OUTLINE_RGB = (60, 60, 60)
ANT_RGB = (243, 125, 40)      # ANS orange #f37d28
ANT_EDGE = (170, 70, 10)
SCALE = 4

rj = json.load(open(RUN_JSON))
da = rj.get("design_antennas")
if not (da and da.get("ant_xy_px")):
    print("make_signalmax_auto_layout: run JSON has no design_antennas.ant_xy_px "
          "(design_N=%r); no design layout to draw, so no PNG and the report says so."
          % rj.get("design_N"))
    print("PNG_DRAWN=no")
    sys.exit(0)

from PIL import Image, ImageDraw

ants = da["ant_xy_px"]
n_da = da.get("N")
remotes = (da.get("remotes_per_floor") or
           (rj.get("design") and None) or
           next((r.get("remotes_per_floor") for r in rj.get("rows") or []
                 if r.get("N") == n_da), None))
zones_given = False  # the JSON gives zone counts (max/remotes_on_floor), not per-antenna membership

floor = json.load(open(FLOOR_FILE))
w_px, h_px = int(floor["w_px"]), int(floor["h_px"])
img = Image.new("RGB", (w_px * SCALE + 16, h_px * SCALE + 46), "white")
d = ImageDraw.Draw(img)
ox = oy = 8
out = floor.get("outline")
if out:
    d.line([(ox + p[0] * SCALE, oy + p[1] * SCALE) for p in out], fill=OUTLINE_RGB, width=3)
for w in floor.get("walls") or []:
    d.line([ox + w["x1"] * SCALE, oy + w["y1"] * SCALE,
            ox + w["x2"] * SCALE, oy + w["y2"] * SCALE], fill=WALL_RGB, width=1)
r = 7
for i, p in enumerate(ants):
    x, y = p[0], p[1]
    cx, cy = ox + x * SCALE, oy + y * SCALE
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ANT_RGB, outline=ANT_EDGE, width=2)
    d.text((cx + r + 2, cy - 6), str(i + 1), fill=(60, 60, 60))
max_zone = next((r2.get("max_zone_ants") for r2 in rj.get("rows") or [] if r2.get("N") == n_da), None)
note1 = "signalmax f2 auto design N=%s, %s remote zones/floor, delivered %s dBm/ant, largest zone %s ant" % (
    n_da, remotes, da.get("delivered_dbm"), max_zone)
note2 = "run JSON gives zone sizes only, not per-antenna zone membership, so antennas are one color (not colored by zone)"
d.text((ox, h_px * SCALE + 14), note1, fill=(20, 20, 20))
d.text((ox, h_px * SCALE + 30), note2, fill=(20, 20, 20))
img.save(OUT_PNG)
print("make_signalmax_auto_layout: wrote %s (%d design antennas, remotes_per_floor=%s)" % (OUT_PNG, len(ants), remotes))
print("PNG_DRAWN=yes remotes_per_floor=%s design_N=%s zones_in_json=%s" % (remotes, n_da, zones_given))
