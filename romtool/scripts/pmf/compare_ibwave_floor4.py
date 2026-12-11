"""Compare the model's floor 4 prediction with Matt's digitized iBwave map
(brief 4, Part M; extended by brief 5, Part P).

Inputs:  scripts/pmf/sugarhouse-26-01038/floor4_soup.json   (0.5 m map, cores)
         scripts/pmf/sugarhouse-26-01038/ibwave_floor4_aws_bins.json (Part L)
Config:  ROMTOOL_CONFIG points at the margin config for the run:
         margin 0 = body 0, fading 0, calibration 0; margin 8 = body 3,
         fading 5, calibration 0 (brief 5: body 3 + fast fading 5 as the
         margins). config/default.json itself is never edited by runs.

Modes (--power):
  fit          EIRP 0 dBm per antenna and one least-squares offset against the
               digitized bin centers (brief 4, Part M). Default.
  known        no free offset: every antenna is fed the linear mean of the four
               boxed schematic values Matt gave (config ibwave_floor4_aws /
               ibwave_floor4_aws_cs03). The boxes are power per carrier after
               the antenna gain (EIRP), so the values are used as EIRP and no
               antenna gain is added (Matt 2026-11-30).
  sensitivity  per-antenna EIRP values instead of the mean, assigned west to
               east in the order given (same config block).

--ibwave-set (brief 9, Part AB) picks the config power block and the digitized
bins file:
  sc528w       ibwave_floor4_aws + ibwave_floor4_aws_bins.json (SC-528W design)
  cs03         ibwave_floor4_aws_cs03 + refl/cs03_cst_nearest.json (Westell
               CS03-022-822/N-BK design, ideal circle antenna)

Run-level switches (brief 5, Part P):
  --wall-model p1238_plus_walls
      folds the project environment P.1238 N in on top of the traced walls of
      loss_mode physics floors as well (the double count the diagnosis
      describes: P.1238 N already includes average wall loss). On drawn-wall
      floors this is the config default.
  --wall-model multiwall_free_space
      the free-space slope, N 20, plus the traced walls (COST 231 Final Report
      1999, multi-wall model), which is what loss_mode physics floors already
      run. Recorded in the output either way.
  --pattern
      applies config vertical_pattern (3GPP TR 38.901 Table 7.3-1) to the
      set's antennas through their config v_bw_3db_deg (the SC-528W has 80 deg
      and downtilt 0; the Westell CS03 has none, so --pattern exits); the
      receiver plane is
      config vertical_pattern.receiver_height_m (1.5 m) above the floor and
      the antenna hangs at the floor's ceiling height. Without --pattern the
      antennas keep today's peak gain in every direction.
  --out JSON / --png PNG
      output paths (PNG written only when --png is given).

The margin (config coverage_margin sum) subtracts from the predicted RSRP
before every residual and coverage number: it is the body/fading margin
between the predicted plane and the handset side.

What it does (all modes):
1. The engine predicts the floor with FIXED antenna positions: the four A-11,
   A-14, A-13, A-12 positions from the Part L fractions, band B66_2100 (2145
   MHz, the AWS DL center the pmf runs use), via romtool.predict.predict_floor
   on the 0.5 m map grid (step_px 1). RSRP follows the pmf runs' convention:
   RSRP = composite + rsrp_offset_db (-30.8).
2. Residual (model minus iBwave bin center, dB) overall (mean, RMS, median,
   p90), by region: corridor cells (brief 2 corridor rows), room cells, core
   cells, and the end band within 6 m of the west and east walls; and the
   residual against the distance to the nearest antenna in 5 m bins.
3. The free offset that would zero the mean (reported, not applied, unless
   --power fit applies it).
4. Coverage at -103 for the model: over all live model cells (cores counted),
   over live cells with the cores left out (cellular coverage-area rule), and
   over the digitized data cells (iBwave's base).
5. Side-by-side PNG when --png is given: iBwave bins, model bins, residual.

Usage (from scripts/pmf):
  ROMTOOL_CONFIG=<margin config> uv run --no-project --with numpy --with pillow \
      python -I compare_ibwave_floor4.py --power known --wall-model multiwall_free_space \
      --pattern --out case.json --png best.png
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DIR = os.path.join(HERE, "sugarhouse-26-01038")
FLOOR_JSON = os.path.join(DIR, "floor4_soup.json")
BINS_JSON = os.path.join(DIR, "ibwave_floor4_aws_bins.json")
# --ibwave-set (brief 9 Part AB): which config power block and which digitized
# bins file a run reads. The boxed values are EIRP per carrier after the
# antenna gain, in both blocks.
IBWAVE_SETS = {
    "sc528w": {"ant_cfg": "surecall_sc528w", "cfg_key": "ibwave_floor4_aws",
               "ibwave_stated_pct": 97.6},
    "cs03": {"ant_cfg": "westell_cs03_022_822",
             "cfg_key": "ibwave_floor4_aws_cs03",
             "bins": os.path.join(HERE, "refl", "cs03_cst_nearest.json"),
             "ibwave_stated_pct": 88.8},
}

sys.path.insert(0, ROOT)
from romtool.config import load_config
from romtool.predict import predict_floor

BAND = "B66_2100"          # the AWS DL center the runs use (2145 MHz)
RSRP_OFFSET = -30.8        # the pmf runs' rsrp_offset_db (RSRP = composite + off)
CORRIDOR_ROWS = (17, 18)   # brief 2: the 0.5 m map's corridor rows
END_BAND_M = 6.0           # end rooms within 6 m of the west and east walls
GAIN_528W_AWS = 6.0        # SC-528W config gain fallback (config gain_db_by_freq resolves it)
LEGEND_COLORS = [(255, 55, 255), (255, 55, 55), (255, 135, 55), (255, 215, 55),
                 (255, 255, 55), (55, 255, 55), (55, 199, 91), (55, 140, 55),
                 (55, 255, 255), (95, 135, 255), (55, 55, 202), (55, 55, 55)]
# panel 2 needs one color per legend row (rows 0 and 1 share magenta); the
# cs03 digitizations add bin 13 under -110 (true black)
ROW_COLORS = [LEGEND_COLORS[0], LEGEND_COLORS[0]] + LEGEND_COLORS[1:] + [(10, 10, 10)]
NODATA_RGB = (225, 225, 225)


def stats(v):
    a = np.asarray(v, dtype=float)
    if len(a) == 0:
        return {"n": 0, "mean": None, "median": None, "p90": None}
    return {"n": int(len(a)), "mean": round(float(a.mean()), 2),
            "median": round(float(np.median(a)), 2),
            "p90": round(float(np.percentile(a, 90)), 2)}


def rms(v):
    a = np.asarray(v, dtype=float)
    return round(float(np.sqrt((a ** 2).mean())), 2) if len(a) else None


def antenna_gain_at(spec, f_mhz, fallback):
    """The spec's gain_db (or gain_db_by_freq band value) at f_mhz."""
    try:
        for row in (spec.get("gain_db_by_freq") or []):
            if float(row["f_lo_mhz"]) <= float(f_mhz) <= float(row["f_hi_mhz"]):
                return float(row["gain_db"])
    except (TypeError, ValueError, KeyError):
        pass
    g = spec.get("gain_db")
    return float(g) if g is not None else float(fallback)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--power", choices=["fit", "known", "sensitivity"], default="fit",
                    help="fit: EIRP 0 + least-squares offset (brief 4). known: the linear "
                         "mean of Matt's four boxed schematic values used as EIRP, no free "
                         "offset, no antenna gain added. sensitivity: the four values "
                         "assigned west to east in the order given, as EIRP")
    ap.add_argument("--ibwave-set", choices=["sc528w", "cs03"], default="sc528w",
                    help="which config power block and which digitized bins file: "
                         "sc528w = ibwave_floor4_aws + ibwave_floor4_aws_bins.json, "
                         "cs03 = ibwave_floor4_aws_cs03 + refl/cs03_cst_nearest.json")
    ap.add_argument("--wall-model", choices=["p1238_plus_walls", "multiwall_free_space"],
                    default=None, help="override config propagation.walls_drawn_model "
                    "(brief 5 Part P); on loss_mode physics floors p1238_plus_walls folds "
                    "the environment P.1238 N in on top of the traced walls, "
                    "multiwall_free_space is what those floors already run")
    ap.add_argument("--sensitivity-by-order", action="store_true",
                    help="in --power sensitivity, assign the boxed EIRPs west to east by "
                    "order when the bins file's antenna labels differ from the config "
                    "block's (the Westell CS03 and SC-528W maps of the same floor carry "
                    "the same four positions with different schematic labels; brief 10 "
                    "Part AH.3). Default off keeps the label equality guard.")
    ap.add_argument("--pattern", action="store_true",
                    help="apply config vertical_pattern to the SC-528W antennas")
    ap.add_argument("--out", default=None, help="output JSON path")
    ap.add_argument("--png", default=None, help="side-by-side PNG path (written only when given)")
    args = ap.parse_args()

    floor = json.load(open(FLOOR_JSON))
    cfg = load_config()
    cfg["wall_materials"]["drywall"]["loss_db"] = -1  # iBwave drywall table, as in pmf.py
    wall_default = ((cfg.get("propagation") or {}).get("walls_drawn_model")
                    or "p1238_plus_walls")
    if args.wall_model:
        cfg.setdefault("propagation", {})
        cfg["propagation"]["walls_drawn_model"] = args.wall_model
        cfg["propagation"]["physics_fold_env_n"] = (args.wall_model == "p1238_plus_walls")
    wall_resolved = args.wall_model or wall_default
    cm = cfg.get("coverage_margin") or {}
    margin_db = (float(cm.get("body_loss_db", 0.0)) + float(cm.get("fast_fading_db", 0.0))
                 + float(cm.get("calibration_db", 0.0)))
    print("config margin: body %s fading %s calibration %s -> margin %.2f dB subtracted "
          "from the predicted RSRP"
          % (cm.get("body_loss_db"), cm.get("fast_fading_db"),
             cm.get("calibration_db"), margin_db))
    print("wall model: flag %r, config default %r, resolved %r"
          % (args.wall_model, wall_default, wall_resolved))

    myset = IBWAVE_SETS[args.ibwave_set]
    ant_cfg = (cfg.get("antennas") or {}).get(myset["ant_cfg"]) or {}
    ant_label = ant_cfg.get("label") or myset["ant_cfg"]
    band_f = next(b["freq_mhz"] for b in cfg["bands"] if b["id"] == BAND)
    gain_db = antenna_gain_at(ant_cfg, band_f, GAIN_528W_AWS)
    bins_path = BINS_JSON if args.ibwave_set == "sc528w" else myset["bins"]
    ib_powers = cfg.get(myset["cfg_key"]) or {}
    labels_we = ib_powers.get("antenna_labels_west_to_east") or []
    comps_we = ib_powers.get("antenna_eirp_dbm_west_to_east") or []
    comp = dict(zip(labels_we, comps_we))
    print("ibwave set: %s (config %s, antenna config %s, bins %s)"
          % (args.ibwave_set, myset["cfg_key"], myset["ant_cfg"],
             os.path.relpath(bins_path, HERE)))
    bins = json.load(open(bins_path))
    vp = cfg.get("vertical_pattern") or {}

    grid = bins["grid"]
    rows, cols = grid["rows"], grid["cols"]
    cell_m = grid["cell_m"]
    W_m = cols * cell_m
    thr = [r["thr_dbm"] for r in bins["rows"]]
    bin_center = bins["bin_center_dbm"]

    bin_idx = np.array(bins["bin_idx"], dtype=int)
    ib_center = np.full(bin_idx.shape, np.nan)
    for k, c in enumerate(bin_center):
        if c is not None:
            ib_center[bin_idx == k] = c
    data = bin_idx >= 0

    # model core cells from the clutter map's own class grid
    cmap = floor["clutter_map"]
    codes = cmap["codes"]
    core_code = [k for k, v in codes.items() if v == "core"][0]
    g = cmap["grid"]
    core_cells = np.zeros((rows, cols), dtype=bool)
    for r in range(min(rows, len(g))):
        line = g[r]
        for c in range(min(cols, len(line))):
            core_cells[r, c] = line[c] == core_code
    print("model core cells (map grid): %d" % core_cells.sum())

    # ---- the model prediction at fixed antenna positions ----
    elements = []
    for a in bins["antennas"]:
        el = {"type": "antenna", "id": a["label"],
              "x": a["fx"] * cols, "y": a["fy"] * rows}
        if args.pattern:
            if ant_cfg.get("v_bw_3db_deg") is None:
                sys.exit("compare: --pattern needs config antennas.%s.v_bw_3db_deg"
                         % myset["ant_cfg"])
            el["v_bw_3db_deg"] = ant_cfg["v_bw_3db_deg"]
            el["downtilt_deg"] = ant_cfg.get("downtilt_deg") or 0.0
        elements.append(el)
    model = {"environment": "office", "building_type": "hotel_residential",
             "floors": [dict(floor, elements=elements)]}
    if args.power == "fit":
        eirps = {a["label"]: 0.0 for a in bins["antennas"]}
    elif args.power == "known":
        if not comp:
            sys.exit("compare: --power known needs config %s powers" % myset["cfg_key"])
        mean_p = float(np.mean(comps_we))
        # brief 9: the boxed values are EIRP after the antenna gain; no gain is added
        eirps = {a["label"]: mean_p for a in bins["antennas"]}
        print("known power: boxed EIRP mean %.4f dBm per antenna, no antenna gain "
              "added, no free offset" % mean_p)
    else:  # sensitivity: west to east in the order given
        if not comp:
            sys.exit("compare: --power sensitivity needs config %s powers" % myset["cfg_key"])
        if args.sensitivity_by_order:
            ants_we = sorted(bins["antennas"], key=lambda a: a["fx"])
            labels_bins = [a["label"] for a in ants_we]
            if set(labels_bins) <= set(labels_we):
                sys.exit("compare: --sensitivity-by-order is pointless, the bins labels "
                         "already match the config block")
            if len(comps_we) != len(ants_we):
                sys.exit("compare: config %s has %d EIRPs for %d antennas"
                         % (myset["cfg_key"], len(comps_we), len(ants_we)))
            print("sensitivity: per-antenna EIRP assigned west to east by order (bins "
                  "labels %s differ from config %s labels %s; same four positions, "
                  "different schematic labels)" % (labels_bins, myset["cfg_key"], labels_we))
            eirps = {a["label"]: float(v) for a, v in zip(ants_we, comps_we)}
        else:
            eirps = {}
            for a in bins["antennas"]:
                if a["label"] not in comp:
                    sys.exit("compare: label %s is not in config %s" % (a["label"], myset["cfg_key"]))
                # brief 9: the boxed values are EIRP after the antenna gain; no gain is added
                eirps[a["label"]] = float(comp[a["label"]])
        print("sensitivity: per-antenna EIRP %s (boxed values, no antenna gain added)"
              % ", ".join("%s %.2f dBm" % (a["label"], eirps[a["label"]])
                          for a in bins["antennas"]))
    solve = {"bands": {BAND: {"antennas": [{"element_id": a["label"], "eirp_dbm": eirps[a["label"]]}
                                           for a in bins["antennas"]]}}}
    print("predicting floor %s band %s at 4 fixed antennas (%s%s)..."
          % (floor["id"], BAND,
             "fit EIRP 0" if args.power == "fit" else "known-power",
             ", vertical pattern on" if args.pattern else ""))
    res = predict_floor(model, cfg, floor["id"], BAND, step_px=1, solve_result=solve)
    vals = np.array(res["values_dbm"], dtype=float)  # composite, cols-then-rows flat
    if len(vals) != rows * cols:
        print("STOP: predict grid %d != %d x %d" % (len(vals), rows, cols))
        sys.exit(2)
    vals = vals.reshape(rows, cols)
    model_rsrp = vals + RSRP_OFFSET - margin_db  # the runs' RSRP convention, minus the margin
    print("model RSRP (unshifted) range %.1f..%.1f dBm"
          % (np.nanmin(model_rsrp), np.nanmax(model_rsrp)))
    print("engine n_exponent %s (source %s), wall model %s"
          % (res["n_exponent"], res["n_exponent_source"],
             (res["loss_model"].get("wall_model") or {}).get("model")))

    dmask = data & ~np.isnan(model_rsrp)
    zero_offset = float(np.mean(ib_center[dmask] - model_rsrp[dmask]))
    if args.power == "fit":
        model_fit = model_rsrp + zero_offset
    else:
        model_fit = model_rsrp  # no free offset applied; zero_offset is reported only
    resid = model_fit - ib_center
    print("free offset that would zero the mean: %+.2f dB over %d data cells"
          % (zero_offset, int(dmask.sum())))
    if args.power == "fit":
        print("implied per-antenna level at the fitted offset:")
        print("   EIRP (engine sense, includes antenna gain): %.2f dBm" % (0.0 + zero_offset))
        print("   port power behind the antenna at 2145 MHz (%s %.1f dBi): %.2f dBm"
              % (myset["ant_cfg"], gain_db, zero_offset - gain_db))
    r2 = resid[dmask]
    print("overall residual: mean %+.2f median %+.2f p90 %+.2f rms(abs) %.2f dB"
          % (r2.mean(), np.median(r2), np.percentile(r2, 90),
             float(np.sqrt((r2 ** 2).mean()))))

    # ---- regions ----
    rr, cc = np.mgrid[0:rows, 0:cols]
    x_m = (cc + 0.5) * cell_m
    corridor = np.zeros((rows, cols), dtype=bool)
    corridor[CORRIDOR_ROWS[0]:CORRIDOR_ROWS[1] + 1, :] = True
    end_band = (x_m < END_BAND_M) | (x_m > W_m - END_BAND_M)
    regions = {
        "corridor (rows %d-%d)" % CORRIDOR_ROWS: corridor & dmask,
        "room (non-corridor, non-core)": (~corridor) & (~core_cells) & dmask,
        "core (map class)": core_cells & dmask,
        "end band within %.0f m of W/E walls" % END_BAND_M: end_band & (~core_cells) & dmask,
    }
    region_stats = {}
    for name, msk in regions.items():
        region_stats[name] = stats(resid[msk])
        s = region_stats[name]
        print("  %-40s n %5d  mean %+.2f  median %+.2f  p90 %+.2f"
              % (name, s["n"], s["mean"], s["median"], s["p90"]))

    # residual vs distance to the nearest antenna, 5 m bins
    ax = np.array([a["fx"] * cols for a in bins["antennas"]]) * cell_m
    ay = np.array([a["fy"] * rows for a in bins["antennas"]]) * cell_m
    dmin = np.full((rows, cols), np.inf)
    for k in range(len(ax)):
        d = np.sqrt((x_m - ax[k]) ** 2 + ((rr + 0.5) * cell_m - ay[k]) ** 2)
        dmin = np.minimum(dmin, d)
    dvals = dmin[dmask]
    rvals = resid[dmask]
    dist_bins = []
    lo = 0.0
    while lo < dvals.max():
        hi = lo + 5.0
        m = (dvals >= lo) & (dvals < hi)
        if m.sum():
            dist_bins.append({"range_m": [lo, hi], "n": int(m.sum()),
                              **stats(rvals[m])})
            b = dist_bins[-1]
            print("  d %4.1f-%4.1f m  n %5d  mean %+.2f  median %+.2f  p90 %+.2f"
                  % (lo, hi, b["n"], b["mean"], b["median"], b["p90"]))
        else:
            dist_bins.append({"range_m": [lo, hi], "n": 0,
                              "mean": None, "median": None, "p90": None})
        lo = hi

    # ---- coverage at -103 ----
    live = np.ones((rows, cols), dtype=bool)  # the 0.5 m map has no exterior cells
    def cov(msk):
        v = model_fit[msk]
        v = v[~np.isnan(v)]
        return round(100.0 * float((v >= -103.0).mean()), 2)
    cov_all = cov(live)
    cov_no_core = cov(live & ~core_cells)
    cov_ib_base = cov(data)
    n_core = int(core_cells.sum())
    print("coverage at -103:")
    print("   all live model cells (cores counted):        %.2f%%  (%d cells)"
          % (cov_all, int(live.sum())))
    print("   live cells minus cores (cores left out):     %.2f%%  (%d cells, %d core)"
          % (cov_no_core, int(live.sum() - n_core), n_core))
    print("   digitized data cells (iBwave base):          %.2f%%  (%d cells)"
          % (cov_ib_base, int(data.sum())))
    print("   iBwave stated (whole area):                  %.2f%%  (%s set)"
          % (myset["ibwave_stated_pct"], args.ibwave_set))

    case = {"power": args.power, "wall_model": wall_resolved, "wall_model_flag": args.wall_model,
            "vertical_pattern": bool(args.pattern), "margin_db": round(margin_db, 2),
            "antenna_eirp_dbm": eirps,
            # brief 9: in known and sensitivity mode the boxed values are EIRP and
            # no antenna gain is added; the config gain is reported for context only
            "antenna_gain_assumed_dbi": (0.0 if args.power in ("known", "sensitivity")
                                         else gain_db),
            "ibwave_set": args.ibwave_set,
            "ibwave_config_key": myset["cfg_key"],
            "ibwave_antenna_config": myset["ant_cfg"],
            "config_margin": {k: cm.get(k) for k in ("body_loss_db", "fast_fading_db",
                                                     "calibration_db")},
            "vertical_pattern_config": {k: vp.get(k) for k in ("sla_db", "receiver_height_m")}}
    out_path = args.out or (
        os.path.join(DIR, "compare_floor4_aws.json") if args.power == "fit"
        else os.path.join(DIR, "compare_floor4_aws_%s_%s_%s%s.json"
                          % (args.ibwave_set, args.power, wall_resolved,
                             "_pattern" if args.pattern else "")))
    out = dict(case, **{
        "band": BAND,
        "rsrp_offset_db": RSRP_OFFSET,
        "antennas": bins["antennas"],
        "zero_offset_db": round(zero_offset, 2),
        "fitted_offset_db": round(zero_offset, 2) if args.power == "fit" else None,
        "implied_per_antenna_eirp_dbm": (round(zero_offset, 2) if args.power == "fit" else None),
        "implied_per_antenna_port_dbm": (round(zero_offset - gain_db, 2)
                                         if args.power == "fit" else None),
        "model_rsrp_range_unshifted": [round(float(np.nanmin(model_rsrp)), 1),
                                       round(float(np.nanmax(model_rsrp)), 1)],
        "residual_overall": dict(stats(r2.tolist()), rms_db=rms(r2)),
        "residual_by_region": region_stats,
        "residual_by_distance_5m_bins": dist_bins,
        "coverage_at_-103": {
            "all_live_cells_cores_counted_pct": cov_all,
            "live_minus_cores_pct": cov_no_core,
            "digitized_data_cells_pct": cov_ib_base,
            "ibwave_stated_pct": myset["ibwave_stated_pct"],
            "n_live_cells": int(live.sum()), "n_core_cells": n_core,
            "n_data_cells": int(data.sum()),
        },
        "provenance": {
            "model": "romtool.predict.predict_floor on floor4_soup.json (0.5 m map "
                     "with cores), fixed 4-antenna layout at the Part L fractions, "
                     "step_px 1 (one grid point per 0.5 m cell corner), RSRP = composite "
                     "+ rsrp_offset_db(-30.8) - the config coverage margin; nothing "
                     "fitted in the engine unless --power fit",
            "ibwave": "ibwave_floor4_aws_bins.json (Part L digitization); the model "
                      "RSRP is compared against the digitized bin centers",
            "config_note": "margin through ROMTOOL_CONFIG (brief 5: body 3 + fading 5 = 8 dB "
                           "rows run a temp config with body 3.0, fading 5.0, calibration 0); "
                           "drywall loss_db set to -1 as pmf.py does (iBwave table path)",
            "script": "scripts/pmf/compare_ibwave_floor4.py",
        },
    })
    with open(out_path, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote %s" % out_path)

    # ---- side-by-side PNG ----
    if not args.png:
        return
    def render_bins(grid_vals, missing):
        img = Image.new("RGB", (cols, rows))
        px = img.load()
        for r in range(rows):
            for c in range(cols):
                v = grid_vals[r][c]
                if missing[r][c] or v is None:
                    px[c, r] = NODATA_RGB
                else:
                    k = 12  # the coldest bin, fallback for values below -110
                    for kk in range(13):  # hottest threshold first
                        if v >= thr[kk]:
                            k = kk
                            break
                    px[c, r] = ROW_COLORS[k]
        return img

    # iBwave bins panel: legend colors by bin index
    ibimg = Image.new("RGB", (cols, rows))
    ip = ibimg.load()
    for r in range(rows):
        for c in range(cols):
            k = bin_idx[r, c]
            ip[c, r] = NODATA_RGB if k < 0 else ROW_COLORS[k]
    # model bins panel: the model's offset-corrected RSRP in the legend bins,
    # over live cells; the digitized no-data cells dimmed
    mod_bins = np.full((rows, cols), np.nan)
    mod_bins[:, :] = model_fit
    modimg = render_bins(mod_bins.tolist(), np.isnan(model_fit) | ~live)
    # residual panel: diverging blue-white-red over [-10, +10] dB
    residimg = Image.new("RGB", (cols, rows))
    rp = residimg.load()
    for r in range(rows):
        for c in range(cols):
            if not data[r, c] or np.isnan(model_fit[r, c]):
                rp[c, r] = NODATA_RGB
                continue
            z = max(-10.0, min(10.0, resid[r, c])) / 10.0
            if z < 0:
                col = (int(240 + z * 180), int(240 - z * 60), 250)
            else:
                col = (250, int(240 - z * 60), int(240 - z * 180))
            rp[c, r] = col

    scale = 6
    gap = 14
    W = 3 * cols * scale + 2 * gap + 2 * 10
    Hh = rows * scale + 46 + 22
    canvas = Image.new("RGB", (W, Hh), (255, 255, 255))
    d = ImageDraw.Draw(canvas)
    case_lbl = ("power %s, wall model %s, vertical pattern %s, margin %.1f dB"
                % (args.power, wall_resolved, "on" if args.pattern else "off", margin_db))
    for i, (im, label) in enumerate((
            (ibimg, "iBwave bins (digitized)"),
            (modimg, "model bins after offset %.2f dB" % zero_offset),
            (residimg, "residual model - iBwave (blue -10 .. +10 red dB)"))):
        big = im.resize((cols * scale, rows * scale), Image.NEAREST)
        canvas.paste(big, (10 + i * (cols * scale + gap), 40))
        d.text((10 + i * (cols * scale + gap), 16), label, fill=(20, 20, 20))
    d.text((10, Hh - 36), case_lbl, fill=(20, 20, 20))
    d.text((10, Hh - 20),
           "gray = no data | residual mean %+.2f dB, median %+.2f dB, p90 %+.2f dB"
           % (r2.mean(), float(np.median(r2)), float(np.percentile(r2, 90))),
           fill=(20, 20, 20))
    canvas.save(args.png)
    print("wrote %s (%d x %d)" % (args.png, canvas.width, canvas.height))


if __name__ == "__main__":
    main()
