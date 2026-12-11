"""Brief 18 Part DB: engine map on aoc2_f2_walls.json with the iBwave layout.

12 fixed antennas (three ports of four, from runs/ibwave_f2_ibwave_bins.json),
AWS 2100 only (B66_2100, 2145 MHz), the brief 11 wall model (temp config
runs/config.json via ROMTOOL_CONFIG: reflection gain enabled, drywall iBwave
table + calibration; wall model flag multiwall_free_space; margin body 3 +
fading 3 subtracted from the RSRP plane like Matt's iBwave render), no seed,
no pmf N loop.

Per-antenna input power (Part DA.1 fallback chain, each step recorded):
  - AOC.ibw is a .NET iBwave storage: antenna parts, cable lengths, splitter
    data and per-antenna input powers are NOT machine-readable (probes in
    the report).
  - Unit AWS output per operator: the SureCall port power this workspace
    runs for the SureCall OEM, read at runtime from the live Sugar House
    run file pmf_surecall_5xmax.json (port dBm on B66).
  - Split: one ideal 4-way split per port, 10*log10(4) dB (no splitter
    family data survives from the design).
  - Coax: no loss (cable types and lengths per antenna are unreadable;
    the map therefore runs hot by the unknown cable attenuation; the DC.1
    shift absorbs the common part of that bias and the report says so).
  - Antenna part: not found -> westell_cs03_022_822 noted as the fallback
    name; predict is isotropic given EIRP, so no gain is added.

Outputs: runs/ibwave_f2_engine_map.json (RSRP per grid point, share table,
averages, A-11 single-antenna coverage at step 4 for Part DC.3).
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir,
                                    os.pardir))
sys.path.insert(0, ROOT)

BAND = "B66_2100"          # the AWS DL center the pmf runs use (2145 MHz)
RSRP_OFFSET = -30.8        # the pmf runs' rsrp_offset_db
THRESHOLDS = [-70, -75, -80, -85, -90, -95, -100, -103]
TABLE_THRESHOLDS = [-60, -65, -70, -75, -80, -85, -90, -95, -100, -103, -110]
OUT_JSON = os.path.join(HERE, "ibwave_f2_engine_map.json")
BINS_JSON = os.path.join(HERE, "ibwave_f2_ibwave_bins.json")
SURECALL_RUN = os.path.abspath(os.path.join(
    ROOT, "scripts", "pmf", "sugarhouse-26-01038", "pmf_5xmax.json"))
CONFIG_JSON = os.path.join(HERE, "config.json")

from romtool.config import load_config          # noqa: E402
from romtool.predict import predict_floor       # noqa: E402


def in_outline(gw, gh, outline):
    mask = [[False] * gw for _ in range(gh)]
    n = len(outline)
    xs = [p[0] for p in outline]
    ys = [p[1] for p in outline]
    ylo = max(0, int(math.floor(min(ys))))
    yhi = min(gh - 1, int(math.ceil(max(ys))))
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
            lo = max(0, int(math.ceil(a_)))
            hi = min(gw - 1, int(math.floor(b_)))
            for ci in range(lo, hi + 1):
                mask[ri][ci] = True
    return mask


def main():
    bins = json.load(open(BINS_JSON))
    f2 = json.load(open(os.path.join(os.path.dirname(HERE), "aoc2_f2_walls.json")))

    cfg = load_config()
    if os.environ.get("ROMTOOL_CONFIG") and \
            os.path.abspath(os.environ["ROMTOOL_CONFIG"]) != CONFIG_JSON:
        print("STOP: ROMTOOL_CONFIG is %r but this brief wants %s"
              % (os.environ.get("ROMTOOL_CONFIG"), CONFIG_JSON))
        sys.exit(2)
    if cfg["propagation"].get("reflection_gain_enabled") is not True:
        print("STOP: reflection_gain_enabled is not true in the loaded config")
        sys.exit(2)
    # the brief 11 wall model, exactly as compare_ibwave_floor4.py applies it
    # with --wall-model multiwall_free_space, and as pmf.py does for drywall:
    cfg["wall_materials"]["drywall"]["loss_db"] = -1
    cfg.setdefault("propagation", {})
    cfg["propagation"]["walls_drawn_model"] = "multiwall_free_space"
    cfg["propagation"]["physics_fold_env_n"] = False

    cm = cfg.get("coverage_margin") or {}
    margin_db = (float(cm.get("body_loss_db", 0.0)) +
                 float(cm.get("fast_fading_db", 0.0)) +
                 float(cm.get("calibration_db", 0.0)))
    band_cfg = next(b for b in cfg["bands"] if b["id"] == BAND)
    print("margin: body %s + fading %s + calibration %s = %.2f dB"
          % (cm.get("body_loss_db"), cm.get("fast_fading_db"),
             cm.get("calibration_db"), margin_db))
    print("band %s freq %s; wall model multiwall_free_space; "
          "reflection_gain_enabled %s"
          % (BAND, band_cfg.get("freq_mhz"),
             cfg["propagation"].get("reflection_gain_enabled")))

    # ---- per-antenna input power ------------------------------------------------
    sc = json.load(open(SURECALL_RUN))
    port_dbm = sc.get("port_dbm")
    if not isinstance(port_dbm, (int, float)):
        print("STOP: no 'port_dbm' number in %s" % SURECALL_RUN)
        sys.exit(2)
    port_dbm = float(port_dbm)
    n_way = 4.0
    split_db = 10.0 * math.log10(n_way)
    eirp = port_dbm - split_db
    print("SureCall port power %.2f dBm (key 'port_dbm' in the live run file); "
          "ideal %.0f-way split %.3f dB; coax unknown (0 applied); "
          "per-antenna input/EIRP %.3f dBm"
          % (port_dbm, n_way, split_db, eirp))

    antennas = bins["antennas"]
    assert len(antennas) == 12
    elements = [{"type": "antenna", "id": a["label"],
                 "x": a["floor_px"][0], "y": a["floor_px"][1]}
                for a in antennas]
    floor = dict(f2)
    floor["elements"] = elements
    model = {"environment": "office", "building_type": "office",
             "floors": [floor]}
    solve = {"bands": {BAND: {"antennas": [
        {"element_id": a["id"], "eirp_dbm": eirp} for a in elements]}}}

    gw, gh = int(f2["w_px"]), int(f2["h_px"])
    print("predicting %s band %s with 12 fixed antennas at step_px 1 ..."
          % (f2["id"], BAND))
    res = predict_floor(model, cfg, f2["id"], BAND, step_px=1,
                        solve_result=solve)
    vals = [v for v in res["values_dbm"]]
    assert len(vals) == gh * gw, (len(vals), gh, gw)
    mask = in_outline(gw, gh, f2["outline"])
    n_in = sum(mask[r][c] for r in range(gh) for c in range(gw))
    print("engine grid %d x %d, in-outline points %d" % (gw, gh, n_in))
    rsrp = [[vals[r * gw + c] + RSRP_OFFSET - margin_db
             for c in range(gw)] for r in range(gh)]
    vals_in = [rsrp[r][c] for r in range(gh) for c in range(gw) if mask[r][c]]
    avg_db = sum(vals_in) / len(vals_in)
    avg_mw_db = 10.0 * math.log10(
        sum(10.0 ** (v / 10.0) for v in vals_in) / len(vals_in))

    def share(th, plane=rsrp, base=mask):
        n_in_ = n_c_ = 0
        for r in range(len(plane)):
            for c in range(len(plane[r])):
                if not base[r][c]:
                    continue
                n_in_ += 1
                if plane[r][c] >= th - 1e-9:
                    n_c_ += 1
        return round(100.0 * n_c_ / n_in_, 2)

    shares = {str(t): share(t) for t in TABLE_THRESHOLDS}
    print("engine shares at or above (unshifted): %s" %
          json.dumps(shares))
    print("engine average over in-outline points: %.2f dBm (dB mean), "
          "%.2f dBm (mean of mW)" % (avg_db, avg_mw_db))

    # ---- A-11 single antenna at step 4 (Part DC.3) ------------------------------
    print("predicting A-11 alone at step_px 4 ...")
    a11 = next(a for a in antennas if a["label"] == "A-11")
    elements1 = [{"type": "antenna", "id": "A-11",
                  "x": a11["floor_px"][0], "y": a11["floor_px"][1]}]
    floor1 = dict(f2)
    floor1["elements"] = elements1
    model1 = {"environment": "office", "building_type": "office",
              "floors": [floor1]}
    solve1 = {"bands": {BAND: {"antennas": [
        {"element_id": "A-11", "eirp_dbm": eirp}]}}}
    res1 = predict_floor(model1, cfg, f2["id"], BAND, step_px=4,
                         solve_result=solve1)
    gw4 = int(math.ceil(gw / 4.0))
    gh4 = int(math.ceil(gh / 4.0))
    vals4 = res1["values_dbm"]
    rsrp4 = [[vals4[r * gw4 + c] + RSRP_OFFSET - margin_db
              for c in range(gw4)] for r in range(gh4)]
    mask4 = [[bool(mask[r * 4][c * 4]) if (r * 4 < gh and c * 4 < gw) else False
              for c in range(gw4)] for r in range(gh4)]
    cov_a11 = share(-103, plane=rsrp4, base=mask4)
    print("A-11 alone at its iBwave input power %.3f dBm: coverage at -103 "
          "(step 4, in-outline) %.2f percent" % (eirp, cov_a11))

    out = {
        "provenance": {
            "brief": "18 Part DB.1",
            "floor_json": os.path.relpath(
                os.path.join(os.path.dirname(HERE), "aoc2_f2_walls.json"), ROOT),
            "config": {"file": os.path.relpath(CONFIG_JSON, ROOT),
                       "note": "brief 11 temp config (reflection gain on, "
                               "drywall iBwave table + calibration, margin "
                               "body 3 + fading 3); config/default.json "
                               "untouched"},
            "wall_model": "multiwall_free_space (flag as the brief 11 runs)",
            "drywall_sentinel": "-1 (as pmf.py; iBwave table path)",
            "drywall_loss_2145_db": None,
            "band": BAND, "band_freq_mhz": band_cfg.get("freq_mhz"),
            "rsrp_offset_db": RSRP_OFFSET,
            "margin_db": margin_db,
            "margin_ref": str(cm.get("margin_ref", ""))[:400],
            "power": {
                "port_dbm": port_dbm, "port_key": "port_dbm",
                "port_source_file": os.path.relpath(SURECALL_RUN, ROOT),
                "port_source_note": "the SureCall OEM port power the "
                                    "workspace's pmf runs use (live Sugar "
                                    "House run file, read only); the AOC2 "
                                    "design's SureCall unit is not "
                                    "identifiable from AOC.ibw, so this is "
                                    "the documented stand-in, not a "
                                    "datasheet page",
                "split_basis": "one ideal 4-way split per port, 10*log10(4) "
                               "dB; the design's splitter parts and cable "
                               "lengths are unreadable from AOC.ibw",
                "coax_loss_db": 0.0,
                "coax_note": "cable types and lengths per antenna are not "
                             "machine-readable; no coax applied; the DC.1 "
                             "shift absorbs the common part of the bias",
                "antenna_part": "not found in AOC.ibw; westell_cs03_022_822 "
                                "named per the brief; predict is isotropic "
                                "given EIRP",
                "per_antenna_input_dbm": round(eirp, 3),
            },
            "positions_source": "runs/ibwave_f2_ibwave_bins.json (screenshot "
                                "digitization + outline registration)",
            "engine_calls": [
                {"call": "romtool.predict.predict_floor", "band": BAND,
                 "step_px": 1, "antennas": 12, "solve": "per-antenna EIRP",
                 "n_exponent": res.get("n_exponent"),
                 "n_exponent_source": res.get("n_exponent_source"),
                 "warnings": res.get("model_warnings")},
                {"call": "romtool.predict.predict_floor", "band": BAND,
                 "step_px": 4, "antennas": 1, "element": "A-11",
                 "purpose": "Part DC.3 comparison with brief 16's 73.1 percent"},
            ],
        },
        "grid": {"cols": gw, "rows": gh, "step_px": 1,
                 "in_outline_count": n_in},
        "antennas": [{"label": a["label"], "port_row": a["port_row"],
                      "floor_px": a["floor_px"],
                      "floor_m": a["floor_m"], "eirp_dbm": round(eirp, 3)}
                     for a in antennas],
        "shares_at_or_above_pct_unshifted": shares,
        "average": {"dbm_mean": round(avg_db, 2),
                    "mw_mean_dbm": round(avg_mw_db, 2),
                    "note": "over the in-outline grid points, margin "
                            "subtracted like the compare convention "
                            "(RSRP = composite + offset - margin)"},
        "a11_single": {
            "eirp_dbm": round(eirp, 3),
            "step_px": 4,
            "coverage_at_-103_pct": cov_a11,
            "brief16_baseline_pct": 73.1,
            "brief16_note": "brief 16 one-antenna build union, min band "
                            "(B66_2100), at the port DL with the brief 15/16 "
                            "settings; 1,375 of 1,881 in-outline plan-grid "
                            "points",
        },
        "rsrp_grid": [[round(v, 2) for v in row] for row in rsrp],
        "in_outline_mask": ["".join("1" if v else "0" for v in row)
                            for row in mask],
    }
    # the resolved drywall loss at the band frequency, for the record
    from romtool.physics import material_wall_loss_db_cal
    out["provenance"]["drywall_loss_2145_db"] = round(
        material_wall_loss_db_cal(
            "drywall", cfg["wall_materials"]["drywall"],
            float(band_cfg["freq_mhz"]), cfg,
            float(cfg.get("wall_loss_ref_mhz", 2000.0))), 3)
    with open(OUT_JSON, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote " + OUT_JSON)


if __name__ == "__main__":
    main()
