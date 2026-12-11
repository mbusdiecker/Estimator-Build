"""refl10.py (brief 10): reflection study on the Westell CS03 maps of Sugar House
26-01038 floor 4.

Scratch in the cs03_compare.py / mw_angle.py line (those files are not edited;
merged_walls and the pair rule are imported from cs03_compare so the geometry is
bit-identical with report 9 AD.1). Model conventions, unchanged from report 9:
the mw_angle scratch geometry (map to 58.82 x 17.87 m, walls x/115*W,
H - y/35*H, antenna fx*W, H*(1-fy)), RSRP = composite - 30.8 - margin with the
margin from config coverage_margin (6.0 dB on 2026-11-30), per-antenna boxed
EIRP from the config block named by --set, no vertical pattern, concrete from
the config table through material_wall_loss_db, and the drywall value as a row
parameter (the calibrated base comes from material_wall_loss_db plus
physics_loss.material_calibration_db, brief 10 AE0).

Stages (--stage, default all):
  repro    solves the model at the report 9 row parameters (drywall 4.940 and
           2.850, as drawn and merged) on both Westell maps and prints the rows
           beside the report 9 values, as the faithfulness check.
  gain     Part AE.1: rebuilds the reflection gain table (first-order image
           reflections plus the concrete floor bounce, ITU-R P.2040-3 Fresnel)
           with the calibrated drywall base, the merged wall geometry, no
           pattern, the Westell per-antenna EIRP and the Westell antenna
           positions from refl/cs03_new_nearest.json. Median gain per
           walls-crossed bin with cell counts, over all grid cells (the brief 7
           gain_table.py convention) and over the map's data cells.
  score    Part AE.2: scores the reflection model itself (direct + reflections
           + floor bounce, margin 6) and the direct model alone against the
           Westell ray-traced map refl/cs03_new_nearest.json: mean residual,
           RMS, residual by walls crossed, coverage at -103 dBm, and the
           power-mean of the predicted cells against the bins file's power-mean.
  fit      Part AF: on the Westell ray-traced map only, on top of the
           calibrated drywall base, fits the two reflection forms:
             gain per wall crossed  (per-path dB adder before the antennas
                 combine, the propagation.reflection_gain_db_by_walls form;
                 Gauss-Newton until the mean residual of every walls-crossed
                 bin 0 to 5 is flat at zero);
             shadow fill (the predicted value raised toward a floor,
                 10*log10(10^(P/10) + 10^(F/10)), with F a straight line in the
                 distance to the nearest antenna, fitted by least squares over
                 the data cells; reported in the compare frame and converted to
                 the engine's composite frame by +30.8 + fit margin).
           Reports the baseline row (no reflection term, drywall 2.71 merged)
           beside every form.
  holdout  Part AG: applies the fitted forms without refitting to the SC-528W
           design (refl/new_nearest.json, the ibwave_floor4_aws boxed EIRP,
           same drywall rule, no pattern) and reports the same columns.

Outputs the tables on stdout and, with --out, a JSON bundle. Writes nothing in
the worktree unless --out points there. Run from anywhere.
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
sys.path.insert(0, HERE)
import cs03_compare as C9                                    # noqa: E402
from romtool.config import load_config                       # noqa: E402
from romtool.physics import (material_calibration_db,        # noqa: E402
                             material_wall_loss_db)

FLOOR_JSON = os.path.join(HERE, "floor4_dxf_85ft.json")
BAND = "B66_2100"
RSRP_OFFSET = -30.8          # the pmf runs' rsrp_offset_db, as in cs03_compare
W_M, H_M, ROWS_N, COLS_N = 58.82, 17.87, 35, 115
DW_BASELINE_DB = 2.71        # report 9 fit-merged baseline row, a brief-given row parameter
REPORT9_ROWS = {             # report 9 AD.2 values for the repro check (printed beside, not asserted)
    "COST 231 map": [
        ("dw 4.940 as drawn", -4.48, 6.35, [-0.70, -3.12, -4.22, -5.56, -5.80, -6.16], 69.5),
        ("dw 4.940 merged", -4.09, 6.08, [-0.70, -2.92, -4.18, -5.06, -4.97, -5.49], 72.0),
        ("dw 2.850 as drawn", +0.30, 4.54, [-0.62, -1.17, -0.18, +0.64, +2.16, +2.34], 92.7),
        ("dw 2.850 merged", +0.50, 4.59, [-0.62, -1.18, +0.08, +1.15, +2.90, +2.64], 94.4)],
    "ray-traced map": [
        ("dw 4.940 as drawn", -5.33, 7.36, [-0.48, -2.31, -3.94, -7.02, -9.17, -10.37], 69.7),
        ("dw 4.940 merged", -4.94, 6.90, [-0.48, -2.22, -4.47, -6.49, -8.21, -9.28], 72.1),
        ("dw 2.850 as drawn", -0.54, 4.16, [-0.40, -0.36, +0.11, -0.82, -1.21, -1.90], 92.9),
        ("dw 2.850 merged", -0.35, 4.05, [-0.40, -0.47, -0.20, -0.30, -0.33, -1.25], 94.6)],
}
BRIEF7_TABLE = {             # report 7 Part T, the table the AE.1 rebuild sits beside
    "median": [0.9, 0.8, 1.2, 1.6, 2.7, 3.3, 2.6, 5.3],
    "cells": [404, 763, 1167, 927, 546, 176, 37, 5]}
P2040 = {"concrete": (5.24, 0.0, 0.0462, 0.7822),
         "drywall": (2.73, 0.0, 0.0085, 0.9395)}   # ITU-R P.2040-3 Table 3
SLAB_M = 0.2012              # mw_refl2 slab thickness


def power_mean_dbm(arr):
    arr = np.asarray(arr, dtype=float)
    return float(10.0 * np.log10(np.mean(10.0 ** (arr / 10.0))))


# ---------------------------------------------------------------- model

class Model:
    """The direct multi-wall composite at fixed antennas, one config power block."""

    def __init__(self, bins, cfg, eirp_key, floor):
        grid = bins["grid"]
        assert (grid["rows"], grid["cols"]) == (ROWS_N, COLS_N), "unexpected bins grid"
        self.ib = np.full((ROWS_N, COLS_N), np.nan)
        bi = np.array(bins["bin_idx"])
        for k, cv in enumerate(bins["bin_center_dbm"]):
            self.ib[bi == k] = cv
        self.ok = bi >= 0
        ipp = cfg.get(eirp_key) or {}
        labels_cfg = list(ipp.get("antenna_labels_west_to_east") or [])
        eirps_cfg = [float(v) for v in (ipp.get("antenna_eirp_dbm_west_to_east") or [])]
        ants = sorted(bins["antennas"], key=lambda a: a["fx"])
        labels = [a["label"] for a in ants]
        if labels != labels_cfg or len(eirps_cfg) != len(ants):
            sys.exit("refl10: bins antenna order %s != config %s[%s]"
                     % (labels, eirp_key, labels_cfg))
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
        self.dry = material_wall_loss_db(cfg["wall_materials"]["drywall"], self.f)
        self.dry_cal = self.dry + material_calibration_db(cfg, "drywall")

    def walls_m(self, wlist):
        """Wall dicts (px units) to the meter tuples the model uses."""
        return [(w["x1"] / COLS_N * W_M, H_M - w["y1"] / ROWS_N * H_M,
                 w["x2"] / COLS_N * W_M, H_M - w["y2"] / ROWS_N * H_M, w["material"])
                for w in wlist]

    def solve(self, walls_m_list, dw_db):
        """Direct composite at dw_db. Returns (v, T0, N, ntot, dmin):
        v the composite dBm grid, T0 the per-antenna mW power at gain 0,
        N the per-antenna wall crossings (all materials, merged geometry),
        ntot the nearest antenna's crossings, dmin the nearest horizontal distance."""
        X, Y = self.X, self.Y
        dz = self.ht - self.rx
        n_ant = len(self.ants)
        T0 = np.empty((n_ant,) + X.shape)
        N = np.zeros((n_ant,) + X.shape, dtype=int)
        for ai, (ax, ay) in enumerate(self.ants):
            hd = np.hypot(X - ax, Y - ay)
            d3 = np.sqrt(hd ** 2 + dz ** 2)
            fspl = 20 * np.log10(d3) + 20 * np.log10(self.f) - 27.55
            wl = np.zeros(X.shape)
            cnt = np.zeros(X.shape, dtype=int)
            for x1, y1, x2, y2, m in walls_m_list:
                hit = cs_cross(X, Y, ax, ay, x1, y1, x2, y2)
                loss = dw_db if m == "drywall" else self.co_db
                wl += hit * loss
                cnt += hit.astype(int)
            T0[ai] = 10 ** ((self.eirps[ai] - fspl - wl) / 10.0)
            N[ai] = cnt
        v = 10 * np.log10(T0.sum(axis=0)) + RSRP_OFFSET - self.margin
        dmin = np.min([np.hypot(X - a[0], Y - a[1]) for a in self.ants], axis=0)
        nant = np.argmin([np.hypot(X - a[0], Y - a[1]) for a in self.ants], axis=0)
        ntot = np.zeros(X.shape, dtype=int)
        for ai in range(n_ant):
            ntot[nant == ai] = N[ai][nant == ai]
        return v, T0, N, ntot, dmin

    def row(self, v, ntot, dmin, name):
        res = v - self.ib
        ok = self.ok & ~np.isnan(res)
        line = {"row": name,
                "mean_residual_db": round(float(res[ok].mean()), 2),
                "rms_db": round(float(np.sqrt((res[ok] ** 2).mean())), 2)}
        bins = []
        for b in range(6):
            m = ok & (ntot >= 5) if b == 5 else ok & (ntot == b)
            bins.append({"walls": b, "n": int(m.sum()),
                         "mean_db": None if not m.sum() else round(float(res[m].mean()), 2)})
        line["by_walls_0_to_5"] = bins
        line["by_walls_span_db"] = (round(max(x["mean_db"] for x in bins if x["mean_db"] is not None)
                                          - min(x["mean_db"] for x in bins if x["mean_db"] is not None), 2))
        dist = []
        for lo, hi in ((0, 5), (5, 10), (10, 15)):
            m = ok & (dmin >= lo) & (dmin < hi)
            dist.append({"range_m": [lo, hi], "n": int(m.sum()),
                         "mean_db": None if not m.sum() else round(float(res[m].mean()), 2)})
        line["distance_bins"] = dist
        line["cov_model_pct"] = round(100.0 * float(np.mean(v[ok] >= -103.0)), 1)
        line["cov_ibwave_pct"] = round(100.0 * float(np.mean(self.ib[ok] >= -103.0)), 1)
        line["power_mean_model_dbm"] = round(power_mean_dbm(v[ok]), 2)
        line["power_mean_map_dbm"] = round(power_mean_dbm(self.ib[ok]), 2)
        return line


def cs_cross(X, Y, ax, ay, x1, y1, x2, y2):
    """mw_angle.seg_cross: segment antenna->cell vs wall; t exclusive, u inclusive."""
    dx = X - ax
    dy = Y - ay
    ex, ey = x2 - x1, y2 - y1
    den = dx * ey - dy * ex
    with np.errstate(divide="ignore", invalid="ignore"):
        t = ((x1 - ax) * ey - (y1 - ay) * ex) / den
        u = ((x1 - ax) * dy - (y1 - ay) * dx) / den
    return ((den != 0) & (t > 0) & (t < 1) & (u >= 0) & (u <= 1)).astype(float)


# ------------------------------------------------- reflection model (AE)

def refl_pow(material, cos_i, thick=None, f_mhz=2145.0):
    """ITU-R P.2040-3 slab reflection power fraction (TE/TM average), mw_refl.py."""
    f_ghz = f_mhz / 1000.0
    a, b, c, d = P2040[material]
    e = a * f_ghz ** b - 1j * 17.98 * c * f_ghz ** d / f_ghz
    lam = 0.299792458 / f_ghz
    s2 = 1 - cos_i ** 2
    root = np.sqrt(e - s2)
    gte = (cos_i - root) / (cos_i + root)
    gtm = (e * cos_i - root) / (e * cos_i + root)
    out = []
    for g in (gte, gtm):
        if thick:
            q = 2 * np.pi * thick / lam * root
            ph = np.exp(-2j * q)
            g = g * (1 - ph) / (1 - g * g * ph)
        out.append(np.abs(g) ** 2)
    return 0.5 * (out[0] + out[1])


def reflection_model(model, walls_m_list, dw_db, thick=SLAB_M, with_bounce=True):
    """Direct + first-order image reflections (+ concrete floor bounce), per
    antenna EIRP, no pattern; returns the composite mW sum and its dBm grid
    with the same RSRP_OFFSET - margin as the direct model."""
    X, Y = model.X, model.Y
    f = model.f
    dz = model.ht - model.rx
    walls = walls_m_list
    tot = np.zeros(X.shape)
    refl_share = np.zeros(X.shape)
    for ai, (ax, ay) in enumerate(model.ants):
        eirp = model.eirps[ai]

        def leg(hd):
            d3 = np.sqrt(hd ** 2 + dz ** 2)
            fspl = 20 * np.log10(np.maximum(d3, 0.1)) + 20 * np.log10(f) - 27.55
            return fspl, d3

        hd = np.hypot(X - ax, Y - ay)
        pl, _ = leg(hd)
        wl = np.zeros(X.shape)
        for x1, y1, x2, y2, m in walls:
            hit = cs_cross(X, Y, ax, ay, x1, y1, x2, y2)
            wl += hit * (dw_db if m == "drywall" else model.co_db)
        tot += 10 ** ((eirp - pl - wl) / 10.0)
        for wi, (wx1, wy1, wx2, wy2, wm) in enumerate(walls):
            ex, ey = wx2 - wx1, wy2 - wy1
            L = np.hypot(ex, ey)
            if L < 0.3:
                continue
            nx, ny = -ey / L, ex / L
            s = (ax - wx1) * nx + (ay - wy1) * ny
            ix, iy = ax - 2 * s * nx, ay - 2 * s * ny
            sr = (X - wx1) * nx + (Y - wy1) * ny
            same = np.sign(sr) == np.sign(s)
            hitm = cs_cross(X, Y, ix, iy, wx1, wy1, wx2, wy2)
            ok = (hitm > 0) & same
            if not ok.any():
                continue
            dxr, dyr = X - ix, Y - iy
            den = dxr * ey - dyr * ex
            with np.errstate(divide="ignore", invalid="ignore"):
                t = ((wx1 - ix) * ey - (wy1 - iy) * ex) / den
            rxp, ryp = ix + t * dxr, iy + t * dyr
            hdr = np.hypot(dxr, dyr)
            plr, d3 = leg(hdr)
            cos_i = np.abs(dxr * nx + dyr * ny) / np.maximum(d3, 1e-9)
            rp = refl_pow(wm, np.clip(cos_i, 1e-3, 1), thick, f)
            wlr = np.zeros(X.shape)
            for wj, (u1, v1, u2, v2, mm) in enumerate(walls):
                if wj == wi:
                    continue
                h1 = cs_cross(rxp, ryp, ax, ay, u1, v1, u2, v2)
                h2 = cs_cross(X, Y, rxp, ryp, u1, v1, u2, v2)
                lw = dw_db if mm == "drywall" else model.co_db
                wlr += (h1 + h2) * lw
            p = np.where(ok, 10 ** ((eirp - plr - wlr) / 10.0) * rp, 0.0)
            tot += p
            refl_share += p
        if with_bounce:
            dzi = model.ht + model.rx
            d3 = np.sqrt(hd ** 2 + dzi ** 2)
            fspl = 20 * np.log10(d3) + 20 * np.log10(f) - 27.55
            rp = refl_pow("concrete", dzi / d3, None, f)
            wl = np.zeros(X.shape)
            for x1, y1, x2, y2, m in walls:
                hit = cs_cross(X, Y, ax, ay, x1, y1, x2, y2)
                wl += hit * (dw_db if m == "drywall" else model.co_db)
            tot += 10 ** ((eirp - fspl - wl) / 10.0) * rp
    v = 10 * np.log10(tot) + RSRP_OFFSET - model.margin
    return v, tot, refl_share / np.maximum(tot, 1e-30)


# ------------------------------------------------------- forms (AF / AG)

def form1_apply(model, T0, N, gains):
    g = np.clip(np.asarray(gains, dtype=float), -60.0, 60.0)
    G = np.take(g, np.clip(N, 0, 5))
    v = 10 * np.log10((T0 * 10 ** (G / 10.0)).sum(axis=0)) + RSRP_OFFSET - model.margin
    return v


def form1_bin_means(model, v, ntot):
    res = v - model.ib
    ok = model.ok & ~np.isnan(res)
    means = []
    for b in range(6):
        m = ok & (ntot >= 5) if b == 5 else ok & (ntot == b)
        means.append(float(res[m].mean()) if m.sum() else np.nan)
    return np.array(means)


def fit_form1(model, walls_m_list, dw_db, h=0.25, iters=40):
    """Gauss-Newton on the 6 point gains until every walls-crossed bin mean is
    flat at zero. Returns (gains, final bin means info)."""
    _v, T0, N, ntot, _dmin = model.solve(walls_m_list, dw_db)
    gains = np.zeros(6)

    def means(g):
        return form1_bin_means(model, form1_apply(model, T0, N, g), ntot)

    m = means(gains)
    lam = 1e-6
    for _ in range(iters):
        if np.nanmax(np.abs(m)) < 1e-4:
            break
        J = np.empty((6, 6))
        for j in range(6):
            gp = gains.copy()
            gp[j] += h
            J[:, j] = (means(gp) - m) / h
        JTJ = J.T @ J
        try:
            delta = np.linalg.solve(JTJ + lam * np.eye(6), -(J.T @ m))
        except np.linalg.LinAlgError:
            delta = np.linalg.lstsq(J, -m, rcond=None)[0]
        step = 1.0
        m_new = means(gains + step * delta)
        while step > 1e-3 and not (np.nanmax(np.abs(m_new)) < np.nanmax(np.abs(m))):
            step *= 0.5
            m_new = means(gains + step * delta)
        gains = gains + step * delta
        m = m_new
    return gains, m, ntot, T0, N


def form2_apply(model, v0, dmin, a, b):
    F = a + b * dmin
    return 10 * np.log10(10 ** (v0 / 10.0) + 10 ** (F / 10.0))


def fit_form2(model, v0, dmin):
    """Least squares over the data cells for F(d) = a + b*d, Nelder-Mead from
    several starts, then a final polish."""
    ok = model.ok & ~np.isnan(v0) & ~np.isnan(model.ib)
    ib = model.ib[ok]
    v0o = v0[ok]
    do = dmin[ok]

    def loss(p):
        vf = form2_apply(model, v0o, do, p[0], p[1])
        return float(np.mean((vf - ib) ** 2))

    def nm(x0, step, iters=400):
        x0 = np.array(x0, dtype=float)
        n = len(x0)
        pts = [x0] + [x0 + np.eye(n)[i] * step[i] for i in range(n)]
        vals = [loss(p) for p in pts]
        for _ in range(iters):
            order = np.argsort(vals)
            pts = [pts[i] for i in order]
            vals = [vals[i] for i in order]
            if vals[0] <= 0.0:
                break
            if abs(vals[-1] - vals[0]) < 1e-12:
                break
            centroid = np.mean(pts[:-1], axis=0)
            xr = centroid + 1.0 * (centroid - pts[-1])
            fr = loss(xr)
            if vals[0] <= fr < vals[-2]:
                pts[-1], vals[-1] = xr, fr
            elif fr < vals[0]:
                xe = centroid + 2.0 * (centroid - pts[-1])
                fe = loss(xe)
                if fe < fr:
                    pts[-1], vals[-1] = xe, fe
                else:
                    pts[-1], vals[-1] = xr, fr
            else:
                xc = centroid + 0.5 * (pts[-1] - centroid)
                fc = loss(xc)
                if fc < vals[-1]:
                    pts[-1], vals[-1] = xc, fc
                else:
                    for i in range(1, len(pts)):
                        pts[i] = pts[0] + 0.5 * (pts[i] - pts[0])
                        vals[i] = loss(pts[i])
        i = int(np.argmin(vals))
        return pts[i], vals[i]

    best = None
    starts = ((-105.0, 0.5), (-100.0, 0.5), (-95.0, 1.0), (-110.0, 0.3))
    for a0, b0 in starts:
        p, l = nm(np.array([a0, b0]), np.array([8.0, 0.5]))
        if best is None or l < best[1]:
            best = (p, l)
    return float(best[0][0]), float(best[0][1]), best[1]


# --------------------------------------------------------------- stages

def stage_repro(models, merged, walls_d, out):
    print("== repro: report 9 AD.2 rows beside this implementation ==")
    rows_out = {}
    for name, model in models:
        rows_out[name] = []
        for dw in (4.940, 2.850):
            for geo, wlist in (("as drawn", walls_d), ("merged", merged)):
                v, _T, _N, ntot, dmin = model.solve(model.walls_m(wlist), dw)
                line = model.row(v, ntot, dmin, "dw %.3f %s" % (dw, geo))
                r9 = next(r for r in REPORT9_ROWS[name] if r[0] == line["row"])
                dev_m = line["mean_residual_db"] - r9[1]
                dev_r = line["rms_db"] - r9[2]
                dev_w = max(abs(a - b) for a, b in zip(
                    [x["mean_db"] for x in line["by_walls_0_to_5"]], r9[3]))
                ok = (abs(dev_m) <= 0.05 and abs(dev_r) <= 0.05 and dev_w <= 0.05)
                print("%-18s %-22s mean %+.2f (r9 %+.2f, d %+.3f) rms %.2f (r9 %.2f, d %+.3f) "
                      "walls dev %.3f cov %.1f (r9 %.1f)  %s"
                      % (name, line["row"], line["mean_residual_db"], r9[1], dev_m,
                         line["rms_db"], r9[2], dev_r, dev_w, line["cov_model_pct"], r9[4],
                         "OK" if ok else "MISMATCH"))
                rows_out[name].append(line)
    out["repro"] = rows_out


def stage_gain(models, merged, dw_base, out):
    model = dict(models)["ray-traced map"]     # the Westell positions come from cs03_new_nearest.json
    print()
    print("== Part AE.1: reflection gain table on the Westell ray-traced setup ==")
    print("walls: merged geometry (cs03_compare.merged_walls), drywall %.4f dB, "
          "concrete %.3f dB, per-antenna EIRP %s, no pattern"
          % (dw_base, model.co_db, model.eirps))
    wl_m = model.walls_m(merged)
    v_dir, _t, _s = reflection_model(model, wl_m, dw_base, thick=None, with_bounce=False)
    v_all, _, share = reflection_model(model, wl_m, dw_base, thick=SLAB_M, with_bounce=True)
    gain = v_all - v_dir
    # walls to the nearest antenna on the merged geometry (all grid cells)
    _v, _T, _N, ntot, _d = model.solve(wl_m, dw_base)
    ok = model.ok
    print("brief 7 table (report 7, SC-528W, as-drawn walls, dw 4.940, pattern):")
    print("  median gain dB " + "  ".join("%+5.1f" % g for g in BRIEF7_TABLE["median"]))
    print("  cells          " + "  ".join("%5d" % c for c in BRIEF7_TABLE["cells"]))
    med, mn, cnt_all, cnt_dat = [], [], [], []
    for k in range(8):
        s = ntot == k
        sd = s & ok
        cnt_all.append(int(s.sum()))
        cnt_dat.append(int(sd.sum()))
        med.append(float(np.median(gain[s])) if s.sum() else float("nan"))
        mn.append(float(np.mean(gain[s])) if s.sum() else float("nan"))
    print("rebuilt (AE.1 parameters), walls crossed 0..7:")
    print("  median gain dB " + "  ".join("%+5.1f" % g for g in med))
    print("  mean gain dB   " + "  ".join("%+5.1f" % g for g in mn))
    print("  cells (all)    " + "  ".join("%5d" % c for c in cnt_all))
    print("  cells (data)   " + "  ".join("%5d" % c for c in cnt_dat))
    beyond = int((ntot > 7).sum())
    print("  cells beyond 7 walls: %d (all) / %d (data)" % (beyond, int(((ntot > 7) & ok).sum())))
    print("  overall mean gain %+.2f dB over all cells; reflected share of power median %.0f%%"
          % (float(gain.mean()), 100 * float(np.median(share))))
    print("  (bins 0..5 are the engine table range; 6 and 7 hold too few cells to trust)")
    out["gain_table"] = {
        "median_gain_db_0_to_7": [round(g, 2) for g in med],
        "mean_gain_db_0_to_7": [round(g, 2) for g in mn],
        "cells_all": cnt_all, "cells_data": cnt_dat,
        "cells_beyond_7": beyond,
        "overall_mean_gain_db": round(float(gain.mean()), 2),
        "reflected_share_median_pct": round(100 * float(np.median(share)), 1),
        "dw_base_db": round(dw_base, 4),
        "brief7_reference": BRIEF7_TABLE}
    return v_all


def stage_score(models, merged, dw_base, out):
    model = dict(models)["ray-traced map"]
    print()
    print("== Part AE.2: reflection model vs direct model on the Westell ray-traced map ==")
    wl_m = model.walls_m(merged)
    res = {}
    _v, _T, _N, ntot, dmin = model.solve(wl_m, dw_base)
    v_dir = 10 * np.log10(_T.sum(axis=0)) + RSRP_OFFSET - model.margin
    line = model.row(v_dir, ntot, dmin, "direct only, dw %.3f" % dw_base)
    print_row(line)
    res["direct"] = line
    v_refl, _t, share = reflection_model(model, wl_m, dw_base)
    line = model.row(v_refl, ntot, dmin, "direct + reflections + floor bounce, dw %.3f" % dw_base)
    print_row(line)
    res["reflection"] = line
    res["reflected_share_median_pct"] = round(100 * float(np.median(share)), 1)
    out["score"] = res


def print_row(line):
    w = " ".join("%+.2f" % b["mean_db"] if b["mean_db"] is not None else "  n/a "
                 for b in line["by_walls_0_to_5"])
    n = " ".join("%5d" % b["n"] for b in line["by_walls_0_to_5"])
    db = " ".join("%+6.2f" % d["mean_db"] if d["mean_db"] is not None else "   n/a "
                  for d in line["distance_bins"])
    print("%-42s mean %+.2f rms %5.2f | walls %s | n %s | dist %s | cov model %.1f%% iBwave %.1f%%"
          " | pm model %+.2f map %+.2f"
          % (line["row"], line["mean_residual_db"], line["rms_db"], w, n, db,
             line["cov_model_pct"], line["cov_ibwave_pct"],
             line["power_mean_model_dbm"], line["power_mean_map_dbm"]))


def stage_fit(models, merged, dw_base, out):
    model = dict(models)["ray-traced map"]
    wl_m = model.walls_m(merged)
    print()
    print("== Part AF: fit on the Westell ray-traced map, drywall base %.4f dB (merged) ==" % dw_base)
    _v, _T, _N, ntot, dmin = model.solve(wl_m, dw_base)
    v0 = 10 * np.log10(_T.sum(axis=0)) + RSRP_OFFSET - model.margin
    res = {"dw_base_db": round(dw_base, 4)}
    line = model.row(v0, ntot, dmin, "direct only, dw %.3f (fit base)" % dw_base)
    print_row(line)
    res["direct_base"] = line
    # baseline row: no reflection term, drywall 2.71
    _v1, _T1, _N1, ntot1, dmin1 = model.solve(wl_m, DW_BASELINE_DB)
    v1 = 10 * np.log10(_T1.sum(axis=0)) + RSRP_OFFSET - model.margin
    line = model.row(v1, ntot1, dmin1, "baseline: direct, dw %.2f, no reflection term" % DW_BASELINE_DB)
    print_row(line)
    res["baseline"] = line
    # form 1: gain per wall crossed
    gains, m_final, ntot2, T2, N2 = fit_form1(model, wl_m, dw_base)
    v1f = form1_apply(model, T2, N2, gains)
    line = model.row(v1f, ntot2, dmin1, "form 1: gain per wall crossed (fitted)")
    print_row(line)
    print("   fitted gains %s; final bin means %s"
          % ([round(g, 3) for g in gains], [None if np.isnan(x) else round(x, 4) for x in m_final]))
    res["form1"] = line
    res["form1_gains_db"] = [round(float(g), 4) for g in gains]
    res["form1_final_bin_means"] = [None if np.isnan(x) else round(float(x), 4) for x in m_final]
    # form 2: shadow fill
    a, b, _l = fit_form2(model, v0, dmin)
    v2f = form2_apply(model, v0, dmin, a, b)
    line = model.row(v2f, ntot, dmin, "form 2: shadow fill (fitted)")
    print_row(line)
    print("   fitted F(d) = %.3f + %.4f * d_m (compare frame, dBm); margin subtracted at fit: %.2f dB"
          % (a, b, model.margin))
    res["form2"] = line
    res["form2_intercept_dbm_compare_frame"] = round(a, 4)
    res["form2_slope_db_per_m"] = round(b, 4)
    res["form2_f_frame"] = ("compare frame: F applies to the predicted value after "
                            "-30.8 - margin(%.2f). Engine composite frame = compare + 30.8 + fit margin."
                            % model.margin)
    res["form2_intercept_dbm_engine_composite_frame"] = round(a + 30.8 + model.margin, 4)
    res["form2_margin_at_fit_db"] = round(model.margin, 2)
    out["fit"] = res


def stage_holdout(models_sc, merged, dw_base, fit_out, out):
    model = dict(models_sc)["ray-traced map"]
    wl_m = model.walls_m(merged)
    print()
    print("== Part AG: holdout on the SC-528W design (no refit), drywall base %.4f dB (merged) ==" % dw_base)
    print("SC-528W: EIRP %s (ibwave_floor4_aws), antennas from new_nearest.json, no pattern" % model.eirps)
    _v, _T, _N, ntot, dmin = model.solve(wl_m, dw_base)
    v0 = 10 * np.log10(_T.sum(axis=0)) + RSRP_OFFSET - model.margin
    res = {"dw_base_db": round(dw_base, 4)}
    line = model.row(v0, ntot, dmin, "direct only, dw %.3f (fit base)" % dw_base)
    print_row(line)
    res["direct_base"] = line
    _v1, _T1, _N1, ntot1, dmin1 = model.solve(wl_m, DW_BASELINE_DB)
    v1 = 10 * np.log10(_T1.sum(axis=0)) + RSRP_OFFSET - model.margin
    line = model.row(v1, ntot1, dmin1, "baseline: direct, dw %.2f, no reflection term" % DW_BASELINE_DB)
    print_row(line)
    res["baseline"] = line
    gains = fit_out["form1_gains_db"]
    v1f = form1_apply(model, _T, _N, gains)
    line = model.row(v1f, ntot, dmin, "form 1: gain per wall crossed (AF values)")
    print_row(line)
    res["form1"] = line
    res["form1_gains_db"] = gains
    a = fit_out["form2_intercept_dbm_compare_frame"]
    b = fit_out["form2_slope_db_per_m"]
    v2f = form2_apply(model, v0, dmin, a, b)
    line = model.row(v2f, ntot, dmin, "form 2: shadow fill (AF values)")
    print_row(line)
    res["form2"] = line
    res["form2_intercept_dbm_compare_frame"] = a
    res["form2_slope_db_per_m"] = b
    # pass check per form (AG rule)
    print("   AG pass rule: |mean residual| <= 1 dB, coverage within 2 points of iBwave (%.1f%%), "
          "by-walls span <= 2 dB" % model.row(v0, ntot, dmin, "x")["cov_ibwave_pct"])
    for fkey in ("form1", "form2", "baseline"):
        L = res[fkey]
        span_ok = L["by_walls_span_db"] <= 2.0
        mean_ok = abs(L["mean_residual_db"]) <= 1.0
        cov_ok = abs(L["cov_model_pct"] - L["cov_ibwave_pct"]) <= 2.0
        print("   %-8s mean %+.2f (%s)  cov gap %.1f pts (%s)  by-walls span %.2f (%s)  -> %s"
              % (fkey, L["mean_residual_db"], "ok" if mean_ok else "FAIL",
                 abs(L["cov_model_pct"] - L["cov_ibwave_pct"]), "ok" if cov_ok else "FAIL",
                 L["by_walls_span_db"], "ok" if span_ok else "FAIL",
                 "PASS" if (mean_ok and cov_ok and span_ok) else "NO PASS"))
        res[fkey + "_pass"] = bool(mean_ok and cov_ok and span_ok)
    out["holdout"] = res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all",
                    choices=["repro", "gain", "score", "fit", "holdout", "all"])
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    cfg = load_config()
    floor = json.load(open(FLOOR_JSON))
    bins_w = json.load(open(os.path.join(HERE, "cs03_new_nearest.json")))
    bins_s = json.load(open(os.path.join(HERE, "new_nearest.json")))
    walls_d = floor["walls"]
    merged, pair_info = C9.merged_walls(walls_d, verbose=True)
    print("== merged geometry ==")
    print(json.dumps(pair_info, indent=1))
    f = float(next(b["freq_mhz"] for b in cfg["bands"] if b["id"] == BAND))
    dw_base = material_wall_loss_db(cfg["wall_materials"]["drywall"], f) \
        + material_calibration_db(cfg, "drywall")
    print("drywall base: table %.4f + calibration %+.4f = %.4f dB at %.0f MHz; margin %.2f dB"
          % (material_wall_loss_db(cfg["wall_materials"]["drywall"], f),
             material_calibration_db(cfg, "drywall"), dw_base, f,
             float(cfg["coverage_margin"]["body_loss_db"])
             + float(cfg["coverage_margin"]["fast_fading_db"])
             + float(cfg["coverage_margin"]["calibration_db"])))
    out = {"dw_base_db": round(dw_base, 4),
           "merged_wall_count": pair_info["n_walls_merged_geometry"],
           "note": "refl10.py, brief 10 (AE/AF/AG); scratch geometry = mw_angle "
                   "convention (58.82 x 17.87 m); margin and per-antenna boxed EIRP "
                   "from config; no vertical pattern"}
    stages = (["repro", "gain", "score", "fit", "holdout"] if args.stage == "all"
              else [args.stage])
    model_w = Model(bins_w, cfg, "ibwave_floor4_aws_cs03", floor)
    models_w = [("COST 231 map", Model(json.load(open(os.path.join(HERE, "cs03_cst_nearest.json"))),
                                       cfg, "ibwave_floor4_aws_cs03", floor)),
                ("ray-traced map", model_w)]
    if "repro" in stages:
        stage_repro(models_w, merged, walls_d, out)
    model_s = Model(bins_s, cfg, "ibwave_floor4_aws", floor)
    models_s = [("ray-traced map", model_s)]
    if "gain" in stages:
        stage_gain(models_w, merged, dw_base, out)
    if "score" in stages:
        stage_score(models_w, merged, dw_base, out)
    if "fit" in stages:
        stage_fit(models_w, merged, dw_base, out)
    if "holdout" in stages:
        if "fit" not in out or "form1_gains_db" not in out.get("fit", {}):
            sys.exit("refl10: --stage holdout needs the fit stage (run --out or a prior fit)")
        stage_holdout(models_s, merged, dw_base, out["fit"], out)
    if args.out:
        with open(args.out, "w") as fh:
            json.dump(out, fh, indent=1)
        print()
        print("wrote %s" % args.out)


if __name__ == "__main__":
    main()
