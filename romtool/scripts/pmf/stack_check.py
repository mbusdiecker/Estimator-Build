"""stack_check.py: trunked-tap stack check on top of the pmf run outputs.

pmf's loss_db(k) models the between-floors slice as a k-way star split plus riser
coax. Real multi-floor coax distribution is a trunked tap chain: the remote sits
mid-stack, 1/2 in riser segments run down and up, and each floor takes power off
a tap whose coupled ratio is the commercial value nearest its equal share (the
trunk end floor has no tap). This script re-solves k, floors per remote, against
those trunk losses and emits the counted stack BOM per OEM.

Inputs: the pmf run JSONs in --dir (P_min per band group at the design N, which
already carries each floor's splitter tree, branch cable and branch hardware
through autoplace_floor), plus oem_results.json for the flat-formula k.
Outputs: stack_results.json and a printed comparison table. Config estimates
(grade E), not measured. No prices, no customer or job names.
"""
import argparse, json, math, os, sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")))
from romtool.config import load_config
from romtool.autoplace import TRUNK_TAP_RATIOS_DB, TRUNK_TAP_EXCESS_DB
from romtool.cascade import cable_loss_db
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from combine_oems import ROWS as OEM_ROWS
from edge_check import edge_passes

KMAX = 48


def tap_loss_db(ratio_db):
    """Through loss of a tap/coupler with the given coupled ratio, plus the
    trunk tap insertion excess (grade E, the same value the trunk4 planner uses)."""
    return -10.0 * math.log10(1.0 - 10.0 ** (-ratio_db / 10.0)) + TRUNK_TAP_EXCESS_DB


def nearest_ratio(exact_db):
    return min(TRUNK_TAP_RATIOS_DB, key=lambda r: (abs(r - exact_db), r))


def trunk_losses(k, seg_db):
    """Per-floor between-floors losses for one remote port feeding k floors:
    the remote's own floor taps off first (ratio nearest its equal share of k),
    then a single trunk string serves the other k-1 floors, each tap ratio the
    commercial value nearest that floor's equal share, the trunk end floor fed
    straight through with no tap. losses[0] is the own floor, losses[1..k-1]
    the trunk floors in order from the remote. Delivered = port - loss."""
    m = k - 1
    r0 = nearest_ratio(10.0 * math.log10(k)) if m > 0 else 0.0
    through = tap_loss_db(r0) if m > 0 else 0.0
    losses = [r0]
    for i in range(1, m + 1):
        r = nearest_ratio(10.0 * math.log10(m - i + 1)) if i < m else 0.0
        losses.append(through + i * seg_db + r)
        if i < m:
            through += tap_loss_db(r)
    return losses


def stack_taps(k):
    """Counted tap devices for k floors on one port: the own-floor tap plus
    one tap per trunk floor except the trunk end."""
    return max(k - 1, 0)


def _tap_positions(k):
    """(floor_from_remote, ratio_db) for the tap devices of a k-floor trunk:
    position 0 is the own-floor tap at the remote floor, positions 1..k-2 the
    trunk taps; the trunk end floor has no tap."""
    m = k - 1
    out = [(0, nearest_ratio(10.0 * math.log10(k)))]
    for i in range(1, m):
        out.append((i, nearest_ratio(10.0 * math.log10(m - i + 1))))
    return out


def worst_loss_db(k, seg_db):
    if k <= 1:
        return 0.0
    return max(trunk_losses(k, seg_db))



def homerun_floors(f, ports, kp):
    """Riser floors from a mid-stack multi-port unit to the start of its farthest
    port's trunk (owner, 2026-11-30: each port climbs to its own floors). The
    farthest floor is f // 2 away and that port's trunk covers kp floors ending
    there. A 1-port unit sits on its own floor and has no homerun."""
    if ports <= 1:
        return 0
    return max(0, f // 2 - kp + 1)


def unit_worst_loss_db(f, ports, seg_db, home_db):
    """Worst floor loss for a unit feeding f floors. The homerun to a port's first
    floor is one continuous 1/2 in cable (home_db per floor, no mid-run connectors);
    the trunk past it uses seg_db per floor (cable plus the tap connectors)."""
    kp = -(-f // ports)
    return homerun_floors(f, ports, kp) * home_db + worst_loss_db(kp, seg_db), kp


def homerun_total_floors(f, ports, kp):
    """Sum over the unit's ports of riser floors from the unit to each port's
    nearest floor. The f floors (offsets -(f - 1 - f // 2) .. f // 2 around the
    unit) are cut into contiguous runs of kp from the bottom, one run per port."""
    if ports <= 1:
        return 0
    up = f // 2
    offs = list(range(-(f - 1 - up), up + 1))
    runs = [offs[i:i + kp] for i in range(0, len(offs), kp)]
    return sum(0 if (r[0] <= 0 <= r[-1]) else min(abs(r[0]), abs(r[-1])) for r in runs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--out")
    ap.add_argument("--res", type=float, default=0.25)
    a = ap.parse_args()

    cfg = load_config()
    cables = cfg.get("cables", {})
    fh = float((cfg.get("autoplace") or {}).get("floor_height_m", 4.0))
    riser_cable = "coax_1_2in"  # Matt (2026-11-25): riser is always 1/2 in, never 7/8 in
    band_f = {b["id"]: float(b["freq_mhz"]) for b in cfg["bands"]}

    def seg_for(bands):
        """riser segment loss at the highest band frequency of a run (worst band)."""
        f = max(band_f[b] for b in bands)
        return fh * cable_loss_db(cables[riser_cable], 1.0, f) + 2.0 * conn, f, fh * cable_loss_db(cables[riser_cable], 1.0, f)
    conn = float(((cfg.get("branch_hardware") or {}).get("connector") or {}).get("loss_db", 0.1))
    floors_seen = set()

    with open(os.path.join(a.dir, "oem_results.json")) as f:
        combined = json.load(f)
    flat = {r["oem"]: r for r in combined["design"]}

    results, table = [], []
    for oem, pcfg, bands, src, prefixes in OEM_ROWS:
        groups = []
        for p in prefixes:
            with open(os.path.join(a.dir, "pmf_%s.json" % p)) as f:
                run = json.load(f)
            dN = flat.get(oem, {}).get("design_N")
            row4 = next((r for r in run["rows"] if r["N"] == dN), None)  # the OEM's design N, never a fixed N
            if row4 is None or row4["P_min"] is None:
                sys.exit("stack_check: %s has no P_min at design N=%s in pmf_%s.json" % (oem, dN, p))
            floors_seen.add(run["floors"])
            sg, sf, hg = seg_for(list(row4["cov_by_band"]))
            groups.append({"prefix": p, "port_dbm": run["port_dbm"], "p_min": row4["P_min"],
                           "thr": run["thr"], "run": run, "seg_db": sg, "home_db": hg, "riser_f_mhz": sf,
                           "bands": ",".join(sorted(json.loads(json.dumps(
                               list(row4["cov_by_band"])))))})
        k_flat = flat.get(oem, {}).get("k_floors_per_port")
        flat_cap = flat.get(oem, {}).get("k_cap")
        design_thr = flat.get(oem, {}).get("thr_dbm")
        # per band group: the largest k whose worst-floor delivered power still
        # covers that group's P_min (P_min already carries the floor chain)
        # floors per unit F: every port carries its own riser from a mid-stack unit
        ports = flat.get(oem, {}).get("ports", 1)
        f_group = {}
        for g in groups:
            best = 0
            for f in range(1, KMAX * ports + 1):
                loss = unit_worst_loss_db(f, ports, g["seg_db"], g["home_db"])[0]
                # inside one bisection step the floor's own coverage decides (edge_check.py)
                if edge_passes(g["run"], dN, g["p_min"], loss, os.path.join(a.dir, "floor4_soup.json")):
                    best = f
                else:
                    break
            f_group[g["prefix"]] = best
        f_unit = min(f_group.values()) if f_group else 0
        k_stack = -(-f_unit // ports) if f_unit else 0  # floors on the busiest port
        FLOORS = groups[0]["run"]["floors"]
        remotes = math.ceil(FLOORS / f_unit) if f_unit else None
        # the binding group's margin at f_unit
        bind = min(f_group, key=lambda p: f_group[p])
        bg = next(g for g in groups if g["prefix"] == bind)
        margin = bg["port_dbm"] - bg["p_min"] - unit_worst_loss_db(f_unit, ports, bg["seg_db"], bg["home_db"])[0] if f_unit else None
        k_group = {p: -(-f // ports) if f else 0 for p, f in f_group.items()}
        taps_total = stack_taps(k_stack)
        segs_total = max(k_stack - 1, 0)
        homerun = homerun_total_floors(f_unit, ports, k_stack) if f_unit else 0
        riser_m = round(segs_total * fh, 1)
        # counted stack BOM: floor tree counts come from the aggregate floor
        # BOM (x45), trunk parts from the tap chain; remotes from the stack
        floor_bom = {"tapper": 0, "riser_segment": 0}
        stack = {"oem": oem, "design_N": dN, "floors": FLOORS, "ports": flat.get(oem, {}).get("ports", 1),
                 "k_flat": k_flat, "k_flat_cap": flat_cap,
                 "k_stack": k_stack, "floors_per_unit": f_unit, "unit": flat.get(oem, {}).get("unit"),
                 "remotes_bldg": remotes,
                 "homerun_riser_floors_per_unit": homerun,
                 "homerun_riser_1_2in_m_per_unit": round(homerun * fh, 1),
                 "groups": [{"prefix": g["prefix"], "port_dbm": g["port_dbm"],
                             "p_min": g["p_min"], "k_stack_group": k_group[g["prefix"]],
                             "seg_db_per_floor": round(g["seg_db"], 3), "riser_f_mhz": g["riser_f_mhz"]}
                            for g in groups],
                 "binding_group": bind,
                 "worst_margin_db_at_k_stack": None if margin is None else round(margin, 2),
                 "design_thr_dbm": design_thr,
                 "tappers": taps_total, "riser_segments": segs_total,
                 "riser_cable_1_2in_m": riser_m,
                 "riser_connectors": 2 * segs_total,
                 "taps_detail": [], "floor_bom": None, "notes": []}
        if k_stack >= 2:
            stack["taps_detail"] = [{"floor_from_remote": idx, "ratio_db": r,
                                     "through_loss_db": round(tap_loss_db(r), 2)}
                                    for idx, r in _tap_positions(k_stack)]
        if a.out:
            pass
        results.append(stack)
        table.append((oem, dN, k_flat, flat_cap, k_stack, f_unit, remotes, margin, taps_total, segs_total, riser_m, homerun))

        # one autoplace run per OEM for the real floor-tree counts (even seed at the design N)
        try:
            import importlib
            autoplace = importlib.import_module("romtool.autoplace")
            NE = [dN]
            def seed_even(self, _planner=autoplace._Planner, _NE=NE):
                xs = self.grid.xs; ys = self.grid.ys
                x0, x1 = min(xs), max(xs); yc = 0.5 * (min(ys) + max(ys))
                for i in range(_NE[0]):
                    x, y = self._nearest_point(x0 + (i + 0.5) * (x1 - x0) / _NE[0], yc)
                    self.add(x, y)
                self.seed_n = _NE[0]
            autoplace._Planner.seed = seed_even
            autoplace._Planner.prune = lambda self: None  # fixed layout, same as pmf.py
            floor = json.load(open(os.path.join(a.dir, "floor4_soup.json")))
            cfg2 = dict(cfg)
            cfg2["wall_materials"] = dict(cfg.get("wall_materials") or {})
            cfg2["wall_materials"]["drywall"] = dict((cfg.get("wall_materials") or {}).get("drywall") or {})
            cfg2["wall_materials"]["drywall"]["loss_db"] = -1
            model = {"environment": "office", "building_type": "hotel_residential", "floors": [floor]}
            union_bands = sorted({b for g in groups for b in g["bands"].split(",")})
            # plan the tree at the design delivery, not at the port maximum: a
            # floor in the stack receives about P_min plus the trunk margin, and
            # planning at the port power would prune the tree to one antenna
            margin_bom = margin if margin is not None else (max(g["port_dbm"] for g in groups) - bg["p_min"])
            dl_bom = min(max(g["port_dbm"] for g in groups),
                         bg["p_min"] + margin_bom + a.res)
            rb = bg["run"]  # every engine input comes from the binding pmf run, as logged there
            req = {"bands": union_bands, "threshold_dbm": rb["thr"], "coverage_target_pct": rb["cov_target"],
                   "rsrp_offset_db": rb["off"], "step_px": rb.get("step_px", 2), "max_antennas": dN,
                   "branch_losses": rb.get("branch_losses", False), **(rb.get("parts") or {}),
                   "system_type": rb.get("system"),
                   "remotes": {"count": 1, "max_dl_out_dbm": dl_bom,
                               "dl_gain_db": rb.get("dl_gain_db", 60.0), "operators": rb["ops"]}}
            r = autoplace.autoplace_floor(model, cfg2, floor["id"], req)
            assert min((r.get("coverage_pct_by_band") or {0: 0}).values()) >= rb["cov_target"]
            from romtool.bom import generate_bom
            items = generate_bom(model, cfg2)["items"]
            agg, per_remote = {}, {}
            for it in items:
                if it["category"] in ("remote", "source", "repeater"):
                    continue
                label = it["item"]
                if "LMR-400" in label:
                    continue  # donor-side feeder, not part of the floor distribution
                key = (it["category"], label, it["unit"])
                if "Fiber" in label:
                    per_remote[key] = per_remote.get(key, 0.0) + float(it["qty"])
                    continue  # the remote's fiber run repeats per remote, not per floor
                agg[key] = agg.get(key, 0.0) + float(it["qty"])
            stack["floor_bom"] = {"%s | %s (%s)" % (c, i, u): q for (c, i, u), q in sorted(agg.items())}
            stack["per_remote_fiber_bom"] = {
                "%s | %s (%s)" % (c, i, u): round(q * (remotes or 0), 1)
                for (c, i, u), q in sorted(per_remote.items())}
        except Exception as exc:  # keep the loss numbers even if the BOM run fails
            stack["notes"].append("floor BOM run failed: %s" % exc)

    print("| OEM | N | floors/port flat | floors/port stack | floors/unit | units | worst margin dB | tappers per port | trunk segments per port | trunk riser m per port | homerun riser floors per unit |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for oem, nN, kf, cap, ks, fu, rem, mrg, taps, segs, rm, hr in table:
        kf_s = "%s%s" % (kf, " (cap)" if cap else "")
        m_s = "" if mrg is None else "%.2f" % mrg
        print("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (oem, nN, kf_s, ks, fu, rem, m_s, taps, segs, rm, hr))

    if a.out:
        with open(a.out, "w") as f:
            json.dump({"floors": sorted(floors_seen),
                       "connector_loss_db_each": conn, "riser_note": "seg_db per group at its highest band frequency",
                       "riser_cable_id": riser_cable,
                       "stack": results}, f, indent=1)


if __name__ == "__main__":
    main()
