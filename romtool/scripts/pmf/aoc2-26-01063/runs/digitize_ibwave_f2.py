"""Digitize Matt's iBwave AOC2 floor 2 RSRP screenshot (brief 18, Part DA.2).

Inputs (read only):
  side-session note folder / ibwave-aoc2-f2-aws-surecall.png  (Matt's screenshot)
  scripts/pmf/aoc2-26-01063/aoc2_f2_walls.json                (outline polygon, ppm)

Method (report 4 as precedent, with the deviations the measurements forced):
  1. Legend: detect the 13 blue label rows of the legend box; each row's chip
     color is the median of the chip strip inside that row's label interval
     (the strip is continuous; rows -40 and -50 share magenta, so 13 rows
     give 12 chip colors; legend bin k spans (T[k], T[k+1]]).
  2. Map pixels: brightness scalar s (rendered color ~= s * chip color,
     report 4); projection onto the piecewise-linear curve through the
     s-scaled colors at the bin centers; projection cut 30; a vertex-first
     rule (a pixel at least as close to a chip vertex as to any curve
     segment reads that vertex's bin value, which keeps every flat chip on
     its own bin instead of tie-breaking into a neighbor) and a charcoal
     vertex for the under -103 dark render (report 4 found the same dark
     render on Sugar House floor 4). Thin annotation features (red room
     outlines, the blue design line, callout ink) die under a 5x5 erosion
     and are excluded like report 4's feeder band; the legend box is
     excluded by rectangle.
  3. Registration: the largest palette component of the CLOSED colored mask
     (binary closing bridges the CAD linework that crosses the colors),
     holes filled; anisotropic scale + translation fit against the
     walls-file outline polygon, coarse-to-fine; residual in metres (ppm).
  4. Antenna discs: white circular blobs inside the colored region, three
     rows of four, labeled per the brief's port lists by west-to-east order.
  5. Output: the digitized RSRP value at the registered position of every
     engine grid point (285 x 163, step 1) and the share check against the
     legend column.

Output: runs/ibwave_f2_ibwave_bins.json (stderr is the run log).
"""
import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
SHOT = (r"C:\Users\MattBusdiecker\AppData\Local\Claude-Data\claude_pzs8sxrjxfjjc"
        r"\side-session-notes\local_cf87e415-e98c-43ec-a6ab-45eef5cfa4f1"
        r"\ibwave-aoc2-f2-aws-surecall.png")
AOC = os.path.dirname(HERE)
FLOOR_JSON = os.path.join(AOC, "aoc2_f2_walls.json")
OUT_JSON = os.path.join(HERE, "ibwave_f2_ibwave_bins.json")

THRESH = [-40, -50, -60, -65, -70, -75, -80, -85, -90, -95, -100, -103, -110]
# the brief's legend column (shares at or above each level, percent)
LEGEND_PCT = {-60: 0.0, -65: 0.0, -70: 1.2, -75: 5.6, -80: 17.1, -85: 51.9,
              -90: 77.3, -95: 87.9, -100: 95.0, -103: 97.0, -110: 100.0}
PORTS = {  # row -> [labels west to east]; Matt's screenshot, brief 18
    "north": ["A-8", "A-11", "A-10", "A-9"],
    "connector": ["A-32", "A-35", "A-34", "A-33"],
    "south": ["A-20", "A-23", "A-22", "A-21"],
}
CUT = 30


def bin_index_of(v):
    """Legend bin k for value v: (T[k], T[k+1]]; -1 = no data; -2 <= -110."""
    if v is None or v != v:
        return -1
    if v <= -110.0:
        return -2
    for k in range(12):
        if v > THRESH[k + 1]:
            return k
    return -1


def main():
    from scipy import ndimage as ndi
    from scipy.spatial import cKDTree

    log = sys.stderr
    img = Image.open(SHOT).convert("RGB")
    arr = np.asarray(img, dtype=np.int32)
    H, W = arr.shape[:2]
    sat = np.abs(arr.max(axis=2) - arr.min(axis=2))
    print("screenshot:", img.size, "(read only)", file=log)

    # ---- 1. legend label rows -------------------------------------------------
    y0b, y1b, x0b, x1b = 40, 360, 50, 320
    box = (slice(y0b, y1b), slice(x0b, x1b))
    bl = (arr[box][..., 2] > arr[box][..., 0] + 25) & \
         (arr[box][..., 2] > arr[box][..., 1] + 25)
    rowbl = bl.sum(axis=1)
    ys = np.where(rowbl > 6)[0]
    lines, cur = [], [ys[0]]
    for y in ys[1:]:
        if y - cur[-1] <= 3:
            cur.append(y)
        else:
            lines.append(cur); cur = [y]
    lines.append(cur)
    centers = [y0b + (l[0] + l[-1]) / 2.0 for l in lines]
    centers = [c for c in centers if 50.0 <= c <= 335.0]
    print("legend label rows: %d  centers %s" % (len(centers),
          [round(c, 1) for c in centers]), file=log)
    assert len(centers) == 13, "expected 13 legend rows"

    # ---- chip strip: color of each row's chip between consecutive labels -----
    cxa, cxb = 12, 28
    stripe = arr[:, cxa:cxb]
    chipsat = np.abs(stripe.max(axis=2) - stripe.min(axis=2)) > 45
    colors12 = []
    for i in range(12):
        y_0 = int(centers[i]) + 3
        y_1 = int(centers[i + 1]) - 1
        rows = [y for y in range(y_0, y_1) if chipsat[y].sum() >= 8]
        assert rows, "no chip pixels in label interval %d (%s)" % (i, THRESH[i])
        m = np.median(arr[rows][:, cxa:cxb][chipsat[rows]], axis=0)
        colors12.append(m.astype(float))
        print("   label %6.1f band y %d..%d rgb %s" %
              (centers[i], rows[0], rows[-1], m.round(1).tolist()), file=log)
    bin_centers = [(THRESH[i] + THRESH[i + 1]) / 2.0 for i in range(12)]
    # the under -103 dark render (report 4, Sugar House floor 4): the map
    # paints the (-110, -103] bin near-dark instead of the chip color, so the
    # -106.5 vertex carries charcoal (the measured dark cluster) as the cold
    # end, with a clamp vertex below it
    charcoal = np.array([[55.0, 55.0, 55.0]])
    anchors = np.vstack([np.array(colors12[:11]), charcoal, charcoal])
    vals_anchor = np.array(bin_centers[:11] + [THRESH[12] + 3.0, THRESH[12] - 6.0])
    print("curve vertices:", np.round(vals_anchor, 2).tolist(), file=log)

    # ---- 2. map pixels + projection -------------------------------------------
    map_band = (sat > 50) | ((arr.max(axis=2) < 200) & (arr.max(axis=2) > 40))
    map_band[:350, :160] = False    # legend box and sheet margin (top left)
    thin = map_band & ~ndi.binary_erosion(map_band, np.ones((5, 5)))
    ys_, xs_ = np.where(map_band & ~thin)
    sub = arr[ys_, xs_].astype(float)
    print("map candidate px: %d, thin-feature px removed: %d" %
          (len(sub), int(thin.sum())), file=log)

    def project(block, s):
        c = anchors * s
        d_vert = np.linalg.norm(block[:, None, :] - c[None, :, :], axis=2)
        kv = d_vert.argmin(axis=1)
        dv = d_vert[np.arange(len(block)), kv]
        p0 = c[:-1][None, :, :]
        p1 = c[1:][None, :, :]
        v = p1 - p0
        w = block[:, None, :] - p0
        vv = np.maximum((v * v).sum(axis=2), 1e-9)
        tt = np.clip((w * v).sum(axis=2) / vv, 0.0, 1.0)
        ds = np.linalg.norm(w - tt[:, :, None] * v, axis=2)
        ks = ds.argmin(axis=1)
        dseg = ds[np.arange(len(block)), ks]
        vertex_wins = dv <= dseg
        dfin = np.where(vertex_wins, dv, dseg)
        vf = np.where(vertex_wins, vals_anchor[kv],
                      vals_anchor[ks] + tt[np.arange(len(block)), ks] *
                      (vals_anchor[ks + 1] - vals_anchor[ks]))
        return vf, dfin

    best = None
    for s in (0.5, 0.6, 0.65, 0.7, 0.74, 0.78, 0.8, 0.85, 0.9, 1.0):
        _, din = project(sub, s)
        frac = float((din < CUT).mean())
        print("  s=%.2f within cut %.2f%%" % (s, frac * 100), file=log)
        if best is None or frac > best[1]:
            best = (s, frac)
    s = best[0]
    vals, dfin = project(sub, s)
    good = dfin < CUT
    print("brightness s=%.2f, kept %d px (%.1f%%), value range %.1f..%.1f" %
          (s, good.sum(), 100.0 * good.mean(), vals.min(), vals.max()), file=log)
    vgood = vals[good]
    counts = np.zeros(12, dtype=int)
    for v in vgood:
        k = bin_index_of(v)
        if k >= 0:
            counts[k] += 1
    n_binned = int(counts.sum())
    per_bin_px = {}
    for k in range(12):
        per_bin_px["(%d,%d]" % (THRESH[k + 1], THRESH[k])] = \
            round(100.0 * counts[k] / max(n_binned, 1), 2)
    print("per-bin pixel shares %s" % json.dumps(per_bin_px), file=log)
    cum_check = {}
    for t, lp in LEGEND_PCT.items():
        cum_check[str(t)] = {"digitized_px": round(100.0 * float((vgood > t).mean()), 2),
                             "legend": lp}
    print("cumulative check (digitized px vs legend) %s" %
          json.dumps(cum_check), file=log)

    # ---- 3. registration -------------------------------------------------------
    colored = np.zeros((H, W), dtype=bool)
    colored[ys_[good], xs_[good]] = True
    closed = ndi.binary_closing(colored, np.ones((9, 9)))
    lab, n = ndi.label(closed)
    sizes = ndi.sum(closed, lab, range(1, n + 1))
    bigm = lab == (int(np.argmax(sizes)) + 1)
    print("largest palette component after closing: %d px" % int(sizes.max()),
          file=log)
    filled = ndi.binary_fill_holes(bigm)
    er = ndi.binary_erosion(filled, np.ones((3, 3)))
    edge = filled & ~er
    ey, ex = np.where(edge)
    pts = np.stack([ex, ey], axis=1).astype(float)
    print("contour px: %d" % len(pts), file=log)
    tree = cKDTree(pts)

    f2 = json.load(open(FLOOR_JSON))
    outline = np.array(f2["outline"], dtype=float)
    ppm = float(f2["ppm"])
    gx0, gx1 = outline[:, 0].min(), outline[:, 0].max()
    gy0, gy1 = outline[:, 1].min(), outline[:, 1].max()
    sx0 = (ex.max() - ex.min()) / (gx1 - gx0)
    sy0 = (ey.max() - ey.min()) / (gy1 - gy0)
    print("outline bbox x %.1f..%.1f y %.1f..%.1f; contour x %d..%d y %d..%d" %
          (gx0, gx1, gy0, gy1, ex.min(), ex.max(), ey.min(), ey.max()),
          file=log)
    print("scale est: x %.4f y %.4f (anisotropy %.3f%%)" %
          (sx0, sy0, 100.0 * abs(sx0 / sy0 - 1)), file=log)

    def sample_outline(sx_, sy_, tx_, ty_):
        p = []
        m = len(outline)
        Ltot = sum(float(np.hypot(outline[(i + 1) % m][0] - outline[i][0],
                                  outline[(i + 1) % m][1] - outline[i][1]))
                   for i in range(m))
        for i in range(m):
            a = outline[i]
            b = outline[(i + 1) % m]
            L = float(np.hypot(b[0] - a[0], b[1] - a[1]))
            steps = max(3, int(240 * L / max(Ltot, 1e-9)))
            for t_ in np.linspace(0, 1, steps, endpoint=False):
                p.append(a + (b - a) * t_)
        p = np.array(p)
        return np.stack([p[:, 0] * sx_ + tx_, p[:, 1] * sy_ + ty_], axis=1)

    def fit(params):
        dx0, _ = tree.query(sample_outline(*params))
        # robust: the median, because iBwave's floor polygon carries features
        # the traced Roten outline lacks (stair arcs, rooftop boxes)
        return float(np.median(dx0))

    best_cfg = None
    for sx_ in np.linspace(sx0 * 0.96, sx0 * 1.04, 17):
        for sy_ in np.linspace(sy0 * 0.96, sy0 * 1.04, 17):
            for tx_ in np.linspace(ex.min() - sx_ * gx1, ex.min() - sx_ * gx0, 25):
                for ty_ in np.linspace(ey.min() - sy_ * gy1, ey.min() - sy_ * gy0, 25):
                    sc = fit((sx_, sy_, tx_, ty_))
                    if best_cfg is None or sc < best_cfg[0]:
                        best_cfg = (sc, sx_, sy_, tx_, ty_)
    print("coarse best median %.3f px sx %.4f sy %.4f tx %.2f ty %.2f" % best_cfg,
          file=log)
    for _ in range(10):
        sc0, sx_, sy_, tx_, ty_ = best_cfg
        imp = best_cfg
        for dsx in (-0.001, 0, 0.001):
            for dsy in (-0.001, 0, 0.001):
                for dtx in (-1.0, 0, 1.0):
                    for dty in (-1.0, 0, 1.0):
                        cand = (sx_ + dsx, sy_ + dsy, tx_ + dtx, ty_ + dty)
                        sc = fit(cand)
                        if sc < imp[0]:
                            imp = (sc,) + cand
        best_cfg = imp
    sc_f, sx, sy, tx, ty = best_cfg
    print("refined median %.4f px sx %.5f sy %.5f tx %.3f ty %.3f" % best_cfg,
          file=log)
    corners = np.stack([outline[:, 0] * sx + tx, outline[:, 1] * sy + ty], axis=1)
    dcr, _ = tree.query(corners)
    samp = sample_outline(sx, sy, tx, ty)
    dall, _ = tree.query(samp)
    resid_rms_m = float(np.sqrt((dcr ** 2).mean())) / max(sx, sy) / ppm
    resid_max_m = float(dcr.max()) / max(sx, sy) / ppm
    print("corner distances px: %s" % ", ".join("%.1f" % v for v in dcr), file=log)
    print("registration residual: edge-median %.3f m, corner rms %.3f m, "
          "corner max %.3f m" %
          (float(np.median(dall)) / max(sx, sy) / ppm, resid_rms_m, resid_max_m),
          file=log)

    # ---- 4. antenna discs ------------------------------------------------------
    # Two instruments run; the final positions are the ones verified in this
    # session's zoomed reads (a tile strip of the white-density candidates at
    # 6x, plus the A-10 and A-33 grid zooms): the density peaks place ten disc
    # centers exactly (w5 = 0.96..1.00 white at the point), and the two zooms
    # pinned A-10 and A-33. The label boxes carry the labels, so the row and
    # order assignments below are the drawing's own. Automatic candidates stay
    # in the log for the record, and each verified center is cross-checked
    # against its nearest automatic candidate.
    whitev = (arr.min(axis=2) > 210).astype(float)
    dens = ndi.uniform_filter(whitev, size=25)
    dens9 = ndi.uniform_filter(whitev, size=9)
    yy, xx = np.mgrid[-9:10, -9:10]
    rr = np.sqrt(yy ** 2.0 + xx ** 2.0)
    ringK = ((rr >= 4.5) & (rr <= 8.5)) * 1.0 - 0.9 * ((rr <= 3.5) * 1.0)
    ringS = ndi.convolve(whitev, ringK[::-1, ::-1], mode='constant') /         float(np.sqrt((ringK ** 2).sum()))
    cand = []
    pk_d = (dens == ndi.maximum_filter(dens, size=41)) & (dens > 0.34)
    pk_r = (ringS == ndi.maximum_filter(ringS, size=31)) & (ringS > 0.4)
    for src_, pk in (("dens", pk_d), ("ring", pk_r)):
        ys2, xs2 = np.where(pk)
        for vx, vy in zip(xs2.tolist(), ys2.tolist()):
            if dens9[vy, vx] > 0.95:      # solid label/callout interiors
                continue
            cand.append((vx, vy, float(ringS[vy, vx]), src_))
    cand2 = sorted(cand, key=lambda c: -c[2])
    auto = []
    for c in cand2:
        if any((c[0] - a[0]) ** 2 + (c[1] - a[1]) ** 2 < 26 ** 2 for a in auto):
            continue
        auto.append(c)
    print("automatic disc/port candidates (for the record):", file=log)
    for a in auto:
        print("   (%4d,%4d) ring %.2f (%s)" % (a[0], a[1], a[2], a[3]), file=log)

    VER = [  # (label, row, screenshot px) verified in this session's zoom reads
        ("A-8", "north", (394, 268)), ("A-11", "north", (568, 265)),
        ("A-10", "north", (728, 249)), ("A-9", "north", (884, 263)),
        ("A-32", "connector", (282, 415)), ("A-35", "connector", (443, 412)),
        ("A-34", "connector", (616, 415)), ("A-33", "connector", (774, 390)),
        ("A-20", "south", (95, 561)), ("A-23", "south", (256, 557)),
        ("A-22", "south", (429, 561)), ("A-21", "south", (585, 556)),
    ]
    VERPORT = [  # the S-port boxes visible in the screenshot, for the record
        ("S-3", "north", (652, 265)), ("S-9", "connector", (546, 413)),
        ("S-6", "south", (353, 558)),
    ]
    antennas = []
    for lbl, row, (cxb, cyb) in VER:
        near = min(auto, key=lambda a_: (a_[0] - cxb) ** 2 + (a_[1] - cyb) ** 2)
        dist = ((near[0] - cxb) ** 2 + (near[1] - cyb) ** 2) ** 0.5
        w5 = float((arr[cyb - 2:cyb + 3, cxb - 2:cxb + 3].min(axis=2) > 210).mean())
        fx = (cxb - tx) / sx
        fy = (cyb - ty) / sy
        antennas.append({"label": lbl, "port_row": row,
                         "shot_px": [int(cxb), int(cyb)],
                         "floor_px": [round(float(fx), 2), round(float(fy), 2)],
                         "floor_m": [round(float(fx) / ppm, 2),
                                     round(float(fy) / ppm, 2)],
                         "w5_white_frac": round(w5, 2),
                         "nearest_auto_candidate_px": [near[0], near[1]],
                         "auto_distance_px": round(float(dist), 1),
                         "detection": ("automatic candidate at the verified "
                                       "center" if dist <= 14.0 else
                                       "verified by this session's zoom reads "
                                       "(no automatic candidate within 14 px)")})
        print("  %s at (%4d,%4d) w5 %.2f nearest auto (%4d,%4d) d %.1f px" %
              (lbl, cxb, cyb, w5, near[0], near[1], dist), file=log)
    assert len(antennas) == 12
    print("S-port boxes (for the record): %s" %
          ", ".join("%s %s" % (l_, p_) for l_, r_, p_ in VERPORT), file=log)

    # ---- 5. values at the engine grid -----------------------------------------
    gw, gh = int(f2["w_px"]), int(f2["h_px"])
    gxi = np.clip((np.arange(gw) * sx + tx).astype(int), 0, W - 1)
    gyi = np.clip((np.arange(gh) * sy + ty).astype(int), 0, H - 1)
    vpx = np.full((H, W), np.nan)
    vpx[ys_[good], xs_[good]] = vals[good]
    v_grid = vpx[np.ix_(gyi, gxi)]
    n_valid = int((~np.isnan(v_grid)).sum())
    bin_grid = np.full((gh, gw), -1, dtype=int)
    vnan = np.isnan(v_grid)
    for ri in range(gh):
        for ci in range(gw):
            if not vnan[ri, ci]:
                bin_grid[ri, ci] = bin_index_of(v_grid[ri, ci])
    print("grid values valid: %d of %d" % (n_valid, gh * gw), file=log)

    out_mask = in_outline(gw, gh, outline)
    print("in-outline grid points: %d" % int(out_mask.sum()), file=log)

    out = {
        "source": {"screenshot": SHOT, "read_only": True,
                   "note": "iBwave prediction legend render, AOC2 floor 2, "
                           "Verizon 2100 MHz AWS LTE"},
        "legend": {
            "rows_thresholds_dbm": THRESH,
            "chip_colors_12": [c.tolist() for c in colors12],
            "rows_share_pct_at_or_above": {str(t): p for t, p in LEGEND_PCT.items()},
            "average_dbm": -80.72,
            "min_note": "Min:-85.00 dBm: 87.9 % < 95.0 % (as rendered; the "
                        "87.9 % pairs with the >-95 row in the percent column)",
        },
        "digitize": {
            "brightness_scalar_s": s,
            "projection_cut": CUT,
            "vertex_first_rule": "a pixel at least as close to a chip vertex "
                                 "as to any curve segment reads that vertex's "
                                 "value (flat chips stay on their own bin)",
            "charcoal_cold_vertex": True,
            "thin_feature_erosion_5x5_excluded_px": int(thin.sum()),
            "per_bin_pixel_shares_pct": per_bin_px,
            "cumulative_check_vs_legend": cum_check,
            "kept_px": int(good.sum()),
            "method": "report 4 (brief 4 Part L) with the measurements' "
                      "deviations: label-interval chip medians, vertex-first "
                      "projection, charcoal cold vertex, dark-candidate mask, "
                      "closing for registration",
            "bin_by_value_not_segment": True,
        },
        "registration": {
            "outline_source": "aoc2_f2_walls.json outline (floor px, ppm 2)",
            "params": {"scale_x": round(float(sx), 5), "scale_y": round(float(sy), 5),
                       "tx": round(float(tx), 2), "ty": round(float(ty), 2)},
            "anisotropy_pct": round(100.0 * abs(sx / sy - 1), 3),
            "corner_distances_px": [round(float(v), 2) for v in dcr],
            "residual_rms_m": round(resid_rms_m, 3),
            "residual_max_m": round(resid_max_m, 3),
            "overlay_note": "the brief 11 overlay PNG (aoc2_f2_overlay.png) is "
                            "not present in the worktree; the outline corners "
                            "of aoc2_f2_walls.json were used directly",
        },
        "antennas": antennas,
        "grid": {
            "cols": gw, "rows": gh, "step_px": 1, "ppm": ppm,
            "in_outline_count": int(out_mask.sum()),
            "valid_px": n_valid,
            "values_grid_rows_first": [[None if np.isnan(v) else round(float(v), 2)
                                        for v in row] for row in v_grid],
            "bin_grid_rows_first": bin_grid.tolist(),
            "bin_code": "legend bin value index (T[k], T[k+1]] for k = 0..11 "
                        "(T = THRESH); -1 = no data; -2 = value at or below "
                        "-110 (no legend bin)",
        },
    }
    with open(OUT_JSON, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote " + OUT_JSON, file=log)


def in_outline(gw, gh, outline):
    mask = np.zeros((gh, gw), dtype=bool)
    n = len(outline)
    xs = outline[:, 0]
    ys = outline[:, 1]
    ylo = int(max(0, np.floor(ys.min())))
    yhi = int(min(gh - 1, np.ceil(ys.max())))
    for ri in range(ylo, yhi + 1):
        y = float(ri)
        xints = []
        j = n - 1
        for i in range(n):
            yi, yj = ys[i], ys[j]
            if (yi > y) != (yj > y):
                xints.append((xs[j] - xs[i]) * (y - ys[i]) / (ys[j] - ys[i]) + xs[i])
            j = i
        if not xints:
            continue
        xints.sort()
        for a_, b_ in zip(xints[0::2], xints[1::2]):
            lo = int(max(0, np.ceil(a_)))
            hi = int(min(gw - 1, np.floor(b_)))
            if hi >= lo:
                mask[ri, lo:hi + 1] = True
    return mask


if __name__ == "__main__":
    main()
