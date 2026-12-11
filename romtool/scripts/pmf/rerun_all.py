"""Rerun the 14 Sugar House pmf runs after the floor 4 map rebuild.

Reads each run's arguments from the LIVE pmf_<name>.json files (they embed
port_dbm, ports, kmax, nmax, thr, floors, bands, span_db and the datasheet
parts), copies the live set to a backup folder named by --tag (never over an
existing backup), then reruns every run against floor4_soup.json (pass
--floor/--outdir for a variant map, which never touches the live folder) with
the current coverage margin from config. SDRC must stay 15.77 dBm at 3 ports;
the driver aborts if the live JSON says otherwise. After each run the new JSON
and log land in the output folder and the driver verifies the run before
reporting it.

Usage (from the romtool folder):
  uv run --no-project --with pillow --with numpy python -I scripts/pmf/rerun_all.py --tag old-pre-cores
  variant: ... rerun_all.py --floor floor4_soup_noservice.json --outdir variant-noservice
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
D = os.path.join(HERE, "sugarhouse-26-01038")
NAMES = ["5xmax", "q4000c", "adxv_high37", "adxv_hpr_hi", "adxv_hpr_lo", "adxv_low33",
         "adxv_lpr_hi", "adxv_lpr_lo", "adxv_mid33", "adxv_mid37", "comba_mruc",
         "jma_t19awe", "sdrc_only", "signalmax"]
SPAN_OVERRIDE = None  # set from --span (main); None = each run's own live span_db
WALL_MODEL = None     # set from --wall-model (main); None = each run uses the config value
KEEP = ("port_dbm", "ports", "kmax", "nmax", "thr", "floors", "bands", "span_db")
BRANCH_KEYS = {"connectors": "--branch-connectors", "jumpers": "--branch-jumpers",
               "diplexers": "--branch-diplexers"}
PART_KEYS = {"antenna_id": "--antenna", "branch_cable_id": "--branch-cable",
             "splitter_family": "--splitter-family"}


def run_one(name, args, floor, outdir):
    """One rerun: args from the live JSON, output into outdir. cwd is the run
    folder D (pmf.py resolves the map relative to it); out paths absolute.
    Each run gets its own `uv run --with pillow --with numpy python -I`
    invocation (the pmf procedure command): inside the driver's uv env a bare
    `python -I` child resolved to the base interpreter without numpy.
    WALL_MODEL (from --wall-model) is passed to pmf.py when set."""
    out = os.path.join(outdir, "pmf_%s.json" % name)
    log = out[:-5] + ".log"
    span = args["span_db"] if not SPAN_OVERRIDE else SPAN_OVERRIDE
    cmd = ["uv", "run", "--no-project", "--with", "pillow", "--with", "numpy",
           "python", "-I", os.path.join(HERE, "pmf.py"), floor, args["oem"],
           str(args["port_dbm"]), "--ports", str(args["ports"]), "--kmax", str(args["kmax"]),
           "--nmax", str(args["nmax"]), "--thr", str(args["thr"]), "--floors", str(args["floors"]),
           "--bands", ",".join(args["bands"]), "--span", str(span), "--nmin", "1",
           "--out", out]
    if WALL_MODEL:
        cmd += ["--wall-model", WALL_MODEL]
    for key, flag in PART_KEYS.items():
        if args.get("parts", {}).get(key):
            cmd += [flag, args["parts"][key]]
    bl = args.get("branch_losses")
    if isinstance(bl, dict):
        for key, flag in BRANCH_KEYS.items():
            if bl.get(key) is not None:
                cmd += [flag, str(bl[key])]
    with open(log, "w") as fh:
        rc = subprocess.run(cmd, cwd=D, stdout=fh, stderr=subprocess.STDOUT).returncode
    new = {}
    if os.path.exists(out):
        with open(out) as fh:
            new = json.load(fh)
    ok = (rc == 0 and new and new.get("oem") is not None
          and new.get("port_dbm") == args["port_dbm"]
          and new.get("status") != "ENGINE_ERROR"
          and not new.get("engine_errors"))
    row = {"rc": rc, "ok": ok, "status": new.get("status", "missing"),
           "design": [new.get("design_N"), new.get("design_k_fit")],
           "old_design": [args.get("design_N"), args.get("design_k_fit")],
           "rows": len(new.get("rows") or []),
           "p_min_not_at_span_floor": all(not r.get("P_min_at_span_floor")
                                          for r in (new.get("rows") or []))}
    print("%-14s %s  design %s -> %s" % (name, "ok" if ok else "FAIL",
                                         row["old_design"], row["design"]), flush=True)
    return name, row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", help="backup folder name for the live set (required for a live rerun)")
    ap.add_argument("--floor", default="floor4_soup.json")
    ap.add_argument("--outdir", default="", help="output folder (relative to the run dir); "
                                                   "default: the live folder")
    ap.add_argument("--runs", default=",".join(NAMES))
    ap.add_argument("--span", type=float, default=None, dest="span",
                    help="override the live span_db for this batch (brief 3: a span wide "
                         "enough that every N from 1 to 8 finds P_min)")
    ap.add_argument("--wall-model", default=None,
                    choices=["p1238_plus_walls", "multiwall_free_space"],
                    help="pass --wall-model to every pmf.py run (brief 5); the margin comes "
                         "from ROMTOOL_CONFIG (set it in the calling environment)")
    a = ap.parse_args()
    global SPAN_OVERRIDE, WALL_MODEL
    SPAN_OVERRIDE = a.span
    WALL_MODEL = a.wall_model
    outdir = os.path.join(D, a.outdir) if a.outdir else D
    live = not a.outdir
    if live and not a.tag:
        ap.error("--tag is required when rerunning into the live folder")

    reads = {}
    for nm in a.runs.split(","):
        path = os.path.join(D, "pmf_%s.json" % nm)
        if not os.path.exists(path):
            sys.exit("rerun_all: live run file missing: %s" % path)
        with open(path) as fh:
            reads[nm] = json.load(fh)
        for k in KEEP:
            if k not in reads[nm]:
                sys.exit("rerun_all: %s has no %s" % (path, k))
    sdrc = reads.get("sdrc_only") or {}
    if sdrc.get("port_dbm") != 15.77 or sdrc.get("ports") != 3:
        sys.exit("rerun_all: live SDRC args drifted (port_dbm=%r ports=%r); must stay 15.77 dBm / 3 ports"
                 % (sdrc.get("port_dbm"), sdrc.get("ports")))

    if live:
        # the map itself is excluded: the backed-up runs belong to the
        # pre-rebuild map, which is kept as floor4_soup_v1.json alongside
        tag_dir = os.path.join(D, a.tag)
        if os.path.exists(tag_dir):
            print("backup folder already exists, keeping it: %s" % tag_dir)
        else:
            os.makedirs(tag_dir)
            for f in os.listdir(D):
                p = os.path.join(D, f)
                if os.path.isfile(p) and f != "floor4_soup.json":
                    shutil.copy(p, tag_dir)
            print("live set backed up to %s" % tag_dir, flush=True)
    else:
        os.makedirs(outdir, exist_ok=True)

    report = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, row in pool.map(lambda nm: run_one(nm, reads[nm], a.floor, outdir),
                                  list(reads)):
            report[name] = row
    bad = [n for n, r in report.items() if not r["ok"]]
    rep_path = os.path.join(tag_dir if live else outdir, "rerun_report.json")
    with open(rep_path, "w") as fh:
        json.dump({"tag": a.tag, "floor": a.floor, "outdir": os.path.relpath(outdir, D),
                   "span_override_db": SPAN_OVERRIDE, "runs": report}, fh, indent=1)
    print("report written: %s" % rep_path)
    if bad:
        print("FAILED RUNS: %s" % ", ".join(bad))
        sys.exit(2)
    print("all %d runs completed" % len(report))


if __name__ == "__main__":
    main()
