"""Brief 21 (2026-12-11): public safety building toggles.

Each toggle value changes the output the cited NFPA 1225-2022 chapter 18 way
(text quoted in scripts/pmf/ps_building.py, from the chapter 18 PDF on disk);
unknown toggles produce an open-item flag and never a defaulted value.
"""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PMF = os.path.join(ROOT, "scripts", "pmf")
if PMF not in sys.path:
    sys.path.insert(0, PMF)

from ps_building import (defaults, open_items, pathway_survivability,
                         resolve_building, signal_threshold, standby_hours,
                         summarize, TOGGLES)
from romtool.oem import expand_oem, PS_CODE_TABLE


def _b(**over):
    b = defaults()
    b.update(over)
    return b


def test_every_toggle_defaults_unknown():
    for key, spec in TOGGLES.items():
        assert spec["default"] == "unknown"
        assert "unknown" in spec["values"]
        assert spec.get("ref")
    assert defaults() == {k: "unknown" for k in TOGGLES}


def test_config_building_block_carries_the_defaults():
    cfg = json.load(open(os.path.join(ROOT, "config", "default.json"),
                         encoding="utf-8"))
    block = cfg.get("building")
    assert block, "config/default.json needs the building block"
    for key in TOGGLES:
        assert block.get(key) == "unknown"


def test_resolve_validates_values_and_follows_the_ask_pattern():
    vals, where = resolve_building({"sprinkler_status": "partial"},
                                   {"code_edition": "nfpa_1225_2022"})
    assert vals["sprinkler_status"] == "partial"
    assert where["sprinkler_status"] == "CLI"
    assert vals["code_edition"] == "nfpa_1225_2022"
    assert where["code_edition"] == "config building block"
    vals2, where2 = resolve_building()
    assert vals2 == defaults() and all("default" in s for s in where2.values())
    with pytest.raises(SystemExit):
        resolve_building({"sprinkler_status": "wet"})
    with pytest.raises(SystemExit):
        resolve_building({"bands_required": "700,cbnd"})


# --------------------------------------------------------------- pathway rule

def test_sprinklered_not_highrise_needs_no_rating_18_12_3_3():
    got = pathway_survivability(_b(sprinkler_status="full_nfpa13",
                                   high_rise="no"))
    assert got["rule"] == "18.12.3.3"
    assert got["rating"] == "none"
    assert "not be required to have a fire resistance rating" in got["quotes"]["18.12.3.3"]
    assert not got["flags"]


def test_nonsprinklered_with_2h_frame_gets_2h_18_12_3_4():
    for fr in ("2h_plus", "heavy_timber"):
        got = pathway_survivability(_b(sprinkler_status="none",
                                       structural_frame_rating=fr))
        assert got["rule"] == "18.12.3.4" and got["rating"] == "2h", fr
        if fr == "heavy_timber":
            assert "heavy timber" in got["rating_why"]
        assert got["option"] and "18.12.3.4(1)" in got["option"]


def test_partial_sprinklered_under_2h_frame_gets_1h():
    got = pathway_survivability(_b(sprinkler_status="partial",
                                   structural_frame_rating="under_2h"))
    assert got["rule"] == "18.12.3.4" and got["rating"] == "1h"
    assert "1 h" in got["rating_why"]


def test_frame_needs_no_rating_when_the_frame_needs_none():
    got = pathway_survivability(_b(sprinkler_status="none",
                                   structural_frame_rating="none"))
    assert got["rule"] == "18.12.3.4" and got["rating"] == "none"
    assert "18.12.3.4(1)(3)" in got["rating_why"]


def test_high_rise_forces_18_12_3_4_even_when_sprinklered():
    got = pathway_survivability(_b(sprinkler_status="full_nfpa13",
                                   high_rise="yes",
                                   structural_frame_rating="2h_plus"))
    assert got["rule"] == "18.12.3.4" and got["rating"] == "2h"
    assert "high-rise" in got["rule_why"]
    # sprinkler unknown no longer blocks the branch once the high-rise is set
    got2 = pathway_survivability(_b(sprinkler_status="unknown", high_rise="yes",
                                    structural_frame_rating="under_2h"))
    assert got2["rule"] == "18.12.3.4" and got2["rating"] == "1h"
    assert not got2["flags"]


def test_unknown_sprinkler_or_highrise_flags_instead_of_picking():
    got = pathway_survivability(_b(sprinkler_status="unknown", high_rise="no"))
    assert got["rule"] is None and got["rating"] == "unknown"
    assert got["flags"] and "18.12.3.3" in got["flags"][0]
    got2 = pathway_survivability(_b(sprinkler_status="full_nfpa13",
                                    high_rise="unknown"))
    assert got2["rule"] is None
    assert got2["flags"] and "high_rise=unknown" in got2["flags"][0]


def test_unknown_frame_rating_flags_the_2h_vs_1h_choice():
    got = pathway_survivability(_b(sprinkler_status="none"))
    assert got["rating"] == "unknown"
    assert got["flags"] and "2 h" in got["flags"][0] and "1 h" in got["flags"][0]


# ------------------------------------------------------------------- standby

@pytest.mark.parametrize("hours,role,qty", [("12", "battery_bbu_120ah", 2),
                                            ("24", "battery_bbu_120ah", 4),
                                            ("generator_2h", "battery_bbu_45ah", 1)])
def test_standby_hours_change_the_battery_kit_the_cited_way(hours, role, qty):
    items = [{"role": "oem.remote", "qty": 2}]
    out, _ov, _notes = expand_oem(items, "adrf_fire_erces", None, None, 58000,
                                  autonomy_hours=standby_hours(
                                      _b(ahj_standby_hours=hours))[0], ps_mode=True)
    got = sum(int(it["qty"]) for it in out if it.get("oem_role") == role)
    assert got == qty, (hours, role, got)


def test_standby_18_13_2_quotes_carry_the_three_options():
    _h, flags = standby_hours(_b(ahj_standby_hours="unknown"))
    assert "12 hours of 100 percent system operation capacity" in flags[0]
    _h2, flags2 = standby_hours(_b(ahj_standby_hours="generator_2h"))
    assert "2-hour standby battery" in flags2[0]
    assert "complete system load for 12 hours" in flags2[0]


def test_ifc_2015_edition_set_24_hour_standby_and_flags_the_wording():
    h, flags = standby_hours(_b(code_edition="ifc_2015_nfpa_72_2013"))
    assert h == 24 and flags and "24 hours of standby" in flags[0]
    assert signal_threshold(_b(code_edition="ifc_2015_nfpa_72_2013"))[
        "edition_wording"].startswith("-95 dBm")
    sig = signal_threshold(_b(code_edition="ifc_2024_nfpa_1225_2022"))
    assert "DAQ 3.0" in sig["edition_wording"]


def test_unknown_standby_keeps_the_code_minimum_but_flags_it():
    h, flags = standby_hours(_b())
    assert h == 12 and flags and "confirm" in flags[0].lower()
    assert flags[0].startswith("BUILDING OPEN ITEM")


def test_standby_other_never_resolves_without_the_ahj_figure():
    h, flags = standby_hours(_b(ahj_standby_hours="other"))
    assert h is None and flags and "AHJ" in flags[0]


# ------------------------------------------------------------------- other flags

def test_unknown_toggles_produce_the_open_items_and_none_when_set():
    b = defaults()
    items = open_items(b, pathway_survivability(b), standby_hours(b))
    joined = "\n".join(items)
    for key in ("sprinkler_status", "structural_frame_rating",
                "ahj_standby_hours", "code_edition", "ahj_coverage_override",
                "below_grade", "critical_areas", "fire_alarm_interface",
                "bands_required"):
        assert key in joined, key
    assert "99 percent floor area radio coverage" in joined
    assert "95 percent floor area radio coverage" in joined
    assert "12,000 square feet" in joined  # IFC 2024 510.1 exception 4
    assert "annunciated by the fire alarm system" in joined  # 18.14.1.1
    # with everything set the pathway/standby/edition flags disappear
    b2 = _b(sprinkler_status="full_nfpa13", high_rise="no",
            structural_frame_rating="none", ahj_standby_hours="12",
            code_edition="ifc_2024_nfpa_1225_2022",
            ahj_coverage_override="code_default", below_grade="none",
            critical_areas="code_list",
            fire_alarm_interface="annunciator_via_facu",
            bands_required="700,800")
    got = open_items(b2, pathway_survivability(b2), standby_hours(b2))
    assert got == []


def test_signal_threshold_never_moves_the_tool_target():
    for ed in ("unknown", "ifc_2015_nfpa_72_2013", "ifc_2024_nfpa_1225_2022",
               "nfpa_1225_2022"):
        sig = signal_threshold(_b(code_edition=ed))
        assert sig["tool_target_dbm"] == -95.0


def test_band_toggle_accepts_a_comma_list():
    vals, _w = resolve_building({"bands_required": " 700 , 800 , b14 "})
    assert vals["bands_required"] == "700,800,b14"


def test_summary_line_names_the_resolved_state():
    got = summarize(_b(sprinkler_status="full_nfpa13", high_rise="no",
                       code_edition="ifc_2024_nfpa_1225_2022",
                       ahj_standby_hours="24"))
    assert "pathway 18.12.3.3 rating none" in got and "standby 24 h" in got


# ------------------------------------------------------- code table + ps_rom wiring

def test_ps_code_table_survivability_row_is_automated_now():
    row = next(r for r in PS_CODE_TABLE if r["topic"] == "Cable and survivability")
    assert "NOT automated" not in row["enforcement"]
    assert "18.12.3.3" in row["enforcement"] and "18.12.3.4" in row["enforcement"]


def test_ps_code_table_standby_row_names_the_toggle():
    row = next(r for r in PS_CODE_TABLE if r["topic"] == "Standby power")
    assert "ahj_standby_hours" in row["enforcement"]


def _fake_run(tmp_path, remotes=2, ant=45):
    run = {"design_N": 1, "rows": [{"N": 1, "ant_bldg": ant,
                                    "remotes_bldg": remotes, "k_fit": 22,
                                    "P_min": -95.0, "headroom_db": 2.0,
                                    "cov_confirmed": 95.0}]}
    (tmp_path / "pmf_ps_fire700.json").write_text(json.dumps(run),
                                                  encoding="utf-8")


def _run_ps_rom(tmp_path, monkeypatch, extra, bom="bom.json"):
    monkeypatch.chdir(PMF)
    monkeypatch.setattr(sys, "argv",
                        ["ps_rom.py", "--dir", str(tmp_path), "--channels", "32"]
                        + extra)
    import ps_rom
    ps_rom.main()
    doc = json.load(open(tmp_path / "ps_rom_results.json", encoding="utf-8"))
    bomdoc = json.load(open(tmp_path / bom, encoding="utf-8"))
    return doc, bomdoc


def _battery_qty(bom):
    g = next(g for g in bom["groups"] if g["pkg"] == "adrf_fire_erces")
    return sum(int(l["qty"]) for l in g["kit_lines"]
               if l.get("role") == "battery_bbu_120ah")


def _riser(bom):
    g = next(g for g in bom["groups"] if g["pkg"] == "adrf_fire_erces")
    return next(l for l in g["plate_lines"] if l["role"] == "plate_riser_coax")


def test_ps_rom_defaults_flag_every_unknown_and_size_12h(tmp_path, monkeypatch):
    _fake_run(tmp_path)
    doc, bom = _run_ps_rom(tmp_path, monkeypatch,
                           ["--bom-out", str(tmp_path / "bom.json")])
    b = doc["building"]
    assert b["values"] == defaults()
    assert all(v == "unknown" for v in b["values"].values())
    path = b["pathway_survivability"]
    assert path["rule"] is None and path["rating"] == "unknown"
    assert b["flags"] == open_items(b["values"], path, standby_hours(b["values"]))
    assert len(b["flags"]) >= 8
    assert _battery_qty(bom) == 2  # 12 h code minimum at 2 remotes
    assert "unresolved" in _riser(bom)["item"]


def test_ps_rom_24h_partial_building_changes_battery_and_riser(tmp_path,
                                                               monkeypatch):
    _fake_run(tmp_path)
    doc, bom = _run_ps_rom(tmp_path, monkeypatch,
                           ["--bom-out", str(tmp_path / "bom.json"),
                            "--standby-hours", "24", "--sprinkler", "partial",
                            "--frame-rating", "2h_plus"])
    b = doc["building"]
    assert b["standby_hours"] == 24 and b["values"]["ahj_standby_hours"] == "24"
    path = b["pathway_survivability"]
    assert path["rule"] == "18.12.3.4" and path["rating"] == "2h"
    assert "18.12.3.4" in path["quotes"]
    unresolved = [f for f in b["flags"]
                  if "sprinkler_status" in f or "structural_frame_rating" in f
                  or "ahj_standby_hours" in f]
    assert not unresolved
    assert _battery_qty(bom) == 4  # 24 h at the same 2-remote load


def test_ps_rom_riser_line_carries_the_rating_wording(tmp_path, monkeypatch):
    _fake_run(tmp_path)
    _doc, bom = _run_ps_rom(tmp_path, monkeypatch,
                            ["--bom-out", str(tmp_path / "bom.json"),
                             "--sprinkler", "partial",
                             "--frame-rating", "heavy_timber"])
    riser = _riser(bom)
    assert "2 h" in riser["item"] and "heavy timber" in riser["item"].lower()
    assert "18.12.3.4" in riser["item"]
    # the unknown branch keeps the plain wording and names the flags
    _doc2, bom2 = _run_ps_rom(tmp_path, monkeypatch,
                              ["--bom-out", str(tmp_path / "bom2.json")],
                              bom="bom2.json")
    riser2 = _riser(bom2)
    assert "unresolved" in riser2["item"]
    assert "18.12.3.4" not in riser2["item"]
