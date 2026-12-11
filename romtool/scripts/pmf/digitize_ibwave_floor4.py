"""Digitize Matt's iBwave floor 4 AWS RSRP prediction map onto the 0.5 m map grid
(brief 4, Part L).

Input:  scripts/pmf/sugarhouse-26-01038/ibwave_floor4_aws_rsrp.png
        (iBwave RSRP heat map, Verizon 2100 MHz AWS LTE, 4 antennas A-11,
        A-14, A-13, A-12 on the corridor centerline fed through splitter S-5.
        iBwave reports average -80.41 dBm and 97.6% of the area above -103 dBm.)
Output: scripts/pmf/sugarhouse-26-01038/ibwave_floor4_aws_bins.json

Method (all measured on this image; see the JSON provenance):
1. Legend: one vertical strip whose flat segments run hot to cold with a notch
   at every legend row. Measured pairing (text row -> its region color):
   >-40 magenta, >-50 magenta (the top magenta segment covers both rows, both
   empty), >-60 red, >-65 orange, >-70 yellow, >-75 yellow-green, >-80 green,
   >-85 teal, >-90 dark green, >-95 cyan, >-100 light blue, >-103 navy,
   >-110 charcoal. Below -110 is black and that row shows 100.0%, so no map
   value lies under -110: the map's near-black areas are the -110..-103 bin's
   own dark render (the legend's charcoal), not missing data.
2. The heat map renders the palette darker (about 0.74x) and quantizes the
   gradient into ~1 dB steps. One brightness scalar s is fitted so the
   s-scaled swatch curve passes through the rendered colors; each colored
   pixel is projected onto the piecewise-linear curve through the s-scaled
   swatches (vertices at the legend thresholds) and reads its RSRP VALUE from
   the projection parameter. Value bins are the legend rows.
3. No data: pixels beyond the projection distance cut (pure black plan hatch,
   sheet text, symbol ink), whites and mid-grays (plan furniture), the antenna
   symbol discs and their labels, the feeder line, and the S-5 box.
4. Each 115 x 35 cell takes the majority value bin of its pixels, recorded as
   the bin lower edge; no data where most of the cell's pixels are no data.
5. Check: digitized bin and cumulative percentages vs the legend's, both at
   pixel level and cell level.

Usage: uv run --no-project --with numpy --with pillow python -I scripts/pmf/digitize_ibwave_floor4.py
"""
import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(HERE, "sugarhouse-26-01038")
PNG = os.path.join(DIR, "ibwave_floor4_aws_rsrp.png")
OUT = os.path.join(DIR, "ibwave_floor4_aws_bins.json")

GRID_COLS, GRID_ROWS = 115, 35  # the 0.5 m map grid, briefs 2 and 3

# Legend rows (label, threshold dBm, cumulative %, anchor rgb, swatch y range).
# Anchor pairing measured on the image; thresholds and cums per the brief.
LEGEND_ROWS = [
    (">-40.00", -40.0, 0.0, (255, 55, 255), "59-96 (shared with >-50)"),
    (">-50.00", -50.0, 0.0, (255, 55, 255), "59-96 (shared with >-40)"),
    (">-60.00", -60.0, 0.0, (255, 55, 55), "97-134"),
    (">-65.00", -65.0, 0.0, (255, 135, 55), "135-152"),
    (">-70.00", -70.0, 2.3, (255, 215, 55), "153-172"),
    (">-75.00", -75.0, 7.8, (255, 255, 55), "173-190"),
    (">-80.00", -80.0, 16.3, (55, 255, 55), "191-210"),
    (">-85.00", -85.0, 24.9, (55, 199, 91), "211-229"),
    (">-90.00", -90.0, 39.6, (55, 140, 55), "230-247"),
    (">-95.00", -95.0, 65.5, (55, 255, 255), "248-267"),
    (">-100.00", -100.0, 93.7, (95, 135, 255), "268-285"),
    (">-103.00", -103.0, 97.6, (55, 55, 202), "286-297"),
    (">-110.00", -110.0, 100.0, (55, 55, 55), "298-322"),
]
THRESHOLDS = [r[1] for r in LEGEND_ROWS]
CUMS = [r[2] for r in LEGEND_ROWS]

# The 12 unique swatch colors hot to cold. Vertex i sits at the value where
# that color is a bin edge: magenta at -50 (the top segment covers the two
# empty >-40/>-50 rows), red -60, orange -65, ... navy -103, charcoal -110.
UNIQUE_ANCHORS = [(255, 55, 255), (255, 55, 55), (255, 135, 55), (255, 215, 55),
                  (255, 255, 55), (55, 255, 55), (55, 199, 91), (55, 140, 55),
                  (55, 255, 255), (95, 135, 255), (55, 55, 202), (55, 55, 55)]
VERTEX_VALUES = [-50.0, -60.0, -65.0, -70.0, -75.0, -80.0, -85.0, -90.0,
                 -95.0, -100.0, -103.0, -110.0]
# pixels hotter than -50 land in rows 1..2; bin k covers
# [THRESHOLDS[k], THRESHOLDS[k-1]) (row 0: at or above -40).

SAT_MIN = 60            # heat pixel: channel spread at least this
NEUTRAL_MAX_SAT = 25    # neutral pixel: channel spread at most this
DARK_MAX_MIN = 70       # dark neutral (charcoal bin) upper min-channel
DIST_CUT = 30.0         # projection distance cut in s-scaled RGB
X_LEFT_MIN = 180        # everything left of this is the legend panel
Y_TOP_MIN = 250         # everything above this is sheet furniture

CLAUDE_EST = {"A-11": (0.10, 0.48), "A-14": (0.35, 0.48),
              "A-13": (0.63, 0.48), "A-12": (0.87, 0.48)}


def longest_run(mask):
    """(start, end) of the longest contiguous True run of a 1-D bool array."""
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


def find_building_rect(sm):
    """Bounding box of the solid colored block right of the legend: the longest
    contiguous run of columns (then rows) whose colored-pixel count is at
    least 30% of the best. Returns (x0, y0, x1, y1) half-open."""
    col = sm[Y_TOP_MIN:, X_LEFT_MIN:].sum(axis=0).astype(float)
    a, b = longest_run(col >= 0.30 * col.max())
    x0, x1 = a + X_LEFT_MIN, b + X_LEFT_MIN
    rows_in = sm[Y_TOP_MIN:, x0:x1].sum(axis=1).astype(float)
    c, d = longest_run(rows_in >= 0.30 * rows_in.max())
    y0, y1 = c + Y_TOP_MIN, d + Y_TOP_MIN
    col = sm[Y_TOP_MIN:y1, x0:x1].sum(axis=0).astype(float)
    a, b = longest_run(col >= 0.30 * col.max())
    x0, x1 = a + x0, b + x0
    return x0, y0, x1, y1


def find_white_components(rgb, rect):
    """Antenna symbol circles and their label boxes: neutral-white blobs.
    Returns [(cx, cy, area, fill, h, w, (y0,y1,x0,x1) bbox in image px)]."""
    from collections import deque
    x0, y0, x1, y1 = rect
    r = rgb[max(0, y0 - 20):y1 + 20, max(0, x0 - 20):x1 + 20]
    mx = r.max(axis=2)
    mn = r.min(axis=2)
    white = (mn >= 225) & ((mx - mn) <= NEUTRAL_MAX_SAT)
    seen = np.zeros(white.shape, dtype=bool)
    out = []
    hh, ww = white.shape
    oy, ox = y0 - 20, x0 - 20
    for yy in range(hh):
        for xx in range(ww):
            if not white[yy, xx] or seen[yy, xx]:
                continue
            q = deque([(yy, xx)])
            seen[yy, xx] = True
            cells = []
            while q:
                cy, cx = q.popleft()
                cells.append((cy, cx))
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < hh and 0 <= nx < ww and white[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
            if len(cells) < 120:
                continue
            arr = np.array(cells)
            hs = int(arr[:, 0].max() - arr[:, 0].min() + 1)
            ws = int(arr[:, 1].max() - arr[:, 1].min() + 1)
            if hs < 10 or ws < 10 or hs > 60 or ws > 60:
                continue
            bbox = (int(arr[:, 0].min()) + oy, int(arr[:, 0].max()) + oy + 1,
                    int(arr[:, 1].min()) + ox, int(arr[:, 1].max()) + ox + 1)
            out.append((round(float(arr[:, 1].mean()) + ox, 1),
                        round(float(arr[:, 0].mean()) + oy, 1),
                        len(cells), round(len(cells) / float(hs * ws), 3),
                        hs, ws, bbox))
    out.sort(key=lambda t: t[0])
    return out


def curve_project(pixels, s, pts, vals):
    """Nearest point on the s-scaled piecewise-linear curve; returns
    (v_est, dist) per pixel. Segment j connects s*pts[j] and s*pts[j+1] and
    spans values vals[j]..vals[j+1] linearly."""
    cpts = [np.asarray(p, dtype=float) * s for p in pts]
    n = len(pixels)
    best_v = np.zeros(n)
    best_d = np.full(n, np.inf)
    for j in range(len(cpts) - 1):
        A, B = cpts[j], cpts[j + 1]
        D = B - A
        dd = float(np.dot(D, D))
        t = np.clip(((pixels - A[None, :]) * D[None, :]).sum(axis=1) / dd, 0.0, 1.0)
        proj = A[None, :] + t[:, None] * D[None, :]
        dist = np.linalg.norm(pixels - proj, axis=1)
        vj = vals[j] + t * (vals[j + 1] - vals[j])
        upd = dist < best_d
        best_d[upd] = dist[upd]
        best_v[upd] = vj[upd]
    return best_v, best_d


def main():
    img = Image.open(PNG).convert("RGB")
    rgb = np.asarray(img)
    h, w, _ = rgb.shape
    print("image: %d x %d px" % (w, h))
    mx = rgb.max(axis=2)
    mn = rgb.min(axis=2)
    sm = (mx - mn) >= SAT_MIN

    rect = find_building_rect(sm)
    x0, y0, x1, y1 = rect
    print("building rect: x %d..%d (w %d), y %d..%d (h %d)"
          % (x0, x1, x1 - x0, y0, y1, y1 - y0))

    comps = find_white_components(rgb, rect)
    print("white components (symbol circles + labels):")
    for c in comps:
        print("  cx=%.1f cy=%.1f area=%d fill=%.2f span %dx%d bbox y%d..%d x%d..%d"
              % (c[0], c[1], c[2], c[3], c[4], c[5], c[6][0], c[6][1], c[6][2], c[6][3]))

    # feeder line row: most all-channel-dark pixels across the rect width
    darkline = (mx <= 90)
    line_counts = darkline[y0:y1, x0:x1].sum(axis=1)
    y_line = int(np.argmax(line_counts)) + y0
    print("feeder line row: y=%d (max row dark px %d)" % (y_line, line_counts.max()))

    # circle centers: each label box has its symbol disc above it on the line.
    # The antenna discs give a consistent white mid-column across +-16 rows off
    # the line; the S-5 label sits under a dark box and has no white disc.
    y_line = int(np.argmax(line_counts)) + y0
    centers = []
    for c in comps:
        bx0, bx1 = c[6][2] - 10, c[6][3] + 10
        mids = []
        for dy in range(-16, 11):
            if abs(dy) <= 3:  # the feeder line and its antialiasing rows
                continue
            row = rgb[y_line + dy, bx0:bx1]
            rmax = row.max(axis=1)
            rmin = row.min(axis=1)
            neutral = ((rmax - rmin) <= NEUTRAL_MAX_SAT) & (rmin >= 225)
            xs = np.nonzero(neutral)[0]
            if len(xs) >= 8 and (xs.max() - xs.min()) <= 30:
                mids.append(0.5 * (xs.min() + xs.max()) + bx0)
        if len(mids) >= 6:
            med0 = float(np.median(mids))
            kept = [m for m in mids if abs(m - med0) <= 4.0]
            if len(kept) >= 6:
                med = float(np.median(kept))
                if max(kept) - min(kept) <= 3.0:
                    centers.append((round(med, 1), round(float(y_line), 1)))
    centers.sort(key=lambda t: t[0])
    names = ["A-11", "A-14", "A-13", "A-12"]
    while len(centers) < 4:
        centers.append((float("nan"), float(y_line)))
    ants = []
    print("antenna centers and fractions of the rectangle:")
    for (cx, cy), nm in zip(centers, names):
        fx = (cx - x0) / float(x1 - x0)
        fy = (cy - y0) / float(y1 - y0)
        est = CLAUDE_EST[nm]
        print("  %s: cx=%.1f cy=%.1f  fx %.4f (claude %.2f) fy %.4f (claude %.2f)"
              % (nm, cx, cy, fx, est[0], fy, est[1]))
        ants.append({"label": nm, "cx": cx, "cy": cy,
                     "fx": round(float(fx), 4), "fy": round(float(fy), 4)})

    # S-5: darkest box on the line between the 2nd and 3rd antennas (A-14, A-13)
    pair = sorted(a["cx"] for a in ants if a["cx"] == a["cx"])
    ax14, ax13 = pair[1], pair[2]
    seg = rgb[y_line - 16:y_line + 16, int(ax14) + 16:int(ax13) - 16]
    sd = seg.max(axis=2) <= 90
    ys, xs = np.nonzero(sd)
    s5 = None
    if len(ys) > 100:
        sx = float(xs.mean()) + ax14 + 16
        sy = float(ys.mean()) + y_line - 16
        s5 = {"cx": round(sx, 1), "cy": round(sy, 1),
              "fx": round((sx - x0) / float(x1 - x0), 4),
              "fy": round((sy - y0) / float(y1 - y0), 4)}
        print("S-5 box: center (%.1f, %.1f) fx %.4f fy %.4f" % (s5["cx"], s5["cy"], s5["fx"], s5["fy"]))

    if len(sys.argv) > 1 and sys.argv[1] == "--probe":
        print("(probe: no JSON written)")
        return

    # ---- digitization ----
    sub = rgb[y0:y1, x0:x1].astype(float)
    sh, sw, _ = sub.shape
    pflat = sub.reshape(-1, 3)
    pmx = pflat.max(axis=1)
    pmn = pflat.min(axis=1)
    pspread = pmx - pmn
    dark_neutral = (pspread <= NEUTRAL_MAX_SAT) & (pmn <= DARK_MAX_MIN)
    colored = ((pspread >= SAT_MIN) | dark_neutral) \
        & ~((pspread <= NEUTRAL_MAX_SAT) & (pmn > DARK_MAX_MIN)) \
        & ~(pmn >= 225)
    idx = np.nonzero(colored)[0]
    print("colored candidate px: %d (%.1f%% of rect)"
          % (len(idx), 100.0 * len(idx) / pflat.shape[0]))
    pcol = pflat[idx]

    sample = pcol if len(pcol) <= 20000 else pcol[::len(pcol) // 20000 + 1]
    best_s, best_cost = None, None
    for s in np.arange(0.55, 1.01, 0.01):
        _v, d = curve_project(sample, float(s), UNIQUE_ANCHORS, VERTEX_VALUES)
        cost = float((d * d).mean())
        if best_cost is None or cost < best_cost:
            best_cost, best_s = cost, float(s)
    print("fitted brightness scale s = %.2f (rms projection distance %.1f RGB units)"
          % (best_s, best_cost ** 0.5))

    v_est, dist = curve_project(pcol, best_s, UNIQUE_ANCHORS, VERTEX_VALUES)
    keep = dist <= DIST_CUT
    print("px beyond the %.0f-unit cut: %d (%.1f%% of colored)"
          % (DIST_CUT, int((~keep).sum()), 100.0 * (~keep).mean()))
    dkept = dist[keep]
    print("kept projection distance: mean %.1f p50 %.1f p90 %.1f" %
          (dkept.mean(), float(np.percentile(dkept, 50)), float(np.percentile(dkept, 90))))

    binpix = np.full(len(pflat), -1, dtype=int)
    vv = v_est[keep]
    b = np.full(len(vv), -1, dtype=int)
    for k in range(12, -1, -1):  # cold first; the last hit wins = the hottest bin
        b[vv >= THRESHOLDS[k]] = k
    binpix[idx[keep]] = b
    data = binpix >= 0
    print("px assigned to a bin: %d (%.1f%% of rect)" % (data.sum(), 100.0 * data.mean()))

    per_bin = np.array([100.0 * ((binpix == k) & data).sum() / data.sum() for k in range(13)])
    cum_pixel = np.array([per_bin[:k + 1].sum() for k in range(13)])
    print("pixel-level per-bin (digitized vs legend per-bin):")
    for k in range(13):
        share = CUMS[k] - (CUMS[k - 1] if k else 0.0)
        print("  bin [%6.1f, %-6.1f)  digit %6.2f%%  legend %5.2f%%"
              % (THRESHOLDS[k], THRESHOLDS[k - 1] if k else -40.0, per_bin[k], share))
    print("pixel-level cumulative (digitized vs legend):")
    worst = 0.0
    for k in range(13):
        d = cum_pixel[k] - CUMS[k]
        worst = max(worst, abs(d))
        print("  >%6.1f  digit %6.2f%%  legend %5.1f%%  diff %+.2f"
              % (THRESHOLDS[k], cum_pixel[k], CUMS[k], d))
    print("max |diff| (pixel level): %.2f points" % worst)

    # average cross-check: the legend's Average row vs the digitized field and
    # vs what the legend's own cumulative percentages imply (bin centers)
    center = [((THRESHOLDS[k] + (THRESHOLDS[k - 1] if k else -37.5)) / 2.0)
              for k in range(13)]
    stated_avg = -80.41
    digit_avg = float(sum(per_bin[k] * center[k] for k in range(13)) / 100.0)
    warm_edge = float(sum(per_bin[k] * (THRESHOLDS[k - 1] if k else -37.5)
                          for k in range(13)) / 100.0)
    cold_edge = float(sum(per_bin[k] * THRESHOLDS[k] for k in range(13)) / 100.0)
    legend_implied = float(sum((CUMS[k] - (CUMS[k - 1] if k else 0.0)) * center[k]
                               for k in range(13)) / 100.0)
    legend_warm = float(sum((CUMS[k] - (CUMS[k - 1] if k else 0.0))
                            * (THRESHOLDS[k - 1] if k else -37.5) for k in range(13)) / 100.0)
    legend_cold = float(sum((CUMS[k] - (CUMS[k - 1] if k else 0.0)) * THRESHOLDS[k]
                            for k in range(13)) / 100.0)
    print("average cross-check: legend Average row states %.2f dBm; digitized "
          "bin-center mean %.2f (within-bin bounds %.2f..%.2f); the legend's own "
          "cumulative percentages imply a mean of %.2f (bounds %.2f..%.2f)"
          % (stated_avg, digit_avg, cold_edge, warm_edge, legend_implied,
             legend_cold, legend_warm))

    # artifact mask in rect coordinates
    yy, xx = np.mgrid[0:sh, 0:sw]
    mask = (~data).reshape(sh, sw).copy()
    for a in ants:
        if a["cx"] != a["cx"]:
            continue
        ax, ay = a["cx"] - x0, y_line - y0
        mask[(xx - ax) ** 2 + (yy - ay) ** 2 <= 17.0 ** 2] = True
    for c in comps:
        m = c[6]
        mask[max(0, m[0] - y0 - 3):min(sh, m[1] - y0 + 3),
             max(0, m[2] - x0 - 3):min(sw, m[3] - x0 + 3)] = True
    ly = y_line - y0
    mask[max(0, ly - 2):min(sh, ly + 3), :] = True
    if s5:
        sx, sy = s5["cx"] - x0, s5["cy"] - y0
        mask[(xx - sx) ** 2 + (yy - sy) ** 2 <= 16.0 ** 2] = True

    # resample to the 115 x 35 grid
    bp2 = binpix.reshape(sh, sw)
    bin_idx = -np.ones((GRID_ROWS, GRID_COLS), dtype=int)
    nd_frac = np.zeros((GRID_ROWS, GRID_COLS))
    for r in range(GRID_ROWS):
        ry0 = int(round(r * sh / float(GRID_ROWS)))
        ry1 = int(round((r + 1) * sh / float(GRID_ROWS)))
        for c in range(GRID_COLS):
            cx0 = int(round(c * sw / float(GRID_COLS)))
            cx1 = int(round((c + 1) * sw / float(GRID_COLS)))
            m = mask[ry0:ry1, cx0:cx1]
            nd_frac[r, c] = round(float(m.mean()), 3)
            n_data = int((~m).sum())
            if n_data == 0 or m.mean() > 0.5:
                continue
            cnt = np.bincount(bp2[ry0:ry1, cx0:cx1][~m].astype(int), minlength=13)
            if cnt.sum() == 0:
                continue
            bin_idx[r, c] = int(cnt.argmax())

    n_cell = int((bin_idx >= 0).sum())
    print("cells with data: %d of %d" % (n_cell, GRID_ROWS * GRID_COLS))
    cell_per_bin = np.array([100.0 * (bin_idx == k).sum() / n_cell for k in range(13)])
    cell_cum = np.array([cell_per_bin[:k + 1].sum() for k in range(13)])
    print("cell-level per-bin (digitized vs legend):")
    for k in range(13):
        share = CUMS[k] - (CUMS[k - 1] if k else 0.0)
        print("  bin [%6.1f, %-6.1f)  cells %6.2f%%  legend %5.2f%%"
              % (THRESHOLDS[k], THRESHOLDS[k - 1] if k else -40.0, cell_per_bin[k], share))
    print("cell-level cumulative (digitized vs legend):")
    worstc = 0.0
    for k in range(13):
        d = cell_cum[k] - CUMS[k]
        worstc = max(worstc, abs(d))
        print("  >%6.1f  cells %6.2f%%  legend %5.1f%%  diff %+.2f"
              % (THRESHOLDS[k], cell_cum[k], CUMS[k], d))
    print("max |diff| (cell level): %.2f points" % worstc)

    lower = list(THRESHOLDS)
    center = [((THRESHOLDS[k] + (THRESHOLDS[k - 1] if k else -37.5)) / 2.0)
              for k in range(13)]

    out = {
        "grid": {"rows": GRID_ROWS, "cols": GRID_COLS, "cell_m": 0.5,
                 "cols_span_m": GRID_COLS * 0.5, "rows_span_m": GRID_ROWS * 0.5},
        "rows": [{"row": LEGEND_ROWS[k][0], "thr_dbm": THRESHOLDS[k],
                  "cum_pct": CUMS[k], "anchor_rgb": list(LEGEND_ROWS[k][3]),
                  "swatch_y": LEGEND_ROWS[k][4], "lo_dbm": THRESHOLDS[k],
                  "hi_dbm": (THRESHOLDS[k - 1] if k else None),
                  "center_dbm": center[k]}
                 for k in range(13)],
        "bin_lower_dbm": lower,
        "bin_center_dbm": center,
        "bin_idx": bin_idx.tolist(),
        "bin_value": [[(lower[v] if v >= 0 else None) for v in row] for row in bin_idx.tolist()],
        "nodata_frac": [[round(float(v), 3) for v in row] for row in nd_frac],
        "antennas": ants,
        "claude_est_fractions": CLAUDE_EST,
        "s5": s5,
        "feeder_line_y": int(y_line),
        "rect_px": {"x0": int(x0), "y0": int(y0), "x1": int(x1), "y1": int(y1),
                    "w": int(x1 - x0), "h": int(y1 - y0)},
        "image": {"path": "ibwave_floor4_aws_rsrp.png", "w": int(w), "h": int(h)},
        "check": {"legend_cum_pct": CUMS,
                  "pixel_cum_pct": [round(float(v), 2) for v in cum_pixel],
                  "pixel_per_bin_pct": [round(float(v), 2) for v in per_bin],
                  "cell_cum_pct": [round(float(v), 2) for v in cell_cum],
                  "cell_per_bin_pct": [round(float(v), 2) for v in cell_per_bin],
                  "max_abs_diff_pixel_pct": round(float(worst), 2),
                  "max_abs_diff_cell_pct": round(float(worstc), 2),
                  "n_data_cells": n_cell,
                  "brightness_scale": round(float(best_s), 3),
                  "rms_projection_rgb": round(float(best_cost) ** 0.5, 2)},
        "provenance": {
            "source": "ibwave_floor4_aws_rsrp.png (iBwave RSRP prediction, floor 4, "
                      "Verizon 2100 MHz AWS LTE, antennas A-11, A-14, A-13, A-12 fed "
                      "through splitter S-5; iBwave average -80.41 dBm, 97.6% above "
                      "-103 dBm)",
            "legend_reading": "legend rows, thresholds and cumulative percentages per "
                              "brief 4; row-to-swatch pairing measured on the image "
                              "(zoomed crops plus segment ends at each row notch): the "
                              "top magenta segment covers the empty >-40 and >-50 "
                              "rows, then red >-60, orange >-65, yellow >-70, "
                              "yellow-green >-75, green >-80, teal >-85, dark green "
                              ">-90, cyan >-95, light blue >-100, navy >-103, "
                              "charcoal >-110; below -110 is black and that row shows "
                              "100.0%, so no map value lies below -110: the map's "
                              "near-black areas are the -110..-103 bin's own dark "
                              "render (charcoal), including the cores",
            "method": "one brightness scalar s is fitted so the s-scaled legend "
                      "swatch curve matches the rendered colors; each colored pixel "
                      "is projected onto the piecewise-linear curve through the "
                      "s-scaled swatches (vertices at the legend thresholds, magenta "
                      "at -50 through charcoal at -110) and takes its RSRP value "
                      "from the projection parameter; value bins are the legend "
                      "rows. No data: projection distance beyond the cut (pure "
                      "black hatch, sheet text, symbol ink), whites and mid-grays "
                      "(plan furniture), the antenna symbol discs and their labels, "
                      "the feeder line band and the S-5 box. Each cell takes the "
                      "majority value bin of its pixels; the bin lower edge is its "
                      "value.",
            "brightness_note": "the map renders the legend palette at about 0.74x "
                               "brightness with ~1 dB quantization steps; the fitted "
                               "s and the projection distance statistics are recorded "
                               "in check",
            "rectangle_mapping": "grid cell (r, c) covers the fractional band "
                                 "[c/115, (c+1)/115) of the building rectangle in x "
                                 "and [r/35, (r+1)/35) in y; the model canvas is "
                                 "57.5 x 17.5 m at 0.5 m cells while the measured "
                                 "building faces are 58.82 x 17.87 m, so the "
                                 "fractional squeeze is inherited from the model map",
            "script": "scripts/pmf/digitize_ibwave_floor4.py",
        },
    }
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote %s" % OUT)

    # QA render for visual inspection (scratch, not the worktree)
    qa_dir = os.environ.get("TMPDIR") or os.path.expandvars(r"$LOCALAPPDATA\Temp")
    qa = Image.new("RGB", (GRID_COLS * 6, GRID_ROWS * 6), (255, 255, 255))
    px = qa.load()
    for r in range(GRID_ROWS):
        for c in range(GRID_COLS):
            v = bin_idx[r, c]
            col = (225, 225, 225) if v < 0 else tuple(int(x) for x in LEGEND_ROWS[v][3])
            for dy in range(6):
                for dx in range(6):
                    px[c * 6 + dx, r * 6 + dy] = col
    qa.save(os.path.join(qa_dir, "digitized_bins_qa.png"))
    print("qa render: %s" % os.path.join(qa_dir, "digitized_bins_qa.png"))


if __name__ == "__main__":
    main()
