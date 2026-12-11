"""make_overlap_layouts.py: the brief 16 Part BF layout plot.

Draws runs/signalmax_f2_overlap_N<n>.png from the overlap run JSON (no engine
rerun): each state's antennas in build order, colored by port, with each
antenna's passing area outlined. The passing area of an antenna is its
worst-band meeting set; the raw shape is a pixel mask on the coverage grid,
so it is outlined as the equal-area circle of that mask (the same
representation the brief 13 and brief 14 plots use for reach), computed from
the state's own union share on the plan grid. The AOC2 run built only 1
antenna (see report 16), so N=1 is the only layout, and N=12 and N=24 do
not exist. Walls are the drawn AOC2 walls (gray); the outline is dark gray;
the passing-area circle is ANS cyan #05cdfb; port 1 is ANS orange #f37d28
(dark navy/black lines are avoided so the lines stay readable).

Usage (from this folder):
  uv run --no-project --with pillow --with numpy python -I make_overlap_layouts.py
"""
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
FLOOR = os.path.join(AO, "aoc2_f2_walls.json")
RUN = os.path.join(HERE, "pmf_signalmax_f2_overlap.json")
NS = (1, 12, 24)
SCALE = 6                 # supersample factor for crisp lines
WALL_RGB = (120, 120, 120)
OUTLINE_RGB = (80, 80, 80)
CIRCLE_RGB = (5, 205, 251)      # ANS cyan #05cdfb
PORT_RGBS = [(243, 125, 40),    # ANS orange #f37d28
             (5, 205, 251),     # ANS cyan #05cdfb
             (44, 160, 44),     # green #2ca02c
             (106, 61, 154)]    # violet #6a3d9a
TITLE_RGB = (17, 39, 50)        # ANS navy #112732
TEXT_RGB = (70, 70, 70)

from PIL import Image, ImageDraw  # noqa: E402


def main():
    with open(FLOOR) as fh:
        floor = json.load(fh)
    ppm = float(floor["ppm"])
    W, H = int(floor["w_px"]) * SCALE, int(floor["h_px"]) * SCALE
    with open(RUN) as fh:
        run = json.load(fh)
    layouts = run.get("overlap_layouts") or {}
    rows = {r["N"]: r for r in run.get("rows") or []}
    build = run.get("overlap_build") or {}
    step = int(run.get("step_px") or 4)   # the run's own coverage grid step
    o = floor.get("outline") or []
    for i, p in enumerate(o):
        if isinstance(p, dict):
            o[i] = [p["x"], p["y"]]
    drawn = 0
    for n in NS:
        lay = layouts.get(str(n))
        if not lay:
            continue
        pos = lay.get("seed_ant_xy_px") or []
        ports = [int(p) for p in (lay.get("ant_ports") or [])]
        cnt_by_port = {int(p["num"]): int(p["ant_count"]) for p in (lay.get("ports_state") or [])}
        unions_by_port = {}
        # the passing-area circle of each antenna: with one antenna per port
        # the port's own union count IS the antenna's passing area; the
        # design record carries union_by_size per port
        for p in (lay.get("ports_state") or []):
            ub = p.get("union_by_size") or {}
            if ub:
                unions_by_port[int(p["num"])] = int(ub.get(str(cnt_by_port[int(p["num"])])) or max(ub.values()))
        img = Image.new("RGB", (W, H), (255, 255, 255))
        d = ImageDraw.Draw(img)
        for w in floor.get("walls") or []:
            d.line([w["x1"] * SCALE, w["y1"] * SCALE,
                    w["x2"] * SCALE, w["y2"] * SCALE], fill=WALL_RGB, width=SCALE)
        if len(o) >= 2:
            d.line([(p[0] * SCALE, p[1] * SCALE) for p in o]
                   + [(o[0][0] * SCALE, o[0][1] * SCALE)],
                   fill=OUTLINE_RGB, width=SCALE * 2)
        row = rows.get(n) or {}
        r_px = None
        for (x, y), pnum in zip(pos, ports):
            cx, cy = float(x) * SCALE, float(y) * SCALE
            col = PORT_RGBS[(pnum - 1) % len(PORT_RGBS)]
            c = unions_by_port.get(pnum)
            if c:
                r_px = math.sqrt(c * step * step / math.pi) * SCALE
                d.ellipse([cx - r_px, cy - r_px, cx + r_px, cy + r_px],
                          outline=CIRCLE_RGB, width=max(1, SCALE // 2))
            d.ellipse([cx - 2.2 * SCALE, cy - 2.2 * SCALE,
                       cx + 2.2 * SCALE, cy + 2.2 * SCALE], fill=col)
        d.text((8 * SCALE, 4 * SCALE),
               "AOC2 26-01063 f2 signalmax overlap N=%d  union %.1f%%  "
               "port-DL coverage %.1f%%  circle = the passing area (%s)"
               % (n, float(lay.get("seed_union_cov_pct") or 0.0),
                  float(row.get("cov_at_port") or -1.0),
                  "grid points, from the state's port unions" if r_px else "n/a"),
               fill=TITLE_RGB)
        d.text((8 * SCALE, (int(floor["h_px"]) - 6) * SCALE),
               "walls gray, outline dark gray, one circle per antenna at the "
               "equal-area circle of its passing area, antennas colored by "
               "port", fill=TEXT_RGB)
        out = os.path.join(HERE, "signalmax_f2_overlap_N%d.png" % n)
        img.save(out)
        drawn += 1
        print("make_overlap_layouts: %s (union %.1f%%, port-DL cov %.1f%%)"
              % (os.path.basename(out), float(lay.get("seed_union_cov_pct") or 0.0),
                 float(row.get("cov_at_port") or -1.0)), flush=True)
    missing = [n for n in NS if str(n) not in layouts]
    if missing:
        print("make_overlap_layouts: no layout for N=%s (the build length is "
              "%s; see report 16)"
              % (", ".join(str(n) for n in missing),
                 build.get("n_antennas")), flush=True)
    print("make_overlap_layouts: %d of %d layouts drawn" % (drawn, len(NS)),
          flush=True)


if __name__ == "__main__":
    main()
