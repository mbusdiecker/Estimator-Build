"""AOC2 floor 2 walls from Matt's iBwave design (26-01063 Comnet GM Financial).

Source: "AOC - Building 1 - Floor 2.dxf", exported by Matt from AOC.ibw on 2026-12-01
(22:36 export, his own walls, not the traced walls in aoc2_f2_walls.json). iBwave puts
every wall on one "Wall" layer with no material, so all walls are drywall (Matt
2026-12-01: "its still just wall, use all drywall"). Units are inches ($INSUNITS 1).

Walls are POLYFACE polylines (bottom and top vertex per corner). Each wall becomes the
chain of its distinct plan points, one segment per link. The floor outline is the
"Horizontal Surface" polygon from the same export. y is flipped to the page frame
(y down) that floor_from_plan expects.

Reads the Jobs folder only. Writes aoc2_f2_walls_ibw.json, .dxf (metres) and an overlay
png into this folder. Does not touch aoc2_f2_walls.*.
Usage (romtool folder):
  uv run --no-project --with numpy --with pillow --with ezdxf python -I
      scripts/pmf/aoc2-26-01063/build_aoc2_f2_ibw_walls.py
"""
import json
import math
import os
import sys

import ezdxf
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..")))
from romtool.config import load_config  # noqa: E402
from romtool.plan_walls import floor_from_plan  # noqa: E402

SRC = (r"C:\Users\MattBusdiecker\Documents\Jobs\26-01063 Comnet GM Financial AOC\AOC2"
       r"\AOC - Building 1 - Floor 2.dxf")
IN_M = 0.0254
CEILING_M = 2.591
MIN_SEG_M = 0.05


def plan_chain(poly):
    """distinct plan points of a polyface wall, in vertex order"""
    pts = []
    for v in poly.vertices:
        f = v.dxf.flags
        if f & 128 and not f & 64:  # face record, not a location
            continue
        x, y = v.dxf.location.x * IN_M, -v.dxf.location.y * IN_M
        if not pts or math.hypot(x - pts[-1][0], y - pts[-1][1]) > 1e-3:
            if all(math.hypot(x - p[0], y - p[1]) > 1e-3 for p in pts[-1:]):
                pts.append((x, y))
    return pts


def main():
    doc = ezdxf.readfile(SRC)
    msp = doc.modelspace()
    assert doc.header.get("$INSUNITS") == 1, "expected inches"
    hs = msp.query('POLYLINE[layer=="Horizontal Surface"]')[0]
    outline = [(v.dxf.location.x * IN_M, -v.dxf.location.y * IN_M) for v in hs.vertices
               if not (v.dxf.flags & 128 and not v.dxf.flags & 64)]
    ox, oy = min(p[0] for p in outline), min(p[1] for p in outline)
    out_m = [(x - ox, y - oy) for x, y in outline]
    n = len(out_m)
    area = 0.5 * abs(sum(out_m[i][0] * out_m[(i + 1) % n][1] - out_m[(i + 1) % n][0] * out_m[i][1]
                         for i in range(n)))
    sq_ft = area / 0.09290304
    segs, n_walls = [], 0
    for w in msp.query('POLYLINE[layer=="Wall"]'):
        ch = plan_chain(w)
        n_walls += 1
        for (x1, y1), (x2, y2) in zip(ch, ch[1:]):
            if math.hypot(x2 - x1, y2 - y1) >= MIN_SEG_M:
                segs.append((x1 - ox, y1 - oy, x2 - ox, y2 - oy))
    scaled = {"segments": segs, "m_per_unit": 1.0, "scale_source": "ibwave_dxf_inches",
              "perimeter": {"outline": out_m}, "sq_ft": sq_ft, "area_m2": round(area, 1),
              "n_raw": n_walls, "merge_counts": {"raw": n_walls, "walls": len(segs)}}
    floor = floor_from_plan(scaled, sq_ft, ppm=2.0, material="drywall", config=load_config(), floor_id="L02")
    mx = min(min(s[0], s[2]) for s in segs)
    my = min(min(s[1], s[3]) for s in segs)
    floor["outline"] = [[round((x - mx) * 2.0, 1), round((y - my) * 2.0, 1)] for x, y in out_m]
    floor["name"] = "AOC2 floor 2 (iBwave walls)"
    floor["ceiling_height_m"] = CEILING_M
    floor["ceiling_height_ref"] = "Matt 2026-11-30: antennas at 8.5 ft"
    floor["walls_ref"] = ("Matt's iBwave walls, AOC - Building 1 - Floor 2.dxf exported from AOC.ibw "
                          "2026-12-01; one Wall layer, all drywall per Matt 2026-12-01; "
                          "build_aoc2_f2_ibw_walls.py")
    with open(os.path.join(HERE, "aoc2_f2_walls_ibw.json"), "w") as f:
        json.dump(floor, f)
    H = max(p[1] for p in out_m)
    d2 = ezdxf.new("R2018")
    d2.header["$INSUNITS"] = 6
    d2.layers.add("IBW_DRYWALL", color=1)
    d2.layers.add("OUTLINE", color=5)
    m2 = d2.modelspace()
    for x1, y1, x2, y2 in segs:
        m2.add_line((x1, H - y1), (x2, H - y2), dxfattribs={"layer": "IBW_DRYWALL"})
    m2.add_lwpolyline([(x, H - y) for x, y in out_m], close=True, dxfattribs={"layer": "OUTLINE"})
    d2.saveas(os.path.join(HERE, "aoc2_f2_walls_ibw.dxf"))
    k = 10.0
    W = int(max(p[0] for p in out_m) * k) + 20
    im = Image.new("RGB", (W, int(H * k) + 20), "white")
    d = ImageDraw.Draw(im)
    d.line([(x * k, y * k) for x, y in out_m + [out_m[0]]], fill=(0, 80, 220), width=2)
    for x1, y1, x2, y2 in segs:
        d.line([(x1 * k, y1 * k), (x2 * k, y2 * k)], fill=(220, 0, 0), width=3)
    im.save(os.path.join(HERE, "aoc2_f2_ibw_overlay.png"))
    tot = sum(math.hypot(s[2] - s[0], s[3] - s[1]) for s in segs)
    print("walls %d, segments %d, %.1f m of wall, outline %.0f SF, %.1f x %.1f m, %.4f m/m2"
          % (n_walls, len(segs), tot, sq_ft, max(p[0] for p in out_m), H, tot / area))


if __name__ == "__main__":
    main()
