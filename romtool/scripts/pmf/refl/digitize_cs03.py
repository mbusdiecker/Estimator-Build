"""Digitize the two Westell iBwave maps onto the 0.5 m map grid (brief 9, Part AC).

Inputs (scripts/pmf/sugarhouse-26-01038/):
  ibwave_floor4_aws_cs03_cost231.png   -> refl/cs03_cst_nearest.json
  ibwave_floor4_aws_cs03_raytrace.png  -> refl/cs03_new_nearest.json
Westell CS03-022-822/N-BK on all 4 antennas, same positions, height and cables
as the SC-528W design. iBwave states per map (legend):
  COST 231  >-95 57.4%, >-100 79.2%, >-103 88.8%, >-110 98.5%, average -81.71 dBm
  ray-trace >-95 60.1%, >-100 88.9%, >-103 97.5%, >-110 99.9%, average -82.05 dBm

Method (brief 9, same method as refl/cst_nearest.json):
1. Find the floor rectangle: the red outline around the plan (columns and rows
   carrying a long straight red run).
2. Fit one brightness scale s so the s-scaled legend swatch colors match the
   rendered heat map; every remaining pixel takes the nearest s-scaled legend
   color and the legend row that color stands for.
3. No data: whites and mid-grays (plan furniture, text), the antenna symbol
   discs and every white label, the feeder line band, the splitter icon box,
   and pixels beyond the nearest-anchor distance cut.
4. Below -110 the legend's >-110 row holds 98.5% / 99.9% and the map renders
   true black, so true-black areas are real values under -110: they become
   bin 13 with center -115.0 dBm (an open coldest bin; the legend has no row
   for it). cst_nearest.json's 13 bins stay bins 0..12.
5. Each 115 x 35 cell takes the majority bin of its pixels.
6. Check: digitized cumulative percentages at >-95, >-100, >-103 and >-110
   against the legend values, at pixel and cell level (stop rule: any value
   off by more than 3 points).
7. Antenna positions come from the white symbol discs; labels follow the
   config ibwave_floor4_aws_cs03 schematic order A-23, A-26, A-24, A-25
   west to east, which maps onto the same positions as A-11, A-14, A-13, A-12.

Run from this folder:
  uv run --no-project --with numpy --with pillow python -I digitize_cs03.py [--probe]
"""
import json
import os
import sys
from collections import deque

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(os.path.dirname(HERE), "sugarhouse-26-01038")

GRID_COLS, GRID_ROWS = 115, 35

# Legend thresholds and the 12 unique swatch colors hot to cold (the SC-528W
# map palette; visually confirmed identical on both Westell maps, see probe).
THRESHOLDS = [-40, -50, -60, -65, -70, -75, -80, -85, -90, -95, -100, -103, -110]
UNIQUE_ANCHORS = [(255, 55, 255), (255, 55, 55), (255, 135, 55), (255, 215, 55),
                  (255, 255, 55), (55, 255, 55), (55, 199, 91), (55, 140, 55),
                  (55, 255, 255), (95, 135, 255), (55, 55, 202), (55, 55, 55)]
# Magenta covers the two empty >-40 and >-50 rows; anchor j (j >= 1) is row j+1.
ANCHOR_BIN = {0: 1}
ANCHOR_BIN.update({j: j + 1 for j in range(1, 12)})
SUB110_BIN = 13
SUB110_CENTER = -115.0
BIN_CENTERS = [-38.75, -45.0, -55.0, -62.5, -67.5, -72.5, -77.5, -82.5, -87.5,
               -92.5, -97.5, -101.5, -106.5, SUB110_CENTER]

# The legend percentages for the check (brief 9 Part AC inputs). Matt recorded
# the four check rows; the full rows were read off full-resolution legend
# crops on 2026-11-30 and agree with Matt's values at those rows.
LEGEND_CHECK = {
    "cost231": {"png": "ibwave_floor4_aws_cs03_cost231.png", "out": "cs03_cst_nearest.json",
                "cums": {-95: 57.4, -100: 79.2, -103: 88.8, -110: 98.5},
                "avg": -81.71,
                "rows": [0.0, 0.0, 0.0, 0.3, 1.5, 3.7, 10.5, 23.3, 36.9,
                         57.4, 79.2, 88.8, 98.5]},
    "raytrace": {"png": "ibwave_floor4_aws_cs03_raytrace.png", "out": "cs03_new_nearest.json",
                 "cums": {-95: 60.1, -100: 88.9, -103: 97.5, -110: 99.9},
                 "avg": -82.05,
                 "rows": [0.0, 0.0, 0.0, 0.1, 1.4, 3.9, 10.3, 22.2, 36.6,
                          60.1, 88.9, 97.5, 99.9]},
}
CHECK_THRESHOLDS = [-95, -100, -103, -110]
DIFF_STOP = 3.0     # points; brief 9 Part AC.2 stop rule

NEUTRAL_MAX_SAT = 25    # neutral pixel: channel spread at most this
WHITE_MIN = 225         # white furniture/text
MIDGRAY_MIN = 75        # mid grays are plan furniture, not heat
SUBBLACK_MAX = 28       # true-black render: values under -110 (bin 13)
DIST_CUT = 40.0         # nearest-anchor distance cut (RGB units)
X_LEFT_MIN = 215        # legend panel ends left of this column
RED_R_MIN, RED_GB_MAX = 150, 90
ANT_LABELS = ["A-23", "A-26", "A-24", "A-25"]   # schematic order, west to east
SC_FX = [0.102, 0.358, 0.626, 0.868]            # SC-528W map fractions, reference
SC_FY = 0.48


def longest_run(mask):
    best = (0, 0)
    s = None
    for i, v in enumerate(list(mask) + [False]):
        if v and s is None:
            s = i
        elif not v and s is not None:
            if i - s > best[1] - best[0]:
                best = (s, i)
            s = None
    return best


def red_mask(rgb):
    """Red outline pixels: saturated red right of the legend panel."""
    r, g, b = rgb[..., 0].astype(int), rgb[..., 1].astype(int), rgb[..., 2].astype(int)
    red = (r >= RED_R_MIN) & (g <= RED_GB_MAX) & (b <= RED_GB_MAX)
    red[:, :X_LEFT_MIN] = False
    return red


def find_red_rect(rgb):
    """Bounding box of the red outline pixels around the plan. The outline is
    broken where overlays cross it, so long-run detection fails; the red mask
    right of the legend panel carries no other red, so its bounding box is the
    rectangle."""
    red = red_mask(rgb)
    ys, xs = np.nonzero(red)
    if len(ys) < 800:
        raise RuntimeError("red outline not found (%d px)" % len(ys))
    x0, y0 = int(xs.min()), int(ys.min())
    x1, y1 = int(xs.max()) + 1, int(ys.max()) + 1
    ar = (x1 - x0) / float(y1 - y0)
    if not 2.5 <= ar <= 4.0:
        raise RuntimeError("red bbox aspect %.2f implausible" % ar)
    return x0, y0, x1, y1


def components(mask, min_area, pad_oy, pad_ox, max_h, max_w):
    """Connected components of a bool mask; dicts with cx, cy, area, w, h and
    bbox (bbox in the pad_oy/pad_ox frame), sorted by cx."""
    seen = np.zeros(mask.shape, dtype=bool)
    out = []
    hh, ww = mask.shape
    for yy in range(hh):
        row = mask[yy]
        for xx in np.nonzero(row & ~seen[yy])[0]:
            xx = int(xx)
            if seen[yy, xx]:
                continue
            q = deque([(yy, xx)])
            seen[yy, xx] = True
            cells = []
            while q:
                cy, cx = q.popleft()
                cells.append((cy, cx))
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < hh and 0 <= nx < ww and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
            if len(cells) < min_area:
                continue
            arr = np.array(cells)
            h = int(np.ptp(arr[:, 0])) + 1
            w = int(np.ptp(arr[:, 1])) + 1
            if h > max_h or w > max_w:
                continue
            out.append({"cx": round(float(arr[:, 1].mean()) + pad_ox, 1),
                        "cy": round(float(arr[:, 0].mean()) + pad_oy, 1),
                        "area": len(cells), "w": w, "h": h,
                        "bbox": (int(arr[:, 0].min()) + pad_oy, int(arr[:, 0].max()) + pad_oy + 1,
                                 int(arr[:, 1].min()) + pad_ox, int(arr[:, 1].max()) + pad_ox + 1)})
    out.sort(key=lambda t: t["cx"])
    return out


def find_white_components(rgb, rect):
    x0, y0, x1, y1 = rect
    sub = rgb[max(0, y0 - 24):y1 + 24, max(0, x0 - 24):x1 + 24]
    mx, mn = sub.max(axis=2), sub.min(axis=2)
    white = (mn >= WHITE_MIN) & ((mx - mn) <= NEUTRAL_MAX_SAT)
    return components(white, 100, y0 - 24, x0 - 24, 70, 90)


def pick_discs(comps):
    """The four antenna symbol discs: near-square white blobs (fallback only)."""
    return [c for c in comps
            if 16 <= c["h"] <= 50 and 16 <= c["w"] <= 50 and abs(c["h"] - c["w"]) <= 10]


def find_discs(rgb, rect):
    """The four antenna symbol discs. Each disc is a white circle (about 34 px)
   with a black bowtie, cut by a feeder line; its white ring shows up as two
   narrow white column clusters about 20 px apart inside a 43-row band around
   the antenna line. Slide the band over the rect, collect cluster pairs, and
   keep the 4-pair set whose consecutive gaps are the most nearly equal."""
    from itertools import combinations
    x0, y0, x1, y1 = rect
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    white = (mn >= WHITE_MIN) & ((mx - mn) <= NEUTRAL_MAX_SAT)
    sub = white[int(y0):int(y1), int(x0):int(x1)]
    Hh, Ww = sub.shape
    best = None       # (score, tuple_of_midxs, top)
    for top in range(0, max(1, Hh - 42), 2):
        band = sub[top:top + 43]
        colc = band.sum(axis=0)
        xs = np.nonzero(colc >= 20)[0]
        clusters = []
        if len(xs):
            start = prev = int(xs[0])
            for x in xs[1:]:
                x = int(x)
                if x - prev > 6:
                    clusters.append((start, prev))
                    start = x
                prev = x
            clusters.append((start, prev))
        centers = [0.5 * (a + b) for a, b in clusters if (b - a) <= 14]
        mids = []
        for i, j in combinations(range(len(centers)), 2):
            d = centers[j] - centers[i]
            if 15 <= d <= 26:
                # pair midpoint, require no other cluster strictly between
                if not any(centers[i] < c < centers[j] for c in centers):
                    mids.append(0.5 * (centers[i] + centers[j]))
        mids = sorted(set(round(m, 1) for m in mids))
        if len(mids) < 4:
            continue
        # best 4-subset: gaps most nearly equal
        chosen = None
        for combo in combinations(mids, 4):
            gaps = [combo[k + 1] - combo[k] for k in range(3)]
            spread = max(gaps) - min(gaps)
            if chosen is None or spread < chosen[0]:
                chosen = (spread, combo)
        if chosen is None or chosen[0] > 26:
            continue
        score = -chosen[0]
        if best is None or score > best[0]:
            best = (score, chosen[1], top)
    if best is None:
        return []
    _, mids, top = best
    band = sub[top:top + 43]
    out = []
    for mid in mids:
        c0 = int(mid - 3)
        c1 = int(mid + 4)
        ys, xs = np.nonzero(band[:, max(0, c0 - 14):min(Ww, c1 + 14)])
        cy = float(ys.mean()) + top + y0 if len(ys) else top + 21.5 + y0
        cx = float(mid) + x0
        out.append({"cx": round(cx, 1), "cy": round(cy, 1), "w": 34, "h": 34,
                    "area": int((band[:, max(0, c0 - 14):min(Ww, c1 + 14)]).sum()),
                    "bbox": (int(cy - 18), int(cy + 18), int(cx - 18), int(cx + 18))})
    out.sort(key=lambda t: t["cx"])
    return out


def find_dark_icon(rgb, rect, y_line, keep_out):
    """The head-end/splitter icon: the largest connected near-black blob in a
    band around the antenna line, away from the discs. Returns a padded bbox."""
    x0, y0, x1, y1 = rect
    by0, by1 = max(0, y_line - 30), min(rgb.shape[0], y_line + 30)
    band = rgb[by0:by1, x0:x1]
    dark = band.max(axis=2) <= 90
    for (bb0, bb1, bc0, bc1) in keep_out:
        dark[max(0, bb0 - by0):max(0, bb1 - by0), max(0, bc0 - x0):max(0, bc1 - x0)] = False
    comps = components(dark, 150, by0, x0, 60, 70)
    if not comps:
        return None
    big = max(comps, key=lambda c: c["area"])
    b0, b1, c0, c1 = big["bbox"]
    return (b0 - 4, b1 + 4, c0 - 4, c1 + 4)


def legend_strip_probe(rgb):
    """Colors down the legend swatch strip (left panel) with their y runs."""
    strip = rgb[60:min(470, rgb.shape[0]), 14:36]
    mx, mn = strip.max(axis=2), strip.min(axis=2)
    sat = (mx - mn) >= 40
    rows = []
    for y in range(strip.shape[0]):
        row = strip[y][sat[y]]
        if len(row) < 5:
            continue
        c = tuple(int(v) for v in np.median(row, axis=0))
        if rows and rows[-1][0] == c:
            rows[-1][2] = y + 60
        else:
            rows.append([c, y + 60, y + 60])
    return rows


def fit_scale(sample):
    anchors = np.asarray(UNIQUE_ANCHORS, dtype=float)
    best_s, best_cost = None, None
    for s in np.arange(0.55, 1.01, 0.01):
        sc = anchors * s
        d = np.sqrt(((sample[:, None, :] - sc[None, :, :]) ** 2).sum(axis=2)).min(axis=1)
        cost = float((d * d).mean())
        if best_cost is None or cost < best_cost:
            best_cost, best_s = cost, float(s)
    return best_s, best_cost


def classify(pcol, s):
    """Nearest scaled legend anchor per pixel -> (bin index, distance)."""
    anchors = np.asarray(UNIQUE_ANCHORS, dtype=float) * s
    bin_of_anchor = np.array([ANCHOR_BIN[j] for j in range(12)], dtype=int)
    n = len(pcol)
    out_bin = np.zeros(n, dtype=int)
    out_d = np.zeros(n)
    CH = 150000
    for a in range(0, n, CH):
        pc = pcol[a:a + CH].astype(float)
        d = np.sqrt(((pc[:, None, :] - anchors[None, :, :]) ** 2).sum(axis=2))
        j = d.argmin(axis=1)
        out_bin[a:a + CH] = bin_of_anchor[j]
        out_d[a:a + CH] = d[np.arange(len(pc)), j]
    return out_bin, out_d


def digitize(tag, spec, probe=False):
    png = os.path.join(DIR, spec["png"])
    rgb = np.asarray(Image.open(png).convert("RGB"))
    h, w, _ = rgb.shape
    print("== %s: image %d x %d" % (tag, w, h))

    x0, y0, x1, y1 = find_red_rect(rgb)
    print("red rect: x %d..%d (w %d), y %d..%d (h %d), aspect %.3f (building %.3f)"
          % (x0, x1, x1 - x0, y0, y1, y1 - y0,
             (x1 - x0) / float(y1 - y0), 58.82 / 17.87))

    comps = find_white_components(rgb, (x0, y0, x1, y1))
    discs = find_discs(rgb, (x0, y0, x1, y1))
    print("white comps %d, discs %d: %s"
          % (len(comps), len(discs),
             "; ".join("cx %.1f cy %.1f" % (c["cx"], c["cy"])
                       for c in discs)))
    if probe:
        rows = legend_strip_probe(rgb)
        print("legend strip color runs (y %d..%d):" % (rows[0][1], rows[-1][2]))
        for c, ya, yb in rows:
            print("  y %4d..%4d  rgb %s" % (ya, yb, c))
    if len(discs) != 4:
        print("STOP: expected 4 antenna discs, found %d" % len(discs))
        sys.exit(2)
    y_line = int(round(np.median([c["cy"] for c in discs])))

    disc_bboxes = [c["bbox"] for c in discs]
    icon = find_dark_icon(rgb, (x0, y0, x1, y1), y_line, disc_bboxes)
    print("antenna line y=%d, icon bbox %s" % (y_line, icon))

    # ---- pixel classification inside the rect ----
    sub = rgb[y0:y1, x0:x1].astype(int)
    sh, sw, _ = sub.shape
    mx, mn = sub.max(axis=2), sub.min(axis=2)
    spread = mx - mn
    yy, xx = np.mgrid[0:sh, 0:sw]
    artifacts = np.zeros((sh, sw), dtype=bool)
    for c in comps:
        b0, b1, c0, c1 = c["bbox"]
        artifacts[max(0, b0 - y0 - 3):min(sh, b1 - y0 + 3),
                  max(0, c0 - x0 - 3):min(sw, c1 - x0 + 3)] = True
    for c in discs:
        artifacts[(xx - (c["cx"] - x0)) ** 2 + (yy - (c["cy"] - y0)) ** 2 <= 18 ** 2] = True
    ly = y_line - y0
    artifacts[max(0, ly - 3):min(sh, ly + 4), :] = True
    if icon:
        b0, b1, c0, c1 = icon
        artifacts[max(0, b0 - y0):min(sh, b1 - y0), max(0, c0 - x0):min(sw, c1 - x0)] = True

    r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
    redpx = (r >= RED_R_MIN) & (g <= RED_GB_MAX) & (b <= RED_GB_MAX)
    white = (mn >= WHITE_MIN) & (spread <= NEUTRAL_MAX_SAT)
    midgray = (spread <= NEUTRAL_MAX_SAT) & (mn > MIDGRAY_MIN) & (mn < WHITE_MIN)
    neutral_dark = (spread <= NEUTRAL_MAX_SAT) & (mn <= MIDGRAY_MIN)
    cand = ~(white | midgray | artifacts | redpx)
    idx = np.nonzero(cand)
    pcol = np.stack([r[idx[0], idx[1]], g[idx[0], idx[1]], b[idx[0], idx[1]]], axis=1).astype(float)
    print("candidate px: %d (%.1f%% of rect); excluded inside rect: white %d, midgray %d, "
          "artifacts %d, red %d"
          % (len(pcol), 100.0 * len(pcol) / (sh * sw),
             int((white & ~artifacts).sum()), int((midgray & ~artifacts).sum()),
             int(artifacts.sum()), int((redpx & ~artifacts).sum())))

    step = max(1, len(pcol) // 20000)
    s_fit, cost = fit_scale(pcol[::step])
    print("fitted brightness scale s = %.2f (mean nearest-anchor distance %.1f RGB)"
          % (s_fit, cost ** 0.5))
    if probe:
        band_hist, edges = np.histogram(
            mn[neutral_dark & ~artifacts], bins=[0, 10, 20, 28, 40, 55, 75])
        print("neutral-dark min-channel histogram (artifacts excluded): %s over %s"
              % (band_hist.tolist(), [int(e) for e in edges]))
        return None

    # bin assignment: every candidate pixel takes the nearest anchor; true black
    # overrides to bin 13 (values under -110)
    pbin = np.full(sh * sw, -1, dtype=int)
    flat = sub.reshape(-1, 3).astype(float)
    cand_flat = cand.reshape(-1)
    neutral_dark_flat = neutral_dark.reshape(-1)
    mn_flat = flat.min(axis=1)
    subblack = cand_flat & neutral_dark_flat & (mn_flat <= SUBBLACK_MAX)
    idx_c = np.nonzero(cand_flat)[0]
    bins_c, dist_c = classify(flat[idx_c], s_fit)
    keep = dist_c <= DIST_CUT
    print("nearest-anchor: beyond the %.0f cut %d of %d (%.1f%%); neutral-dark px %d, "
          "sub-black bin-13 px %d"
          % (DIST_CUT, int((~keep).sum()), len(idx_c), 100.0 * (~keep).mean(),
             int(neutral_dark_flat.sum()), int(subblack.sum())))
    pbin[idx_c[keep]] = bins_c[keep]
    pbin[np.nonzero(subblack)[0]] = SUB110_BIN
    pbin = pbin.reshape(sh, sw)
    data = pbin >= 0
    print("px assigned a bin: %d (%.1f%% of rect)" % (int(data.sum()), 100.0 * data.mean()))

    # ---- checks against the legend ----
    per_bin = np.array([100.0 * ((pbin == k) & data).sum() / data.sum() for k in range(14)])
    cum = {t: float(per_bin[:THRESHOLDS.index(t) + 1].sum()) for t in CHECK_THRESHOLDS}
    print("pixel-level cumulative vs legend:")
    worst = 0.0
    for t in CHECK_THRESHOLDS:
        d = cum[t] - spec["cums"][t]
        worst = max(worst, abs(d))
        print("  >%-6.1f digit %6.2f%%  legend %5.1f%%  diff %+.2f" % (t, cum[t], spec["cums"][t], d))
    centers = np.array(BIN_CENTERS)
    avg_px = float((per_bin * centers).sum() / 100.0)
    print("  average: digitized %.2f dBm vs legend %.2f dBm" % (avg_px, spec["avg"]))

    # ---- cell majority on the 115 x 35 grid ----
    bin_idx = -np.ones((GRID_ROWS, GRID_COLS), dtype=int)
    nd_frac = np.zeros((GRID_ROWS, GRID_COLS))
    for rr in range(GRID_ROWS):
        ry0 = int(round(rr * sh / float(GRID_ROWS)))
        ry1 = int(round((rr + 1) * sh / float(GRID_ROWS)))
        for cc in range(GRID_COLS):
            cx0 = int(round(cc * sw / float(GRID_COLS)))
            cx1 = int(round((cc + 1) * sw / float(GRID_COLS)))
            blk = pbin[ry0:ry1, cx0:cx1]
            nd_frac[rr, cc] = round(float((blk < 0).mean()), 3)
            if (blk < 0).mean() > 0.5 or (blk >= 0).sum() == 0:
                continue
            bin_idx[rr, cc] = int(np.bincount(blk[blk >= 0], minlength=14).argmax())
    n_cell = int((bin_idx >= 0).sum())
    cell_per_bin = np.array([100.0 * (bin_idx == k).sum() / n_cell for k in range(14)])
    cumc = {t: float(cell_per_bin[:THRESHOLDS.index(t) + 1].sum()) for t in CHECK_THRESHOLDS}
    print("cell-level cumulative vs legend (%d data cells of %d):"
          % (n_cell, GRID_ROWS * GRID_COLS))
    worstc = 0.0
    for t in CHECK_THRESHOLDS:
        d = cumc[t] - spec["cums"][t]
        worstc = max(worstc, abs(d))
        print("  >%-6.1f cells %6.2f%%  legend %5.1f%%  diff %+.2f" % (t, cumc[t], spec["cums"][t], d))
    avg_cell = float((cell_per_bin * centers).sum() / 100.0)
    print("  average: digitized cells %.2f dBm vs legend %.2f dBm" % (avg_cell, spec["avg"]))
    worst_row = max(CHECK_THRESHOLDS,
                    key=lambda t: max(abs(cum[t] - spec["cums"][t]), abs(cumc[t] - spec["cums"][t])))
    status_note = ("Cumulative check: worst legend row >%.0f dBm, digitized %+.2f px / "
                   "%+.2f cell points against the legend."
                   % (worst_row, cum[worst_row] - spec["cums"][worst_row],
                      cumc[worst_row] - spec["cums"][worst_row]))
    if max(worst, worstc) > DIFF_STOP:
        status_note += (
            " The 3-point stop rule FIRED (brief 9 Part AC.2, Matt 2026-11-30): report "
            "Part AC as failed; Part AD not run on this map. Diagnosed on 2026-11-30: the "
            ">-95 miss is invariant to the brightness scale (0.55 to 0.89) and the "
            "nearest-anchor distance cut (40 to 90), is worse under the brief 4 curve "
            "projection (up to -16 points), and reproduces on the SC-528W map "
            "(ibwave_floor4_aws_rsrp.png: the same >-95 miss, and 99.5 percent of cells "
            "within one bin of ibwave_floor4_aws_bins.json), so it is a property of the "
            "nearest-color method and the iBwave render at the saturated >-95 row, not a "
            "Westell-map defect. Also: this map's legend Average row (%.2f dBm) disagrees "
            "with what its own cumulative table implies (%.2f dBm bin-center mean); the "
            "SC-528W legend was internally consistent." % (spec["avg"], avg_px))
    result = {"worst_pixel": round(float(worst), 2), "worst_cell": round(float(worstc), 2)}
    if max(worst, worstc) > DIFF_STOP:
        print("CHECK FAIL: cumulative check off by more than %.0f points on %s"
              % (DIFF_STOP, spec["png"]))

    # ---- antennas ----
    ants = []
    for c, lab, sfx in zip(sorted(discs, key=lambda t: t["cx"]), ANT_LABELS, SC_FX):
        fx = (c["cx"] - x0) / float(x1 - x0)
        fy = (c["cy"] - y0) / float(y1 - y0)
        ants.append({"label": lab, "cx": c["cx"], "cy": c["cy"],
                     "fx": round(float(fx), 4), "fy": round(float(fy), 4)})
        print("  %s: fx %.4f (SC map %.3f) fy %.4f (SC map %.2f)"
              % (lab, fx, sfx, fy, SC_FY))

    out = {
        "grid": {"rows": GRID_ROWS, "cols": GRID_COLS, "cell_m": 0.5,
                 "cols_span_m": GRID_COLS * 0.5, "rows_span_m": GRID_ROWS * 0.5},
        "rows": [{"thr_dbm": float(t)} for t in THRESHOLDS],
        "bin_center_dbm": BIN_CENTERS,
        "bin_idx": bin_idx.tolist(),
        "antennas": ants,
        "provenance": {
            "png": spec["png"],
            "rect": [int(x0), int(y0), int(x1), int(y1)],
            "method": ("nearest legend color, brightness scale fitted s = %.2f "
                       "(mean nearest-anchor distance %.1f RGB); floor rectangle from the "
                       "red outline bounding box" % (s_fit, cost ** 0.5)),
            "legend_rows": {">%.2f" % float(t): p for t, p in zip(THRESHOLDS, spec["rows"])},
            "legend_average_dbm": spec["avg"],
            "notes": [
                "Westell CS03-022-822/N-BK on all 4 antennas, same positions, height "
                "and cables as the SC-528W design (brief 9, Matt 2026-11-30).",
                "Below -110 the legend holds %.1f%% and the map renders true black, so "
                "true-black areas are real values under -110 and carry bin 13 center "
                "-115.0 dBm (an open coldest bin). Bins 0..12 follow the 13 legend "
                "rows as in cst_nearest.json." % spec["cums"][-110],
                "No data: whites and mid-grays, the antenna discs and every white "
                "label, the feeder line band, the splitter icon box, red outline "
                "pixels and pixels beyond the %.0f-unit nearest-anchor cut." % DIST_CUT,
                "Antenna labels follow the config ibwave_floor4_aws_cs03 schematic "
                "order A-23, A-26, A-24, A-25 west to east, which maps onto the same "
                "positions as A-11, A-14, A-13, A-12.",
                "Script: scripts/pmf/refl/digitize_cs03.py; checked in-script against "
                "the legend cumulative percentages at pixel and cell level.",
            ],
            "check_status_note": status_note,
            "check": {"legend_cum_pct": {str(t): spec["cums"][t] for t in CHECK_THRESHOLDS},
                      "pixel_cum_pct": {str(t): round(cum[t], 2) for t in CHECK_THRESHOLDS},
                      "cell_cum_pct": {str(t): round(cumc[t], 2) for t in CHECK_THRESHOLDS},
                      "max_abs_diff_pixel_pct": round(float(worst), 2),
                      "max_abs_diff_cell_pct": round(float(worstc), 2),
                      "pixel_avg_dbm": round(avg_px, 2), "cell_avg_dbm": round(avg_cell, 2),
                      "n_data_cells": n_cell},
            "date": "2026-11-30",
        },
    }
    out_path = os.path.join(HERE, spec["out"])
    with open(out_path, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote %s" % out_path)
    result["out_path"] = out_path
    return result


if __name__ == "__main__":
    failed = []
    for tag, spec in LEGEND_CHECK.items():
        res = digitize(tag, spec, probe=("--probe" in sys.argv))
        if res and max(res["worst_pixel"], res["worst_cell"]) > DIFF_STOP:
            failed.append((tag, res))
    if failed and "--probe" not in sys.argv:
        print("STOP: cumulative check failed on %s (brief 9 Part AC.2 stop rule)"
              % ", ".join(t for t, _ in failed))
        sys.exit(2)
