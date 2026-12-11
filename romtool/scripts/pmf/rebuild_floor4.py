"""Rebuild the Sugar House 26-01038 floor 4 clutter map from the plan PDF.

The old floor4_soup.json was built from a 1150 x 350 crop of LEVEL 4
(sheet hA104) and the source image is gone. Render page 4 of the plans PDF,
crop to the exterior wall rectangle (outer faces, measured on the sheet at
1/8 inch = 1 foot: 1736.8 pt long = 192.98 ft), scale to 1150 px wide and
rebuild the map with the old map's own options and floor fields. Keep the old
file as floor4_soup_v1.json, then mark the concrete cores:

  stair 1 + EL 1/EL 2   x 0.19-0.29, y 0.00-0.45   (fractions of the outline)
  EL 3 service elevator x 0.59-0.65, y 0.00-0.45
  stair 2               x 0.66-0.72, y 0.55-1.00

--cell-m selects the clutter cell size in metres (brief 2, 2026-11-30:
approved 0.5 m). The default is the old map's recorded cell_m, which
reproduces the brief 1 rebuild. A rebuild at a different cell size backs the
live maps up as floor4_soup_3m.json / floor4_soup_noservice_3m.json before it
writes anything (never overwriting a backup).

Writes floor4_soup.json (all three cores) and floor4_soup_noservice.json
(without EL 3), and prints the old vs new map comparison, the corridor band
check and any auto-detected core squares outside the core rectangles.

Usage: uv run --no-project --with pymupdf --with pillow --with numpy python -I scripts/pmf/rebuild_floor4.py [--cell-m 0.5]
"""
import argparse
import json
import math
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
from romtool.config import load_config
from romtool.clutter_map import build_clutter_map, mark_core_rect

PDF = r"C:\Users\MattBusdiecker\Documents\Jobs\26-01038-Sugar House Hotel\Design\Comparisons\SUGAR HOUSE- Plans_2025-10-16.pdf"
PAGE = 3  # 0-based: page 4, LEVEL 4 FLOOR PLAN, sheet hA104
# exterior wall rectangle, outer faces of the exterior walls, PDF points,
# measured on the sheet (1/8" = 1'-0"); read-only, nothing is written to Jobs
X0, Y0, X1, Y1 = 661.5, 840.8, 2398.3, 1368.3
WIDTH_PX = 1150  # the crop is scaled to the old 1150 px width
DIR = os.path.join(HERE, "sugarhouse-26-01038")

CORES = [
    ("stair 1 + EL 1/EL 2", 0.19, 0.29, 0.00, 0.45),
    ("EL 3 service elevator", 0.59, 0.65, 0.00, 0.45),
    ("stair 2", 0.66, 0.72, 0.55, 1.00),
]
NOSERVICE = {"EL 3 service elevator"}  # variant skips this one
# corridor scan lines on floor4_crop.png (brief 2: y px 172 to 189, the
# low-ink band between cell rows 2 and 3 of the 3 m grid)
CORRIDOR_Y_PX = (172, 189)


def render_crop(path):
    """Render the page-4 clip and scale it to 1150 px wide, preserving the CAD
    line work: draw at 4x zoom (about 600 dpi over the clip), binarize at
    gray < 180 (dark enough for line ink; paper white and the lightest
    furniture fills stay white), then BOX-downscale to 1150 so a drawn wall
    that spans 0.3 px at target scale still lands as solid ink instead of a
    dashed mid-gray line. When rendered straight at 0.66 zoom the same lines
    anti-alias into 130-180 gray and drop below the engine's 128 ink threshold
    in runs, which breaks the wall mask and undercounts crossings.
    Returns (width, height, gray samples, stride) and saves the PNG at path.
    """
    import pymupdf
    import numpy as np
    from PIL import Image
    doc = pymupdf.open(PDF)
    pg = doc[PAGE]
    zoom = 4 * WIDTH_PX / (X1 - X0)
    pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=pymupdf.Rect(X0, Y0, X1, Y1),
                        colorspace=pymupdf.csGRAY, alpha=False)
    big = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)[:pix.height, :pix.width]
    binz = np.where(big < 180, np.uint8(0), np.uint8(255))
    img = Image.fromarray(binz, "L").resize(
        (WIDTH_PX, int(round(pix.height * WIDTH_PX / pix.width))), Image.BOX)
    img.convert("L").save(path)
    a = np.asarray(img.convert("L"), dtype=np.uint8)
    return a.shape[1], a.shape[0], a.tobytes(), a.shape[1]


def stats(cm):
    vals = [v for row in cm["cpm"] for v in row]
    live = [v for row, g in zip(cm["cpm"], cm["grid"]) for v, ch in zip(row, g)
            if cm["codes"][ch] != "exterior"]
    out = {"grid": "%dx%d" % (cm["cols"], cm["rows"]),
           "mean": round(sum(live) / len(live), 4) if live else 0.0,
           "min": round(min(live), 4) if live else 0.0,
           "max": round(max(live), 4) if live else 0.0,
           "live_cells": len(live),
           "classes": cm["stats"]}
    for key in ("cpm_x", "cpm_y"):
        grid = cm.get(key)
        if grid:
            lv = [v for row, g in zip(grid, cm["grid"]) for v, ch in zip(row, g)
                  if cm["codes"][ch] != "exterior"]
            out["%s_mean" % key] = round(sum(lv) / len(lv), 4) if lv else 0.0
            out["%s_min" % key] = round(min(lv), 4) if lv else 0.0
            out["%s_max" % key] = round(max(lv), 4) if lv else 0.0
    return out


def row_live_means(cm, key):
    """Mean of one density grid (cpm, cpm_x, cpm_y) over the live cells of
    each row; None for a row with no live cells."""
    grid = cm[key]
    means = []
    for r in range(cm["rows"]):
        g, row = cm["grid"][r], grid[r]
        lv = [row[c] for c in range(cm["cols"]) if cm["codes"][g[c]] != "exterior"]
        means.append(sum(lv) / len(lv) if lv else None)
    return means


def corridor_rows(cm):
    """The cell rows that cover the corridor scan band CORRIDOR_Y_PX. The crop
    pixels map to floor pixels through sy = image_h / floor h_px, and each
    cell row r covers floor y in [r*cell_px, (r+1)*cell_px)."""
    h_px = cm["floor_px"][1]
    sy = cm["source"]["image_h"] / float(h_px)
    cell_px = float(cm["cell_px"])
    y0, y1 = CORRIDOR_Y_PX[0] / sy, CORRIDOR_Y_PX[1] / sy
    r0 = min(cm["rows"] - 1, max(0, int(math.floor(y0 / cell_px))))
    r1 = min(cm["rows"] - 1, max(0, int(math.floor(y1 / cell_px))))
    return list(range(r0, r1 + 1))


def corridor_check(cm, name):
    corr = corridor_rows(cm)  # brief 2: corridor mean cpm_x far below the room rows
    means_x = row_live_means(cm, "cpm_x")
    means = row_live_means(cm, "cpm")
    band_x = [means_x[r] for r in corr if means_x[r] is not None]
    rooms_x = [means_x[r] for r in range(cm["rows"])
               if r not in corr and means_x[r] is not None]
    band_m = sum(band_x) / len(band_x) if band_x else 0.0
    rooms_m = sum(rooms_x) / len(rooms_x) if rooms_x else 0.0
    print("corridor check %s: rows %s cover y px %d-%d; mean cpm_x corridor rows %.4f, "
          "mean cpm_x room rows %.4f, ratio %.2f"
          % (name, corr, CORRIDOR_Y_PX[0], CORRIDOR_Y_PX[1], band_m, rooms_m,
             band_m / rooms_m if rooms_m else 0.0))
    for r in range(cm["rows"]):
        if means[r] is not None:
            print("  row %2d: mean cpm %.4f  cpm_x %.4f" % (r, means[r], means_x[r]))
    return {"rows": corr, "corridor_cpm_x": round(band_m, 4),
            "room_rows_cpm_x": round(rooms_m, 4)}


def auto_core_outside(cm, rect_cells, name):
    """Cells the auto detector classed core (solid ink, fill >= core_fill_pct)
    outside the given core rectangles. With core_rect_exclusive the regrid has
    already moved those back to the builder's core-detection-off class, so the
    printed count comes from the provenance record when one exists."""
    inv = {v: k for k, v in cm["codes"].items()}
    core_code = inv.get("core")
    rects = set()
    for cells in rect_cells:
        rects.update(cells)
    outside = [(r, c) for r, line in enumerate(cm["auto_grid"])
               for c, ch in enumerate(line) if ch == core_code and (r, c) not in rects]
    inside = sum(1 for r, line in enumerate(cm["auto_grid"])
                 for c, ch in enumerate(line) if ch == core_code and (r, c) in rects)
    adjusted = []
    for rec in cm.get("core_detection_adjust") or []:
        adjusted += [tuple(c) for c in rec["cells"]]
    print("auto core squares %s: %d inside the marked rectangles, %d outside%s"
          % (name, inside, len(outside),
             (": %s" % sorted(outside)) if outside else ""))
    if adjusted:
        print("  core_rect_exclusive demoted %d auto core square(s): %s (classes %s)"
              % (len(adjusted), sorted(adjusted),
                 [rec.get("classes") for rec in cm.get("core_detection_adjust")]))
    return outside


def rect_cells_from_records(cm):
    """Cells of the rectangles recorded on a map's core_overrides (for the old
    map, whose cells are not returned by a fresh mark call)."""
    out = set()
    for rec in cm.get("core_overrides") or []:
        r0, r1 = rec["cell_rows"]
        c0, c1 = rec["cell_cols"]
        out.update((r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cell-m", type=float, default=None,
                    help="clutter cell size in metres; default: the old map's recorded value")
    a = ap.parse_args()

    config = load_config()
    old_floor = json.load(open(os.path.join(DIR, "floor4_soup.json")))
    old_map = old_floor["clutter_map"]
    old_cell_m = float(old_map["source"]["options"].get("cell_m", 3.0))
    cell_m = float(a.cell_m) if a.cell_m is not None else old_cell_m
    # back up the pre-rebuild map exactly once; never overwrite a backup
    v1 = os.path.join(DIR, "floor4_soup_v1.json")
    if not os.path.exists(v1):
        shutil.copy(os.path.join(DIR, "floor4_soup.json"), v1)
        print("old map kept as floor4_soup_v1.json")
    if cell_m != old_cell_m:
        # a different cell size rewrites the live maps: keep the 3 m set first
        for src, dst in (("floor4_soup.json", "floor4_soup_3m.json"),
                         ("floor4_soup_noservice.json", "floor4_soup_noservice_3m.json")):
            p = os.path.join(DIR, dst)
            if not os.path.exists(p):
                shutil.copy(os.path.join(DIR, src), p)
                print("3 m live map kept as %s" % dst)
            else:
                print("backup already exists, keeping it: %s" % dst)
    elif not (os.environ.get("REBUILD_NO_TOUCH_BACKUP")):
        # same cell size but the mark rules changed (center snap + the
        # core_rect_exclusive demote): keep the pre-J 0.5 m maps once
        for src, dst in (("floor4_soup.json", "floor4_soup_05m_touch.json"),
                         ("floor4_soup_noservice.json", "floor4_soup_noservice_05m_touch.json")):
            p = os.path.join(DIR, dst)
            if not os.path.exists(p) and os.path.exists(os.path.join(DIR, src)):
                shutil.copy(os.path.join(DIR, src), p)
                print("pre-rebuild 0.5 m map kept as %s" % dst)

    png = os.path.join(DIR, "floor4_crop.png")
    iw, ih, samples, stride = render_crop(png)
    if stride != iw:  # re-pack padded rows into one contiguous gray buffer
        samples = b"".join(samples[y * stride:y * stride + iw] for y in range(ih))
    print("crop saved: floor4_crop.png %d x %d px (building %.1f ft x %.1f ft at 1/8\" = 1')"
          % (iw, ih, (X1 - X0) / 9.0, (Y1 - Y0) / 9.0))

    # rebuild with the same options and floor fields as the current file,
    # cell size from --cell-m (default: the old map's recorded value)
    options = dict(old_map["source"]["options"])
    options["cell_m"] = cell_m
    base = build_clutter_map(samples, iw, ih, old_floor, config,
                             outline=old_floor["outline"], **options)
    print("cell_m: old %.3g, new %.3g" % (old_cell_m, cell_m))

    # cores, all three, then the without-service-elevator variant
    core_cells = {}
    withcores = json.loads(json.dumps(base))
    for label, x0, x1, y0, y1 in CORES:
        r = mark_core_rect(withcores, x0, x1, y0, y1, config, label=label)
        core_cells[label] = r["cells"]
        rec = r["record"]
        rect_area = rec["x_side_m"] * rec["y_side_m"]
        cell_area = rec["cells"] * cell_m * cell_m
        print("core %-22s cells=%d rows %d..%d cols %d..%d sides (m) x %.3g y %.3g "
              "cpm=%s cpm_x=%s cpm_y=%s area cells %.3g m2 vs drawn %.3g m2"
              % (label, rec["cells"], *rec["cell_rows"], *rec["cell_cols"],
                 rec["x_side_m"], rec["y_side_m"], rec["cpm_per_m"],
                 rec["cpm_x_per_m"], rec["cpm_y_per_m"], cell_area, rect_area))
    noservice = json.loads(json.dumps(base))
    for label, x0, x1, y0, y1 in CORES:
        if label in NOSERVICE:
            continue
        mark_core_rect(noservice, x0, x1, y0, y1, config, label=label)

    # gate on the maps as written: both final maps carry the same core
    # rectangles, so their live-cell mean cpm is the like-for-like comparison
    old = stats(old_map)
    new = stats(withcores)
    print("old map:", json.dumps(old))
    print("base (pre-cores):", json.dumps(stats(base)))
    print("new map:", json.dumps(new))
    drift = abs(new["mean"] - old["mean"]) / old["mean"] if old["mean"] else 1.0
    print("mean cpm drift: %.1f%%" % (100.0 * drift))
    if drift > 0.15 and not os.environ.get("REBUILD_ALLOW_DRIFT"):
        print("STOP: mean cpm differs by more than 15%")
        sys.exit(2)

    withcores_floor = dict(old_floor)
    withcores_floor["clutter_map"] = withcores
    json.dump(withcores_floor, open(os.path.join(DIR, "floor4_soup.json"), "w"), indent=1)
    f2 = dict(old_floor)
    f2["clutter_map"] = noservice
    json.dump(f2, open(os.path.join(DIR, "floor4_soup_noservice.json"), "w"), indent=1)
    print("wrote floor4_soup.json (3 cores) and floor4_soup_noservice.json (2 cores)")
    for label, c in core_cells.items():
        print("core cells %s: %s" % (label, sorted(c)))

    corridor_check(withcores, "new map")
    corridor_check(old_map, "old map")
    rects = [core_cells[label] for label, _x0, _x1, _y0, _y1 in CORES]
    auto_core_outside(withcores, rects, "new map (final)")
    auto_core_outside(old_map, rect_cells_from_records(old_map), "old map")


if __name__ == "__main__":
    main()
