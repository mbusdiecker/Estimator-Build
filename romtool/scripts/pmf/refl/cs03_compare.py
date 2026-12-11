"""cs03_compare.py (brief 9, Part AD): the direct multi-wall model against the
two Westell CS03 iBwave maps of Sugar House 26-01038 floor 4.

Scratch in the mw_angle.py style (mw_angle.py itself is not edited). The model
is mw_angle.run with three Part AD changes:

  - Power: per-antenna EIRP from config ibwave_floor4_aws_cs03
    (antenna_eirp_dbm_west_to_east, the boxed schematic values used as EIRP,
    no antenna gain added; Matt 2026-11-30 ruling).
  - Pattern: none. The design antenna is the Westell CS03-022-822/N-BK, an
    ideal circle (no vertical pattern, config antennas.westell_cs03_022_822
    has no v_bw_3db_deg).
  - Margin: from config coverage_margin (body 3.0 + fast fading 3.0 +
    calibration 0.0 = 6.0 dB on 2026-11-30).

The wall losses come from config wall_materials through the engine's own
romtool.physics.material_wall_loss_db at 2145 MHz, so the concrete value
follows the config table and only the drywall value is the row parameter.

Geometry: the mw_angle.py scratch convention (map to 58.82 x 17.87 m, walls
x/115*W, H - y/35*H, antenna fx*W, H*(1-fy)). It reproduces the brief 9
context findings row for row on the SC-528W COST 231 map (drywall 4.940:
-2.11/-3.94/-5.86/-6.26/-7.51 dB at 0-4 walls; drywall 2.85: -2.01/-2.03/
-1.89/-0.08/+0.32), so the numbers here stay comparable with those findings.

Rows (Part AD.1/AD.2), on each map (refl/cs03_cst_nearest.json and
refl/cs03_new_nearest.json):

  1. drywall at the config value, DXF as drawn
  2. drywall at 2.85 dB (Matt's own iBwave probe step across one drywall,
     brief 9 context; a row parameter from the brief, not a config value),
     DXF as drawn
  3. drywall at the config value, DXF with parallel pairs merged
  4. drywall at 2.85 dB, DXF with parallel pairs merged
  5. the least-squares drywall fit on the DXF as drawn (see below)
  6. the least-squares drywall fit on the merged DXF

Parallel pairs (Part AD.1): two DXF lines with perpendicular gap under
0.600 m, overlap along their shared direction over 0.300 m, any material.
Every qualifying pair is counted as one wall; the two lines of a pair are
replaced by one wall on the pair centerline over the overlap span (material:
concrete if either line is concrete, else drywall), and any spans of the two
lines outside the overlap stay as individual walls, so merging only removes
the double charge inside the overlap. A line can sit in more than one pair;
every overlap span it takes part in is merged.

The least-squares fit (Part AD.1): the single drywall value that makes the
mean residual by walls crossed flattest - the mean residual of the bins
0 to 5 (5 holds 5 and more walls crossed on the path to the nearest antenna,
horizontal distance) fitted as a line over the bin index; the fit minimizes
the squared slope of that line over drywall values in 0 to 10 dB.

Per row (Part AD.2): mean residual, RMS, mean residual by walls crossed
(0 to 5, with cell counts), the three distance bins 0-5, 5-10, 10-15 m
(horizontal distance to the nearest antenna), and coverage at -103 dBm for
the model and for iBwave (both over the map's digitized data cells).

Part AD.3, on the COST 231 map with the DXF as drawn: for every drywall line
crossed by a path from the nearest antenna whose horizontal length is 3 to
10 m, the digitized bin value one cell (0.5 m) before and one cell after the
wall along that path. Median step and count; events whose two sample points
land in the same cell (the wall lies inside one cell for that path angle)
are reported separately and excluded from the median.

Outputs: the stdout tables and, with --out, a JSON dump. Run from anywhere;
the input paths resolve from this folder. Writes nothing in the worktree
unless --out points there.
"""
import argparse
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
from romtool.config import load_config                     # noqa: E402
from romtool.physics import material_wall_loss_db          # noqa: E402

FLOOR_JSON = os.path.join(HERE, "floor4_dxf_85ft.json")
MAP_COST231 = os.path.join(HERE, "cs03_cst_nearest.json")
MAP_RAYTRACE = os.path.join(HERE, "cs03_new_nearest.json")
BAND = "B66_2100"
RSRP_OFFSET = -30.8          # the pmf runs' rsrp_offset_db (compare_ibwave_floor4)
W_M, H_M = 58.82, 17.87      # mw_angle.py scratch convention for the 115 x 35 map
ROWS_N, COLS_N = 35, 115
GAP_MAX_M, OVER_MIN_M = 0.600, 0.300   # brief 9 Part AD.1 pair thresholds
DW_PROBE_DB = 2.85           # Matt's iBwave probe step across one drywall (brief 9)
FIT_LO, FIT_HI, FIT_COARSE, FIT_FINE = 0.0, 10.0, 0.01, 0.0001
STEP_WINDOW_M = 0.5          # "one cell before / one cell after", cell_m 0.5
DIST_LO_M, DIST_HI_M = 3.0, 10.0       # Part AD.3 path-length band


def seg_params(w):
    """(fixed coordinate, span low, span high, horizontal?, material) for one wall."""
    if abs(w["y2"] - w["y1"]) < 1e-9:
        return (w["y1"], min(w["x1"], w["x2"]), max(w["x1"], w["x2"]), True, w["material"])
    return (w["x1"], min(w["y1"], w["y2"]), max(w["y1"], w["y2"]), False, w["material"])


def m_per_px():
    return W_M / COLS_N


def find_pairs(walls):
    """Every qualifying parallel pair as (gap_m, i, j, overlap_px)."""
    mpx = m_per_px()
    out = []
    for i in range(len(walls)):
        fi, lo_i, hi_i, hi_i_is_h, mat_i = seg_params(walls[i])
        for j in range(i + 1, len(walls)):
            fj, lo_j, hi_j, fj_is_h, mat_j = seg_params(walls[j])
            if hi_i_is_h != fj_is_h:
                continue
            gap_m = abs(fi - fj) * mpx
            if gap_m >= GAP_MAX_M:
                continue
            ov_px = min(hi_i, hi_j) - max(lo_i, lo_j)
            if ov_px * mpx <= OVER_MIN_M:
                continue
            out.append((gap_m, i, j, ov_px))
    out.sort(key=lambda c: c[0])
    return out


def merged_walls(walls, verbose=False):
    """The Part AD.1 merged geometry for one wall list."""
    mpx = m_per_px()
    pairs = find_pairs(walls)
    in_pairs = {}
    for _g, i, j, _o in pairs:
        in_pairs.setdefault(i, []).append((_g, j))
        in_pairs.setdefault(j, []).append((_g, i))
    out = []
    for k, w in enumerate(walls):
        f, lo, hi, is_h, mat = seg_params(w)
        if k not in in_pairs:
            out.append(dict(w))
            continue
        covered = []
        for _g, other in in_pairs[k]:
            fo, lo_o, hi_o, _h, _m = seg_params(walls[other])
            covered.append((max(lo, lo_o), min(hi, hi_o)))
        covered.sort()
        pos = lo
        for c0, c1 in covered:
            if c0 - pos > 1e-9:      # span outside every overlap: stays a wall
                out.append(_span_wall(f, pos, c0, is_h, mat))
            pos = max(pos, c1)
        if hi - pos > 1e-9:
            out.append(_span_wall(f, pos, hi, is_h, mat))
    centers = []
    for gap_m, i, j, ov_px in pairs:
        fi, lo_i, hi_i, is_h, mat_i = seg_params(walls[i])
        fj, lo_j, hi_j, _h2, mat_j = seg_params(walls[j])
        f_c = 0.5 * (fi + fj)
        mat_c = "concrete" if "concrete" in (mat_i, mat_j) else "drywall"
        s0, s1 = max(lo_i, lo_j), min(hi_i, hi_j)
        centers.append(_span_wall(f_c, s0, s1, is_h, mat_c))
    out.extend(centers)
    if verbose:
        used = sorted(set(k for _g, i, j, _o in pairs for k in (i, j)))
        lens = [math.hypot(walls[k]["x2"] - walls[k]["x1"],
                           walls[k]["y2"] - walls[k]["y1"]) * mpx for k in used]
        gaps = sorted(p[0] for p in pairs)
        ng = len(gaps)
        med = 0.5 * (gaps[(ng - 1) // 2] + gaps[ng // 2]) if ng else None
        return out, {
            "n_lines": len(walls),
            "total_length_m": round(sum(math.hypot(w["x2"] - w["x1"], w["y2"] - w["y1"])
                                        * mpx for w in walls), 2),
            "pairs": len(pairs),
            "lines_in_pairs": len(used),
            "lines_in_pairs_length_m": round(sum(lens), 2),
            "median_gap_m": None if med is None else round(med, 3),
            "min_gap_m": round(pairs[0][0], 3),
            "max_gap_m": round(pairs[-1][0], 3),
            "overlap_sum_m": round(sum(o * mpx for _g, _i, _j, o in pairs), 2),
            "n_walls_merged_geometry": len(out),
            "n_centerline_walls": len(centers),
        }
    return out


def _span_wall(f, s0, s1, is_h, material):
    if is_h:
        return {"x1": s0, "y1": f, "x2": s1, "y2": f, "material": material}
    return {"x1": f, "y1": s0, "x2": f, "y2": s1, "material": material}


class Model:
    """The direct multi-wall model at fixed antennas, drywall value as parameter."""

    def __init__(self, floor, bins, cfg):
        grid = bins["grid"]
        assert (grid["rows"], grid["cols"]) == (ROWS_N, COLS_N), "unexpected bins grid"
        self.ib = np.full((ROWS_N, COLS_N), np.nan)
        bi = np.array(bins["bin_idx"])
        for k, cv in enumerate(bins["bin_center_dbm"]):
            self.ib[bi == k] = cv
        self.ok = bi >= 0
        # antennas west to east, EIRP from the config block in the same order
        ipp = cfg.get("ibwave_floor4_aws_cs03") or {}
        labels_cfg = list(ipp.get("antenna_labels_west_to_east") or [])
        eirps_cfg = [float(v) for v in (ipp.get("antenna_eirp_dbm_west_to_east") or [])]
        ants = sorted(bins["antennas"], key=lambda a: a["fx"])
        labels = [a["label"] for a in ants]
        if labels != labels_cfg or len(eirps_cfg) != len(ants):
            sys.exit("cs03_compare: bins antenna order %s != config %s"
                     % (labels, labels_cfg))
        self.labels = labels
        self.eirps = eirps_cfg
        self.ants = [(a["fx"] * W_M, H_M * (1.0 - a["fy"])) for a in ants]
        ys = H_M - (np.arange(ROWS_N) + 0.5) * H_M / ROWS_N
        xs = (np.arange(COLS_N) + 0.5) * W_M / COLS_N
        self.X, self.Y = np.meshgrid(xs, ys)
        self.f = float(next(b["freq_mhz"] for b in cfg["bands"] if b["id"] == BAND))
        cm = cfg.get("coverage_margin") or {}
        self.margin = (float(cm.get("body_loss_db", 0.0)) + float(cm.get("fast_fading_db", 0.0))
                       + float(cm.get("calibration_db", 0.0)))
        self.ht = float(floor.get("ceiling_height_m"))
        self.rx = float((cfg.get("vertical_pattern") or {}).get("receiver_height_m", 1.5))
        self.co_db = material_wall_loss_db(cfg["wall_materials"]["concrete"], self.f)

    def solve(self, walls, dw_db):
        """One model grid for a wall list and a drywall value.

        Returns (rsrp grid, drywall count per antenna, concrete count per
        antenna, nearest-antenna walls-crossed count, nearest distance).
        """
        mpx = m_per_px()
        wlist = []
        for w in walls:
            wlist.append((w["x1"] / COLS_N * W_M, H_M - w["y1"] / ROWS_N * H_M,
                          w["x2"] / COLS_N * W_M, H_M - w["y2"] / ROWS_N * H_M,
                          w["material"]))
        X, Y, ants, f = self.X, self.Y, self.ants, self.f
        dz = self.ht - self.rx
        T = np.empty((len(ants),) + X.shape)      # per-antenna power term at dw=0
        D = np.zeros((len(ants),) + X.shape)      # drywall crossings per antenna
        C = np.zeros((len(ants),) + X.shape)      # concrete crossings per antenna
        for ai, (ax, ay) in enumerate(ants):
            dx, dy = X - ax, Y - ay
            hd = np.hypot(dx, dy)
            d3 = np.sqrt(hd ** 2 + dz ** 2)
            fspl = 20 * np.log10(d3) + 20 * np.log10(f) - 27.55
            wl_c = np.zeros(X.shape)
            d_c = np.zeros(X.shape)
            c_c = np.zeros(X.shape)
            for x1, y1, x2, y2, m in wlist:
                hit = self._cross(self.X, self.Y, ax, ay, x1, y1, x2, y2)
                loss = dw_db if m == "drywall" else self.co_db
                wl_c += hit * loss
                if m == "drywall":
                    d_c += hit
                else:
                    c_c += hit
            T[ai] = 10 ** ((self.eirps[ai] - fspl - wl_c) / 10.0)
            D[ai] = d_c
            C[ai] = c_c
        v = 10 * np.log10(T.sum(axis=0)) + RSRP_OFFSET - self.margin
        dmin = np.min([np.hypot(X - a[0], Y - a[1]) for a in ants], axis=0)
        nant = np.argmin([np.hypot(X - a[0], Y - a[1]) for a in ants], axis=0)
        ntot = np.zeros(X.shape, dtype=int)
        for ai in range(len(ants)):
            sel = nant == ai
            ntot[sel] = (D[ai] + C[ai]).astype(int)[sel]
        return v, T, D, C, ntot, dmin

    @staticmethod
    def _cross(X, Y, ax, ay, x1, y1, x2, y2):
        """mw_angle.seg_cross: segment antenna->cell vs wall; t exclusive, u inclusive."""
        dx = X - ax
        dy = Y - ay
        ex, ey = x2 - x1, y2 - y1
        den = dx * ey - dy * ex
        with np.errstate(divide="ignore", invalid="ignore"):
            t = ((x1 - ax) * ey - (y1 - ay) * ex) / den
            u = ((x1 - ax) * dy - (y1 - ay) * dx) / den
        return ((den != 0) & (t > 0) & (t < 1) & (u >= 0) & (u <= 1)).astype(float)

    def row(self, v, ntot, dmin, name):
        """Part AD.2 statistics for one model grid."""
        res = v - self.ib
        ok = self.ok & ~np.isnan(res)
        line = {"row": name}
        line["mean_residual_db"] = round(float(res[ok].mean()), 2)
        line["rms_db"] = round(float(np.sqrt((res[ok] ** 2).mean())), 2)
        bins = []
        for b in range(6):
            m = ok & (ntot >= 5) if b == 5 else ok & (ntot == b)
            bins.append({"walls": b, "n": int(m.sum()),
                         "mean_db": None if not m.sum() else round(float(res[m].mean()), 2)})
        line["by_walls_0_to_5"] = bins
        dist = []
        for lo, hi in ((0, 5), (5, 10), (10, 15)):
            m = ok & (dmin >= lo) & (dmin < hi)
            dist.append({"range_m": [lo, hi], "n": int(m.sum()),
                         "mean_db": None if not m.sum() else round(float(res[m].mean()), 2)})
        line["distance_bins"] = dist
        line["cov_model_pct"] = round(100.0 * float(np.mean(v[ok] >= -103.0)), 1)
        line["cov_ibwave_pct"] = round(100.0 * float(np.mean(self.ib[ok] >= -103.0)), 1)
        return line


def print_row(line):
    w = " ".join("%+.2f" % b["mean_db"] if b["mean_db"] is not None else "  n/a "
                 for b in line["by_walls_0_to_5"])
    n = " ".join("%5d" % b["n"] for b in line["by_walls_0_to_5"])
    db = " ".join("%+6.2f" % d["mean_db"] if d["mean_db"] is not None else "   n/a "
                  for d in line["distance_bins"])
    print("%-34s mean %+.2f rms %5.2f | walls %s | n %s | dist %s | cov model %.1f%% iBwave %.1f%%"
          % (line["row"], line["mean_residual_db"], line["rms_db"], w, n, db,
             line["cov_model_pct"], line["cov_ibwave_pct"]))


def bin_means_line(res, ok, ntot, nbin=6):
    """Mean residual per walls-crossed bin (bin 5 holds 5+)."""
    means = []
    for b in range(nbin):
        m = ok & (ntot >= 5 if b == 5 else ntot == b)
        means.append(float(res[m].mean()) if m.sum() else np.nan)
    return np.array(means)


def slope_of(means):
    """Least-squares slope over the non-empty bins (x = bin index)."""
    xs, ys = [], []
    for i, y in enumerate(means):
        if not np.isnan(y):
            xs.append(i)
            ys.append(y)
    if len(xs) < 2:
        return 0.0
    xs = np.array(xs, dtype=float)
    ys = np.array(ys, dtype=float)
    return float(np.polyfit(xs, ys, 1)[0])


def fit_dw(model, walls, dw_cfg, label=""):
    """Drywall value making the mean residual by walls crossed have zero slope.

    Part AD.1 ("least squares slope zero"): coarse scan 0-10 dB in 0.01 steps,
    then refine the negative-to-positive crossing by bisection to 1e-4 dB; the
    reported value is the scanned or refined point with the smallest |slope|.
    """
    # drywall-free power terms: T_a(dw) = T_a(0) * 10^(-dw * D_a / 10)
    _v, T0, D, _C, ntot, dmin = model.solve(walls, 0.0)
    ok = model.ok

    def slope_at(dw):
        v = 10 * np.log10((T0 * 10 ** (-dw * D / 10.0)).sum(axis=0)) + RSRP_OFFSET - model.margin
        res = v - model.ib
        return slope_of(bin_means_line(res, ok, ntot))

    lo, hi = FIT_LO, FIT_HI
    best = (abs(slope_at(0.0)), 0.0)
    prev = slope_at(0.0)
    crossing = None
    w = lo
    while w <= hi:
        s = slope_at(w)
        if abs(s) < best[0]:
            best = (abs(s), w)
        if prev < 0 <= s and crossing is None:
            crossing = (w - FIT_COARSE, w)
        prev = s
        w += FIT_COARSE
    if crossing is None:
        crossing = (max(lo, best[1] - FIT_COARSE), min(hi, best[1] + FIT_COARSE))
    a, b = max(lo, crossing[0]), min(hi, crossing[1])
    while b - a >= FIT_FINE:
        mid = 0.5 * (a + b)
        s = slope_at(mid)
        if abs(s) < best[0]:
            best = (abs(s), mid)
        if s < 0:
            a = mid
        else:
            b = mid
    dw_fit = round(best[1], 4)
    v, _T, _D, _C, ntot2, dmin2 = model.solve(walls, dw_fit)
    out = {"dw_fit_db": dw_fit, "slope_at_fit": round(slope_at(dw_fit), 5),
           "slope_at_config_dw": round(slope_at(dw_cfg), 4),
           "slope_at_2p85": round(slope_at(DW_PROBE_DB), 4),
           "means_at_fit": [None if np.isnan(m) else round(float(m), 2)
                            for m in bin_means_line(v - model.ib, ok, ntot2)],
           "n_cells": [int((ok & (ntot2 >= 5 if b == 5 else ntot2 == b)).sum())
                       for b in range(6)]}
    if not label:
        label = "dw %.4f fit" % dw_fit
    else:
        label = "dw %.3f %s" % (dw_fit, label)
    return dw_fit, model.row(v, ntot2, dmin2, "fit %s" % label), out


def single_wall_steps(model, walls):
    """Part AD.3: one-cell step across every drywall line on 3-10 m paths."""
    X, Y, ants = model.X, model.Y, model.ants
    ib = model.ib
    # nearest antenna per data cell, path only to that antenna
    dmin = np.min([np.hypot(X - a[0], Y - a[1]) for a in ants], axis=0)
    nant = np.argmin([np.hypot(X - a[0], Y - a[1]) for a in ants], axis=0)
    steps = []
    same_cell = out_grid = no_data = 0
    used_lines = set()
    for r in range(ROWS_N):
        for c in range(COLS_N):
            if not model.ok[r, c]:
                continue
            d = dmin[r, c]
            if d < DIST_LO_M or d > DIST_HI_M:
                continue
            ai = nant[r, c]
            ax, ay = ants[ai]
            bx, by = X[r, c], Y[r, c]
            ex, ey = bx - ax, by - ay
            L = math.hypot(ex, ey)
            ux, uy = ex / L, ey / L
            for k, w in enumerate(walls):
                if w["material"] != "drywall":
                    continue
                hit, t = _cross_t(ax, ay, bx, by, w)
                if not hit:
                    continue
                px_, py_ = ax + t * ex, ay + t * ey
                vals = []
                for s in (-STEP_WINDOW_M, STEP_WINDOW_M):
                    qx, qy = px_ + s * ux, py_ + s * uy
                    cc = int(round(qx * COLS_N / W_M - 0.5))
                    rr = int(round((H_M - qy) * ROWS_N / H_M - 0.5))
                    if not (0 <= rr < ROWS_N and 0 <= cc < COLS_N):
                        out_grid += 1
                        vals = None
                        break
                    vals.append((rr, cc))
                if vals is None:
                    continue
                used_lines.add(k)
                if vals[0] == vals[1]:
                    same_cell += 1
                    continue
                (r0, c0), (r1, c1) = vals
                if not (model.ok[r0, c0] and model.ok[r1, c1]):
                    no_data += 1
                    continue
                steps.append(float(ib[r1, c1] - ib[r0, c0]))
    arr = np.array(steps)
    out = {"events": len(arr), "same_cell_events": same_cell,
           "outside_grid_events": out_grid, "no_data_events": no_data,
           "distinct_drywall_lines_hit": len(used_lines)}
    if len(arr):
        hist = {}
        for s in arr:
            hist[float(s)] = hist.get(float(s), 0) + 1
        out.update({"median_step_db": round(float(np.median(arr)), 2),
                    "mean_step_db": round(float(arr.mean()), 2),
                    "q1_db": round(float(np.percentile(arr, 25)), 2),
                    "q3_db": round(float(np.percentile(arr, 75)), 2),
                    "min_db": round(float(arr.min()), 2),
                    "max_db": round(float(arr.max()), 2),
                    "step_histogram_db": {("%+g" % k): v for k, v in sorted(hist.items())},
                    "pct_at_0": round(100.0 * float(np.mean(arr == 0.0)), 1),
                    "pct_under_minus5": round(100.0 * float(np.mean(arr <= -5.0)), 1),
                    "pct_over_0": round(100.0 * float(np.mean(arr > 0.0)), 1)})
    return out


def _cross_t(ax, ay, bx, by, w):
    """Segment antenna->cell vs wall segment: hit flag and fraction t."""
    dx, dy = bx - ax, by - ay
    ex, ey = w["x2"] / COLS_N * W_M - w["x1"] / COLS_N * W_M, \
        (H_M - w["y2"] / ROWS_N * H_M) - (H_M - w["y1"] / ROWS_N * H_M)
    x1, y1 = w["x1"] / COLS_N * W_M, H_M - w["y1"] / ROWS_N * H_M
    den = dx * ey - dy * ex
    if den == 0:
        return False, 0.0
    t = ((x1 - ax) * ey - (y1 - ay) * ex) / den
    u = ((x1 - ax) * dy - (y1 - ay) * dx) / den
    return (t > 0) & (t < 1) & (u >= 0) & (u <= 1), t


def run_map(path, name, dw_cfg, merged_walls_list, pair_info):
    bins = json.load(open(path))
    model = Model(FLOOR_JSON_FLOOR, bins, CFG)
    walls_d = json.load(open(FLOOR_JSON))["walls"]
    print()
    print("== %s (%s) ==" % (name, os.path.basename(path)))
    print("per-antenna EIRP %s dBm (labels %s), margin %.2f dB, concrete %.3f dB"
          % (model.eirps, model.labels, model.margin, model.co_db))
    rows = []
    for dw in (dw_cfg, DW_PROBE_DB):
        for geoname, wlist in (("as drawn", walls_d), ("merged", merged_walls_list)):
            v, _T, _D, _C, ntot, dmin = model.solve(wlist, dw)
            line = model.row(v, ntot, dmin, "dw %.3f %s" % (dw, geoname))
            print_row(line)
            rows.append(line)
    fits = {}
    for geoname, wlist in (("as drawn", walls_d), ("merged", merged_walls_list)):
        dw_fit, line, finfo = fit_dw(model, wlist, dw_cfg, label=geoname)
        print_row(line)
        rows.append(line)
        fits[geoname] = finfo
        print("   fit %s: dw %.3f dB, slope at fit %+.5f (slope at config dw %+.4f, at 2.85 %+.4f)"
              % (geoname, dw_fit, finfo["slope_at_fit"], finfo["slope_at_config_dw"],
                 finfo["slope_at_2p85"]))
    return {"map": os.path.basename(path), "rows": rows, "fits": fits,
            "cov_ibwave_pct": rows[0]["cov_ibwave_pct"]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="output JSON path (optional)")
    args = ap.parse_args()
    CFG = load_config()
    FLOOR_JSON_FLOOR = json.load(open(FLOOR_JSON))
    dw_cfg = material_wall_loss_db(CFG["wall_materials"]["drywall"],
                                   float(next(b["freq_mhz"] for b in CFG["bands"]
                                              if b["id"] == BAND)))
    walls = FLOOR_JSON_FLOOR["walls"]
    merged, pair_info = merged_walls(walls, verbose=True)
    print("== Parallel pairs (gap < %.2f m, overlap > %.2f m) ==" % (GAP_MAX_M, OVER_MIN_M))
    print(json.dumps(pair_info, indent=1))
    print("merged geometry: %d lines -> %d walls (centerline walls included)"
          % (pair_info["n_lines"], pair_info["n_walls_merged_geometry"]))
    res_maps = [run_map(MAP_COST231, "COST 231 map", dw_cfg, merged, pair_info),
                run_map(MAP_RAYTRACE, "ray-traced map", dw_cfg, merged, pair_info)]
    model_c = Model(FLOOR_JSON_FLOOR, json.load(open(MAP_COST231)), CFG)
    steps = single_wall_steps(model_c, walls)
    print()
    print("== Part AD.3: single-wall steps on the COST 231 map (DXF as drawn) ==")
    print("paths from the nearest antenna %.1f to %.1f m (horizontal), sample points "
          "+/- %.1f m along the path" % (DIST_LO_M, DIST_HI_M, STEP_WINDOW_M))
    print(json.dumps(steps, indent=1))
    if args.out:
        payload = {"pairs": pair_info, "maps": res_maps, "steps_cost231": steps,
                   "dw_config_db": round(dw_cfg, 3), "dw_probe_db": DW_PROBE_DB,
                   "margin_db": round(sum(float(CFG["coverage_margin"][k])
                                          for k in ("body_loss_db", "fast_fading_db",
                                                    "calibration_db")), 2),
                   "note": "cs03_compare.py, brief 9 Part AD; scratch geometry = "
                           "mw_angle convention (58.82 x 17.87 m)"}
        json.dump(payload, open(args.out, "w"), indent=1)
        print()
        print("wrote %s" % args.out)
