"""Brief 18 Part DC: the gap between the engine map and Matt's iBwave map.

Reads runs/ibwave_f2_engine_map.json (Part DB) and runs/ibwave_f2_ibwave_bins.json
(Part DA.2). Nothing is tuned: the shift from DC.1 is a reported quantity, and
where DC.3 applies it, it is applied as a post-hoc extra loss on the stored
A-11 prediction only.

DC.1  the single dB shift added to the engine map whose share column from
      -70 dBm to -103 dBm best matches Matt's legend column (least squares).
DC.2  the residual (engine after the shift minus digitized map) split by the
      brief's regions: within 5 m of an antenna, 5 to 15 m, beyond 15 m;
      open office / closed rooms / light office / core from the floor's own
      clutter classes; and points next to the core.
DC.3  A-11 alone at its iBwave input power: coverage at -103 unshifted and
      with the DC.1 shift as extra loss, against brief 16's 73.1 percent.
      The A-11 step 4 prediction is re-run here with the driver's exact call
      (deterministic) because the driver stored only its coverage number.
DC.4  evidence tables for the missing-or-light-walls versus engine-offset
      verdict.

Outputs runs/ibwave_f2_gap.json, runs/ibwave_f2_engine_vs_ibwave.png and
runs/ibwave_f2_residual.png.
"""
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir,
                                    os.pardir))
sys.path.insert(0, ROOT)

ENGINE_JSON = os.path.join(HERE, "ibwave_f2_engine_map.json")
BINS_JSON = os.path.join(HERE, "ibwave_f2_ibwave_bins.json")
GAP_JSON = os.path.join(HERE, "ibwave_f2_gap.json")
PNG_MAIN = os.path.join(HERE, "ibwave_f2_engine_vs_ibwave.png")
PNG_RESID = os.path.join(HERE, "ibwave_f2_residual.png")

BAND = "B66_2100"
RSRP_OFFSET = -30.8
SURECALL_RUN = os.path.join(ROOT, "scripts", "pmf", "sugarhouse-26-01038",
                            "pmf_5xmax.json")
CONFIG_JSON = os.path.join(HERE, "config.json")
LEGEND = {"-70": 1.2, "-75": 5.6, "-80": 17.1, "-85": 51.9, "-90": 77.3,
          "-95": 87.9, "-100": 95.0, "-103": 97.0}
TABLE_TH = [-60, -65, -70, -75, -80, -85, -90, -95, -100, -103, -110]

from romtool.config import load_config          # noqa: E402
from romtool.predict import predict_floor       # noqa: E402


def main():
    eng = json.load(open(ENGINE_JSON))
    bins = json.load(open(BINS_JSON))
    f2 = json.load(open(os.path.join(os.path.dirname(HERE),
                                     "aoc2_f2_walls.json")))
    gw, gh = eng["grid"]["cols"], eng["grid"]["rows"]
    rsrp = np.array(eng["rsrp_grid"], dtype=float)
    mask_rows = eng["in_outline_mask"]
    mask = np.array([[c == "1" for c in row] for row in mask_rows])
    v_grid = np.array([[np.nan if v is None else v
                        for v in row]
                       for row in bins["grid"]["values_grid_rows_first"]],
                      dtype=float)
    ppm = float(bins["grid"]["ppm"])
    ants = [(a["floor_px"][0], a["floor_px"][1]) for a in bins["antennas"]]
    labels = [a["label"] for a in bins["antennas"]]

    in_vals = rsrp[mask]
    print("engine in-outline points: %d, mean %.2f dBm (dB), %.2f dBm (mW)"
          % (len(in_vals), eng["average"]["dbm_mean"], eng["average"]["mw_mean_dbm"]))

    # ---- DC.1 the least squares shift -----------------------------------------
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
    share_shift = 100.0 * (n - np.searchsorted(svals, ths - shift, side="left")) / n
    print("DC.1: best shift %+.2f dB, SSE %.3f (8 levels)" % (shift, sse))
    table = {}
    for t in TABLE_TH:
        un = 100.0 * (n - np.searchsorted(svals, float(t), side="left")) / n
        sh = 100.0 * (n - np.searchsorted(svals, float(t) - shift, side="left")) / n
        table["%d" % t] = {"engine_unshifted_pct": round(un, 2),
                           "engine_after_shift_pct": round(sh, 2)}
    print("share table (threshold | engine | engine+shift):")
    for k, v in table.items():
        print("  %5s  %6.2f  %6.2f" % (k, v["engine_unshifted_pct"],
                                       v["engine_after_shift_pct"]))

    # ---- DC.2 residual splits ---------------------------------------------------
    shifted = rsrp + shift
    dmask = mask & ~np.isnan(v_grid)
    resid = (shifted - v_grid)[dmask]
    gy, gx = np.where(dmask)
    # distance to the nearest antenna (metres)
    dmin = np.full(len(gx), np.inf)
    for ax, ay in ants:
        d = np.hypot(gx - ax, gy - ay) / ppm
        dmin = np.minimum(dmin, d)
    # clutter classes at 3 m cells
    cm = f2["clutter_map"]
    cell = float(cm["cell_m"])
    codes = cm["codes"]
    gclut = cm["grid"]
    rows_c, cols_c = len(gclut), len(gclut[0])
    cx = np.clip((gx / ppm / cell).astype(int), 0, cols_c - 1)
    cy = np.clip((gy / ppm / cell).astype(int), 0, rows_c - 1)
    cls = np.array([gclut[r][c] for r, c in zip(cy, cx)])
    core_cells = np.array([[1 if c in "ct" else 0 for c in row] for row in gclut])
    from scipy import ndimage as ndi
    near_core = ndi.binary_dilation(core_cells.astype(bool),
                                    np.ones((7, 7)))  # 3 cells = 9 m
    nearcore_pt = near_core[cy, cx]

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
    splits = {"by_distance": {}, "by_region": {}}
    for nm, m_ in bands.items():
        splits["by_distance"][nm] = stats(resid[m_])
    for nm, m_ in regions.items():
        splits["by_region"][nm] = stats(resid[m_])
    print("residual (engine+shift minus digitized, dB):")
    for grp, dd in splits.items():
        for nm, st in dd.items():
            if st["n"]:
                print("  %-34s n %6d  mean %+.2f  median %+.2f  p90 %+.2f" %
                      (nm, st["n"], st["mean"], st["median"], st["p90"]))
            else:
                print("  %-34s n 0" % nm)

    # ---- DC.3 A-11 alone ---------------------------------------------------------
    cfg = load_config()
    if os.environ.get("ROMTOOL_CONFIG") and \
            os.path.abspath(os.environ["ROMTOOL_CONFIG"]) != CONFIG_JSON:
        print("NOTE: ROMTOOL_CONFIG is %r; the analyze re-run of A-11 uses "
              "load_config() with the environment's config"
              % os.environ.get("ROMTOOL_CONFIG"))
    cfg["wall_materials"]["drywall"]["loss_db"] = -1
    cfg.setdefault("propagation", {})
    cfg["propagation"]["walls_drawn_model"] = "multiwall_free_space"
    cfg["propagation"]["physics_fold_env_n"] = False
    cmg = cfg.get("coverage_margin") or {}
    margin_db = (float(cmg.get("body_loss_db", 0.0)) +
                 float(cmg.get("fast_fading_db", 0.0)) +
                 float(cmg.get("calibration_db", 0.0)))
    sc = json.load(open(SURECALL_RUN))
    port_dbm = float(sc["port_dbm"])
    eirp = port_dbm - 10.0 * math.log10(4.0)
    band_f = next(b["freq_mhz"] for b in cfg["bands"] if b["id"] == BAND)
    a11 = next(a for a in bins["antennas"] if a["label"] == "A-11")
    floor = dict(f2)
    floor["elements"] = [{"type": "antenna", "id": "A-11",
                          "x": a11["floor_px"][0], "y": a11["floor_px"][1]}]
    model1 = {"environment": "office", "building_type": "office",
              "floors": [floor]}
    solve1 = {"bands": {BAND: {"antennas": [
        {"element_id": "A-11", "eirp_dbm": eirp}]}}}
    print("re-running the driver's A-11 step-4 prediction (band %s at %s MHz, "
          "EIRP %.3f dBm)..." % (BAND, band_f, eirp))
    res1 = predict_floor(model1, cfg, f2["id"], BAND, step_px=4,
                         solve_result=solve1)
    gw4 = int(math.ceil(gw / 4.0))
    gh4 = int(math.ceil(gh / 4.0))
    vals4 = np.array(res1["values_dbm"], dtype=float).reshape(gh4, gw4)
    mask4 = np.array([[bool(mask[r * 4][c * 4]) if (r * 4 < gh and c * 4 < gw)
                       else False for c in range(gw4)] for r in range(gh4)])
    rsrp4 = vals4 + RSRP_OFFSET - margin_db
    in4 = rsrp4[mask4]
    cov_un = 100.0 * float((in4 >= -103.0).mean())
    cov_sh = 100.0 * float((in4 + shift >= -103.0).mean())
    print("DC.3: A-11 alone at %.3f dBm: coverage at -103 unshifted %.2f pct, "
          "with the %+.2f dB shift %.2f pct (brief 16 baseline 73.10)"
          % (eirp, cov_un, shift, cov_sh))
    print("   driver stored unshifted %.2f (check)" %
          eng["a11_single"]["coverage_at_-103_pct"])

    # ---- DC.4 evidence -----------------------------------------------------------
    # drywall loss at the band and the wall count of the traced floor, with the
    # AOC.ibw extraction limitation stated
    from romtool.physics import material_wall_loss_db_cal
    dry = material_wall_loss_db_cal(
        "drywall", cfg["wall_materials"]["drywall"], float(band_f), cfg,
        float(cfg.get("wall_loss_ref_mhz", 2000.0)))
    ev = {
        "aoc_ibw_walls": "AOC.ibw carries no machine-readable wall list; the "
                         "Part DA.3 comparison runs against the traced walls "
                         "from the same Roten drawing, and the shape check "
                         "against the iBwave polygon is the registration",
        "drywall_loss_db_at_band": round(dry, 3),
        "traced_walls_count": len(f2["walls"]),
        "mean_residual_by_region": splits["by_region"],
        "mean_residual_by_distance": splits["by_distance"],
        "shift_db": round(shift, 2),
    }
    out = {
        "brief": "18 Part DC",
        "dc1_shift_db": round(shift, 2),
        "dc1_sse": round(sse, 4),
        "dc1_share_table": table,
        "dc1_legend_column": LEGEND,
        "dc2_residual_after_shift_dB": splits,
        "dc3": {"eirp_dbm": round(eirp, 3),
                "coverage_at_-103_unshifted_pct": round(cov_un, 2),
                "coverage_at_-103_with_shift_pct": round(cov_sh, 2),
                "brief16_baseline_pct": 73.1,
                "driver_stored_unshifted_pct":
                    eng["a11_single"]["coverage_at_-103_pct"],
                "basis": "same call as the driver (config.json with brief 11 "
                         "wall model, margin subtracted, in-outline step-4 "
                         "points), re-run for the shifted curve"},
        "dc4_evidence": ev,
        "engine_average": eng["average"],
        "provenance": {
            "engine_map": "runs/ibwave_f2_engine_map.json",
            "digitized_map": "runs/ibwave_f2_ibwave_bins.json",
            "ibw_note": "AOC.ibw design data is .NET serialized and not "
                        "machine-readable; positions digitized from Matt's "
                        "screenshot, per-antenna input from the SureCall OEM "
                        "port power minus an ideal 4-way split, no coax",
        },
    }
    with open(GAP_JSON, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote " + GAP_JSON)

    # ---- PNG 1: engine map in the legend colors beside the screenshot -----------
    THRESH = bins["legend"]["rows_thresholds_dbm"]
    chips = bins["legend"]["chip_colors_12"]
    charc = [38, 38, 38]
    def color_of(v):
        if v is None or v != v or v <= THRESH[12]:
            return (225, 225, 225)
        for k in range(12):
            if v > THRESH[k + 1]:
                c = chips[k]
                if k == 11:
                    c = charc
                return tuple(int(x) for x in c)
        return (225, 225, 225)
    img_e = Image.new("RGB", (gw, gh))
    px = img_e.load()
    for r in range(gh):
        for c in range(gw):
            if not mask[r][c]:
                px[c, r] = (225, 225, 225)
            else:
                px[c, r] = color_of(rsrp[r][c])
    shot = Image.open(bins["source"]["screenshot"]).convert("RGB")
    h0 = max(gh * 6, shot.size[1] // 2)
    scale_e = h0 / gh
    big_e = img_e.resize((int(gw * scale_e), h0), Image.NEAREST)
    Wp = big_e.size[0] + shot.size[0] // 2 + 24
    Hp = h0 + 46
    canvas = Image.new("RGB", (Wp, Hp), (255, 255, 255))
    canvas.paste(big_e, (10, 34))
    canvas.paste(shot.resize((shot.size[0] // 2, shot.size[1] // 2)), (big_e.size[0] + 16, 34))
    d = ImageDraw.Draw(canvas)
    d.text((10, 8), "Engine map (brief 11 wall model, RSRP = composite - 30.8 - margin 6), AOC2 floor 2 AWS 2100",
           fill=(20, 20, 20))
    d.text((big_e.size[0] + 16, 8), "Matt's iBwave legend render (screenshot)", fill=(20, 20, 20))
    d.text((10, Hp - 22),
           "gray = outside the floor outline or no data | colors = the iBwave legend chips | "
           "DC.1 best shift %+.2f dB" % shift, fill=(20, 20, 20))
    canvas.save(PNG_MAIN)
    print("wrote " + PNG_MAIN)

    # ---- PNG 2: residual panel ----------------------------------------------------
    img_r = Image.new("RGB", (gw, gh))
    pr = img_r.load()
    for r in range(gh):
        for c in range(gw):
            if not dmask[r][c]:
                pr[c, r] = (225, 225, 225)
                continue
            z = max(-10.0, min(10.0, (shifted - v_grid)[r][c])) / 10.0
            if z < 0:
                col = (int(240 + z * 180), int(240 - z * 60), 250)
            else:
                col = (250, int(240 - z * 60), int(240 - z * 180))
            pr[c, r] = col
    big_r = img_r.resize((int(gw * scale_e), h0), Image.NEAREST)
    c2 = Image.new("RGB", (big_r.size[0] + 20, h0 + 46), (255, 255, 255))
    c2.paste(big_r, (10, 34))
    d2 = ImageDraw.Draw(c2)
    d2.text((10, 8), "Residual after the %+.2f dB shift: engine minus digitized (blue -10 .. +10 red dB)" % shift,
            fill=(20, 20, 20))
    d2.text((10, Hp - 22),
            "mean %+.2f dB over %d cells (region means in ibwave_f2_gap.json)" % (float(resid.mean()), len(resid)),
            fill=(20, 20, 20))
    c2.save(PNG_RESID)
    print("wrote " + PNG_RESID)


if __name__ == "__main__":
    main()
