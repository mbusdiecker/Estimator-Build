"""analyze_hex.py: build the brief 14 Part AU tables from the run JSONs.

Inputs (this folder): pmf_signalmax_f2_hex.json (the brief 14 hex run),
pmf_signalmax_f2.json (the brief 11 spread run) and
pmf_signalmax_f2_nested_off.json (the brief 13 nested-off run). Prints, and
writes to hex_analysis.txt:
- the coverage table N = 1..60 (min-band coverage at the port DL) for hex next
  to the spread and nested-off runs, with the step-to-step gain;
- the design N and P_min pmf picks for hex and spread;
- every drop from N to N+1 larger than 1 point on the hex curve, next to the
  10*log10((N+1)/N) dB per-antenna power split that step causes;
- the N the knee rule picks on the hex curve (each step adds >= 5 points) and
  the N where hex first reaches 95%;
- per N: hex_scale, hex_fill_sites, hex_added, hex_rule, cover complete,
  reach (smallest/median/largest) and seed_gap_pct;
- run info (rows, designs, engine errors, cache settings from the run JSON).
"""
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    with open(os.path.join(HERE, name)) as fh:
        return json.load(fh)


def knee(rows):
    """pmf's knee rule (stop-rule knee): advance while each step adds at
    least --advance-pts (5) points from the first row; the last row that
    advanced."""
    d = None
    for r in rows:
        if not r.get("area_ok"):
            break
        g = r.get("gain_vs_prev")
        if d is None or (g is not None and g >= 5.0):
            d = r
        else:
            break
    return d["N"] if d else None


def main():
    hex_ = load("pmf_signalmax_f2_hex.json")
    spread = load("pmf_signalmax_f2.json")
    nested = load("pmf_signalmax_f2_nested_off.json")
    rh, rs, rn = hex_["rows"], spread["rows"], nested["rows"]
    layouts = hex_.get("hex_layouts") or {}
    n = min(len(rh), len(rs), len(rn))
    lines = []

    def out(s=""):
        lines.append(s)
        print(s)

    out("== coverage table: min-band coverage at the port DL (%)")
    out(" N     hex   gain_hex  spread_b11  nested_off")
    for i in range(n):
        a, s_, o = rh[i], rs[i], rn[i]
        gain = "" if i == 0 else "%+5.1f" % (a["cov_at_port"] - rh[i - 1]["cov_at_port"])
        out("%2d  %6.1f  %7s   %6.1f    %6.1f" % (
            a["N"], a["cov_at_port"], gain, s_["cov_at_port"], o["cov_at_port"]))
    out()
    out("== drops from N to N+1 larger than 1 point on the hex curve")
    for i in range(1, len(rh)):
        drop = rh[i - 1]["cov_at_port"] - rh[i]["cov_at_port"]
        if drop > 1.0:
            nn = rh[i]["N"]
            db = 10.0 * math.log10((nn + 1.0) / nn)
            out("  hex: N %d -> %d drops %.1f points; the per-antenna EIRP "
                "drop for that step is %.2f dB" % (nn - 1, nn, drop, db))
    out()
    out("== design picks (default stop rule)")
    for tag, d in (("hex", hex_), ("spread b11", spread)):
        dn, dk = d.get("design_N"), d.get("design_k_fit")
        prow = next((r for r in d["rows"] if r["N"] == dn), None)
        out("  %s: design_N %s  design_k_fit %s  P_min %s (row)  rows %d  "
            "engine_errors %d" % (tag, dn, dk, prow and prow.get("P_min"),
                                  len(d["rows"]), len(d.get("engine_errors") or [])))
    out("  spread design_antennas: N %s k_fit %s" % (
        (spread.get("design_antennas") or {}).get("N"),
        (spread.get("design_antennas") or {}).get("k_fit")))
    out()
    out("== knee rule (each step must add 5+ points) and first 95 percent")
    for tag, rows in (("hex", rh), ("spread b11", rs), ("nested off", rn)):
        out("  %s: knee N = %s" % (tag, knee(rows)))
    first95 = next((r["N"] for r in rh if r["cov_at_port"] >= 95.0), None)
    out("  hex: first N at 95.0 or more (recorded, 1-decimal rows) = %s" % first95)
    out("  nested off: first N at 95.0 or more = %s"
        % next((r["N"] for r in rn if r["cov_at_port"] >= 95.0), None))
    out("  spread b11: first N at 95.0 or more = %s"
        % next((r["N"] for r in rs if r["cov_at_port"] >= 95.0), None))
    out()
    out("== hex per-N record: scale, fill sites, added, rule, cover complete,")
    out("   reach smallest/median/largest (m), seed gap (% at s = 1, own reach)")
    for r in rh:
        lay = layouts.get(str(r["N"])) or {}
        reach = sorted(lay.get("reach_m") or [])
        if reach:
            out("  N=%2d  scale %.3f  fill %4d  added %2d  rule %-5s  cover %-5s  "
                "reach %6.2f / %6.2f / %6.2f  gap %5.1f%%"
                % (r["N"], lay.get("hex_scale") or -1, lay.get("hex_fill_sites") or 0,
                   lay.get("hex_added") or 0, lay.get("hex_rule") or "?",
                   lay.get("hex_cover_complete"), reach[0],
                   reach[len(reach) // 2], reach[-1], r.get("seed_gap_pct") or -1))
        else:
            out("  N=%2d  no hex record (row: scale %s gap %s)"
                % (r["N"], r.get("hex_scale"), r.get("seed_gap_pct")))
    out()
    out("== run info")
    out("  hex: rows %d sqft %s seed %s step_px %s port %.1f port_dbm "
        "bisection rows %d" % (len(hex_["rows"]), hex_.get("sqft_floor"),
                               hex_.get("seed"), hex_.get("step_px"),
                               hex_.get("port_dbm"),
                               sum(1 for r in hex_["rows"] if r.get("P_min") is not None)))
    cache = hex_.get("hex_cache") or {}
    for k in ("shape_memo", "shape_memo_kept", "shapes_cached", "reach_memo",
              "hist_bin_db", "sub_lattice_step_px"):
        out("  hex_cache.%s = %s" % (k, cache.get(k)))
    out("  spread b11: rows %d sqft %s seed %s design_N %s P_min(row) %s"
        % (len(spread["rows"]), spread.get("sqft_floor"), spread.get("seed"),
           spread.get("design_N"),
           next((r.get("P_min") for r in spread["rows"]
                 if r["N"] == spread.get("design_N")), None)))
    out("  nested off: rows %d design_N %s" % (len(nested["rows"]),
                                               nested.get("design_N")))
    with open(os.path.join(HERE, "hex_analysis.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("analyze_hex: wrote hex_analysis.txt (%d lines)" % len(lines))


if __name__ == "__main__":
    main()
