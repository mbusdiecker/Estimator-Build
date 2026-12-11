"""analyze_nested.py: build the brief 13 Part AQ tables from the run JSONs.

Inputs (this folder): pmf_signalmax_f2_nested_off.json,
pmf_signalmax_f2_nested_edge.json (the brief 13 nested runs) and
pmf_signalmax_f2.json (the brief 11 spread run). Prints, per row count:
- the coverage table N = 1..60 (min-band coverage at the port DL) for the two
  nudge settings next to the spread run, with the gain at each step;
- every drop from N to N+1 larger than 1 point per run, next to the
  10*log10((N+1)/N) dB per-antenna power drop that same step causes;
- the N the knee rule would pick per curve (each step adds >= 5 points);
- the edge run's reach_m smallest/median/largest, nudge_max_m and
  seed_gap_pct per N (to the console; the run JSONs carry the full lists).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = HERE


def load(name):
    with open(os.path.join(RUNS, name)) as fh:
        return json.load(fh)


def knee(rows):
    """pmf's knee rule (stop-rule knee): advance while each step adds at least
    --advance-pts (5) points from the first row; the last row that advanced."""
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
    off = load("pmf_signalmax_f2_nested_off.json")
    edge = load("pmf_signalmax_f2_nested_edge.json")
    spread = load("pmf_signalmax_f2.json")
    ro, re_, rs = off["rows"], edge["rows"], spread["rows"]
    n = min(len(ro), len(re_), len(rs))
    import math
    print("== coverage table: min-band coverage at the port DL (%)")
    print(" N   nested_nudge_off  gain_off   nested_nudge_edge  gain_edge   spread_b11")
    for i in range(n):
        a, b, s = ro[i], re_[i], rs[i]
        print("%2d   %5.1f          %6s     %5.1f            %6s     %5.1f" % (
            a["N"], a["cov_at_port"],
            ("" if i == 0 else "%+.1f" % (a["cov_at_port"] - ro[i - 1]["cov_at_port"])),
            b["cov_at_port"],
            ("" if i == 0 else "%+.1f" % (b["cov_at_port"] - re_[i - 1]["cov_at_port"])),
            s["cov_at_port"]))
    off["knee_n"] = knee(ro)
    print("\n== drops from N to N+1 > 1 point per run")
    for tag, rows in (("nudge off", ro), ("nudge edge", re_), ("spread b11", rs)):
        for i in range(1, len(rows)):
            drop = rows[i - 1]["cov_at_port"] - rows[i]["cov_at_port"]
            if drop > 1.0:
                nn = rows[i]["N"]
                db = 10.0 * math.log10((nn + 1.0) / nn)
                print("  %s: N %d -> %d drops %.1f points; the per-antenna EIRP "
                      "drop for that step is %.2f dB" % (tag, nn - 1, nn, drop, db))
    print("\n== knee N (each step must add 5+ points)")
    for tag, rows in (("nudge off", ro), ("nudge edge", re_), ("spread b11", rs)):
        print("  %s: N = %s" % (tag, knee(rows)))
    print("\n== edge run: reach smallest/median/largest, nudge_max_m, seed_gap_pct per N")
    nests = edge.get("nested_layouts") or {}
    for row in re_:
        lay = nests.get(str(row["N"])) or {}
        reach = sorted(lay.get("reach_m") or [])
        if reach:
            print("  N=%2d  reach %.2f / %.2f / %.2f m  nudge_max %.2f m  seed gap %.1f%%"
                  % (row["N"], reach[0], reach[len(reach) // 2], reach[-1],
                     row.get("nudge_max_m") or 0.0, row.get("seed_gap_pct") or -1.0))
    print("\n== designs")
    for tag, d in (("nudge off", off), ("nudge edge", edge), ("spread b11", spread)):
        da = d.get("design_antennas") or {}
        print("  %s: design_N %s design_k_fit %s meets_target %s cov_target %.0f"
              % (tag, d.get("design_N"), d.get("design_k_fit"),
                 d.get("design_meets_target"), d.get("cov_target")))
    print("\n== run info")
    for tag, d in (("nudge off", off), ("nudge edge", edge)):
        print("  %s: rows %d sqft %s seed %s nudge %s step_px %s port %.1f"
              % (tag, len(d["rows"]), d.get("sqft_floor"), d.get("seed"),
                 d.get("nudge"), d.get("step_px"), d.get("port_dbm")))


if __name__ == "__main__":
    main()
