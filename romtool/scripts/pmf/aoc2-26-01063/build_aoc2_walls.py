"""AOC2 (26-01063 Comnet GM Financial) drawn-wall floors from the vector plan PDFs.

The plans draw walls and furniture at one line weight (0.72 pt black), so weight and
layer cannot separate them. Walls are drawn as two parallel lines a wall-thickness
apart; workstation spines are drawn at 120 deg and most furniture is a single line.
Rule used here:

1. Black straight strokes (and rectangle sides) from PyMuPDF get_drawings(), turned
   to the floor 3 orientation (floors 1 and 2 are printed portrait, rotated 90 deg).
2. Axis-aligned strokes (within 1 deg) longer than 0.3 m.
3. Parallel pairs GAP_MIN_M to GAP_MAX_M apart that overlap by at least 0.5 m become
   one wall on the pair midline (a drawn wall face pair).
4. Collinear pieces (within 0.15 m) join across gaps up to BRIDGE_M. That closes
   doorways, because doors count as drywall (Matt 2026-11-30).
5. Runs shorter than MIN_RUN_M drop (workstation end panels, tables, fixtures).
6. Runs are clipped to the building outline.

Scale: floor 3 is 0.1276 m per point. The outer outline at that scale is 7,596 m2
(81.8k SF; Matt gives 82k SF per floor) and its diagonal is 164.9 m against 164.6 m
for the AOC2.kml line Matt drew corner to corner. Floors 1 and 2 are scaled so the
upper wing inner faces match floor 3 (95.46 x 32.26 m) and aligned on that wing's
inner top-left corner. Every floor uses the floor 3 outline.

All walls are drywall (Matt 2026-11-30: doors and cores are drywall). Ceiling 2.591 m
(8.5 ft antennas). Vision checks of the overlays are in the AOC2 report.

Reads the Jobs folder only. Writes into this folder.
Usage (romtool folder):
  uv run --no-project --with pymupdf --with numpy --with pillow --with ezdxf python -I
      scripts/pmf/aoc2-26-01063/build_aoc2_walls.py
"""
import json
import math
import os
import sys

import numpy as np
import pymupdf
import ezdxf
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..")))
from romtool.config import load_config  # noqa: E402
from romtool.plan_walls import floor_from_plan  # noqa: E402

JOBS = r"C:\Users\MattBusdiecker\Documents\Jobs\26-01063 Comnet GM Financial AOC\AOC2"
SQ_FT = 82000.0
GAP_MIN_M, GAP_MAX_M = 0.06, 0.30
BRIDGE_M = 1.1
MIN_RUN_M = 2.0
CEILING_M = 2.591

# per floor: file, rotate (portrait sheets turned 90 deg CCW), m per pt,
# upper wing inner top-left corner in (rotated) page points
FLOORS = {
    1: {"file": "AOC2-01 GMF_Roten_IT.pdf", "rot": True, "s": 0.1927, "corner": (266.5, 102.8)},
    2: {"file": "AOC2-02-GMF_Roten_IT.pdf", "rot": True, "s": 0.1893, "corner": (275.1, 114.1)},
    3: {"file": "AOC2-03-GMF_Roten_IT.pdf", "rot": False, "s": 0.1276, "corner": (411.5, 98.2)},
}
# floor 3 outer outline in page points (outer face of the exterior band)
OUTLINE_F3_PT = [(398.0, 83.1), (1172.9, 83.1), (1172.9, 366.0), (823.9, 366.0),
                 (823.9, 719.5), (49.2, 719.5), (49.2, 437.9), (398.0, 437.9)]


def page_segments(fl):
    pg = pymupdf.open(os.path.join(JOBS, fl["file"]))[0]
    M = pg.rotation_matrix
    segs = []
    for d in pg.get_drawings():
        if tuple(d.get("color") or ()) != (0.0, 0.0, 0.0):
            continue
        for it in d["items"]:
            if it[0] == "l":
                p, q = it[1] * M, it[2] * M
                segs.append((p.x, p.y, q.x, q.y))
            elif it[0] == "re":
                r = it[1]
                pts = [x * M for x in (r.tl, r.tr, r.br, r.bl)]
                for i in range(4):
                    segs.append((pts[i].x, pts[i].y, pts[(i + 1) % 4].x, pts[(i + 1) % 4].y))
    a = np.array(segs, dtype=float)
    if fl["rot"]:
        W = pg.rect.width
        a = np.stack([a[:, 1], W - a[:, 0], a[:, 3], W - a[:, 2]], 1)
    return a


def to_m(a, fl):
    """page points to metres, origin at the floor 3 upper wing inner top-left corner"""
    s, (cx, cy) = fl["s"], fl["corner"]
    b = a.copy()
    b[:, [0, 2]] = (a[:, [0, 2]] - cx) * s
    b[:, [1, 3]] = (a[:, [1, 3]] - cy) * s
    return b


def outline_m():
    f3 = FLOORS[3]
    return [((x - f3["corner"][0]) * f3["s"], (y - f3["corner"][1]) * f3["s"]) for x, y in OUTLINE_F3_PT]


def pair_runs(a):
    """a: segments in metres. Returns wall runs (horiz, c, lo, hi) in metres."""
    dx, dy = a[:, 2] - a[:, 0], a[:, 3] - a[:, 1]
    L = np.hypot(dx, dy)
    ang = np.degrees(np.arctan2(dy, dx)) % 180
    H = (L > 0.3) & ((ang < 1) | (ang > 179))
    V = (L > 0.3) & (np.abs(ang - 90) < 1)
    runs = []
    for horiz, mask in ((1, H), (0, V)):
        idx = np.where(mask)[0]
        if horiz:
            c = (a[idx, 1] + a[idx, 3]) / 2
            lo, hi = np.minimum(a[idx, 0], a[idx, 2]), np.maximum(a[idx, 0], a[idx, 2])
        else:
            c = (a[idx, 0] + a[idx, 2]) / 2
            lo, hi = np.minimum(a[idx, 1], a[idx, 3]), np.maximum(a[idx, 1], a[idx, 3])
        o = np.argsort(c)
        c, lo, hi = c[o], lo[o], hi[o]
        pairs = []
        n = len(c)
        for i in range(n):
            j = i + 1
            while j < n and c[j] - c[i] <= GAP_MAX_M:
                if c[j] - c[i] >= GAP_MIN_M:
                    ol = min(hi[i], hi[j]) - max(lo[i], lo[j])
                    if ol >= 0.5:
                        pairs.append(((c[i] + c[j]) / 2, max(lo[i], lo[j]), min(hi[i], hi[j])))
                j += 1
        if not pairs:
            continue
        pairs.sort()
        groups, cur = [], [pairs[0]]
        for p in pairs[1:]:
            if p[0] - cur[-1][0] <= 0.15:
                cur.append(p)
            else:
                groups.append(cur)
                cur = [p]
        groups.append(cur)
        for g in groups:
            cc = float(np.mean([p[0] for p in g]))
            iv = sorted((p[1], p[2]) for p in g)
            l0, h0 = iv[0]
            for l1, h1 in iv[1:]:
                if l1 - h0 <= BRIDGE_M:
                    h0 = max(h0, h1)
                else:
                    runs.append((horiz, cc, l0, h0))
                    l0, h0 = l1, h1
            runs.append((horiz, cc, l0, h0))
    return [r for r in runs if r[3] - r[2] >= MIN_RUN_M]


def inside(x, y, poly):
    ins = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            if x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                ins = not ins
    return ins


def clip_runs(runs, poly, step=0.1):
    out = []
    for h, c, lo, hi in runs:
        ts = np.arange(lo, hi + 1e-9, step)
        flags = [inside(t, c, poly) if h else inside(c, t, poly) for t in ts]
        start = None
        for t, f in zip(ts, flags):
            if f and start is None:
                start = t
            if not f and start is not None:
                if t - step - start >= MIN_RUN_M:
                    out.append((h, c, start, t - step))
                start = None
        if start is not None and ts[-1] - start >= MIN_RUN_M:
            out.append((h, c, start, ts[-1]))
    return out


def seg_xy(r):
    h, c, lo, hi = r
    return (lo, c, hi, c) if h else (c, lo, c, hi)


def main():
    cfg = load_config()
    poly = outline_m()
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    ox, oy = min(xs), min(ys)
    area = 0.5 * abs(sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
                         for i in range(len(poly))))
    summary = {"outline_area_m2": round(area, 1), "outline_sq_ft": round(area / 0.09290304),
               "outline_w_m": round(max(xs) - ox, 2), "outline_h_m": round(max(ys) - oy, 2), "floors": {}}
    for n, fl in FLOORS.items():
        raw = page_segments(fl)
        am = to_m(raw, fl)
        runs = clip_runs(pair_runs(am), poly)
        # shift so the outline starts at (0, 0)
        segs = [(x1 - ox, y1 - oy, x2 - ox, y2 - oy) for x1, y1, x2, y2 in map(seg_xy, runs)]
        out_m = [(x - ox, y - oy) for x, y in poly]
        scaled = {"segments": segs, "m_per_unit": 1.0, "scale_source": "perimeter",
                  "perimeter": {"outline": out_m}, "sq_ft": SQ_FT, "area_m2": round(area, 1),
                  "n_raw": int(len(raw)), "merge_counts": {"raw": int(len(raw)), "walls": len(segs)}}
        floor = floor_from_plan(scaled, SQ_FT, ppm=2.0, material="drywall", config=cfg, floor_id="L%02d" % n)
        # floor_from_plan offsets px by the walls' bbox; restate the outline in that frame
        mx = min(min(s[0], s[2]) for s in segs)
        my = min(min(s[1], s[3]) for s in segs)
        floor["outline"] = [[round((x - mx) * 2.0, 1), round((y - my) * 2.0, 1)] for x, y in out_m]
        floor["name"] = "AOC2 floor %d" % n
        floor["ceiling_height_m"] = CEILING_M
        floor["ceiling_height_ref"] = "Matt 2026-11-30: antennas at 8.5 ft"
        floor["walls_ref"] = ("drawn walls traced from %s (double-line wall pairs, doorways bridged, "
                              "runs >= %.1f m, clipped to the outline); build_aoc2_walls.py" % (fl["file"], MIN_RUN_M))
        with open(os.path.join(HERE, "aoc2_f%d_walls.json" % n), "w") as f:
            json.dump(floor, f)
        # DXF: metres, origin at the outline's south-west corner, y up
        H = max(ys) - oy
        doc = ezdxf.new("R2018")
        doc.header["$INSUNITS"] = 6
        doc.layers.add("IBW_DRYWALL", color=1)
        doc.layers.add("OUTLINE", color=5)
        msp = doc.modelspace()
        for x1, y1, x2, y2 in segs:
            msp.add_line((x1, H - y1), (x2, H - y2), dxfattribs={"layer": "IBW_DRYWALL"})
        msp.add_lwpolyline([(x, H - y) for x, y in out_m], close=True, dxfattribs={"layer": "OUTLINE"})
        doc.saveas(os.path.join(HERE, "aoc2_f%d_walls.dxf" % n))
        # overlay: plan line work grey, walls red, outline blue (10 px per m)
        k = 10.0
        W, Hh = int((max(xs) - ox) * k) + 20, int(H * k) + 20
        im = Image.new("RGB", (W, Hh), "white")
        d = ImageDraw.Draw(im)
        for x1, y1, x2, y2 in am:
            d.line([((x1 - ox) * k, (y1 - oy) * k), ((x2 - ox) * k, (y2 - oy) * k)], fill=(195, 195, 195), width=1)
        d.line([(x * k, y * k) for x, y in out_m + [out_m[0]]], fill=(0, 80, 220), width=2)
        for x1, y1, x2, y2 in segs:
            d.line([(x1 * k, y1 * k), (x2 * k, y2 * k)], fill=(220, 0, 0), width=3)
        im.save(os.path.join(HERE, "aoc2_f%d_overlay.png" % n))
        tot = sum(math.hypot(s[2] - s[0], s[3] - s[1]) for s in segs)
        summary["floors"][n] = {"file": fl["file"], "m_per_pt": fl["s"], "raw_segments": int(len(raw)),
                                "walls": len(segs), "wall_m": round(tot, 1),
                                "wall_m_per_m2": round(tot / area, 4)}
        print("floor %d: %d raw strokes, %d walls, %.1f m of wall" % (n, len(raw), len(segs), tot))
    with open(os.path.join(HERE, "aoc2_walls_summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != "floors"}))


if __name__ == "__main__":
    main()
