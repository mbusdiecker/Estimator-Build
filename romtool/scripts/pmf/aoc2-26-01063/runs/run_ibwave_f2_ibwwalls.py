"""Brief 18b Part EB: brief 18 Part DB rerun on Matt's iBwave-exported walls.

Copy of runs/run_ibwave_f2.py (DO NOT EDIT THE ORIGINAL), adapted for:
  - the new wall file aoc2_f2_walls_ibw.json (117 iBwave walls, 296 segments,
    1581.9 m, all drywall, outline 82,176 SF, 144.1 x 80.0 m, ppm 2.0,
    w_px 293 h_px 164) instead of the traced aoc2_f2_walls.json;
  - the 12 antenna positions from runs/ibwave_f2_ibwave_bins.json (brief 18's
    screenshot digitization on the OLD traced-walls file), re-registered onto
    this file's own outline (see runs/ibwave_f2_ibwwalls_registration.json for
    the transform and residual, computed in this brief -- not a new
    digitization, the same floor_m positions moved through an outline fit);
  - BOTH reflection-gain config states: runs/config.json (reflection_gain_enabled
    true, as brief 18 used) and runs/config_reflgain_off.json (a brief-18b-made
    copy that differs only in that one flag being false). Both are run inside
    this one process (load_config(path=...) with an explicit path for each),
    so one invocation produces both result sets side by side; neither existing
    config file is modified.

Same AWS 2100 (B66_2100, 2145 MHz) band, 3 ports of 4, no seed, no pmf N loop,
no uplink request, same brief-11 wall-model flags and margin handling as
run_ibwave_f2.py, same power basis (port_dbm from the live Sugar House run
file pmf_5xmax.json, ideal 4-way split, no coax).

Outputs: runs/ibwave_f2_ibwwalls_engine_map.json (both config states),
runs/ibwave_f2_ibwwalls_engine_vs_ibwave.png (engine map, reflgain-on state,
in the iBwave legend colors, beside the screenshot -- the reflgain-off panel
is a second row of the same figure).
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
TABLE_THRESHOLDS = [-60, -65, -70, -75, -80, -85, -90, -95, -100, -103, -110]
OUT_JSON = os.path.join(HERE, "ibwave_f2_ibwwalls_engine_map.json")
BINS_JSON = os.path.join(HERE, "ibwave_f2_ibwave_bins.json")
REG_JSON = os.path.join(HERE, "ibwave_f2_ibwwalls_registration.json")
SURECALL_RUN = os.path.abspath(os.path.join(
    ROOT, "scripts", "pmf", "sugarhouse-26-01038", "pmf_5xmax.json"))
CONFIG_ON = os.path.join(HERE, "config.json")
CONFIG_OFF = os.path.join(HERE, "config_reflgain_off.json")
IBW_FLOOR = os.path.join(os.path.dirname(HERE), "aoc2_f2_walls_ibw.json")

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


def share(plane, base, th):
    n_in_ = n_c_ = 0
    for r in range(len(plane)):
        for c in range(len(plane[r])):
            if not base[r][c]:
                continue
            n_in_ += 1
            if plane[r][c] >= th - 1e-9:
                n_c_ += 1
    return round(100.0 * n_c_ / n_in_, 2)


def run_one(cfg_path, label, reg, f2, port_dbm, gw, gh, mask, n_in):
    cfg = load_config(path=cfg_path)
    expect_on = (label == "reflgain_on")
    actual = cfg["propagation"].get("reflection_gain_enabled")
    if bool(actual) != expect_on:
        print("STOP: %s has reflection_gain_enabled %r, expected %r"
              % (cfg_path, actual, expect_on))
        sys.exit(2)
    cfg["wall_materials"]["drywall"]["loss_db"] = -1
    cfg.setdefault("propagation", {})
    cfg["propagation"]["walls_drawn_model"] = "multiwall_free_space"
    cfg["propagation"]["physics_fold_env_n"] = False

    cm = cfg.get("coverage_margin") or {}
    margin_db = (float(cm.get("body_loss_db", 0.0)) +
                 float(cm.get("fast_fading_db", 0.0)) +
                 float(cm.get("calibration_db", 0.0)))
    band_cfg = next(b for b in cfg["bands"] if b["id"] == BAND)
    print("[%s] margin %.2f dB, band freq %s, reflection_gain_enabled %s"
          % (label, margin_db, band_cfg.get("freq_mhz"),
             cfg["propagation"].get("reflection_gain_enabled")))

    n_way = 4.0
    split_db = 10.0 * math.log10(n_way)
    eirp = port_dbm - split_db

    antennas = reg["antennas_new"]
    elements = [{"type": "antenna", "id": a["label"],
                 "x": a["new_floor_px"][0], "y": a["new_floor_px"][1]}
                for a in antennas]
    floor = dict(f2)
    floor["elements"] = elements
    model = {"environment": "office", "building_type": "office",
             "floors": [floor]}
    solve = {"bands": {BAND: {"antennas": [
        {"element_id": a["id"], "eirp_dbm": eirp} for a in elements]}}}

    print("[%s] predicting %s band %s with 12 fixed antennas at step_px 1 ..."
          % (label, f2["id"], BAND))
    res = predict_floor(model, cfg, f2["id"], BAND, step_px=1,
                        solve_result=solve)
    vals = res["values_dbm"]
    assert len(vals) == gh * gw, (len(vals), gh, gw)
    rsrp = [[vals[r * gw + c] + RSRP_OFFSET - margin_db
             for c in range(gw)] for r in range(gh)]
    vals_in = [rsrp[r][c] for r in range(gh) for c in range(gw) if mask[r][c]]
    avg_db = sum(vals_in) / len(vals_in)
    avg_mw_db = 10.0 * math.log10(
        sum(10.0 ** (v / 10.0) for v in vals_in) / len(vals_in))

    shares = {str(t): share(rsrp, mask, t) for t in TABLE_THRESHOLDS}
    print("[%s] shares: %s" % (label, json.dumps(shares)))
    print("[%s] average: %.2f dBm (dB mean), %.2f dBm (mW mean)"
          % (label, avg_db, avg_mw_db))

    # ---- A-11 single antenna at step 4 (for EC) --------------------------------
    a11 = next(a for a in antennas if a["label"] == "A-11")
    elements1 = [{"type": "antenna", "id": "A-11",
                  "x": a11["new_floor_px"][0], "y": a11["new_floor_px"][1]}]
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
    cov_a11 = share(rsrp4, mask4, -103)
    a11_vals_in = sorted(rsrp4[r][c] for r in range(gh4) for c in range(gw4)
                         if mask4[r][c])
    print("[%s] A-11 alone at %.3f dBm: coverage at -103 (step4) %.2f pct"
          % (label, eirp, cov_a11))

    from romtool.physics import material_wall_loss_db_cal
    dry_db = material_wall_loss_db_cal(
        "drywall", cfg["wall_materials"]["drywall"],
        float(band_cfg["freq_mhz"]), cfg,
        float(cfg.get("wall_loss_ref_mhz", 2000.0)))

    return {
        "config_file": os.path.relpath(cfg_path, ROOT),
        "reflection_gain_enabled": bool(actual),
        "margin_db": margin_db,
        "drywall_loss_2145_db": round(dry_db, 3),
        "eirp_dbm": round(eirp, 3),
        "shares_at_or_above_pct": shares,
        "average": {"dbm_mean": round(avg_db, 2), "mw_mean_dbm": round(avg_mw_db, 2)},
        "a11_single": {"eirp_dbm": round(eirp, 3), "step_px": 4,
                       "coverage_at_-103_pct": cov_a11,
                       "rsrp4_values_in_outline": [round(v, 3) for v in a11_vals_in]},
        "rsrp_grid": [[round(v, 2) for v in row] for row in rsrp],
    }


def main():
    reg = json.load(open(REG_JSON))
    f2 = json.load(open(IBW_FLOOR))
    gw, gh = int(f2["w_px"]), int(f2["h_px"])
    mask = in_outline(gw, gh, f2["outline"])
    n_in = sum(mask[r][c] for r in range(gh) for c in range(gw))
    print("engine grid %d x %d, in-outline points %d" % (gw, gh, n_in))

    sc = json.load(open(SURECALL_RUN))
    port_dbm = sc.get("port_dbm")
    if not isinstance(port_dbm, (int, float)):
        print("STOP: no 'port_dbm' number in %s" % SURECALL_RUN)
        sys.exit(2)
    port_dbm = float(port_dbm)
    print("SureCall port power %.2f dBm (key 'port_dbm' in the live run file)"
          % port_dbm)

    results = {}
    for cfg_path, label in [(CONFIG_ON, "reflgain_on"), (CONFIG_OFF, "reflgain_off")]:
        results[label] = run_one(cfg_path, label, reg, f2, port_dbm, gw, gh,
                                  mask, n_in)

    out = {
        "provenance": {
            "brief": "18b Part EB",
            "floor_json": os.path.relpath(IBW_FLOOR, ROOT),
            "positions_source": "runs/ibwave_f2_ibwwalls_registration.json "
                                "(brief 18 digitized floor_px registered "
                                "onto this file's own outline)",
            "power": {
                "port_dbm": port_dbm, "port_key": "port_dbm",
                "port_source_file": os.path.relpath(SURECALL_RUN, ROOT),
                "split_basis": "one ideal 4-way split per port, 10*log10(4) dB",
                "coax_loss_db": 0.0,
            },
            "band": BAND,
            "rsrp_offset_db": RSRP_OFFSET,
        },
        "grid": {"cols": gw, "rows": gh, "step_px": 1, "in_outline_count": n_in},
        "antennas": reg["antennas_new"],
        "results": {k: v for k, v in results.items()},
        "in_outline_mask": ["".join("1" if v else "0" for v in row)
                            for row in mask],
    }
    with open(OUT_JSON, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote " + OUT_JSON)


if __name__ == "__main__":
    main()
