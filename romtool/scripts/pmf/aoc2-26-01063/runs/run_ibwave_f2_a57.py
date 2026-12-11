"""Brief 18b Part EA: single antenna A-57 on both wall files, both reflgain states.

New file (does not touch run_ibwave_f2.py, aoc2_f2_walls.json, aoc2_f2_walls_ibw.json
or config.json). Runs the engine with one antenna, A-57, at its registered
position:
  - on aoc2_f2_walls_ibw.json (the new iBwave-exported walls) at floor_px
    (157.8, 79.9), the position the brief gives directly (iBwave DXF (86.31,
    -60.61) m via x_px=(X_m-7.4206)*2, y_px=(-Y_m-20.6366)*2);
  - on aoc2_f2_walls.json (brief 18's traced walls) at the matching point,
    found by running this brief's outline-corner registration in reverse
    (runs/ibwave_f2_ibwwalls_registration.json, inverse transform) -- floor_px
    (153.57, 82.76).

Power basis (brief 18b Part EA, resolved explicitly): A-57 is fed by one 12 ft
jumper (L4-HMDM-12-D) on one SureCall port with NO splitter (single antenna,
unlike the 12-antenna 4-way-split case in Part EB). So EIRP = SureCall port
power (port_dbm, read at run time from the live Sugar House run file
pmf_5xmax.json, same as brief 18's 12-antenna basis) minus ONE jumper's
insertion loss (config branch_hardware.jumper.loss_db, 0.3 dB in runs/config.json
and runs/config_reflgain_off.json -- read at run time, not hard-coded here).
No 4-way split (there is no splitter on this branch) and no coax (cable length
unreadable from AOC.ibw, same fallback brief 18 used). This is "the SureCall
AWS output per carrier less the jumper" the brief asks for; "the antenna part
brief 18 used" is westell_cs03_022_822 in provenance only (predict is
isotropic given EIRP, as brief 18's driver notes).

Runs both config states (runs/config.json, reflection_gain_enabled true; and
runs/config_reflgain_off.json, a copy this brief made with it false) inside
one process. Output: runs/ibwave_f2_a57_engine.json.
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir,
                                    os.pardir))
sys.path.insert(0, ROOT)

BAND = "B66_2100"
RSRP_OFFSET = -30.8
TABLE_THRESHOLDS = [-95, -100, -103, -110]
OUT_JSON = os.path.join(HERE, "ibwave_f2_a57_engine.json")
SURECALL_RUN = os.path.abspath(os.path.join(
    ROOT, "scripts", "pmf", "sugarhouse-26-01038", "pmf_5xmax.json"))
CONFIG_ON = os.path.join(HERE, "config.json")
CONFIG_OFF = os.path.join(HERE, "config_reflgain_off.json")
IBW_FLOOR = os.path.join(os.path.dirname(HERE), "aoc2_f2_walls_ibw.json")
OLD_FLOOR = os.path.join(os.path.dirname(HERE), "aoc2_f2_walls.json")

A57_IBW_PX = (157.8, 79.9)     # given directly by the brief
A57_OLD_PX = (153.57, 82.76)   # this brief's registration, inverse transform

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


def run_one_floor(floor_path, px, cfg_path, label_floor, label_cfg,
                   port_dbm, jumper_db):
    f = json.load(open(floor_path))
    gw, gh = int(f["w_px"]), int(f["h_px"])
    mask = in_outline(gw, gh, f["outline"])
    n_in = sum(mask[r][c] for r in range(gh) for c in range(gw))

    cfg = load_config(path=cfg_path)
    expect_on = (label_cfg == "reflgain_on")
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

    eirp = port_dbm - jumper_db

    floor = dict(f)
    floor["elements"] = [{"type": "antenna", "id": "A-57", "x": px[0], "y": px[1]}]
    model = {"environment": "office", "building_type": "office", "floors": [floor]}
    solve = {"bands": {BAND: {"antennas": [{"element_id": "A-57", "eirp_dbm": eirp}]}}}
    print("[%s/%s] predicting A-57 alone at %.3f dBm EIRP (step_px 1) ..."
          % (label_floor, label_cfg, eirp))
    res = predict_floor(model, cfg, f["id"], BAND, step_px=1, solve_result=solve)
    vals = res["values_dbm"]
    rsrp = [[vals[r * gw + c] + RSRP_OFFSET - margin_db for c in range(gw)]
            for r in range(gh)]
    vals_in = [rsrp[r][c] for r in range(gh) for c in range(gw) if mask[r][c]]
    avg_db = sum(vals_in) / len(vals_in)
    avg_mw_db = 10.0 * math.log10(
        sum(10.0 ** (v / 10.0) for v in vals_in) / len(vals_in))
    shares = {str(t): share(rsrp, mask, t) for t in TABLE_THRESHOLDS}
    print("[%s/%s] shares %s, avg %.2f dBm (dB mean) %.2f dBm (mW mean)"
          % (label_floor, label_cfg, json.dumps(shares), avg_db, avg_mw_db))

    from romtool.physics import material_wall_loss_db_cal
    dry_db = material_wall_loss_db_cal(
        "drywall", cfg["wall_materials"]["drywall"], float(band_cfg["freq_mhz"]),
        cfg, float(cfg.get("wall_loss_ref_mhz", 2000.0)))

    return {
        "floor_json": os.path.relpath(floor_path, ROOT),
        "position_floor_px": list(px),
        "config_file": os.path.relpath(cfg_path, ROOT),
        "reflection_gain_enabled": bool(actual),
        "margin_db": margin_db,
        "drywall_loss_2145_db": round(dry_db, 3),
        "eirp_dbm": round(eirp, 3),
        "grid": {"cols": gw, "rows": gh, "in_outline_count": n_in},
        "shares_at_or_above_pct": shares,
        "average": {"dbm_mean": round(avg_db, 2), "mw_mean_dbm": round(avg_mw_db, 2)},
    }


def main():
    sc = json.load(open(SURECALL_RUN))
    port_dbm = float(sc["port_dbm"])
    cfg0 = load_config(path=CONFIG_ON)
    jumper_db = float(cfg0["branch_hardware"]["jumper"]["loss_db"])
    print("port_dbm %.2f, jumper loss %.3f dB (config branch_hardware.jumper), "
          "A-57 EIRP = port - jumper = %.3f dBm" %
          (port_dbm, jumper_db, port_dbm - jumper_db))

    out = {"provenance": {
        "brief": "18b Part EA",
        "power_basis": "SureCall port power (pmf_5xmax.json port_dbm) minus "
                        "one jumper insertion loss (config branch_hardware."
                        "jumper.loss_db); no splitter (single antenna branch, "
                        "no 4-way split as in Part EB); no coax (cable length "
                        "unreadable from AOC.ibw, same fallback as brief 18)",
        "port_dbm": port_dbm, "jumper_loss_db": jumper_db,
        "eirp_dbm": round(port_dbm - jumper_db, 3),
        "ibwave_tables": {
            "matts_walls": {"-95": 10.8, "-100": 19.3, "-103": 26.5, "-110": 53.8,
                            "average_dbm": -87.06},
            "our_traced_walls": {"-95": 21.3, "-100": 35.3, "-103": 43.4, "-110": 70.5,
                                 "average_dbm": -85.58},
        },
    }, "runs": {}}

    for floor_path, px, label_floor in [
        (IBW_FLOOR, A57_IBW_PX, "ibw_walls"),
        (OLD_FLOOR, A57_OLD_PX, "old_traced_walls"),
    ]:
        out["runs"][label_floor] = {}
        for cfg_path, label_cfg in [(CONFIG_ON, "reflgain_on"), (CONFIG_OFF, "reflgain_off")]:
            out["runs"][label_floor][label_cfg] = run_one_floor(
                floor_path, px, cfg_path, label_floor, label_cfg, port_dbm, jumper_db)

    with open(OUT_JSON, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote " + OUT_JSON)


if __name__ == "__main__":
    main()
