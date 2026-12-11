# Public safety codes followed, and the building toggles that change the design

Brief 21 (Matt 2026-12-11): "Start with the codes that are followed, then toggles
based on building characteristics that affect design." This file is the code
inventory (table 1) and the building-characteristic map (table 2) behind
`scripts/pmf/ps_building.py` and the public safety ROM run.

Sources, all read before any requirement was recorded (standing rule: never
assume a code requirement):

- `codes/NFPA-1225-2022-Chapter-18.pdf` (the Georgia OCI adoption copy of the
  NFPA 1225-2022 chapter 18 ERCES chapter) - quoted verbatim in table 1.
- `codes/ifc510_2024_sections.md` - IFC 2024 section 510, read verbatim from
  codes.iccsafe.org on 2026-11-26.
- `codes/nfpa1225_ch18_key_sections.md` - the chapter 18 extracts in text form.
- `codes_sbc_quick_reference.md` - the Safer Buildings Coalition Quick Code
  Reference (August 2026), the IFC 2015/2018/2021/2024 and NFPA 72/1221/1225
  side-by-side on disk.
- codes.iccsafe.org, IFC 2024 chapter 2 definitions, fetched 2026-12-11 for the
  high-rise building definition.
- ecfr.gov, 47 CFR 90.219 (current), fetched 2026-12-11 for the FCC Part 90
  signal booster rules.

Where a requirement rests only on a secondary source (the SBC table, the
ifc510 extract) it says so. Where nothing cited could be found: **UNVERIFIED**,
and the tool does not implement it.

## Table 1: codes followed (inventory)

Status column: what the ROM tool does, on HEAD 0d9d959 with the brief 21 edits
in place. `automated` = the tool produces or checks it. `datasheet` = enforced
on part selection by the OEM data sheets on file. `manual` = estimator or
commissioning step the ROM flags and records. file:line references are this
repo's PS layer.

| Code + edition | Section | Requirement (quoted) | What the ROM tool does now | Status |
| --- | --- | --- | --- | --- |
| NFPA 1225-2022 (local PDF) | 18.8.3 | "Critical areas, including fire command centers, fire pump rooms, exit stairs, exit passageways, elevators, elevator lobbies, standpipe cabinets, sprinkler sectional valve locations, and other areas deemed critical by the AHJ, shall be provided with 99 percent floor area radio coverage." | Coverage plates run against the 99 percent critical-area target; the critical-area list is the critical_areas building toggle, flagged when unset (`ps_building.py:73` TOGGLES; `ps_rom.py:169`) | automated (targets) / manual (AHJ list) |
| NFPA 1225-2022 | 18.8.4 | "General building areas shall be provided with 95 percent floor area radio coverage." | General-area 95 percent target on the same plates | automated (targets) |
| IFC 2024 510.4.1 (codes.iccsafe.org extract) | 510.4.1 | "signal strength measurements in 95 percent of all areas and 99 percent of areas designated as critical areas by the fire code official on each floor" | Same targets; the 2024 IFC references NFPA 1225-2022 for design (510.4.2) | automated (targets) |
| IFC 2024 and NFPA 1225 | 510.4.1.1 / 18.9, 18.9.1, 18.9.2 | DAQ 3.0 downlink and uplink; NFPA 1225 18.9.1 quote: "A minimum downlink signal shall be sufficient to provide a minimum of DAQ 3.0 for voice communications"; the 2024 IFC has no dBm figure | Link-budget side; the grid checks SINR separately. The -95 dBm tool target is the owner decision (2026-11-26) and stands regardless of DAQ wording | design side, recorded |
| IFC 2015/2021 (SBC table, on disk) | 510.4.1.1 | the -95 dBm figure "appears only in the IFC 2015 and 2021 editions" (SBC Quick Code Reference) | code_edition building toggle records the wording and flags when the edition is unknown (`oem.py:234` PS_CODE_TABLE row; `ps_building.py:326` signal_threshold) | automated (annotation, no threshold change) |
| NFPA 1225-2022 | 18.12.1.3 | "All repeaters, transmitters, receivers, signal-booster components, remote annunciators and operational consoles, power supplies, and battery charging system components shall be listed and labeled in accordance with UL 2524" | PS package parts carry UL 2524 listing from data sheets (oem_specs.json limits.ul_listing); enforced on selection | datasheet |
| IFC 2021/2024 510.4 | 510.4 | "Equipment required to provide the in-building ERCES shall be listed in accordance with UL 2524." | Same as above | datasheet |
| NFPA 1225-2022 | 18.3.1.2 | "All repeater, transmitter, receiver, signal booster components, optical-to-RF and RF-to-optical converters, and external filters shall be contained in a NEMA 4- or NEMA 4X-type enclosure(s)." | Enclosure ratings carried on part data sheets (for example the NEMA 4 head end variant ADXV-H-NMS-AC-N4 in the price list precedent) | datasheet |
| NFPA 1225-2022 | 18.3.1.1 | "Battery systems used for the emergency power source shall be contained in a NEMA 3R or higher-rated cabinet." | Battery data sheets carry the rating; BOM notes it | datasheet |
| NFPA 1225-2022 | 18.3.2, 18.3.2.1, 18.3.2.2 | "Signal boosters used in emergency responder communications enhancement systems shall have built-in oscillation detection and control circuitry to reduce gain and maintain operation."; supervisory signal on detection; shutdown permitted when uncorrectable | Selected parts carry oscillation management per data sheets; verified at commissioning; PS_CODE_TABLE row records it | datasheet + manual |
| NFPA 1225-2022 | 18.3.3.2 | "If a donor antenna exists, isolation shall be maintained between the donor antenna and all inside antennas to a minimum of 20 dB above system gain." | Isolation check is a commissioning/cross-building item (ps_compliance.py:115 cross-building rule); recorded in the ROM notes | manual (commissioning) |
| NFPA 1225-2022 | 18.13.2 | "The secondary power source shall consist of one of the following: (1) A storage battery dedicated to the system with 12 hours of 100 percent system operation capacity (2) An alternative power source of 12 hours at 100 percent system operation capacity as approved by the AHJ (3) A 2-hour standby battery and connection to the facility generator power system, providing the facility generator power system can support the complete system load for 12 hours" | Battery sized by the tool: Ah = load x hours / vendor sizing constant (oem.py:311-339); autonomy from the ahj_standby_hours building toggle (12 code minimum default, 24 owner option, generator_2h sizes 2 h and opens the generator item; unknown flags, never picked) (ps_building.py:285 standby_hours) | automated |
| IFC 2024 510.4.2.3 | 510.4.2.3 | "The standby power supply shall operate the system at 100-percent system capacity for not less than 12 hours" (dedicated batteries, or 2 h batteries plus the facility generator per Section 1203) | Same battery sizing; IFC 2015 wording required 24 h (SBC table) and the edition toggle carries it | automated |
| NFPA 1225-2022 | 18.12.3.3 | "Backbone cables and backbone cable components installed in buildings that are fully protected by an automatic sprinkler system in accordance with NFPA 13 shall not be required to have a fire resistance rating." | NEW brief 21: pathway_survivability picks 18.12.3.3 (no rating) when the building is fully sprinklered per NFPA 13 and not high-rise; the BOM riser line carries the wording (ps_building.py:198; ps_rom.py:61 _riser_item) | automated (brief 21) |
| NFPA 1225-2022 | 18.12.3.4 | "Backbone cables ... installed in nonsprinklered buildings, in buildings that are partially protected by a sprinkler system, or in high-rise buildings shall be protected from attack by fire in accordance with one of the following: (1) Use a cable with a listed fire-resistance rating ... (1) Where the primary structural frame ... 2 hours or more or is classified as heavy timber ... 2 hours. (2) ... less than 2 hours ... 1 hour. (3) ... does not require a fire-resistance rating, a fire resistance rating shall not be required. (2) A protected enclosure or area ..." (2 h / 1 h / none in the same pattern) | NEW brief 21: sprinkler status + high_rise + structural_frame_rating toggles drive the 2 h / 1 h / none rating for the cable or protected-enclosure option; unknown toggles are ROM open-item flags (ps_building.py:198 pathway_survivability; ps_rom.py:169; tests test_ps_building_toggles.py) | automated (brief 21) |
| NFPA 1225-2022 | 18.12.3.5, 18.12.3.6 | connections into a fire-resistant enclosure: "The connection between the backbone cable and the distribution antenna cables shall be made within an enclosure or protected area" and fire-stopped to the equivalent rating; 18.12.3.6 exception when both backbone and components are rated | Recorded in the pathway block notes; enclosure-detail step stays with design | manual (recorded) |
| NFPA 1225-2022 / NEC | 18.12.3.1, 18.12.3.2 | "All cables shall be installed in accordance with Chapters 7 and 8 of NFPA 70."; mechanical protection per Article 820 | Coax parts carry plenum/riser ratings from data sheets; NEC compliance is the installer's | datasheet + manual |
| NFPA 1225-2022 | 18.4, 18.4.1-18.4.4 | "The donor antenna coaxial cable(s) shall be protected by antenna discharge units in accordance with Article 820 of NFPA 70."; units "listed to UL 497C"; each donor coax gets one; antenna, mast and units grounded per Article 820 | Arrestor parts in the kits (arrestor_ps, IS-50NX-C2 class per oem_specs.json) | datasheet |
| NFPA 1225-2022 / NFPA 72 | 18.14.1, 18.14.1.1 | "The system shall include automatic supervisory signals for malfunctions of the in-building emergency responder communications enhancement system that are annunciated by the fire alarm system in accordance with NFPA 72." | fire_alarm_interface building toggle records the path (FACU vs the IFC 510.4.2.5 audible alternate) and flags when unset; 18.14.1.2 supervisory list carried in the monitoring PS_CODE_TABLE row | toggle + manual wiring |
| NFPA 1225-2022 | 18.14.2.1 | "A dedicated annunciator shall be provided within the fire command center to annunciate the status of all RF-emitting devices and active system component locations." | Annunciator part included by every PS package (annunciator site part, oem_specs.json); critical_areas toggle notes the fire command center placement | datasheet (part) / toggle |
| NFPA 1225-2022 | 18.7.1, 18.7.2, 18.6.1 | "Plans, including, but not limited to, specifications, link budget, and other information required by the AHJ and frequency license holder(s), shall be submitted for approval prior to installation."; written license-holder authorization on initial install and before activation | Process items in the ROM notes and the code tables emitted with every PS BOM (oem.py:264 Approvals row) | manual (process) |
| NFPA 1225-2022 | 18.2.1 | AHJ and license-holder approval of the system and RF-emitting devices prior to installation (quoted in the chapter PDF annex per 18.2) | Same process notes | manual (process) |
| NFPA 1225-2022 | 18.5, 20.3.10, 20.3.10.1 | "Systems that are used to comply with the requirements of Chapter 18 shall be tested in accordance with 20.3.10 and 20.3.10.1" (initial, acceptance; then annual and 5-year per the IFC 510.6.1 row in the SBC table) | Process notes | manual (process) |
| NFPA 1225-2022 | 18.2, 3.3.115 | Personnel: FCC GROL plus approved in-building training or demonstrated skills to the fire code official (IFC 510.5.3 wording) | Process note | manual (process) |
| NFPA 1225-2022 | 18.3.4 | "In-building emergency responder communication enhancement systems shall be designed to minimize the near-far effect." (18.3.4.1); density to address reduced gain (18.3.4.2) | Uplink near-far pair test, AGC starvation model, near levers and density solve in ps_ul.py:272-385 | automated |
| NFPA 1225-2022 | 18.9.3, 18.6 | Uplink noise coordination with license holders ("If the design of the in..."); no interference | Uplink noise plate and squelch design in ps_ul.py; coordination stays with the license holder | automated (plate) + manual |
| NFPA 1225-2022 | 18.3.3.1 | Donor antenna permanently affixed or on an approved movable sled with the sign | ROM note | manual |
| NFPA 1225-2022 | 18.15 | AHJ technical criteria document (frequencies, delay, and so on) | AHJ profiles (ps_ahj_profiles.json via ps_profiles.resolve) carry per-jurisdiction thresholds; the AHJ document itself is a per-site input | automated (profiles) + manual |
| IFC 2024 chapter 2 (codes.iccsafe.org, fetched 2026-12-11) | 202 (definitions) | "HIGH-RISE BUILDING. A building with an occupied floor located more than 75 feet (22 860 mm) above the lowest level of fire department vehicle access." | high_rise building toggle (ps_building.py TOGGLES); the tool does not compute the 75 ft test - the estimator enters yes/no/unknown, unknown flags | toggle (manual entry) |
| IFC 2024 510.1 exception 4 (extract on disk) | 510.1 Exc. 4 | "one-story buildings not exceeding 12,000 square feet (1115 m2) with no below-ground area(s)" | below_grade building toggle; ERCES applicability note, flagged when unset | toggle (note) |
| FCC 47 CFR 90.219 (ecfr.gov current, fetched 2026-12-11) | 90.219(a) | "A signal booster is deemed to be a Class A signal booster if none of its passbands exceed 75 kHz. A signal booster is deemed to be a Class B signal booster if it has a passband that exceeds 75 kHz." | OEM hardware rows carry the AGC behavior; the compliance plate prints class B registration text | automated (plate) |
| FCC 47 CFR 90.219 | 90.219(d)(3)(i) | "signal boosters must be deployed such that the radiated power of each retransmitted channel ... does not exceed 5 Watts effective radiated power (ERP)" | ERP-per-channel check at 37 dBm in ps_compliance.py:87-94 and per-row ERP in the ROM plates | automated |
| FCC 47 CFR 90.219 | 90.219(d)(5), (e)(5) | "Class B signal booster installations must be registered in the FCC signal booster database"; Class A or Class B device label | Registration recorded as an equipment-list step in the compliance plate (ps_compliance.py:122) | manual (recorded) |
| FCC 47 CFR 90.219 | 90.219(e)(2), (d)(6) | "The noise figure of a signal booster must not exceed 9 dB"; noise ERP -43 dBm/10 kHz in band, -70 dBm at 1 MHz out | NF check against the vendor NF (ps_compliance.py:95-97); quiescent noise plates (ps_compliance.py:98-102), squelch design in ps_ul | automated |
| IFC 2018 (SBC table only - primary 2018 text not re-read) | 510.4.1.1, 510.4.2.3 | 2018 wording: DAQ 3.0 (SBC row); 12 hours standby; references NFPA 1221-2016 | code_edition toggle value ifc_2018_nfpa_1221_2016 exists; edition-specific 2018 behavior beyond the SBC rows is UNVERIFIED | toggle (SBC-sourced) |
| IFC 2021 (SBC table) | 510.4.1.1, 510.4 | "-95 dBm & DAQ 3.0" (SBC row); UL 2524 listing from 2021; NFPA 1221-2019 reference | code_edition toggle value ifc_2021_nfpa_1221_2019; -95 dBm wording flag | toggle (SBC-sourced) |
| NFPA 1 | 11.10.2/11.10.4 (per public_safety.md) | approved ERCES required where radio strength cannot be maintained; UL 2524 components | Applies when the adopted base is NFPA 1 rather than the IFC; local reading stays per jurisdiction | not implemented (local) |

IFC 2018 vs 2021 vs 2024 differences worth carrying (from the SBC table on
disk; re-read the primary text per jurisdiction before quoting it in a letter):

- Referenced standards shift: 2018 references NFPA 72-2016 and NFPA 1221-2016;
  2021 references NFPA 72-2019 and NFPA 1221-2019; 2024 references NFPA 72-2022
  and NFPA 1225-2022.
- Signal strength: 2015 carries -95 dBm; 2018 carries DAQ 3.0 per the SBC row;
  2021 carries -95 dBm and DAQ 3.0; 2024 carries DAQ 3.0 only.
- 99 percent critical areas: not addressed in the IFC 2015/2018 510 text; in
  the IFC 2021/2024 510.4.1.
- Standby: IFC 2015 required 24 hours; 2018/2021/2024 require 12 hours (or the
  2 h battery plus generator alternative).
- Equipment listing: UL 2524 from the 2021 IFC onward.
- Backbone/riser and plenum requirements: undefined in 2015/2018 IFC 510; from
  2018 they come through the referenced NFPA standard (2024 = NFPA 1225-2022).

Known per-jurisdiction nuance: state amendments change the high-rise definition
(for example the Washington 2024 state code adds an occupied-roof clause), so
the estimator reads the adopted edition; the tool carries the IFC 2024 base
wording above.

## UNVERIFIED items

- NFPA 1221-2019 / NFPA 1221-2016 / NFPA 72-2013 section-level requirements
  (the pre-2024 referenced standards): carried only through the SBC table on
  disk. The tool implements none of their text directly.
- IFC 2018 primary text: the DAQ-3.0-only 2018 wording rests on the SBC row.
- The IBC 2024 high-rise definition text and its occupied-roof change: the
  fetch used here was the IFC 2024 chapter 2 definition; a per-state adopted
  edition must be read before relying on the 75 ft test.
- NFPA 5000 primary-structural-frame rating tables: only the A.18.12.3.4
  statement ("The fire-resistance rating for the primary structural frame
  under NFPA 5000 is established by the required rating for structural
  columns") is quoted; the frame rating itself is an estimator entry.
- Per-state ERCES adoption status per jurisdiction: not researched in this
  brief (the tool asks the estimator through the toggles).

## Table 2: building characteristics that change the design or BOM

Every row is a `building` toggle in `scripts/pmf/ps_building.py` (TOGGLES,
`ps_building.py:73`), carried as a `building` block in `config/default.json`
and overrideable per run on ps_rom. Allowed values are exact tokens; the
default is `unknown` and the ROM output flags every unknown that changes the
result - never a picked value.

| Toggle (allowed values) | What it changes | Cited section | Wired where |
| --- | --- | --- | --- |
| sprinkler_status (unknown, full_nfpa13, partial, none) | backbone pathway rule: 18.12.3.3 (no rating) vs 18.12.3.4 (rated cable or protected enclosure); BOM riser line wording | NFPA 1225 18.12.3.3 / 18.12.3.4 (PDF on disk) | ps_building.py:198; ps_rom.py:61 _riser_item; ps_rom --sprinkler |
| high_rise (unknown, yes, no) | forces 18.12.3.4 pathway protection even when fully sprinklered; drives the flag pair with sprinkler status | NFPA 1225 18.12.3.4 ("or in high-rise buildings"); definition IFC 2024 ch. 2 | ps_building.py:198; ps_rom --high-rise |
| structural_frame_rating (unknown, 2h_plus, heavy_timber, under_2h, none) | the rating: 2 h when the frame is rated 2 h or more or heavy timber; 1 h when under 2 h; none when the frame needs none | NFPA 1225 18.12.3.4(1)(1)-(3); A.18.12.3.4 (frame rating = the building code's primary structural frame; under NFPA 5000, the columns) | ps_building.py:198; ps_rom --frame-rating |
| code_edition (unknown, ifc_2024_nfpa_1225_2022, ifc_2021_nfpa_1221_2019, ifc_2018_nfpa_1221_2016, ifc_2015_nfpa_72_2013, nfpa_1225_2022, local) | signal-threshold wording (-95 dBm in the 2015/2021 editions, DAQ 3.0 in 2018/2024 and NFPA 1225) and the edition-side standby figure (IFC 2015 = 24 h); the tool's -95 dBm working target does not move (owner rule 2026-11-26) | IFC 510.4.2 references the adopted NFPA standard; SBC Quick Code Reference rows | ps_building.py:326 signal_threshold; ps_rom --code-edition |
| ahj_standby_hours (unknown, 12, 24, generator_2h, other) | battery Ah sizing (12 h code minimum, 24 h owner option, 2 h battery when the generator alternate is set, generator adequacy an open item) | NFPA 1225 18.13.2 (three options quoted in table 1); IFC 510.4.2.3 | ps_building.py:285 standby_hours; oem.py:311-339 battery rule; ps_rom --standby-hours |
| ahj_coverage_override (unknown, code_default, custom) | the coverage targets the plates run against (99 critical / 95 general is the code default; an AHJ figure is passed per run) | NFPA 1225 18.8.3/18.8.4; IFC 510.4.1; 18.15 technical criteria | ps_building.py:352 open_items; coverage targets are per-run entries |
| below_grade (unknown, none, has) | ERCES applicability: the one-story <= 12,000 sq ft exception needs no below-ground areas | IFC 2024 510.1 exception 4 | ps_building.py:352 open_items; ps_rom --below-grade |
| critical_areas (unknown, code_list, ahj_list_plus) | which rooms the 99 percent plate must hold; fire command center existence places the dedicated annunciator | NFPA 1225 18.8.3 (the code list quoted in table 1); 18.14.2.1 | ps_building.py:352 open_items; ps_rom --critical-areas; annunciator part per package |
| fire_alarm_interface (unknown, annunciator_via_facu, audible_attended_approved) | how supervisory signals annunciate (fire alarm system wiring vs the IFC audible alternate where approved); the monitoring wiring parts | NFPA 1225 18.14.1.1; IFC 2024 510.4.2.5 | ps_building.py:352 open_items; ps_rom --fire-alarm-interface |
| bands_required (unknown, or a comma list of vhf, uhf, 700, 800, b14) | band-pass filters, package selection and the explicit channel count on every run | NFPA 1225 18.11 (assigned frequencies); 18.15 | ps_building.py:73 TOGGLES (validated list); the channel count is already an explicit ps_rom/ps_ul entry |

Design-effect summary (verified text only):

1. Sprinkler + high-rise + frame rating are the 18.12.3 branch. Fully
   sprinklered per NFPA 13 and not high-rise: no backbone fire-resistance
   rating (18.12.3.3). Nonsprinklered, partially sprinklered, or high-rise:
   protect with a listed fire-resistant cable or a protected enclosure at the
   frame rating (2 h / 1 h / none) per 18.12.3.4. Unknown anywhere in that
   triple leaves the rating `unknown` and flags the ROM - the plain
   plenum/riser cable stays in the BOM with the `unresolved` wording, and
   NFPA 70 plenum/riser rules (18.12.3.1-2) still apply.
2. Standby hours set the battery Ah through the existing oem battery rule
   (load x hours / vendor sizing constant). The 12 h minimum is the code
   option 18.13.2(1) and stays the sized default when the AHJ figure is unset;
   the flag says to confirm. The generator alternate (18.13.2(3)) sizes a
   2 h battery and opens the generator item.
3. The adopted edition drives only the wording and the IFC 2015 24 h standby
   figure. It does not move the tool's -95 dBm target (owner rule) or the
   coverage defaults.
4. The remaining toggles (coverage override, below grade, critical areas, fire
   alarm interface, bands) change what the estimator must confirm and record;
   while `unknown` they emit open items with the quoted text rather than
   changing hardware.

Bands required carries one extra note from the owner convention (public_safety.md,
2026-11-26): the channel count is an explicit entry on every PS run and has no
default anywhere in ps_ul, ps_grid, ps_compliance or ps_rom. The toggle
records which bands; the channel count stays a separate explicit number.
