"""gap_split.py (brief 8, Part Z): split the pmf q4000c gap on Sugar House floor 4.

pmf q4000c at N 4 scores B66 coverage at -103 dBm far below the floor 4
comparison at Matt's antenna positions and known power (brief 7: 81.2% at the
port against 93-98%). This script computes B66 coverage at -103 dBm four ways
over the cells pmf scores (the autoplace verify grid minus the cellular
coverage-area exclusions):

  1. Matt's 4 antenna positions (compare_ibwave_floor4 Part L fractions) with
     his known power (config ibwave_floor4_aws, linear mean). Brief 9 (Matt
     2026-11-30): the boxed schematic values are power per carrier after the
     antenna gain (EIRP), so the mean is used as EIRP and no antenna gain is
     added. This script's saved outputs (gap_split.json, gap_positions.png)
     were computed on 2026-11-30 under the withdrawn reading that added the
     6.0 dBi SC-528W gain on top, so they ran 6 dB hot.
  2. Matt's positions with the per-antenna power pmf delivers for q4000c at
     N 4 (port 16 dBm through the splitter tree, branch cable, connectors and
     jumpers the chain builds). The loss terms are reported.
  3. The autoplace positions pmf picks at N 4 (pmf.py's even seed, fill adds
     nothing below max_antennas, prune off) with Matt's known power.
  4. The autoplace positions with the pmf power, reported beside the engine's
     own coverage_pct_by_band figure for the same run (case 4 check).

Case 1 is additionally computed over the comparison scoring set (the digitized
iBwave data cells of new_nearest.json and cst_nearest.json at the 0.5 m grid),
because the two scoring sets differ.

The engine call uses the q4000c run arguments (fit-dry95/pmf_q4000c.json, else
the live pmf_q4000c.json) and ROMTOOL_CONFIG for the margin 8 temp config
(body 3 + fading 5, drywall cores, reflection gain off). The multiwall
free-space wall model the reruns pass is set here too. config/default.json is
never edited.

Outputs: a JSON dump (--out), the table on stdout, and the position PNG
--png (brief 8: sugarhouse-26-01038/gap_positions.png).
"""
import argparse
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PMF = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(PMF, "..", ".."))
D = os.path.join(PMF, "sugarhouse-26-01038")

sys.path.insert(0, ROOT)
sys.path.insert(0, PMF)

from romtool.config import load_config              # noqa: E402
from romtool import autoplace as A                  # noqa: E402
from romtool.autoplace import autoplace_floor       # noqa: E402
from romtool.cascade import cable_loss_db           # noqa: E402
from romtool.clutter_map import coverage_area_drop  # noqa: E402
from romtool.lossmodel import floor_clutter_map     # noqa: E402
from romtool.predict import predict_floor           # noqa: E402
import ibwloss  # noqa: F401,E402  (the pmf drywall sentinel, parity with pmf.py)

B66 = "B66_2100"


def antenna_gain_at(spec, f_mhz, fallback=6.0):
    for row in (spec.get("gain_db_by_freq") or []):
        if float(row["f_lo_mhz"]) <= float(f_mhz) <= float(row["f_hi_mhz"]):
            return float(row["gain_db"])
    g = spec.get("gain_db")
    return float(g) if g is not None else float(fallback)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--floor", default=os.path.join(D, "floor4_s0_85ft.json"))
    ap.add_argument("--run", default=None,
                    help="q4000c run JSON with the engine arguments "
                         "(default: fit-dry95, else the live pmf_q4000c.json)")
    ap.add_argument("--n", type=int, default=4)
    ap.add_argument("--bins", nargs="*", default=["new_nearest.json", "cst_nearest.json"])
    ap.add_argument("--out", default=os.path.join(D, "gap_split.json"))
    ap.add_argument("--png", default=os.path.join(D, "gap_positions.png"))
    a = ap.parse_args()

    cfg = load_config()
    cfg["wall_materials"]["drywall"]["loss_db"] = -1  # pmf parity (iBwave table)
    wall_model = ((cfg.get("propagation") or {}).get("walls_drawn_model") or "")
    if wall_model != "multiwall_free_space":
        # the reruns pass --wall-model multiwall_free_space; reproduce it here
        cfg.setdefault("propagation", {})
        cfg["propagation"]["walls_drawn_model"] = "multiwall_free_space"
        cfg["propagation"]["physics_fold_env_n"] = False

    floor = json.load(open(a.floor))
    run_path = a.run
    if run_path is None:
        c95 = os.path.join(D, "fit-dry95", "pmf_q4000c.json")
        run_path = c95 if os.path.exists(c95) else os.path.join(D, "pmf_q4000c.json")
    run = json.load(open(run_path))
    assert (run["oem"] or "").lower() == "q4000c" and run["port_dbm"] == 16.0, \
        "run JSON is not the q4000c port run"
    cm = run["coverage_margin"]
    assert abs(cm["body_loss_db"] + cm["fast_fading_db"] + cm["calibration_db"] - 8.0) < 1e-9, \
        "ROMTOOL_CONFIG margin is not 8 dB"
    assert (cfg.get("propagation") or {}).get("reflection_gain_enabled", False) is False, \
        "reflection gain must stay off in brief 8"

    # pmf.py's fixed layout: the even seed IS the design, prune off. With
    # max_antennas N equal to the seed count, fill cannot add anything.
    NE = [a.n]

    def seed_even(self):
        xs = self.grid.xs
        ys = self.grid.ys
        x0, x1 = min(xs), max(xs)
        yc = 0.5 * (min(ys) + max(ys))
        for i in range(NE[0]):
            x, y = self._nearest_point(x0 + (i + 0.5) * (x1 - x0) / NE[0], yc)
            self.add(x, y)
        self.seed_n = NE[0]

    A._Planner.seed = seed_even
    A._Planner.prune = lambda self: None

    model = {"environment": "office", "building_type": "hotel_residential",
             "floors": [floor]}
    PARTS = {k: v for k, v in run["parts"].items()
             if k in ("antenna_id", "branch_cable_id", "splitter_family")}
    req = {"bands": run["bands"], "threshold_dbm": run["thr"],
           "coverage_target_pct": run["cov_target"], "rsrp_offset_db": run["off"],
           "step_px": run["step_px"], "max_antennas": a.n,
           "branch_losses": run["branch_losses"], "system_type": run["system"],
           "remotes": {"count": run["ports"], "max_dl_out_dbm": run["port_dbm"],
                       "dl_gain_db": run["dl_gain_db"], "operators": run["ops"]},
           **PARTS}
    thr_eff = run["thr"] - run["off"] + 8.0             # pmf threshold domain
    print("engine call: q4000c N %d at port %.2f dBm, cov target %s%%, %s"
          % (a.n, run["port_dbm"], run["cov_target"], PARTS))

    r = autoplace_floor(model, cfg, floor["id"], req)
    engine_cov = (r["coverage_pct_by_band"] or {}).get(B66)
    ant_rows = r["antennas"]
    auto = sorted(ant_rows, key=lambda x: x["x_px"])
    auto_x = [x["x_px"] for x in auto]
    auto_y = [x["y_px"] for x in auto]
    auto_labels = [x["label"] for x in auto]
    auto_eirp = [x["eirp_dbm"][B66] for x in auto]
    print("autoplace: %d antennas %s at %s px, B66 EIRP %s dBm"
          % (len(auto), auto_labels,
             [(round(v, 1), round(w, 1)) for v, w in zip(auto_x, auto_y)],
             [round(v, 3) for v in auto_eirp]))

    # ---- the delivered power and its loss terms (case 2 report) ----
    chain_ant_ids = set(x["element_id"] for x in ant_rows)
    splitters = [e for e in floor.get("elements", []) if e.get("type") == "splitter"]
    runs = [e for e in floor.get("elements", []) if e.get("type") == "cable_run"]
    cfg2 = load_config()
    fams = (cfg2.get("parts") or {}).get("splitter_families") or {}
    spl_txt = []
    for e in splitters:
        ways = int(e.get("ways") or 0)
        il = None
        part = None
        for wname, wrec in (fams.get(PARTS.get("splitter_family") or "", {})
                            .get("ways") or {}).items():
            if wname == "%dway" % ways:
                il, part = float(wrec["il_db"]), wrec.get("part")
        spl_txt.append({"ways": ways, "part": part, "il_db": il,
                        "x_px": e.get("x"), "y_px": e.get("y")})
    band_f = {b["id"]: float(b["freq_mhz"]) for b in cfg2["bands"]}
    f66 = band_f[B66]
    branch = r.get("branch_losses") or {}
    units = (r.get("remotes") or {}).get("units") or []
    run_losses = []
    for e in runs:
        cable = (cfg2.get("cables") or {}).get(e.get("cable_id"))
        loss_db = None
        per_100 = None
        if cable:
            per_100 = cable_loss_db(cable, 100.0, f66)
            loss_db = round(cable_loss_db(cable, float(e["length_m"]), f66), 2)
        run_losses.append({"id": e.get("id"), "from": e.get("from_id"),
                           "to": e.get("to_id"), "cable": e.get("cable_id"),
                           "length_m": e.get("length_m"),
                           "loss_db": loss_db,
                           "loss_dB_per_100m_at_2145": None if per_100 is None else round(per_100, 2)})
    ant_branch = {}
    for e in floor.get("elements", []):
        if e.get("type") == "antenna" and e.get("id") in chain_ant_ids:
            ant_branch[e["id"]] = {"branch_loss_db": e.get("branch_loss_db"),
                                   "parts": e.get("branch_parts")}
    gain66 = antenna_gain_at((cfg2.get("antennas") or {}).get(PARTS["antenna_id"]) or {}, f66)
    # parity check: eirp - gain must equal the remote per-operator out minus
    # the splitter, the antenna's own cable run and the branch hardware
    spl_db = sum((s["il_db"] or 0.0) for s in spl_txt)
    remot_out = None
    if units:
        remot_out = units[0].get("out_dbm", {}).get(B66)
    parity = []
    for row in ant_rows:
        eid = row["element_id"]
        rl = [el_["loss_db"] for el_ in run_losses if el_["to"] == eid]
        rl = rl[0] if rl else None
        comp_solved = round(row["eirp_dbm"][B66] - gain66, 2)
        comp_terms = None
        if remot_out is not None and rl is not None:
            comp_terms = round(remot_out - spl_db - rl
                               - float(branch.get("per_antenna_db") or 0.0), 2)
        parity.append({"antenna": row["label"],
                       "eirp_dbm": round(row["eirp_dbm"][B66], 3),
                       "composite_solved": comp_solved,
                       "composite_from_terms": comp_terms})
    loss = {"remote_rated_out_dbm": run["port_dbm"],
            "remote_out_dbm_per_carrier": remot_out,
            "operators_sharing": run["ops"],
            "operator_split_db": round(10.0 * math.log10(run["ops"]), 2),
            "splitter": spl_txt, "cable_runs": run_losses,
            "branch_hw_per_antenna": ant_branch,
            "branch_losses": {"enabled": branch.get("enabled"),
                              "per_antenna_db": branch.get("per_antenna_db"),
                              "parts": branch.get("parts_per_antenna")},
            "antenna_gain_dbi_at_2145": gain66,
            "parity_check_per_antenna": parity}

    # ---- the pmf scoring set: the autoplace verify grid minus area drops ----
    px = run["step_px"]
    w_px, h_px = int(floor["w_px"]), int(floor["h_px"])
    cols = max(1, -(-w_px // px))
    rows = max(1, -(-h_px // px))
    cmap_eff = floor_clutter_map(model, cfg, floor, run["system"])
    drop_fn, _drop_info = coverage_area_drop(cfg, "cellular", cmap_eff)
    outline = A._prep_poly(floor["outline"]) if floor.get("outline") \
        else A._wall_bbox_outline(floor)
    kept = np.zeros((rows, cols), dtype=bool)
    excluded = 0
    for ri in range(rows):
        for ci in range(cols):
            x, y = ci * px, ri * px
            if drop_fn is not None and drop_fn(x, y):
                excluded += 1
                continue
            if outline is None or A._inside(x, y, outline):
                kept[ri, ci] = True
    n_kept = int(kept.sum())
    y_m = np.arange(rows) * px
    corr_pts = int(kept[(y_m >= 17) & (y_m <= 19), :].sum())
    print("pmf scoring set: %d x %d at step %d px -> kept %d points; core-class points "
          "excluded %d (cellular rule); corridor-band points %d"
          % (cols, rows, px, n_kept, excluded, corr_pts))
    assert r["grid"]["n_points"] == n_kept, "verify grid does not match the replica"
    assert r["targets"]["coverage_area"]["n_points_excluded"] == excluded

    # Matt's positions (Part L fractions) and known power, west to east.
    # The fractions are of the full floor (w_px 115, h_px 35 at ppm 2): the
    # same pixels the autoplace positions come back in.
    bins_new = json.load(open(os.path.join(HERE, "new_nearest.json")))
    matt = sorted(bins_new["antennas"], key=lambda x: x["fx"])
    matt_x = [a_["fx"] * w_px for a_ in matt]
    matt_y = [a_["fy"] * h_px for a_ in matt]
    ib = cfg2.get("ibwave_floor4_aws") or {}
    comps = [float(v) for v in ib["antenna_eirp_dbm_west_to_east"]]
    mean_p = float(np.mean(comps))
    # brief 9: the boxed values are EIRP after the antenna gain; no gain is added
    known_eirp = mean_p
    print("Matt known power: boxed EIRP mean %.4f dBm per antenna, used as EIRP, "
          "no antenna gain added" % known_eirp)

    ant_cfg = (cfg2.get("antennas") or {}).get(PARTS["antenna_id"]) or {}

    def elements_at(xs, ys, eirps):
        els = []
        for i in range(len(xs)):
            els.append({"type": "antenna", "id": "ant%d" % i,
                        "x": float(xs[i]), "y": float(ys[i]),
                        "v_bw_3db_deg": ant_cfg.get("v_bw_3db_deg"),
                        "downtilt_deg": ant_cfg.get("downtilt_deg") or 0.0})
        solve = {"bands": {B66: {"antennas": [{"element_id": "ant%d" % i,
                                               "eirp_dbm": float(eirps[i])}
                                              for i in range(len(xs))]}}}
        return els, solve

    def coverage(values, mask, rule_engine):
        arr = np.array(values, dtype=float)
        good = mask & ~np.isnan(arr)
        if not good.sum():
            return None
        if rule_engine:
            hit = arr >= thr_eff - 0.05 - 1e-12        # autoplace _Req rule (linear)
        else:
            hit = np.round(arr, 1) >= thr_eff - 1e-12  # predict's 0.1 dB rounding
        return 100.0 * float(np.mean(hit[good]))

    def predict_case(xs, ys, eirps, step, shape):
        els, solve = elements_at(xs, ys, eirps)
        m = {"environment": "office", "building_type": "hotel_residential",
             "floors": [dict(floor, elements=els)]}
        res = predict_floor(m, cfg, floor["id"], B66, step_px=step, solve_result=solve)
        return res, np.array(res["values_dbm"], dtype=float).reshape(shape)

    sh_pmf = (rows, cols)
    v1 = predict_case(matt_x, matt_y, [known_eirp] * 4, px, sh_pmf)[1]
    cov1 = coverage(v1.reshape(-1), kept.reshape(-1), rule_engine=True)
    v2 = predict_case(matt_x, matt_y, auto_eirp, px, sh_pmf)[1]
    cov2 = coverage(v2.reshape(-1), kept.reshape(-1), rule_engine=True)
    v3 = predict_case(auto_x, auto_y, [known_eirp] * 4, px, sh_pmf)[1]
    cov3 = coverage(v3.reshape(-1), kept.reshape(-1), rule_engine=True)
    v4 = predict_case(auto_x, auto_y, auto_eirp, px, sh_pmf)[1]
    cov4 = coverage(v4.reshape(-1), kept.reshape(-1), rule_engine=True)
    cases = [
        {"case": "1 Matt positions, Matt known power", "scoring_set": "pmf cells",
         "coverage_pct": None if cov1 is None else round(cov1, 2), "n_cells": n_kept},
        {"case": "2 Matt positions, pmf power", "scoring_set": "pmf cells",
         "coverage_pct": None if cov2 is None else round(cov2, 2), "n_cells": n_kept,
         "per_antenna_eirp_dbm": [round(v, 3) for v in auto_eirp]},
        {"case": "3 pmf autoplace positions, Matt known power", "scoring_set": "pmf cells",
         "coverage_pct": None if cov3 is None else round(cov3, 2), "n_cells": n_kept,
         "positions_px": [[round(v, 1), round(w, 1)] for v, w in zip(auto_x, auto_y)]},
        {"case": "4 pmf autoplace positions, pmf power", "scoring_set": "pmf cells",
         "coverage_pct": None if cov4 is None else round(cov4, 2), "n_cells": n_kept,
         "engine_coverage_pct_same_run": engine_cov},
    ]
    for c in cases:
        print("%-45s %6.2f%%" % (c["case"], c["coverage_pct"]))
    print("engine coverage_pct_by_band B66 (same run): %s%%" % engine_cov)

    # ---- case 1 on the comparison sets (the iBwave digitized data cells) ----
    cmp_sets = {}
    for bname in a.bins:
        bins = json.load(open(os.path.join(HERE, bname)))
        br, bc = bins["grid"]["rows"], bins["grid"]["cols"]
        assert (br, bc) == (35, 115), "unexpected bins grid %s" % ((br, bc),)
        ba = sorted(bins["antennas"], key=lambda x: x["fx"])
        bx = [a_["fx"] * bc for a_ in ba]
        by = [a_["fy"] * br for a_ in ba]
        bi = np.array(bins["bin_idx"], dtype=int)
        vC = predict_case(bx, by, [known_eirp] * 4, 1, (br, bc))[1]
        rsrp = np.round(vC + (-30.8) - 8.0, 1)   # compare_ibwave_floor4 rule
        ok = bi >= 0
        okn = ok & ~np.isnan(rsrp)
        cov_cmp = 100.0 * float(np.mean(rsrp[okn] >= -103.0))
        core_code = [k for k, v in floor["clutter_map"]["codes"].items() if v == "core"][0]
        g = floor["clutter_map"]["grid"]
        core_mask = np.array([[g[rr][cc] == core_code for cc in range(bc)]
                              for rr in range(br)])
        cmp_sets[bname] = {
            "coverage_pct": round(cov_cmp, 2), "n_data_cells": int(okn.sum()),
            "core_cells_in_set": int((okn & core_mask).sum()),
            "corridor_cells_in_set": int(okn[17:19, :].sum()),
            "no_data_cells_left_out": int((~ok).sum()),
            "note": "the comparison scoring set keeps cores; it is the digitized "
                    "iBwave data cells"}
        print("case 1 on comparison set %s: %.2f%% over %d data cells (cores %d in "
              "set, corridor rows 17-18 %d cells)"
              % (bname, cov_cmp, int(okn.sum()), int((okn & core_mask).sum()),
                 int(okn[17:19, :].sum())))

    stats_sets = {
        "pmf_set": {"point_grid": "%d cols x %d rows" % (cols, rows),
                    "step_px": px, "n_kept": n_kept,
                    "core_points_excluded": excluded,
                    "corridor_points_in_set": corr_pts,
                    "exterior_cells_in_map": int((floor["clutter_map"].get("stats") or {})
                                                 .get("exterior", 0)),
                    "cores_count": False, "corridors_count": True,
                    "exterior_count": False,
                    "note": "the cellular coverage-area rule leaves the core cells out; "
                            "corridors are open/light class and stay in; the map has no "
                            "exterior-class cells"},
        "comparison_sets": cmp_sets}

    eff = {
        "power_effect_matt_positions_pts":
            None if None in (cov1, cov2) else round(cov2 - cov1, 2),
        "power_effect_autoplace_positions_pts":
            None if None in (cov3, cov4) else round(cov4 - cov3, 2),
        "placement_effect_at_known_power_pts":
            None if None in (cov1, cov3) else round(cov3 - cov1, 2),
        "placement_effect_at_pmf_power_pts":
            None if None in (cov2, cov4) else round(cov4 - cov2, 2),
        "scoring_set_effect_case1_new_map_pts":
            round(cov1 - cmp_sets["new_nearest.json"]["coverage_pct"], 2),
        "scoring_set_effect_case1_cst_map_pts":
            round(cov1 - cmp_sets["cst_nearest.json"]["coverage_pct"], 2),
    }
    print("effects (percentage points):", json.dumps(eff))
    biggest = max((k for k in eff if eff[k] is not None), key=lambda k: abs(eff[k]))
    print("largest single effect: %s (%.2f pts)" % (biggest, eff[biggest]))

    out = {"floor": os.path.basename(a.floor), "band": B66,
           "threshold_dbm": run["thr"], "rsrp_offset_db": run["off"],
           "margin_db": 8.0, "n": a.n,
           "engine_coverage_pct_B66_same_run": engine_cov,
           "cases": cases, "cell_sets": stats_sets,
           "loss_terms": loss, "effects": eff,
           "matt": {"composite_mean_dbm": mean_p, "gain_dbi": gain66,
                    "eirp_dbm": round(known_eirp, 4),
                    "positions_px": [[round(v, 2), round(w, 2)] for v, w in zip(matt_x, matt_y)],
                    "labels": ib.get("antenna_labels_west_to_east")},
           "run_json": run_path,
           "config": "ROMTOOL_CONFIG: margin 8 (body 3 + fading 5), drywall cores, "
                     "reflection gain off; run flag wall-model multiwall_free_space"}
    json.dump(out, open(a.out, "w"), indent=1)
    print("wrote %s" % a.out)

    if a.png:
        draw_png(a.png, floor, matt_x, matt_y, auto_x, auto_y, auto_labels,
                 cov1, cov2, cov3, cov4, thr_eff)


def draw_png(path, floor, matt_x, matt_y, auto_x, auto_y, auto_labels,
             cov1, cov2, cov3, cov4, thr_eff):
    from PIL import Image, ImageDraw
    cmap = floor["clutter_map"]
    codes = cmap["codes"]
    cls_color = {"open": (247, 243, 228), "light_office": (235, 240, 245),
                 "dense_rooms": (226, 232, 239), "core": (235, 210, 198)}
    cols, rows = cmap["cols"], cmap["rows"]
    s = 14
    m = 60
    w = m + cols * s + m
    h = 56 + rows * s + 86
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    for rr in range(rows):
        for cc in range(cols):
            cls = codes[cmap["grid"][rr][cc]]
            d.rectangle([m + cc * s, 56 + rr * s, m + (cc + 1) * s - 1, 56 + (rr + 1) * s - 1],
                        fill=cls_color.get(cls, (255, 255, 255)))
    for rec in cmap["core_overrides"]:
        r0, r1 = rec["cell_rows"]
        c0, c1 = rec["cell_cols"]
        d.rectangle([m + c0 * s, 56 + r0 * s, m + (c1 + 1) * s - 1, 56 + (r1 + 1) * s - 1],
                    outline=(190, 66, 44), width=2)
    for i, (x, y) in enumerate(zip(matt_x, matt_y)):
        cx, cy = m + x * s, 56 + y * s
        d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], outline=(33, 128, 60), width=3)
        d.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill=(33, 128, 60))
        d.text((cx - 16, cy + 16), "Matt %s" % (i + 1), fill=(26, 92, 46))
    for i, (x, y) in enumerate(zip(auto_x, auto_y)):
        cx, cy = m + x * s, 56 + y * s
        d.rectangle([cx - 12, cy - 12, cx + 12, cy + 12], outline=(214, 108, 24), width=3)
        d.line([cx - 6, cy - 6, cx + 6, cy + 6], fill=(214, 108, 24), width=2)
        d.line([cx - 6, cy + 6, cx + 6, cy - 6], fill=(214, 108, 24), width=2)
        d.text((cx - 16, cy - 28), "pmf %s" % auto_labels[i], fill=(150, 74, 12))
    d.text((m, 10), "Sugar House 26-01038 floor 4, brief 8 Part Z: Matt's iBwave antenna "
                    "positions (green circles) vs pmf q4000c N 4 autoplace positions (orange "
                    "squares)", fill=(17, 39, 50))
    d.text((m, 26), "red outline = stair/elevator cores (poured concrete on the plans, drywall "
                    "cores in the model after the 2026-11-30 ruling); scale 0.5 m per map cell",
           fill=(90, 90, 90))
    d.text((m, 40), "pale fills: map classes; cores are excluded from the pmf cellular "
                    "coverage area; both layouts sit on the corridor centerline",
           fill=(90, 90, 90))
    d.text((m, h - 54),
           "B66 coverage at -103 dBm over the pmf scoring cells (cores excluded): case 1 "
           "%.1f%% (Matt positions, known power), case 2 %.1f%% (Matt positions, pmf power), "
           "case 3 %.1f%% (pmf positions, known power), case 4 %.1f%% (pmf positions, pmf power)"
           % (cov1, cov2, cov3, cov4), fill=(17, 39, 50))
    d.text((m, h - 38), "threshold on composite %.2f dBm (RSRP -103 dBm, offset -30.8, margin "
                        "8 dB)", fill=(90, 90, 90))
    d.text((m, h - 22), "green circles: Matt's four antennas west to east; orange squares: "
                        "pmf autoplace (even seed, corridor centerline)", fill=(90, 90, 90))
    img.save(path)
    print("wrote %s (%d x %d)" % (path, img.width, img.height))


if __name__ == "__main__":
    main()
