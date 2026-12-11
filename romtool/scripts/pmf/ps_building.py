"""Public safety building-characteristic toggles (brief 21, 2026-12-11).

Matt 2026-12-11: "Start with the codes that are followed, then toggles based on
building characteristics that affect design." Every toggle's allowed values and
code ref live in TOGGLES; the default is "unknown" and the ROM never picks a
building characteristic on its own. Unknown values that change the output come
back in the ROM open-item flags with the cited section text.

Verified code text (no requirement assumed; each string carries its source):
- scripts/pmf/codes/NFPA-1225-2022-Chapter-18.pdf (the Georgia OCI adoption copy)
  quoted verbatim for 18.8.3/18.8.4, 18.12.3.3, 18.12.3.4(1), 18.13.2, 18.14.1.1,
  18.14.2.1, 18.9.1/18.9.2, 18.3.1, 18.3.2, 18.3.3.2, 18.4.
- scripts/pmf/codes/ifc510_2024_sections.md (codes.iccsafe.org, IFC 2024
  section 510) for 510.1 exception 4, 510.4.1, 510.4.2.3, 510.4.2.5.
- scripts/pmf/codes_sbc_quick_reference.md (codes.iccsafe.org / IFC 2024 ch. 2)
  for the high-rise-building definition: "A building with an occupied floor
  located more than 75 feet (22 860 mm) above the lowest level of fire
  department vehicle access." and the IFC edition differences (2015 carried
  -95 dBm and 24-hour standby; 2018/2021/2024 carry DAQ 3.0 and 12 hours).
"""
import math

# Backbone pathway quotes, verbatim from the chapter 18 PDF on disk.
Q_18_12_3_3 = ("Backbone cables and backbone cable components installed in "
               "buildings that are fully protected by an automatic sprinkler "
               "system in accordance with NFPA 13 shall not be required to have "
               "a fire resistance rating.")
Q_18_12_3_4 = ("Backbone cables and backbone cable components installed in "
               "nonsprinklered buildings, in buildings that are partially "
               "protected by a sprinkler system, or in high-rise buildings shall "
               "be protected from attack by fire in accordance with one of the "
               "following: (1) Use a cable with a listed fire-resistance rating "
               "in accordance with the following: (1) Where the primary "
               "structural frame of a building is required to have a "
               "fire-resistance rating of 2 hours or more or is classified as "
               "heavy timber construction, the minimum fire-resistance rating "
               "shall be 2 hours. (2) Where the primary structural frame of a "
               "building is required to have a fire-resistance rating of less "
               "than 2 hours, the minimum fire resistance rating shall be 1 "
               "hour. (3) Where the primary structural frame of a building does "
               "not require a fire-resistance rating, a fire resistance rating "
               "shall not be required. (2) A protected enclosure or area shall "
               "have a fire-resistance rating in accordance with the following: "
               "...")
Q_18_13_2 = ("The secondary power source shall consist of one of the "
             "following: (1) A storage battery dedicated to the system with 12 "
             "hours of 100 percent system operation capacity (2) An alternative "
             "power source of 12 hours at 100 percent system operation capacity "
             "as approved by the AHJ (3) A 2-hour standby battery and connection "
             "to the facility generator power system, providing the facility "
             "generator power system can support the complete system load for "
             "12 hours")
Q_18_14_1_1 = ("The system shall include automatic supervisory signals for "
               "malfunctions of the in-building emergency responder "
               "communications enhancement system that are annunciated by the "
               "fire alarm system in accordance with NFPA 72.")
Q_18_14_2_1 = ("A dedicated annunciator shall be provided within the fire "
               "command center to annunciate the status of all RF-emitting "
               "devices and active system component locations.")
Q_18_8_3 = ("Critical areas, including fire command centers, fire pump rooms, "
            "exit stairs, exit passageways, elevators, elevator lobbies, "
            "standpipe cabinets, sprinkler sectional valve locations, and other "
            "areas deemed critical by the AHJ, shall be provided with 99 "
            "percent floor area radio coverage.")
Q_18_8_4 = "General building areas shall be provided with 95 percent floor area radio coverage."
Q_18_9_1 = "A minimum downlink signal shall be sufficient to provide a minimum of DAQ 3.0 for voice communications"
Q_IFC_510_1_EXC4 = ("one-story buildings not exceeding 12,000 square feet "
                    "(1115 m2) with no below-ground area(s)")
Q_IFC_510_4_2_5 = ("Monitored by a listed fire alarm control unit, or where "
                   "approved an audible signal at a constantly attended on-site "
                   "location.")

TOGGLES = {
    "sprinkler_status": {
        "values": ["unknown", "full_nfpa13", "partial", "none"],
        "default": "unknown",
        "ref": "NFPA 1225-2022 18.12.3.3 and 18.12.3.4 (chapter 18 PDF on disk)",
        "change": "backbone pathway fire-resistance rating: 18.12.3.3 (no rating) "
                  "vs 18.12.3.4 (rated cable or protected enclosure)"},
    "high_rise": {
        "values": ["unknown", "yes", "no"],
        "default": "unknown",
        "ref": "NFPA 1225-2022 18.12.3.4 ('or in high-rise buildings'); "
               "high-rise building definition, IFC 2024 chapter 2: 'A building "
               "with an occupied floor located more than 75 feet (22 860 mm) "
               "above the lowest level of fire department vehicle access.'",
        "change": "forces the 18.12.3.4 pathway protection even in a fully "
                  "sprinklered building"},
    "structural_frame_rating": {
        "values": ["unknown", "2h_plus", "heavy_timber", "under_2h", "none"],
        "default": "unknown",
        "ref": "NFPA 1225-2022 18.12.3.4(1)(1)-(3); A.18.12.3.4: the frame rating "
               "is the adopted building code's primary structural frame "
               "(under NFPA 5000, the structural columns)",
        "change": "picks the 2 h / 1 h / no rating for the rated pathway "
                  "(cable option (1) or protected enclosure option (2))"},
    "code_edition": {
        "values": ["unknown", "ifc_2024_nfpa_1225_2022", "ifc_2021_nfpa_1221_2019",
                   "ifc_2018_nfpa_1221_2016", "ifc_2015_nfpa_72_2013",
                   "nfpa_1225_2022", "local"],
        "default": "unknown",
        "ref": "IFC 510.4.2 references the adopted NFPA standard (ifc510_2024 "
               "extract on disk: 2024 references NFPA 1225-2022); edition "
               "differences per the SBC Quick Code Reference (2015 carries "
               "-95 dBm and 24-hour standby; 2018/2021/2024 carry DAQ 3.0 and "
               "12 hours)",
        "change": "signal-threshold wording (-95 dBm vs DAQ 3.0) and the "
                  "edition-side standby figure; the tool coverage threshold "
                  "stays -95 dBm per owner direction 2026-11-26"},
    "ahj_standby_hours": {
        "values": ["unknown", "12", "24", "generator_2h", "other"],
        "default": "unknown",
        "ref": "NFPA 1225-2022 18.13.2 (verbatim in Q_18_13_2); IFC 510.4.2.3",
        "change": "battery Ah sizing (oem battery rule): 12 h code minimum, "
                  "24 h owner option, generator_2h sizes a 2 h battery and "
                  "opens the generator item"},
    "ahj_coverage_override": {
        "values": ["unknown", "code_default", "custom"],
        "default": "unknown",
        "ref": "NFPA 1225-2022 18.8.3/18.8.4 (99 percent critical / 95 percent "
               "general); IFC 510.4.1; AHJ technical criteria 18.15",
        "change": "the coverage targets the design plates run against "
                  "(passed per run; the toggle records the AHJ figure)"},
    "below_grade": {
        "values": ["unknown", "none", "has"],
        "default": "unknown",
        "ref": "IFC 2024 510.1 exception 4 ('" + Q_IFC_510_1_EXC4 + "')",
        "change": "ERCES applicability: the one-story <= 12,000 sq ft exception "
                  "does not apply when below-ground areas exist"},
    "critical_areas": {
        "values": ["unknown", "code_list", "ahj_list_plus"],
        "default": "unknown",
        "ref": "NFPA 1225-2022 18.8.3 (verbatim in Q_18_8_3); the fire command "
               "center also drives the dedicated annunciator 18.14.2.1",
        "change": "which rooms the 99 percent coverage plate must hold, and "
                  "where the annunciator lands"},
    "fire_alarm_interface": {
        "values": ["unknown", "annunciator_via_facu", "audible_attended_approved"],
        "default": "unknown",
        "ref": "NFPA 1225-2022 18.14.1.1 (verbatim in Q_18_14_1_1); IFC 2024 "
               "510.4.2.5 ('" + Q_IFC_510_4_2_5 + "')",
        "change": "how supervisory signals land (fire alarm system wiring vs "
                  "the IFC audible alternate); annunciator wiring parts"},
    "bands_required": {
        "values": ["unknown", "vhf", "uhf", "700", "800", "b14"],
        "default": "unknown",
        "ref": "NFPA 1225-2022 18.11 (assigned frequencies and modulation "
               "technologies; AHJ technical criteria 18.15); the band set is "
               "also the explicit channels entry on every run",
        "change": "band-pass filters, packages and channel counts (b14 accepts "
                  "a comma list, e.g. '700,800,b14')"},
}

BAND_TOKENS = {"vhf", "uhf", "700", "800", "b14"}


def defaults():
    """Every toggle at its 'unknown' default."""
    return {k: v["default"] for k, v in TOGGLES.items()}


def _norm(key, value):
    value = str(value).strip()
    if key == "bands_required" and value != "unknown":
        toks = [t.strip() for t in value.split(",") if t.strip()]
        for t in toks:
            if t not in BAND_TOKENS:
                raise SystemExit("building toggle 'bands_required' value '%s' not "
                                 "in %s" % (value, sorted(BAND_TOKENS)))
        return ",".join(toks)
    if value not in TOGGLES[key]["values"]:
        raise SystemExit("building toggle '%s' value '%s' not in %s"
                         % (key, value, TOGGLES[key]["values"]))
    return value


def resolve_building(overrides=None, config_block=None):
    """Follows the ps_profiles.resolve pattern: CLI overrides win, then the
    config building block, then the toggle default ('unknown'). Provenance
    names the source of every value."""
    values, where = {}, {}
    for key, spec in TOGGLES.items():
        v = None
        src = "toggle default (unknown)"
        if overrides and overrides.get(key) is not None:
            v, src = overrides[key], "CLI"
        elif config_block and config_block.get(key) is not None:
            v, src = config_block[key], "config building block"
        if v is None:
            v = spec["default"]
            if key == "bands_required":
                src = "unknown default"
        values[key] = _norm(key, v)
        where[key] = src
    return values, where


def pathway_survivability(b):
    """Sprinkler status + high-rise + structural frame rating -> the backbone
    pathway requirement. Refs quote the chapter 18 PDF on disk."""
    flags = []
    spr, hr, fr = b["sprinkler_status"], b["high_rise"], b["structural_frame_rating"]
    if hr == "yes":
        rule = "18.12.3.4"
        why = ("high-rise building: 18.12.3.4 covers 'or in high-rise buildings' "
               "regardless of sprinkler status")
    elif spr == "full_nfpa13" and hr == "no":
        rule = "18.12.3.3"
        why = ("fully protected by an automatic sprinkler system per NFPA 13 and "
               "not high-rise: 18.12.3.3 applies")
    elif spr == "full_nfpa13":
        rule = None
        why = ("sprinkler status full but high-rise status unknown: 18.12.3.4 "
               "applies to high-rise buildings sprinklered or not, so the "
               "backbone rule cannot branch")
        flags.append(OPEN_ITEM_PREFIX + " sprinkler_status=full but high_rise=unknown "
                     "(allowed yes/no): NFPA 1225 18.12.3.4 covers high-rise "
                     "buildings even when fully sprinklered, so 18.12.3.3 cannot "
                     "be applied until the high-rise status is set. Q: \"%s\""
                     % Q_18_12_3_3)
    elif spr in ("partial", "none"):
        rule = "18.12.3.4"
        why = ("nonsprinklered or partially sprinklered building: 18.12.3.4 "
               "applies ('in nonsprinklered buildings, in buildings that are "
               "partially protected by a sprinkler system')")
    else:  # sprinkler unknown
        rule = None
        why = ("sprinkler status unknown: the backbone rule cannot branch "
               "between 18.12.3.3 (fully sprinklered) and 18.12.3.4 "
               "(nonsprinklered / partial / high-rise)")
        flags.append(OPEN_ITEM_PREFIX + " sprinkler_status=unknown "
                     "(allowed full_nfpa13/partial/none): set whether the building "
                     "is fully protected by an automatic sprinkler system per "
                     "NFPA 13. Q 18.12.3.3: \"%s\"; Q 18.12.3.4: \"%s\""
                     % (Q_18_12_3_3, Q_18_12_3_4[:120] + "..."))

    def _frame_unknown_flag():
        # the rated pathway needs the frame to pick 2 h (frame 2 h or more or
        # heavy timber) vs 1 h (under 2 h) vs no rating (frame needs none)
        return (OPEN_ITEM_PREFIX + " structural_frame_rating=unknown "
                "(allowed 2h_plus/heavy_timber/under_2h/none): the rated "
                "pathway cannot pick 2 h (frame 2 h or more or heavy timber) "
                "vs 1 h (frame under 2 h) vs no rating (frame needs none). "
                "Q 18.12.3.4(1): \"%s\"" % Q_18_12_3_4)

    if rule == "18.12.3.3":
        rating = "none"
        rating_why = ("no fire-resistance rating required (18.12.3.3); plenum/riser "
                      "cable per NFPA 70 still applies (18.12.3.1)")
    elif rule == "18.12.3.4":
        rating, rating_why = {
            "2h_plus": ("2h", "the primary structural frame is rated 2 h or more: "
                              "minimum 2 h rating (18.12.3.4(1)(1))"),
            "heavy_timber": ("2h", "heavy timber construction: minimum 2 h rating "
                                   "(18.12.3.4(1)(1))"),
            "under_2h": ("1h", "the primary structural frame is rated under 2 h: "
                               "minimum 1 h rating (18.12.3.4(1)(2))"),
            "none": ("none", "the primary structural frame requires no rating: "
                             "a fire-resistance rating is not required "
                             "(18.12.3.4(1)(3))"),
        }.get(fr, ("unknown", "structural frame rating unknown"))
        if rating == "unknown":
            flags.append(_frame_unknown_flag())
    elif rule is None and fr == "unknown":
        # the rule branch itself is unresolved, so the frame rating will be
        # needed the moment the sprinkler/high-rise status is set
        flags.append(_frame_unknown_flag())
        rating, rating_why = "unknown", ("backbone rule unresolved: see the "
                                         "sprinkler/high-rise flags")
    else:
        rating, rating_why = "unknown", ("backbone rule unresolved: see the "
                                         "sprinkler/high-rise flags")
    cites = {"18.12.3.3": Q_18_12_3_3, "18.12.3.4": Q_18_12_3_4} if rule else \
            {"18.12.3.3": Q_18_12_3_3, "18.12.3.4": Q_18_12_3_4}
    return {"rule": rule, "rule_why": why,
            "rating": rating,
            "option": ("listed fire-resistance-rated cable (18.12.3.4(1); the "
                       "industry product form is CI-listed coax) or a protected "
                       "enclosure at the same rating (18.12.3.4(2))")
                      if rating in ("1h", "2h") else None,
            "rating_why": rating_why,
            "quotes": cites, "flags": flags}


def standby_hours(b):
    """Battery autonomy hours from the AHJ standby toggle plus the edition.
    Returns (hours_or_None, flags). When unknown the tool still sizes at the
    12 h code minimum (owner decision recorded in public_safety.md) and the
    flag says to confirm - the toggle value itself stays unknown."""
    v, ed = b["ahj_standby_hours"], b["code_edition"]
    if v == "unknown":
        if ed == "ifc_2015_nfpa_72_2013":
            return 24, [OPEN_ITEM_PREFIX + " ahj_standby_hours=unknown with the "
                        "IFC 2015 edition: the 2015 IFC 510.4.2.3 wording required "
                        "24 hours of standby (SBC Quick Code Reference, 2015 "
                        "column '24 Hours'); the 2018/2021/2024 wording and NFPA "
                        "1225 18.13.2 carry 12 hours; confirm the adopted edition"]
        return 12, [OPEN_ITEM_PREFIX + " ahj_standby_hours=unknown "
                    "(allowed 12/24/generator_2h/other): the battery sizes at the "
                    "12 h code minimum and must be confirmed with the AHJ. "
                    "Q 18.13.2: \"%s\"" % Q_18_13_2]
    if v == "generator_2h":
        return 2, [OPEN_ITEM_PREFIX + " ahj_standby_hours=generator_2h: the "
                   "18.13.2(3) alternate is \"A 2-hour standby battery and "
                   "connection to the facility generator power system, providing "
                   "the facility generator power system can support the complete "
                   "system load for 12 hours\"; the battery sizes to 2 h and the "
                   "generator adequacy is an open design item"]
    if v == "other":
        return None, [OPEN_ITEM_PREFIX + " ahj_standby_hours=other: enter the AHJ "
                      "hours; the battery line sizes at the 12 h code minimum and "
                      "is not to be trusted until the AHJ figure is set"]
    return int(v), []


def signal_threshold(b):
    """Edition wording around the signal threshold. The tool's own dBm target
    is untouched (owner rule 2026-11-26: -95 dBm stands regardless of DAQ
    wording; SINR checked separately)."""
    ed = b["code_edition"]
    out = {"tool_target_dbm": -95.0,
           "owner_rule": "2026-11-26: -95 dBm stands regardless of DAQ wording"}
    if ed in ("ifc_2015_nfpa_72_2013", "ifc_2021_nfpa_1221_2019"):
        out.update({"edition_wording": "-95 dBm and DAQ 3.0 (IFC 2015 and 2021 "
                    "wording per the SBC Quick Code Reference)", "flag": None})
    elif ed == "ifc_2018_nfpa_1221_2016":
        out.update({"edition_wording": "DAQ 3.0 (IFC 2018 wording per the SBC "
                    "Quick Code Reference; the -95 dBm figure is in the 2015 and "
                    "2021 wording)", "flag": None})
    elif ed in ("ifc_2024_nfpa_1225_2022", "nfpa_1225_2022"):
        out.update({"edition_wording": "DAQ 3.0 (IFC 2024 510.4.1.1: 'not less "
                    "than Delivered Audio Quality (DAQ) of 3.0'; no dBm figure in "
                    "the 2024 text; NFPA 1225 18.9.1/18.9.2 same)", "flag": None})
    elif ed == "local":
        out.update({"edition_wording": "local code: read the adopted text before "
                    "quoting",
                    "flag": OPEN_ITEM_PREFIX + " code_edition=local: read the "
                    "adopted code text for this jurisdiction before the ROM "
                    "relies on it"})
    else:  # unknown
        out.update({"edition_wording": "DAQ 3.0 assumed per NFPA 1225 18.9.1 "
                    "('%s...'/18.9.2) and IFC 2024 510.4.1.1; the -95 dBm figure "
                    "appears only in the IFC 2015 and 2021 wording" % Q_18_9_1,
                    "flag": OPEN_ITEM_PREFIX + " code_edition=unknown "
                    "(allowed ifc_2024_nfpa_1225_2022, ifc_2021, ifc_2018, "
                    "ifc_2015, nfpa_1225_2022, local): confirm the adopted "
                    "edition; the 2015/2021 wording carries -95 dBm and the 2015 "
                    "edition sets 24 h standby"})
    return out


def open_items(b, pathway=None, standby=None):
    """The ROM open items: every unknown toggle that changes the output, with
    the cited text. Never a silently picked value."""
    items = []
    if pathway is None:
        pathway = pathway_survivability(b)
    if standby is None:
        standby = standby_hours(b)
    items.extend(pathway.get("flags", []))
    items.extend(standby[1])
    sig = signal_threshold(b)
    if sig.get("flag"):
        items.append(sig["flag"])
    if b["ahj_coverage_override"] == "unknown":
        items.append(OPEN_ITEM_PREFIX + " ahj_coverage_override=unknown "
                     "(allowed code_default/custom): the code targets are 99 "
                     "percent of critical areas and 95 percent of general areas "
                     "per floor; Q 18.8.3: \"%s\"; Q 18.8.4: \"%s\"; pass the AHJ "
                     "figure per run when it differs" % (Q_18_8_3, Q_18_8_4))
    elif b["ahj_coverage_override"] == "custom":
        items.append(OPEN_ITEM_PREFIX + " ahj_coverage_override=custom: enter "
                     "the AHJ coverage figure on the run that needs it "
                     "(IFC 510.4.2.2: the fire code official maintains the "
                     "technical criteria document)")
    if b["below_grade"] == "unknown":
        items.append(OPEN_ITEM_PREFIX + " below_grade=unknown (allowed none/has): "
                     "the IFC 2024 510.1 exception 4 applies only to buildings "
                     "'%s', so the ERCES applicability test needs the below-grade "
                     "status" % Q_IFC_510_1_EXC4)
    if b["critical_areas"] == "unknown":
        items.append(OPEN_ITEM_PREFIX + " critical_areas=unknown (allowed "
                     "code_list/ahj_list_plus): set the AHJ's critical-area list; "
                     "the code floor is Q 18.8.3: \"%s\", and the fire command "
                     "center also places the dedicated annunciator: \"%s\""
                     % (Q_18_8_3, Q_18_14_2_1))
    if b["fire_alarm_interface"] == "unknown":
        items.append(OPEN_ITEM_PREFIX + " fire_alarm_interface=unknown (allowed "
                     "annunciator_via_facu/audible_attended_approved): set how "
                     "supervisory signals annunciate; Q 18.14.1.1: \"%s\"; the IFC "
                     "510.4.2.5 alternate is '%s' where approved"
                     % (Q_18_14_1_1, Q_IFC_510_4_2_5))
    if b["bands_required"] == "unknown":
        items.append(OPEN_ITEM_PREFIX + " bands_required=unknown (allowed "
                     "vhf/uhf/700/800/b14, comma list ok): the band set drives "
                     "the band-pass filters, the packages and the explicit "
                     "channel count on every run")
    return items


OPEN_ITEM_PREFIX = "BUILDING OPEN ITEM"


def summarize(b, pathway=None, standby=None):
    """One-line summary for the run printout."""
    if pathway is None:
        pathway = pathway_survivability(b)
    if standby is None:
        standby, _f = standby_hours(b)
    return ("building | sprinkler %s | high-rise %s | frame %s | edition %s | "
            "pathway %s rating %s | standby %s h" % (
                b["sprinkler_status"], b["high_rise"],
                b["structural_frame_rating"], b["code_edition"],
                pathway["rule"], pathway["rating"],
                standby if standby is not None else "unresolved"))
