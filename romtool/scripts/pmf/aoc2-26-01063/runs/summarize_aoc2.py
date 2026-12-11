"""summarize_aoc2.py: report data for the AOC2 first runs (brief 11 Part AK).

Reads the run JSONs and aoc2_run_report.json in this folder and prints, per
run: antennas per floor, sq ft per antenna on the outline basis and on pmf's
canvas basis, coverage per band at the design N, delivered DL per antenna,
floors per port, and run time. Prints the per-floor outline areas first and
marks runs with no design (never 95% on the minimum band at any N up to nmax).

Usage (from this folder):
  uv run --no-project python -I summarize_aoc2.py
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
NAMES = [(n, fl) for n in ("q4000c", "signalmax", "comba_mruc", "adxv_lpr_lo",
                           "adxv_lpr_hi", "adxv_mid37", "sdrc_only")
         for fl in ([1, 2, 3] if n == "q4000c" else [2])]
SQFT_PER_M2 = 10.7639


def poly_area_m2(ppm):
    """Outline area in m2 by the shoelace formula (px coordinates, ppm px/m)."""
    areas = {}
    for fl, f in ((1, "aoc2_f1_walls.json"), (2, "aoc2_f2_walls.json"), (3, "aoc2_f3_walls.json")):
        d = json.load(open(os.path.join(AO, f)))
        pts = d["outline"]
        s = 0.0
        j = len(pts) - 1
        for i in range(len(pts)):
            s += (pts[j][0] - pts[i][0]) * (pts[j][1] + pts[i][1])
            j = i
        areas[fl] = abs(s) / 2.0 / float(ppm) ** 2
    return areas


def main():
    areas = poly_area_m2(2.0)
    for fl, a in areas.items():
        print("floor %d outline: %.0f m2 = %.0f sq ft" % (fl, a, a * SQFT_PER_M2))
    rep = {}
    rep_path = os.path.join(HERE, "aoc2_run_report.json")
    if os.path.exists(rep_path):
        rep = json.load(open(rep_path)).get("runs") or {}
    lines = []
    for name, fl in NAMES:
        path = os.path.join(HERE, "pmf_%s_f%d.json" % (name, fl))
        if not os.path.exists(path):
            lines.append("pmf_%s_f%d: MISSING" % (name, fl))
            continue
        d = json.load(open(path))
        rrep = rep.get("%s_f%d" % (name, fl)) or {}
        mins = (rrep.get("duration_s") or 0.0) / 60.0
        steps = [a["step_px"] for a in (rrep.get("attempts") or [])]
        tag = "pmf_%s_f%d" % (name, fl)
        sqft_outline = areas[fl] * SQFT_PER_M2
        if d.get("design_N") is None:
            last = (d.get("rows") or [{}])[-1] if d.get("rows") else {}
            cov_txt = {k: v for k, v in (last.get("cov_by_band") or {}).items()}
            lines.append(
                "%s: NO DESIGN (status %s, nmax %d, seed %s; last row N=%s cov@port %s; "
                "%.1f min, step %s, attempts %d)"
                % (tag, d.get("status"), d.get("nmax"), d.get("seed"),
                   last.get("N"), cov_txt, mins, rrep.get("step_px_final"),
                   len(steps) if steps else 1))
            continue
        design = next((r for r in d["rows"] if r["N"] == d["design_N"]), None)
        da = d.get("design_antennas") or {}
        n = d["design_N"]
        k = design.get("k_fit") if design else None
        fpp = design.get("floors_per_remote") if design else None
        cov = (design or {}).get("cov_by_band")
        lines.append(
            "%s: design N=%d (%d antennas placed), %.0f sq ft/ant outline basis "
            "(pmf row: %s canvas basis), cov@design %s, delivered DL %s dBm/ant, "
            "k_fit %s -> %s floors/remote (%s ports), confirmed %s%%, "
            "%.1f min, step %s, attempts %d, seed %s"
            % (tag, n, len(da.get("ant_xy_px") or []),
               sqft_outline / n, (design or {}).get("sqft_per_ant"),
               cov, (design or {}).get("delivered_dbm"),
               k, fpp, d.get("ports"), (design or {}).get("cov_confirmed"),
               mins, rrep.get("step_px_final"), len(steps) if steps else 1, d.get("seed")))
    for ln in lines:
        print(ln, flush=True)
    with open(os.path.join(HERE, "summary_lines.txt"), "w") as fh:
        fh.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
