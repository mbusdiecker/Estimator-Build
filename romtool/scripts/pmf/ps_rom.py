"""PS ROM assembler: builds ps_rom_results.json from the run artifacts and
applies the owner design gates when they are turned on.

Inputs (all under sugarhouse-26-01038/ by default):
  pmf_ps_*.json           the DL coverage runs (per OEM per frequency)
  ps_ul_results.json      the uplink engine output
  ps_grid_results.json    the grid-test self-check
  ps_compliance_*.json    the FPC 90.219 and delay plates per OEM
  ps_imd_results.json     the intermod screen for converged plates

Design gates (the owner 2026-11-26: 'build it in but do not turn it on yet'):
  --caps-area-sqft  maximum square feet per service antenna; the tool reports
                    the minimum antenna count the gate would require
  --caps-k          maximum floors per remote port; the tool reports the
                    minimum remote/port count the gate would require
Neither gate changes the runs while off; they report only.
"""
import argparse
import json
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
if os.path.isdir(os.path.join(_HERE, os.pardir)):
    _ROOT = os.path.abspath(os.path.join(_HERE, os.pardir))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
from ps_building import (open_items, pathway_survivability, resolve_building,
                         signal_threshold, standby_hours, summarize)

SPECS = [
    ("ps_fire700", "ADRF", "FiRe-78-8-U1 + ADXV-R-3378P-U2", "700 PS", 33.0,
     {"oem": "adrf_fire", "pkg": "adrf_fire_erces"}),
    ("ps_fire800", "ADRF", "FiRe-78-8-U1 + ADXV-R-3378P-U2", "800 PS", 33.0,
     {"oem": "adrf_fire", "pkg": "adrf_fire_erces", "share_of": "ps_fire700"}),
    ("ps_fire_b14", "ADRF", "FiRe-78-8-U1 (FirstNet)", "FirstNet B14", 30.0,
     {"oem": "adrf_fire", "pkg": "adrf_fire_erces", "share_of": "ps_fire700"}),
    ("ps_vu_vhf", "ADRF", "PSR-VU-9537-X", "VHF 136-174", 28.0,
     {"oem": "adrf_vu", "pkg": "adrf_psr_vu"}),
    ("ps_vu_uhf", "ADRF", "PSR-VU-9537-X", "UHF 380-512", 37.0,
     {"oem": "adrf_vu", "pkg": "adrf_psr_vu", "share_of": "ps_vu_vhf"}),
    ("ps_westell700", "Westell", "CS45-734-834-A0", "700 PS", 34.0,
     {"oem": "westell", "pkg": "westell_cs45_ps"}),
    ("ps_westell800", "Westell", "CS45-734-834-A0", "800 PS", 34.0,
     {"oem": "westell", "pkg": "westell_cs45_ps", "share_of": "ps_westell700"}),
    ("ps_comba700", "Comba", "ComFlex NG V3 PS", "700 PS", 33.0,
     {"oem": "comba", "pkg": "comba_ps_v3"}),
    ("ps_comba800", "Comba", "ComFlex NG V3 PS", "800 PS", 33.0,
     {"oem": "comba", "pkg": "comba_ps_v3", "share_of": "ps_comba700"}),
]

def even_split(total, parts):
    base = total // parts
    rem = total % parts
    return [base + 1] * rem + [base] * (parts - rem) if parts else []


def _riser_item(path):
    """Backbone riser wording keyed to the pathway rating (brief 21, from the
    NFPA 1225-2022 18.12.3.3 / 18.12.3.4 text on disk)."""
    base = "riser coax 1/2 in trunk and taps (per the run geometry"
    rating, rule = path["rating"], path["rule"]
    if rating == "2h":
        return (base + "; 2 h listed fire-resistant cable or a 2 h protected "
                "enclosure per NFPA 1225 18.12.3.4 (primary structural frame "
                "rated 2 h or more or heavy timber)")
    if rating == "1h":
        return (base + "; 1 h listed fire-resistant cable or a 1 h protected "
                "enclosure per NFPA 1225 18.12.3.4 (primary structural frame "
                "under 2 h)")
    if rating == "none" and rule == "18.12.3.3":
        return (base + "; no fire-resistance rating required per NFPA 1225 "
                "18.12.3.3 (fully sprinklered per NFPA 13, not high-rise)")
    if rating == "none":
        return (base + "; no fire-resistance rating required per NFPA 1225 "
                "18.12.3.4(1)(3) (the primary structural frame needs none)")
    return (base + "; the package line carries the survivable plenum run; "
            "backbone rating unresolved, see the building flags)")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="sugarhouse-26-01038")
    ap.add_argument("--floors", type=int, default=45)
    ap.add_argument("--ant-gain", type=float, default=5.0)
    ap.add_argument("--channels", type=int, required=True,
                    help="channels in each passband: the composite port splits "
                         "by 10log10(channels); explicitly entered every run")
    ap.add_argument("--caps-area-sqft", type=float, default=None)
    ap.add_argument("--caps-k", type=int, default=None)
    ap.add_argument("--caps-remote-sqft", type=float, default=None,
                    help="max building sq ft per remote/BDA (industry "
                         "practice about 250,000); report-only gate")
    ap.add_argument("--caps-near-density", action="store_true",
                    help="apply the near-test density from the ps_ul solve "
                         "(the DC OUC margins when that profile ran): the "
                         "plate takes max(coverage N, density N)")
    # public safety building toggles (brief 21, 2026-12-11): the site values
    # live in the config/default.json building block; these arguments override
    # per run. Every default is "unknown" and every unknown that changes the
    # output comes back in the ROM open-item flags (never a picked value).
    ap.add_argument("--sprinkler", dest="sprinkler_status", default=None,
                    choices=("unknown", "full_nfpa13", "partial", "none"),
                    help="sprinkler status vs NFPA 13 (NFPA 1225 18.12.3.3/.4)")
    ap.add_argument("--high-rise", dest="high_rise", default=None,
                    choices=("unknown", "yes", "no"),
                    help="high-rise building per the adopted code definition "
                         "(IFC 2024 ch. 2: occupied floor > 75 ft above the "
                         "lowest fire department vehicle access level)")
    ap.add_argument("--frame-rating", dest="structural_frame_rating",
                    default=None,
                    choices=("unknown", "2h_plus", "heavy_timber", "under_2h",
                             "none"),
                    help="primary structural frame fire-resistance rating "
                         "(NFPA 1225 18.12.3.4(1))")
    ap.add_argument("--code-edition", dest="code_edition", default=None,
                    choices=("unknown", "ifc_2024_nfpa_1225_2022",
                             "ifc_2021_nfpa_1221_2019", "ifc_2018_nfpa_1221_2016",
                             "ifc_2015_nfpa_72_2013", "nfpa_1225_2022", "local"),
                    help="adopted code and edition (drives the signal wording "
                         "and the IFC 2015 24 h standby figure)")
    ap.add_argument("--standby-hours", dest="ahj_standby_hours", default=None,
                    choices=("unknown", "12", "24", "generator_2h", "other"),
                    help="secondary power: 12 h code minimum, 24 h owner "
                         "option, 2 h battery plus generator (NFPA 1225 18.13.2)")
    ap.add_argument("--coverage-target", dest="ahj_coverage_override",
                    default=None,
                    choices=("unknown", "code_default", "custom"),
                    help="AHJ coverage targets vs the 18.8.3/18.8.4 code pair")
    ap.add_argument("--below-grade", dest="below_grade", default=None,
                    choices=("unknown", "none", "has"),
                    help="below-ground areas (IFC 2024 510.1 exception 4)")
    ap.add_argument("--critical-areas", dest="critical_areas", default=None,
                    choices=("unknown", "code_list", "ahj_list_plus"),
                    help="critical-area list vs the NFPA 1225 18.8.3 code list")
    ap.add_argument("--fire-alarm-interface", dest="fire_alarm_interface",
                    default=None,
                    choices=("unknown", "annunciator_via_facu",
                             "audible_attended_approved"),
                    help="supervisory annunciation path (18.14.1.1 vs the IFC "
                         "510.4.2.5 audible alternate)")
    ap.add_argument("--bands-required", dest="bands_required", default=None,
                    help="bands the ERCES must carry, comma list of "
                         "vhf/uhf/700/800/b14 (validated in ps_building)")
    ap.add_argument("--bom-out", default=None,
                    help="write the flat BOM JSON (the kit lines from the "
                         "package expansion plus the design plate lines, "
                         "rebalance included)")
    ap.add_argument("--bom-csv", default=None, help="write the flat BOM CSV")
    ap.add_argument("--combine", default=None,
                    help="mash another ps_rom_results.json into this one "
                         "(the floors-split approach: run the chosen floor "
                         "groups as separate designs, then combine; the "
                         "remote and antenna counts add)")
    ap.add_argument("--caps-on", action="store_true",
                    help="apply the gates to the reported design numbers "
                         "(default: report-only)")
    args = ap.parse_args()
    # building toggles (brief 21): config/default.json building block with the
    # CLI arguments above overriding per run. Unknown toggles that change the
    # output come back in BFLAGS; the tool never picks a characteristic.
    try:
        from romtool.config import load_config as _lc_bld
        _bld_block = _lc_bld().get("building")
    except Exception:
        _bld_block = None
    BVAL, BWHERE = resolve_building({
        "sprinkler_status": args.sprinkler_status,
        "high_rise": args.high_rise,
        "structural_frame_rating": args.structural_frame_rating,
        "code_edition": args.code_edition,
        "ahj_standby_hours": args.ahj_standby_hours,
        "ahj_coverage_override": args.ahj_coverage_override,
        "below_grade": args.below_grade,
        "critical_areas": args.critical_areas,
        "fire_alarm_interface": args.fire_alarm_interface,
        "bands_required": args.bands_required,
    }, _bld_block)
    BPATH = pathway_survivability(BVAL)
    BAH, BAH_FLAGS = standby_hours(BVAL)
    BSIG = signal_threshold(BVAL)
    BFLAGS = open_items(BVAL, BPATH, (BAH, BAH_FLAGS))
    # battery autonomy: the AHJ standby hours (12/24/generator_2h); when the
    # AHJ figure is unset the sizing stays at the 12 h code minimum and the
    # open item above says to confirm it
    AUTONOMY = BAH if BAH is not None else 12
    d = args.dir
    floor_sqft = None
    floor_total_sqft = None
    grid_hint = None
    try:
        grid_hint = json.load(open(f"{d}/ps_grid_results.json"))
        floor_sqft = (grid_hint.get("caps_report") or {}).get("floor_area_sqft")
    except FileNotFoundError:
        pass
    if floor_sqft:
        floor_total_sqft = floor_sqft * args.floors
    rows = []
    area_sqft = None
    for prefix, oem, model, freq, port, meta in SPECS:
        try:
            run = json.load(open(f"{d}/pmf_{prefix}.json"))
        except FileNotFoundError:
            run = None
        if run is None:
            continue
        dN = run["design_N"]
        dr = next(r for r in run["rows"] if r["N"] == dN)
        ant_n = dr["ant_bldg"]
        remotes = dr["remotes_bldg"]
        k = dr["k_fit"]
        # per-channel plate: the composite splits by the channel count, and the
        # coverage runs (pmf_ps_*) were executed AT the per-channel port
        port_ch = round(port - 10.0 * math.log10(args.channels), 2)
        plate = {"port_composite_dbm": port, "channels": args.channels,
                 "port_per_channel_dbm": port_ch,
                 "design_N": dN, "p_min_dbm": dr["P_min"],
                 "headroom_db": dr["headroom_db"], "k": k,
                 "cov_pct": dr["cov_confirmed"], "antennas_per_floor": dN,
                 "antennas_bldg": ant_n, "remotes_bldg": remotes,
                 "floors_per_port": k}
        # the owner gates (report-only unless --caps-on)
        gate = {"area_cap_sqft": args.caps_area_sqft, "k_cap": args.caps_k,
                "remote_sqft_cap": args.caps_remote_sqft,
                "applied": False}
        if args.caps_on and args.caps_k:
            gate["applied"] = True
            gate["k_now"] = k
            gate["min_ports_required"] = math.ceil(args.floors / args.caps_k)
            gate["note"] = "the floors-per-port gate would change the remote " \
                           "count to the minimum above; the plate k shown " \
                           "stays the engine's fit"
        if args.caps_remote_sqft and floor_total_sqft:
            gate["min_remotes_required"] = math.ceil(floor_total_sqft
                                                     / args.caps_remote_sqft)
            if args.caps_on and (gate["min_remotes_required"]
                                 > (remotes or 0)):
                gate["applied"] = True
        if args.caps_area_sqft:
            gate["area_note"] = "the antenna-area gate evaluates per floor in " \
                                "the grid module (caps_report): pass the same " \
                                "value there"
        # the near-density gate (owner 2026-11-26: 'add density until the
        # near-far rule passes, as well as the DC OUC'): when on, the plate
        # takes max(coverage N, the density N from the ps_ul solve)
        if args.caps_near_density:
            ul_art = {"adrf_fire": f"{d}/ps_ul_results.json",
                      "westell": f"{d}/ps_ul_westell.json",
                      "comba": f"{d}/ps_ul_comba.json",
                      "adrf_vu": f"{d}/ps_ul_vu.json"}.get(meta.get("oem"))
            dens_n = None
            if ul_art:
                try:
                    uj = json.load(open(ul_art))
                    vals = [b.get("density_solve", {}).get("antennas_per_floor")
                            for b in uj.get("bands", [])]
                    vals = [v for v in vals if v]
                    dens_n = max(vals) if vals else None
                except (FileNotFoundError, json.JSONDecodeError):
                    dens_n = None
            if dens_n and dens_n > plate["design_N"]:
                plate["near_density_gate"] = {
                    "coverage_n": plate["design_N"], "near_density_n": dens_n,
                    "design_N": dens_n,
                    "note": "plate raised to the near-test density (the DC "
                            "OUC margins); the pad alternative is reported in "
                            "the UL artifact"}
                plate["design_N"] = dens_n
                plate["antennas_per_floor"] = dens_n
                plate["antennas_bldg"] = dens_n * args.floors
        # BOM rebalance (owner 2026-11-26): equal per remote at BOM emission.
        # Example: the design says 21 antennas over 2 remotes -> 11 + 10, with
        # the splitters and coax split the same way. Day 3 note: re-running
        # the count with the floors split into equal zones per remote may
        # reduce the total; this block balances whatever the design said.
        n_r = plate["remotes_bldg"] or 0
        if n_r > 1:
            ant_total = plate["antennas_bldg"]
            spl_total = max(ant_total - n_r, 0)
            fl = even_split(args.floors, n_r)
            reb = {"remotes": n_r,
                   "antennas_per_remote": even_split(ant_total, n_r),
                   "floors_per_remote": fl,
                   "splitters_per_remote": even_split(spl_total, n_r),
                   "note": "antennas, tap plates, splitters and riser coax "
                           "balanced equally per remote in the emitted BOM; "
                           "day 3 may re-run the antennas needed by splitting "
                           "the square footage and floors equally per remote "
                           "to reduce the count; this balances the current "
                           "design"}
        else:
            reb = {"remotes": 1,
                   "note": "single remote: no rebalance needed"}
        # the ERP plate per retransmitted channel (90.219)
        erp = round(port_ch + args.ant_gain, 1)
        plate["erp_per_channel_dbm"] = erp
        plate["erp_pass_5w"] = bool(erp <= 37.0)
        if not plate["erp_pass_5w"]:
            plate["erp_pad_db"] = round(erp - 37.0, 1)
        rows.append({"oem": oem, "model": model, "freq": freq,
                     "prefix": prefix, "plate": plate, "gate": gate,
                     "bom_rebalance": reb})
    ul = None
    try:
        ul = json.load(open(f"{d}/ps_ul_results.json"))
    except FileNotFoundError:
        pass
    grid = None
    try:
        grid = json.load(open(f"{d}/ps_grid_results.json"))
    except FileNotFoundError:
        pass
    comp = {}
    for name in ("ps_compliance_fire.json", "ps_compliance_comba.json",
                 "ps_compliance_westell.json", "ps_compliance_vu.json"):
        try:
            comp[name.replace("ps_compliance_", "").replace(".json", "")] = \
                json.load(open(f"{d}/{name}"))
        except FileNotFoundError:
            pass
    imd = None
    try:
        imd = json.load(open(f"{d}/ps_imd_results.json"))
    except FileNotFoundError:
        pass
    caps_block = {
        "enabled": bool(args.caps_on),
        "area_cap_sqft": args.caps_area_sqft,
        "k_cap": args.caps_k,
        "note": "Owner direction 2026-11-26: build the antenna square-footage "
                "and remote-coverage gates in but leave them off. While off, "
                "the gates report what they WOULD require; --caps-on applies "
                "them to the reported design numbers. Per-antenna area and "
                "floors-per-port as built live in the grid block and the "
                "plates."},
    # SBC architecture guidance (owner message 2026-11-26)
    floor_sqft = None
    if grid:
        floor_sqft = (grid.get("caps_report") or {}).get("floor_area_sqft")
    total = (floor_sqft * args.floors) if floor_sqft else None
    if total is not None:
        passive_fav = total < 500000.0
        fiber_backbone = total > 250000.0
        arch = {
            "floor_area_sqft": floor_sqft, "floors": args.floors,
            "total_building_sqft": round(total, 0),
            "passive_vs_active": {
                "sbc_guidance": "passive favored generally under about "
                                "500,000 sq ft; active common for 500,000 to "
                                "1,000,000+ sq ft or dense/steel-heavy "
                                "buildings",
                "verdict": ("passive-simple side of the boundary" if passive_fav
                            else "active DAS territory"),
                "this_building": ("about %.0f sq ft: under the 500K passive "
                                  "boundary, but a 45-floor dense/steel "
                                  "high-rise is the active case the guidance "
                                  "names" % total)
                               if passive_fav else
                               ("about %.0f sq ft: active DAS territory" % total)},
            "fiber_vs_coax": {
                "sbc_guidance": "fiber optic backbones recommended over coax "
                                "for buildings over 250,000 sq ft or campus "
                                "layouts (lower signal loss)",
                "verdict": "fiber backbone recommended" if fiber_backbone
                           else "coax backbone permissible",
                "this_building": ("about %.0f sq ft is over the 250,000 sq ft "
                                  "line: the SBC recommends the fiber "
                                  "backbone, which favors the fiber-star "
                                  "architectures (ADRF FiRe remotes, the "
                                  "Westell V2 fiber DAS kit, the Comba MU+RU "
                                  "fiber DAS) over the pure coax trunk "
                                  "standalone BDAs" % total)
                                 if fiber_backbone else "coax acceptable"}}
    else:
        arch = {"note": "floor area unknown: run ps_grid first to get "
                        "floor_area_sqft"}
    converged_note = {
        "requirement": "CONVERGED SYSTEMS: the order MUST include the "
                       "channel-specific (Class A channelized) filters for "
                       "every PS channel, on every shared plate and every "
                       "BDA carrying PS bands (owner direction 2026-11-26; "
                       "SBC practice)",
        "applies_to": "any kit combining cellular and ERCES on shared coax, "
                      "tap plates, or donor-side hardware"}
    doc = {"basis": "PS ROM per OEM and frequency: the DL plate from the pmf "
                    "runs, the uplink from the ps_ul noise-coordination "
                    "engine, the grid-method self-check from the floor model, "
                    "the 90.219 and delay plates, and the converged-plate "
                    "intermod screen. Config estimates (grade E). No prices.",
           "floors": args.floors, "ant_gain_dbi": args.ant_gain,
           "architecture_sbc": arch, "converged_order_requirement": converged_note,
           "rom": rows, "uplink": ul, "grid": grid, "compliance": comp,
           "intermod": imd, "caps": caps_block,
           "building": {
               "basis": "brief 21 (2026-12-11) building-characteristic "
                        "toggles: every value changes design or BOM, the "
                        "defaults are unknown and the open items below flag "
                        "every unknown that changes the result (no picked "
                        "values). Code text: NFPA 1225-2022 ch. 18 PDF and "
                        "IFC 2024 extracts on disk (scripts/pmf/codes).",
               "values": BVAL, "provenance": BWHERE,
               "pathway_survivability": BPATH,
               "standby_hours": BAH, "standby_flags": BAH_FLAGS,
               "battery_autonomy_hours_sized": AUTONOMY,
               "signal_threshold": BSIG, "flags": BFLAGS}}
    # BOM export (owner 2026-11-26): the kit lines from the package expansion
    # plus the design plate lines, with the rebalance split per remote. Built
    # for the budget tool to pull; pricing is day 3 on the fresh ask.
    if args.bom_out or args.bom_csv:
        sys.path.insert(0, "..")
        from romtool.oem import expand_oem, load_oem_packages
        pkgs = load_oem_packages()
        groups = []
        seen_pkg = set()
        csv_rows = []
        rmap = {r["prefix"]: r for r in rows}
        for prefix, oem, model, freq, port, meta in SPECS:
            if prefix not in rmap:
                continue
            if meta.get("share_of"):
                continue  # the shared-band rows ride the primary deployment
            row = rmap[prefix]
            plate = row["plate"]
            remotes = plate["remotes_bldg"]
            pkg_key = meta["pkg"]
            if pkg_key in seen_pkg:
                continue
            seen_pkg.add(pkg_key)
            exp_lines = []
            try:
                exp, _ov, _nt = expand_oem(
                    [{"role": "oem.remote", "qty": remotes}], pkg_key, None,
                    None, 58000, autonomy_hours=AUTONOMY, ps_mode=True)
                parts = (pkgs["packages"][pkg_key] or {}).get("parts", {})
                for l in exp:
                    info = parts.get(l.get("oem_role") or "", {})
                    exp_lines.append({
                        "item": l.get("item") or info.get("description", ""),
                        "manufacturer": info.get("manufacturer", ""),
                        "model": info.get("model", ""),
                        "qty": l.get("qty"), "unit": l.get("unit", "ea"),
                        "role": l.get("oem_role", "")})
                    csv_rows.append({
                        "group": "%s %s" % (model, freq),
                        "manufacturer": info.get("manufacturer", ""),
                        "model": info.get("model", ""),
                        "item": l.get("item") or info.get("description", ""),
                        "qty": l.get("qty"), "unit": l.get("unit", "ea"),
                        "note": l.get("role", "")})
            except Exception as exc:
                exp_lines.append({"item": "BOM EXPANSION FAILED: %s" % exc,
                                  "qty": 1, "unit": "ea", "role": "",
                                  "manufacturer": "", "model": ""})
            reb = row.get("bom_rebalance", {})
            ant = plate["antennas_bldg"]
            spl = max(ant - remotes, 0)
            plate_lines = [
                {"item": "service antennas (design plate %d per floor)"
                         % plate["design_N"], "qty": ant, "unit": "ea",
                 "role": "plate_service_antennas"},
                {"item": "tap plates / splitter devices (1/2 in trunk)",
                 "qty": spl, "unit": "ea", "role": "plate_splitters"},
                {"item": _riser_item(BPATH), "qty": "per design",
                 "unit": "ft", "role": "plate_riser_coax"},
            ]
            if remotes > 1 and reb.get("antennas_per_remote"):
                plate_lines.append({
                    "item": "REBALANCE PER REMOTE (equal split): antennas "
                            "%s, splitters %s, floors %s"
                            % (reb["antennas_per_remote"],
                               reb.get("splitters_per_remote"),
                               reb.get("floors_per_remote")),
                    "qty": remotes, "unit": "group",
                    "role": "rebalance"})
            groups.append({"group": "%s %s" % (model, freq), "oem": oem,
                           "pkg": pkg_key, "freq": freq,
                           "kit_lines": exp_lines,
                           "plate_lines": plate_lines})
            for pl in plate_lines:
                csv_rows.append({"group": groups[-1]["group"],
                                 "manufacturer": "", "model": "",
                                 "item": pl["item"], "qty": pl["qty"],
                                 "unit": pl["unit"], "note": pl["role"]})
        doc_bom = {"basis": "PS BOM export for the budget tool: the kit lines "
                            "from the package expansion at the design remote "
                            "count plus the design plate lines, rebalanced "
                            "equally per remote. Counts and config only; "
                            "pricing is day 3 on the fresh ask.",
                   "floors": args.floors, "channels": args.channels,
                   "ant_gain_dbi": args.ant_gain, "groups": groups}
        if args.bom_out:
            json.dump(doc_bom, open(args.bom_out, "w"), indent=1)
            print("BOM JSON:", args.bom_out, "| groups:", len(groups))
        if args.bom_csv:
            import csv
            with open(args.bom_csv, "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["group", "manufacturer",
                                                  "model", "item", "qty",
                                                  "unit", "note"])
                w.writeheader()
                w.writerows(csv_rows)
            print("BOM CSV:", args.bom_csv, "| lines:", len(csv_rows))

    # mash (owner 2026-11-26): split the building by chosen floors, run as
    # two designs, combine. The remote and antenna counts add; the rebalance
    # re-splits the summed antennas across the summed remotes.
    if args.combine:
        other = json.load(open(args.combine))
        merged_rows = []
        for row in rows:
            for orow in other.get("rom", []):
                if (orow.get("oem") == row["oem"]
                        and orow.get("freq") == row["freq"]):
                    a = row["plate"]
                    b = orow["plate"]
                    a["remotes_bldg"] = a["remotes_bldg"] + b["remotes_bldg"]
                    a["antennas_bldg"] = a["antennas_bldg"] + b["antennas_bldg"]
                    n_r = a["remotes_bldg"]
                    a["antennas_per_remote"] = even_split(a["antennas_bldg"], n_r)
                    a["mash_note"] = ("combined from %s: the remote and "
                                      "antenna counts added; floors per "
                                      "remote re-split" % args.combine)
            merged_rows.append(row)
        doc["rom"] = merged_rows
        doc["mash"] = {"combined_from": args.combine,
                       "note": "the floors-split approach: separate designs "
                               "per floor group, mashed quantities; the "
                               "coverage numbers stay per design"}
        out = f"{d}/ps_rom_results.json"
        json.dump(doc, open(out, "w"), indent=1)
        print("combined into", out)
        return

    out = f"{d}/ps_rom_results.json"
    json.dump(doc, open(out, "w"), indent=1)
    print("wrote", out, "| rows:", len(rows))
    print(summarize(BVAL, BPATH, BAH))
    print("building open items: %d (unknown toggles that change the output; "
          "set them before quoting)" % len(BFLAGS))
    for f in BFLAGS:
        print("  " + f)
    for r in rows:
        p = r["plate"]
        print("%-22s %-10s comp %4.1f %-2dch -> %5.2f ch  N=%d  k=%d  rem=%d  ERP %s" % (
            r["model"], r["freq"], p["port_composite_dbm"], p["channels"],
            p["port_per_channel_dbm"], p["design_N"], p["k"],
            p["remotes_bldg"],
            "%.1f dBm %s" % (p["erp_per_channel_dbm"],
                             "PASS" if p["erp_pass_5w"] else
                             "FAIL pad %.1f" % p.get("erp_pad_db", 0))))

if __name__ == "__main__":
    main()
