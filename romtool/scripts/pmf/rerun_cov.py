"""rerun_cov.py: rerun_all.py at an explicit pmf coverage target.

Brief 7 Part W needed 98% (pmf.py's default); brief 8 Part Y2 needs 95% and
98% into two folders. rerun_all.py has no coverage-target option, so this
driver copies it and passes --cov <pct> to every pmf.py call. Everything else
(args from the live pmf_<name>.json files, --floor/--outdir/--runs/--span/
--wall-model, the SDRC 15.77 dBm / 3 ports check) is rerun_all.py's behavior.

Usage (from the romtool folder):
  uv run --no-project --with pillow --with numpy python -I \
      scripts/pmf/rerun_cov.py --cov 95 --floor floor4_s0_85ft.json \
      --wall-model multiwall_free_space --outdir fit-dry95
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rerun_all  # noqa: E402  (same folder: scripts/pmf)

COV = 98.0


def run_one_with_cov(name, args, floor, outdir):
    """rerun_all.run_one with a --cov flag appended to each pmf.py call."""
    import json
    import subprocess

    out = os.path.join(outdir, "pmf_%s.json" % name)
    log = out[:-5] + ".log"
    span = args["span_db"] if not rerun_all.SPAN_OVERRIDE else rerun_all.SPAN_OVERRIDE
    cmd = ["uv", "run", "--no-project", "--with", "pillow", "--with", "numpy",
           "python", "-I", os.path.join(HERE, "pmf.py"), floor, args["oem"],
           str(args["port_dbm"]), "--ports", str(args["ports"]), "--kmax", str(args["kmax"]),
           "--nmax", str(args["nmax"]), "--thr", str(args["thr"]), "--floors", str(args["floors"]),
           "--bands", ",".join(args["bands"]), "--span", str(span), "--nmin", "1",
           "--cov", str(COV), "--out", out]
    if rerun_all.WALL_MODEL:
        cmd += ["--wall-model", rerun_all.WALL_MODEL]
    for key, flag in rerun_all.PART_KEYS.items():
        if args.get("parts", {}).get(key):
            cmd += [flag, args["parts"][key]]
    bl = args.get("branch_losses")
    if isinstance(bl, dict):
        for key, flag in rerun_all.BRANCH_KEYS.items():
            if bl.get(key) is not None:
                cmd += [flag, str(bl[key])]
    with open(log, "w") as fh:
        rc = subprocess.run(cmd, cwd=rerun_all.D, stdout=fh, stderr=subprocess.STDOUT).returncode
    new = {}
    if os.path.exists(out):
        with open(out) as fh:
            new = json.load(fh)
    ok = (rc == 0 and new and new.get("oem") is not None
          and new.get("port_dbm") == args["port_dbm"]
          and new.get("status") != "ENGINE_ERROR"
          and not new.get("engine_errors"))
    row = {"rc": rc, "ok": ok, "status": new.get("status", "missing"),
           "cov_target": (new or {}).get("cov_target"),
           "design": [new.get("design_N"), new.get("design_k_fit")],
           "old_design": [args.get("design_N"), args.get("design_k_fit")],
           "rows": len(new.get("rows") or []),
           "p_min_not_at_span_floor": all(not r.get("P_min_at_span_floor")
                                          for r in (new.get("rows") or []))}
    print("%-14s %s  design %s -> %s" % (name, "ok" if ok else "FAIL",
                                         row["old_design"], row["design"]), flush=True)
    return name, row


def main():
    global COV
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--cov", type=float, default=95.0, dest="cov",
                    help="pmf.py coverage target percent (95 for fit-dry95, 98 for fit-dry)")
    args, remain = ap.parse_known_args()
    COV = args.cov
    # strip --cov (--cov 95 and --cov=95 both) so rerun_all's own parser,
    # which has no such flag, never sees it
    clean = []
    skip = False
    for token in remain:
        if skip:
            skip = False
            continue
        if token == "--cov":
            skip = True
            continue
        if token.startswith("--cov="):
            continue
        clean.append(token)
    rerun_all.run_one = run_one_with_cov
    sys.argv = [sys.argv[0]] + clean
    rerun_all.main()


if __name__ == "__main__":
    main()
