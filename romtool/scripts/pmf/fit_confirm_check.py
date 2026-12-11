"""fit_confirm_check.py: K.6 verification, the confirm runs against the arithmetic.

Reads the fit-margin windows scan (fit_windows.json) and the real confirm runs
(fit-confirm/pmf_*.json + oem_results.json), and prints:

 - the shift check: P_min(confirm run, N) - P_min(zero-margin run, N) must equal
   the fitted total T for every row where both exist (the margin shifts every
   threshold by exactly T, so P_min moves up by exactly T);
 - the design table: real combine_oems design at the confirm margin against the
   arithmetic prediction (design = the walk result, floors per unit) per OEM.
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def load(dir_path, prefix):
    with open(os.path.join(dir_path, "pmf_%s.json" % prefix)) as f:
        return json.load(f)


def main():
    windows_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        HERE, "sugarhouse-26-01038", "fit-m0", "fit_windows.json")
    m0_dir = os.path.join(HERE, "sugarhouse-26-01038", "fit-m0")
    cf_dir = os.path.join(HERE, "sugarhouse-26-01038", "fit-confirm")
    with open(os.path.join(cf_dir, "oem_results.json")) as f:
        combined = json.load(f)
    scan = json.load(open(windows_path))
    results = {r["oem"]: r for r in scan["results"]}
    t_fit = scan.get("most_match_margin")

    print("== shift check: P_min(confirm) - P_min(fit-m0) vs the margin in the confirm runs ==")
    worst = 0.0
    pref_rows = [("adxv_mpr", ("adxv_low33", "adxv_high37")),
                 ("adxv_lpr", ("adxv_lpr_lo", "adxv_lpr_hi")),
                 ("adxv_hpr", ("adxv_hpr_lo", "adxv_hpr_hi")),
                 ("jma_t19awe", ("jma_t19awe",))]
    for oem, prefixes in pref_rows:
        line = []
        for p in prefixes:
            d0, dc = load(m0_dir, p), load(cf_dir, p)
            f0 = {r["N"]: r["P_min"] for r in d0["rows"]}
            fc = {r["N"]: r["P_min"] for r in dc["rows"]}
            margin_cfg = round(dc["coverage_margin"]["body_loss_db"]
                               + dc["coverage_margin"]["fast_fading_db"]
                               + dc["coverage_margin"]["calibration_db"], 2)
            diffs = {n: round(fc[n] - f0[n], 2) for n in sorted(f0)
                     if f0[n] is not None and fc[n] is not None}
            off = max((abs(v - margin_cfg) for v in diffs.values()), default=0.0)
            worst = max(worst, off)
            line.append("%s margin %.2f rows %s (max off %.2f)" % (p, margin_cfg, diffs, off))
        print("  %-10s %s" % (oem, " | ".join(line)))
    print("  worst deviation from the exact shift: %.2f dB" % worst)

    print("\n== design table: real confirm combine against the arithmetic at the same margin ==")
    cols = "| OEM | design N (real) | fpu (real) | units (real) | design N (arith) | fpu (arith) | agrees |"
    print(cols)
    print("|---|---|---|---|---|---|---|")
    for row in combined["design"]:
        oem = row["oem"]
        r = results.get(oem)
        arith = r.get("confirm_arith") or {}
        # no design either side is agreement: fpu 0 with no P_min at N 4
        real_none = row["design_N"] is None
        arith_none = arith.get("design_N") is None and not arith.get("fpu")
        if real_none or arith_none:
            agree = real_none and arith_none
            print("| %s | %s | %s | %s | %s | %s | %s |" % (
                oem, row["design_N"], row["floors_per_remote"], row["remotes_bldg"],
                arith.get("design_N"), arith.get("fpu"),
                ("yes (no design at N 4 on both sides)" if agree else "NO")))
        else:
            agree = row["design_N"] == arith.get("design_N") and \
                row["floors_per_remote"] == arith.get("fpu")
            print("| %s | %s | %s | %s | %s | %s | %s |" % (
                oem, row["design_N"], row["floors_per_remote"], row["remotes_bldg"],
                arith.get("design_N"), arith.get("fpu"), "yes" if agree else "NO"))


if __name__ == "__main__":
    main()
