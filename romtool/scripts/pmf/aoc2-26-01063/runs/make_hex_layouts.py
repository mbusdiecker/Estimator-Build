"""make_hex_layouts.py: the brief 14 Part AU layout plots.

Draws runs/signalmax_f2_hex_N<n>.png for N = 4, 12, 24 and 49 from the hex
run JSON (no engine rerun): each layout is the seed's hex layout for that N
(hex_layouts seed_ant_xy_px, in build order) and each antenna's circle is
drawn at s times its own reach (the scale the fill used, reach_m at the run
DL the row used), scaled into floor pixels with the floor's ppm. Walls are
the drawn AOC2 walls (all drywall, gray); the outline is dark gray; circles
are ANS cyan #05cdfb; antennas are ANS orange #f37d28, as in the brief 13
plots.

Usage (from this folder):
  uv run --no-project --with pillow --with numpy python -I runs/make_hex_layouts.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
FLOOR = os.path.join(AO, "aoc2_f2_walls.json")
HEX_RUN = os.path.join(HERE, "pmf_signalmax_f2_hex.json")
NS = (4, 12, 24, 49)
SCALE = 6                 # supersample factor for crisp lines
WALL_RGB = (120, 120, 120)
OUTLINE_RGB = (80, 80, 80)
CIRCLE_RGB = (5, 205, 251)      # ANS cyan #05cdfb
ANT_RGB = (243, 125, 40)        # ANS orange #f37d28
TITLE_RGB = (17, 39, 50)        # ANS navy #112732
TEXT_RGB = (70, 70, 70)

from PIL import Image, ImageDraw  # noqa: E402


def main():
    with open(FLOOR) as fh:
        floor = json.load(fh)
    ppm = float(floor["ppm"])
    W, H = int(floor["w_px"]) * SCALE, int(floor["h_px"]) * SCALE
    if not os.path.exists(HEX_RUN):
        print("make_hex_layouts: missing run JSON: %s" % HEX_RUN, flush=True)
        return
    with open(HEX_RUN) as fh:
        run = json.load(fh)
    layouts = run.get("hex_layouts") or {}
    rows = {r["N"]: r for r in run.get("rows") or []}
    o = floor.get("outline") or []
    for i, p in enumerate(o):
        if isinstance(p, dict):
            o[i] = [p["x"], p["y"]]
    made = 0
    for n in NS:
        lay = layouts.get(str(n))
        if not lay:
            print("make_hex_layouts: no hex layout for N=%d" % n, flush=True)
            continue
        reach = lay.get("reach_m") or []
        pos = lay.get("seed_ant_xy_px") or []
        scale = float(lay.get("hex_scale") or 1.0)
        if not pos or len(pos) != len(reach):
            print("make_hex_layouts: N=%d reach/positions mismatch (%d antennas)"
                  % (n, len(pos)), flush=True)
            continue
        img2 = Image.new("RGB", (W, H), (255, 255, 255))
        d2 = ImageDraw.Draw(img2)
        for w in floor.get("walls") or []:
            d2.line([w["x1"] * SCALE, w["y1"] * SCALE,
                     w["x2"] * SCALE, w["y2"] * SCALE], fill=WALL_RGB, width=SCALE)
        if len(o) >= 2:
            d2.line([(p[0] * SCALE, p[1] * SCALE) for p in o]
                    + [(o[0][0] * SCALE, o[0][1] * SCALE)],
                    fill=OUTLINE_RGB, width=SCALE * 2)
        row = rows.get(n) or {}
        for (x, y), rm in zip(pos, reach):
            cx, cy = float(x) * SCALE, float(y) * SCALE
            r_px = scale * float(rm) * ppm * SCALE
            d2.ellipse([cx - r_px, cy - r_px, cx + r_px, cy + r_px],
                       outline=CIRCLE_RGB, width=max(1, SCALE // 2))
        for x, y in pos:
            cx, cy = float(x) * SCALE, float(y) * SCALE
            rad = 2.2 * SCALE
            d2.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=ANT_RGB)
        d2.text((8 * SCALE, 4 * SCALE),
                "AOC2 26-01063 f2 signalmax hex N=%d  scale %.2f  runs DL %.2f dBm  "
                "port-DL coverage %.1f%%  seed gap %.1f%%"
                % (n, scale, float(lay.get("dl_dbm") or -99.0),
                   float(row.get("cov_at_port") or -1.0),
                   float(lay.get("seed_gap_pct") or -1.0)),
                fill=TITLE_RGB)
        d2.text((8 * SCALE, (int(floor["h_px"]) - 6) * SCALE),
                "walls gray, outline dark gray, one circle per antenna at s times "
                "its own reach (cyan), antennas orange", fill=TEXT_RGB)
        out = os.path.join(HERE, "signalmax_f2_hex_N%d.png" % n)
        img2.save(out)
        made += 1
        print("make_hex_layouts: %s (scale %.3f, reach %.2f-%.2f m, %d antennas, "
              "port-DL cov %.1f%%)" % (os.path.basename(out), scale, min(reach),
                                       max(reach), len(pos),
                                       float(row.get("cov_at_port") or -1.0)),
              flush=True)
    print("make_hex_layouts: %d of %d layouts drawn" % (made, len(NS)), flush=True)


if __name__ == "__main__":
    main()
