"""Brief 18b Part EC: the gap between the iBwave-walls engine map and Matt's map.

Repeats brief 18 Part DC's methods (runs/analyze_ibwave_f2_gap.py, read-only
reference, not edited) on the new engine map from
runs/ibwave_f2_ibwwalls_engine_map.json (Part EB, aoc2_f2_walls_ibw.json,
both reflgain states), instead of the old traced-walls engine map.

Deviation this brief must flag: the digitized map in
runs/ibwave_f2_ibwave_bins.json is a pixel grid on the OLD traced-walls file's
285 x 163 frame (it was never re-digitized -- brief 18b's own text says
Claude should re-register brief 18's *antenna positions*, it does not ask for
a re-digitization of the colour map). The new engine ran on a different grid
(293 x 164, its own outline). To compare per-cell, this script resamples the
new engine's RSRP plane onto the OLD grid: for every OLD-grid cell inside the
OLD outline, it applies this brief's outline-fit transform
(runs/ibwave_f2_ibwwalls_registration.json, forward scale_x/scale_y/tx/ty) to
get the matching NEW-grid coordinate, and takes the nearest NEW-grid cell's
RSRP value (nearest-neighbour resample, no interpolation). This is the one
place this brief invents a method beyond a literal copy of DC's; it is
flagged here and in the report's Deviations section.

DC.1  single dB shift vs Matt's legend column, both reflgain states.
DC.2  residual split (distance bands, clutter regions) after the shift, both
      states.
DC.3  A-11 alone coverage at -103, unshifted and shifted, both states,
      against brief 16's 73.1 pct and report 18's own numbers.

Outputs: runs/ibwave_f2_ibwwalls_gap.json.
"""
import json
import math
import os
import sys

import numpy as np
from scipy import ndimage as ndi

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir,
                                    os.pardir))
sys.path.insert(0, ROOT)

ENGINE_JSON = os.path.join(HERE, "ibwave_f2_ibwwalls_engine_map.json")
BINS_JSON = os.path.join(HERE, "ibwave_f2_ibwave_bins.json")
REG_JSON = os.path.join(HERE, "ibwave_f2_ibwwalls_registration.json")
GAP_JSON = os.path.join(HERE, "ibwave_f2_ibwwalls_gap.json")
OLD_FLOOR = os.path.join(os.path.dirname(HERE), "aoc2_f2_walls.json")

LEGEND = {"-70": 1.2, "-75": 5.6, "-80": 17.1, "-85": 51.9, "-90": 77.3,
          "-95": 87.9, "-100": 95.0, "-103": 97.0}
TABLE_TH = [-60, -65, -70, -75, -80, -85, -90, -95, -100, -103, -110]

# report 18's own DC numbers, for the side-by-side table
REPORT18_DC = {
    "shift_db": -0.70, "sse": 91.498,
    "a11_unshifted_pct": 44.81, "a11_shifted_pct": 44.13,
    "brief16_baseline_pct": 73.1,
    "region_residual": {
        "within 5 m of an antenna": {"n": 1483, "mean": 0.77},
        "5 to 15 m": {"n": 17971, "mean": -0.80},
        "beyond 15 m": {"n": 3331, "mean": -1.30},
        "open office (clutter o)": {"n": 8908, "mean": -1.57},
        "closed rooms (clutter d)": {"n": 849, "mean": -2.09},
        "light office (clutter l)": {"n": 12403, "mean": -0.25},
        "core (clutter c)": {"n": 171, "mean": 0.28},
        "next to the core (within 9 m)": {"n": 4162, "mean": -0.59},
    },
}


def resample_new_onto_old(rsrp_new, gw_new, gh_new, mask_new,
                           gw_old, gh_old, sx, sy, tx, ty):
    out = np.full((gh_old, gw_old), np.nan)
    for r in range(gh_old):
        ny = r * sy + ty
        nr = int(round(ny))
        if nr < 0 or nr >= gh_new:
            continue
        for c in range(gw_old):
            nx = c * sx + tx
            nc = int(round(nx))
            if nc < 0 or nc >= gw_new or not mask_new[nr][nc]:
                continue
            out[r, c] = rsrp_new[nr][nc]
    return out


def main():
    eng = json.load(open(ENGINE_JSON))
    bins = json.load(open(BINS_JSON))
    reg = json.load(open(REG_JSON))
    f2 = json.load(open(OLD_FLOOR))
    sx = reg["transform"]["scale_x"]; sy = reg["transform"]["scale_y"]
    tx = reg["transform"]["tx"]; ty = reg["transform"]["ty"]

    gw_new, gh_new = eng["grid"]["cols"], eng["grid"]["rows"]
    mask_new_rows = eng["in_outline_mask"]
    mask_new = [[c == "1" for c in row] for row in mask_new_rows]

    gw_old, gh_old = f2["w_px"], f2["h_px"]
    v_grid = np.array([[np.nan if v is None else v for v in row]
                       for row in bins["grid"]["values_grid_rows_first"]],
                      dtype=float)
    ppm = float(bins["grid"]["ppm"])
    ants = [(a["floor_px"][0], a["floor_px"][1]) for a in bins["antennas"]]

    # outline mask on the OLD grid (same helper logic as run_ibwave_f2.py)
    def in_outline(gw, gh, outline):
        mask = [[False] * gw for _ in range(gh)]
        n = len(outline)
        xs = [p[0] for p in outline]; ys = [p[1] for p in outline]
        ylo = max(0, int(math.floor(min(ys))))
        yhi = min(gh - 1, int(math.ceil(max(ys))))
        for ri in range(ylo, yhi + 1):
            y = float(ri); xints = []; j = n - 1
            for i in range(n):
                yi, yj = ys[i], ys[j]
                if (yi > y) != (yj > y):
                    xints.append((xs[j] - xs[i]) * (y - ys[i]) / (ys[j] - ys[i]) + xs[i])
                j = i
            if not xints:
                continue
            xints.sort()
            for a_, b_ in zip(xints[0::2], xints[1::2]):
                lo = max(0, int(math.ceil(a_))); hi = min(gw - 1, int(math.floor(b_)))
                for ci in range(lo, hi + 1):
                    mask[ri][ci] = True
        return mask

    mask_old = np.array(in_outline(gw_old, gh_old, f2["outline"]))

    cm = f2["clutter_map"]
    cell = float(cm["cell_m"]); codes = cm["codes"]; gclut = cm["grid"]
    rows_c, cols_c = len(gclut), len(gclut[0])
    core_cells = np.array([[1 if c in "ct" else 0 for c in row] for row in gclut])
    near_core_grid = ndi.binary_dilation(core_cells.astype(bool), np.ones((7, 7)))

    results = {}
    for state in ("reflgain_on", "reflgain_off"):
        r = eng["results"][state]
        rsrp_new = r["rsrp_grid"]
        resampled = resample_new_onto_old(rsrp_new, gw_new, gh_new, mask_new,
                                          gw_old, gh_old, sx, sy, tx, ty)
        in_vals = resampled[mask_old & ~np.isnan(resampled)]
        print("[%s] resampled onto OLD grid: %d in-outline cells with data"
              % (state, len(in_vals)))

        svals = np.sort(in_vals)
        n = len(svals)
        ths = np.array([float(k) for k in LEGEND])
        tgt = np.array([LEGEND[k] for k in LEGEND])
        best = None
        for sh in np.arange(-12.0, 12.0001, 0.05):
            share = 100.0 * (n - np.searchsorted(svals, ths - sh, side="left")) / n
            sse = float(((share - tgt) ** 2).sum())
            if best is None or sse < best[0]:
                best = (sse, sh)
        sse, shift = best
        table = {}
        for t in TABLE_TH:
            un = 100.0 * (n - np.searchsorted(svals, float(t), side="left")) / n
            sh = 100.0 * (n - np.searchsorted(svals, float(t) - shift, side="left")) / n
            table["%d" % t] = {"engine_unshifted_pct": round(un, 2),
                               "engine_after_shift_pct": round(sh, 2)}
        print("[%s] DC.1 best shift %+.2f dB, SSE %.3f" % (state, shift, sse))

        shifted = resampled + shift
        dmask = mask_old & ~np.isnan(resampled) & ~np.isnan(v_grid)
        resid = (shifted - v_grid)[dmask]
        gy, gx = np.where(dmask)
        dmin = np.full(len(gx), np.inf)
        for ax, ay in ants:
            d = np.hypot(gx - ax, gy - ay) / ppm
            dmin = np.minimum(dmin, d)
        cx = np.clip((gx / ppm / cell).astype(int), 0, cols_c - 1)
        cy = np.clip((gy / ppm / cell).astype(int), 0, rows_c - 1)
        cls = np.array([gclut[rr][cc] for rr, cc in zip(cy, cx)])
        nearcore_pt = near_core_grid[cy, cx]

        def stats(v):
            if len(v) == 0:
                return {"n": 0, "mean": None, "median": None, "p90": None}
            return {"n": int(len(v)), "mean": round(float(v.mean()), 2),
                    "median": round(float(np.median(v)), 2),
                    "p90": round(float(np.percentile(v, 90)), 2)}

        bands = {"within 5 m of an antenna": dmin < 5.0,
                 "5 to 15 m": (dmin >= 5.0) & (dmin < 15.0),
                 "beyond 15 m": dmin >= 15.0}
        regions = {"open office (clutter o)": cls == "o",
                   "closed rooms (clutter d)": cls == "d",
                   "light office (clutter l)": cls == "l",
                   "core (clutter c)": cls == "c",
                   "next to the core (within 9 m)": nearcore_pt}
        splits = {"by_distance": {nm: stats(resid[m_]) for nm, m_ in bands.items()},
                  "by_region": {nm: stats(resid[m_]) for nm, m_ in regions.items()}}

        # DC.3 A-11 alone
        a11_stored = r["a11_single"]
        cov_un = a11_stored["coverage_at_-103_pct"]
        a11_vals = np.array(a11_stored["rsrp4_values_in_outline"], dtype=float)
        cov_sh = 100.0 * float((a11_vals + shift >= -103.0).mean())
        cov_un_check = 100.0 * float((a11_vals >= -103.0).mean())
        results.setdefault(state, {})
        out_state = {
            "dc1_shift_db": round(float(shift), 2),
            "dc1_sse": round(float(sse), 4),
            "dc1_share_table": table,
            "dc2_residual_after_shift_dB": splits,
            "dc3_a11_unshifted_pct": cov_un,
            "dc3_a11_unshifted_pct_check": round(cov_un_check, 2),
            "dc3_a11_shifted_pct": round(cov_sh, 2),
            "resample_note": "new-engine RSRP resampled onto the OLD 285x163 "
                             "grid via the outline-fit transform (nearest "
                             "neighbour); %d of %d OLD in-outline cells got a "
                             "resampled value" % (int(mask_old.sum()) -
                             int(np.isnan(resampled[mask_old]).sum()),
                             int(mask_old.sum())),
        }
        results[state] = out_state
        print("[%s] region residual means: %s" % (state,
              {k: v["mean"] for k, v in splits["by_region"].items()}))

    out = {
        "brief": "18b Part EC",
        "results": results,
        "report18_dc": REPORT18_DC,
        "provenance": {
            "engine_map": "runs/ibwave_f2_ibwwalls_engine_map.json",
            "digitized_map": "runs/ibwave_f2_ibwave_bins.json",
            "registration": "runs/ibwave_f2_ibwwalls_registration.json",
        },
    }
    with open(GAP_JSON, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote " + GAP_JSON)


if __name__ == "__main__":
    main()
