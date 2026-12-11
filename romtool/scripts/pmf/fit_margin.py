"""fit_margin.py: find the total coverage margin that refits the Sugar House designs (brief 3, Part K).

The margin adds the same dB to every coverage threshold, so P_min(N, m) = P_min(N, 0) + m and
headroom(N, m) = headroom(N, 0) - m exactly (every receive point shifts by -m dB, so a
threshold raised by m is the same set as the point set evaluated at dl - m). This script
combines that arithmetic with the fit-m0 rows (zero-margin runs):

  - unit_floors at margin m: the combine_oems.py loop with headroom(m) = headroom(0) - m;
    a floor whose loss sits inside one bisection step of the headroom is decided by a real
    engine run through edge_check (same rule combine_oems uses), evaluated at the
    zero-margin engine and delivered level port - loss - m (same coverage decision).
  - k_fit(m): pmf.py's confirmed splitter depth at the margin (arithmetic split loss first,
    then the engine confirm downward).
  - the design walk: combine_oems.walk_design on the shifted series (P_min(m) = P_min(0) + m
    while the margin is within headroom; the coverage-gain branch reads real engine coverage
    at port - m, margin 0).

Scans the total margin on a 0.05 dB grid from 0 to 10 dB and reports, per OEM, the windows
where the design is N 4 with the target floors per unit.

Run from scripts/pmf with ROMTOOL_CONFIG pointing at the zero-margin fit config:
  uv run --no-project --with pillow --with numpy python -I fit_margin.py --dir sugarhouse-26-01038/fit-m0
"""
import argparse, json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)
from combine_oems import ROWS as OEM_ROWS, split_db
from edge_check import edge_coverage

TARGET = {  # brief 3, Part K step 3: design N 4, floors per unit, units at 45 floors
    "q4000c": (1, 45), "signalmax": (4, 12), "surecall_5xmax": (1, 45),
    "adxv_mpr": (6, 8), "adxv_lpr": (2, 23), "adxv_hpr": (12, 4),
    "comba_mruc": (8, 6), "jma_t19awe": (12, 4), "sdrc_only": (3, 15),
}
DESIGN_N = 4
M_LO, M_HI, M_RES = 0.0, 10.0, 0.05
FLOORS = 45


def load_runs(dir_path, prefixes):
    runs = []
    for p in prefixes:
        with open(os.path.join(dir_path, "pmf_%s.json" % p)) as f:
            d = json.load(f)
        runs.append((p, d, {r["N"]: r for r in d["rows"]}))
    return runs


def loss_table(data, fmax):
    """unit_floors' per-floor loss for one unit feeding f floors (owner
    2026-11-30: every port carries its own riser from a mid-stack unit)."""
    seg = data["floor_height_m"] * data["riser_db_m"]
    ports = data["ports"]
    return {f: (split_db(-(-f // ports), data["splitter_il_db"]) + (f // 2) * seg)
            for f in range(1, fmax + 1)}


def k_loss_table(data, kmax):
    """pmf.py's loss_db(k): one port splitting k ways, (k // 2) floors of riser."""
    seg = data["floor_height_m"] * data["riser_db_m"]
    return {k: split_db(k, data["splitter_il_db"]) + (k // 2) * seg
            for k in range(1, kmax + 1)}


class Margin:
    """The margin-shifted model of one OEM's run group."""

    def __init__(self, runs, floor_path):
        self.runs = runs
        self.floor_path = floor_path
        first = runs[0][1]
        self.kmax = first["kmax"]
        self.res = float(first.get("res_db", 0.25))
        self.cov_target = first["cov_target"]
        self.fmax = self.kmax * max(d["ports"] for _, d, _ in runs)
        self.loss = {}       # prefix -> loss(f) table (unit floors)
        self.kloss = {}      # prefix -> pmf loss_db(k) table
        for p, d, _ in runs:
            self.loss[p] = loss_table(d, self.fmax + 2)
            self.kloss[p] = k_loss_table(d, self.kmax)
        self._edge = {}

    def edge_ok(self, prefix, n, loss, m):
        """unit_floors' edge_passes at margin m: floor f passes when either the
        split loss clears the shifted headroom outright or its miss is inside
        one bisection step and the engine still covers at the delivered level."""
        head = self.head(prefix, n, m)
        if head is None:
            return False
        if loss <= head + 1e-9:
            return True
        if loss - head >= self.res:
            return False
        _, d, _ = self._run(prefix)
        key = (id(d), n, round(d["port_dbm"] - loss - m, 2))
        cov = self._edge.get(key)
        if cov is None:
            cov = edge_coverage(d, n, d["port_dbm"] - loss - m, self.floor_path)
            self._edge[key] = cov
        return cov >= self.cov_target - 1e-9

    def cov_at_port(self, prefix, n, m):
        _, d, _ = self._run(prefix)
        key = ("cov", id(d), n, round(m, 2))
        cov = self._edge.get(key)
        if cov is None:
            cov = edge_coverage(d, n, d["port_dbm"] - m, self.floor_path)
            self._edge[key] = cov
        return cov

    def k_fit(self, prefix, n, m):
        """pmf.py's confirmed k at margin m: arithmetic split loss first, then
        the engine confirm downward from the loss table."""
        if self.head0(prefix, n) is None:
            return 0
        head = self.head(prefix, n, m)
        kl = self.kloss[prefix]
        k_arith = 0
        for k in range(1, self.kmax + 1):
            if kl[k] <= head + 1e-9:
                k_arith = k
            else:
                break
        k = k_arith
        while k >= 1:
            # the confirm run: coverage at port - loss_db(k) with the threshold
            # raised by m must still reach the target
            _, d2, _ = self._run(prefix)
            key = ("kc", id(d2), n, round(d2["port_dbm"] - kl[k] - m, 2))
            cov = self._edge.get(key)
            if cov is None:
                cov = edge_coverage(d2, n, d2["port_dbm"] - kl[k] - m, self.floor_path)
                self._edge[key] = cov
            if cov >= self.cov_target - 1e-9:
                return k
            k -= 1
        return 0

    # -- pure arithmetic on the shifted rows
    def _run(self, prefix):
        for p, d, rows in self.runs:
            if p == prefix:
                return p, d, rows
        raise KeyError(prefix)

    def head0(self, prefix, n):
        """Zero-margin headroom, None when the row never reached the target."""
        row = self.rows(prefix)[n]
        if row["P_min"] is None:
            return None
        if row.get("P_min_at_span_floor"):
            raise RuntimeError(
                "fit_margin: %s N=%d has P_min at the span floor (P_min %.2f, span %.1f): a bound "
                "cannot be shifted, widen span_db and rerun the fit-m0 batch"
                % (prefix, n, row["P_min"], self._run(prefix)[1].get("span_db")))
        return round(self._run(prefix)[1]["port_dbm"] - row["P_min"], 2)

    def head(self, prefix, n, m):
        """Shifted headroom (port - P_min(m)) when the row has a real P_min."""
        h0 = self.head0(prefix, n)
        return None if h0 is None else h0 - m

    def unit_floors(self, prefix, n, m):
        _, d, _ = self._run(prefix)
        if not self.in_budget(prefix, n, m):
            return 0, 0
        kfit = self.k_fit(prefix, n, m)
        if not kfit:
            return 0, 0
        ports = d["ports"]
        best, kpb = 0, 0
        for f in range(1, ports * (kfit + 1) + 1):
            kp = -(-f // ports)
            if self.edge_ok(prefix, n, self.loss[prefix][f], m):
                best, kpb = f, kp
            else:
                break
        return best, kpb

    def in_budget(self, prefix, n, m):
        """P_min(m) exists at this margin: the margin sits within headroom."""
        h0 = self.head0(prefix, n)
        return h0 is not None and m <= h0 + 1e-9

    def qual(self, m):
        """N values where every run has coverage and area at this margin."""
        out = []
        for n in range(1, self.nmax() + 1):
            if all(self.in_budget(p, n, m) and self.rows(p)[n]["area_ok"]
                   for p in self.prefixes()):
                out.append(n)
        return out

    def prefixes(self):
        return [p for p, _, _ in self.runs]

    def rows(self, prefix):
        return self._run(prefix)[2]

    def nmax(self):
        return max(len(rows) for _, _, rows in self.runs)

    def combined_at(self, n, m):
        """Min across band-group runs, as combine_oems.combined_at: floors per
        unit = min over runs; k = min k_fit; k_port of the floor-bound runs."""
        ents = self.prefixes()
        for p in ents:
            if n not in self.rows(p):
                return None
        fpu_per = [self.unit_floors(p, n, m) for p in ents]
        fpr = min(f for f, _ in fpu_per)
        k = min(self.k_fit(p, n, m) for p in ents)
        kp = min([kpb for f, kpb in fpu_per if f == fpr] or [0]) if fpr else 0
        return {"k": k, "k_port": kp, "floors_per_remote": fpr}

    def walk_design(self, m):
        """combine_oems.walk_design on the shifted series: base = first N with
        coverage and area; advance while the next N buys 5+ coverage points
        (min across runs) or one more floor per unit; stop at the first
        unjustified step or a whole-building design. The coverage-gain branch
        runs the engine only when the floors-per-unit rule is silent."""
        qual = self.qual(m)
        if not qual:
            return None
        d = qual[0]
        prev_fpu = self.combined_at(d, m)["floors_per_remote"]
        for n in qual[1:]:
            cur = self.combined_at(n, m)
            if cur is None:
                break
            if cur["floors_per_remote"] < prev_fpu + 1:
                gain = (min(self.cov_at_port(p, n, m) for p in self.prefixes())
                        - min(self.cov_at_port(p, d, m) for p in self.prefixes()))
                if gain < 5.0:
                    break
            d = n
            prev_fpu = cur["floors_per_remote"]
            if prev_fpu >= FLOORS:
                break
        return d

    def design_at(self, n, m):
        mm = self.combined_at(n, m)
        return None if mm is None else mm["floors_per_remote"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--floor", default="floor4_soup.json")
    ap.add_argument("--out")
    ap.add_argument("--mlo", type=float, default=M_LO)
    ap.add_argument("--mhi", type=float, default=M_HI)
    ap.add_argument("--mres", type=float, default=M_RES)
    ap.add_argument("--oems", help="comma list of OEM ids to scan (default: all)")
    ap.add_argument("--at", type=float, default=None, dest="at_margin",
                    help="also record the arithmetic design and floors per unit at this one "
                         "margin per OEM (used by fit_confirm_check.py for the K.6 comparison)")
    a = ap.parse_args()
    floor_path = os.path.join(a.dir, a.floor)
    if not os.path.isfile(floor_path):
        sys.exit("fit_margin: no %s in %s (copy the map into the fit folder)" % (a.floor, a.dir))

    grid_m = [round(x, 2) for x in frange(a.mlo, a.mhi, a.mres)]
    results = []
    for oem, pcfg, bands, src, prefixes in OEM_ROWS:
        if a.oems and oem not in a.oems.split(","):
            continue
        tgt_fpu = TARGET[oem][0]
        runs = load_runs(a.dir, prefixes)
        mg = Margin(runs, floor_path)
        # quick view at the scan ends
        rows0 = {n: {"P_min": mg.rows(prefixes[0])[n]["P_min"],
                     "H0": (mg.rows(prefixes[0])[n]["P_min"] is not None
                            and round(runs[0][1]["port_dbm"] - mg.rows(prefixes[0])[n]["P_min"], 2))}
                 for n in range(1, mg.nmax() + 1)}
        match = [m for m in grid_m
                 if mg.walk_design(m) == DESIGN_N
                 and (mg.combined_at(DESIGN_N, m) or {"floors_per_remote": 0})["floors_per_remote"] == tgt_fpu]
        windows = contiguous(match)
        fpu_curve = {m: mg.combined_at(DESIGN_N, m)["floors_per_remote"]
                     if mg.combined_at(DESIGN_N, m) is not None else None for m in grid_m}
        design_curve = {m: mg.walk_design(m) for m in grid_m}
        # closest result if unmatched: smallest |fpu(m) - target| over the grid
        closest = None
        if not match:
            best = None
            for m in grid_m:
                mm = mg.combined_at(DESIGN_N, m)
                if mm is None:
                    continue
                diff = abs((mm["floors_per_remote"] or 0) - tgt_fpu)
                if best is None or diff < best[0]:
                    best = (diff, m, mm["floors_per_remote"], design_curve[m])
            closest = best
        results.append({"oem": oem, "target_fpu": tgt_fpu, "target_units": TARGET[oem][1],
                        "windows": windows, "matches": len(match),
                        "fpu_at_0": fpu_curve[grid_m[0]], "design_at_0": design_curve[grid_m[0]],
                        "fpu_at_max": fpu_curve[grid_m[-1]], "design_at_max": design_curve[grid_m[-1]],
                        "H0_by_N": {n: rows0[n]["H0"] for n in rows0},
                        "closest": closest})
        if a.at_margin is not None:
            m_at = a.at_margin
            results[-1]["confirm_arith"] = {
                "margin": m_at,
                "design_N": design_curve[m_at] if m_at in design_curve else mg.walk_design(m_at),
                "fpu": mg.design_at(DESIGN_N, m_at),
                "k_port": (mg.combined_at(DESIGN_N, m_at) or {}).get("k_port"),
            }
        print("%-16s target fpu %2d  windows %s  (fpu(0)=%s design(0)=%s fpu(10)=%s design(10)=%s)"
              % (oem, tgt_fpu, windows, fpu_curve[grid_m[0]], design_curve[grid_m[0]],
                 fpu_curve[grid_m[-1]], design_curve[grid_m[-1]]), flush=True)
        if closest:
            print("    no match: closest m=%.2f fpu=%s design=%s (diff %.1f floors)"
                  % (closest[1], closest[2], closest[3], closest[0]), flush=True)
        if a.out:
            # incremental dump: every scanned OEM is on disk before the next one starts
            with open(a.out + ".partial", "w") as fh:
                json.dump({"grid": {"lo": a.mlo, "hi": a.mhi, "res": a.mres},
                           "results": results}, fh, indent=1)

    # Step 5: the total that matches the most OEMs
    counts = {}
    for r in results:
        for lo, hi in r["windows"]:
            for m in grid_m:
                if lo <= m <= hi:
                    counts[m] = counts.get(m, 0) + 1
    best_n = max(counts.values()) if counts else 0
    tied = sorted(m for m, c in counts.items() if c == best_n) if best_n else []
    mid = tied[len(tied) // 2] if tied else None
    print("\nmost-match margin: %s dB (matches %d OEMs); tied range %s"
          % (mid, best_n, ("%s..%s" % (tied[0], tied[-1])) if tied else "none"))
    for r in results:
        hit = any(lo <= mid <= hi for lo, hi in r["windows"]) if mid is not None else False
        if hit:
            print("  %-16s MATCH at %.2f dB" % (r["oem"], mid))
        elif r["closest"] is not None:
            print("  %-16s miss: fpu %s at %.2f dB against target %d (%.1f floors off; window %s)"
                  % (r["oem"], r["closest"][2], r["closest"][1], r["target_fpu"],
                     r["closest"][0], r["windows"] or "none"))
        else:
            print("  %-16s miss: no margin in the scan gives a design at N 4" % r["oem"])
    if a.out:
        with open(a.out, "w") as fh:
            json.dump({"grid": {"lo": a.mlo, "hi": a.mhi, "res": a.mres},
                       "results": results, "most_match_margin": mid,
                       "tied": tied, "match_count": best_n}, fh, indent=1)


def frange(lo, hi, step):
    n = int(round((hi - lo) / step))
    return [lo + i * step for i in range(n + 1)]


def contiguous(ms):
    """[lo, hi] spans of a sorted list of matching margins (0.05 grid)."""
    if not ms:
        return []
    out, lo, prev = [], ms[0], ms[0]
    for v in ms[1:]:
        if abs(v - prev) <= 0.05 + 1e-9:
            prev = v
        else:
            out.append((lo, prev))
            lo = prev = v
    out.append((lo, prev))
    return out


if __name__ == "__main__":
    main()
