"""run_aoc2_ul.py: brief 17 Part CD, Matt Busdiecker 2026-12-01 (run session on Hermes).

Copied from runs/run_aoc2_multi.py (that file is untouched, as is
runs/run_aoc2.py). Two pmf runs of SignalMax on aoc2_f2_walls.json with
--uplink on and --sectors 1 (brief 17 CB), the brief 12 settings plus
--min-channel-dbm 7 (Matt's new minimum; the brief 12 run used 5):

- --mode auto: the brief 12 Part AL command (--seed spread --remotes-per-floor
  auto --rmax 16 --stop-rule target --max-ants-per-port 4 --step-px 4),
  output pmf_signalmax_f2_auto_ul.json and .log.
- --mode overlap: the brief 16 Part BE command (--seed overlap
  --overlap-target 0.1333 --min-channel-dbm 7 --max-ants-per-port 4
  --stop-rule target, R from the seed), output
  pmf_signalmax_f2_overlap_ul.json and .log.

Both pass --uplink on --sectors 1; the funneling values (uplink.remote_nf_db
8.0, uplink.funneling on) live in the temp config runs/config.json this
driver hands through ROMTOOL_CONFIG.

The 45-minute rule: the briefs' remedy for an over-running attempt is to stop
it and raise --step-px, and --step-px 4 is already the last rung, so there is
no coarser rerun to make (brief 12 came out the same way and ran its single
attempt to completion, 116.1 min, reviewed). This driver therefore does NOT
kill the run at 45 minutes; it records limit_exceeded_45min and keeps going.
Stopping would have destroyed the run's own output (pmf writes the run JSON
only at the end). The orphan scan for this output file runs after exit (with
the Get-CimInstance check the session runs beside it). Peak memory of the
python child comes from psutil, polled while it runs.

Usage (from this folder):
  uv run --no-project --with psutil --with pillow --with numpy python -I runs/run_aoc2_ul.py --mode auto
  uv run --no-project --with psutil --with pillow --with numpy python -I runs/run_aoc2_ul.py --mode overlap
"""
import json
import os
import subprocess
import sys
import threading
import time

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))          # .../aoc2-26-01063/runs
AO = os.path.dirname(HERE)                                 # .../aoc2-26-01063
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(AO)))  # worktree root
SH = os.path.join(ROOT, "scripts", "pmf", "sugarhouse-26-01038")
PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")

NAME, FLOOR = "signalmax", 2
KEEP = ("port_dbm", "ports", "kmax", "thr", "bands", "span_db")
BRANCH_KEYS = {"connectors": "--branch-connectors", "jumpers": "--branch-jumpers",
               "diplexers": "--branch-diplexers"}
FLOOR_FILE = "aoc2_f2_walls.json"
ANTENNA = "westell_cs03_022_822"
NMAX = 60
STEP_PX = 4
MIN_CHANNEL_DBM = "7"           # brief 17 CD: Matt's new minimum (brief 12 used 5)
MAX_ANTS_PER_PORT = "4"
MIN_SQFT_PER_ANT = "1000"
RMAX = "16"
OVERLAP_TARGET = "0.1333"       # the brief 16 BA.3 value, unchanged
LIMIT_S = 45 * 60          # recorded, not used to kill (see the module note)

env = dict(os.environ)
env.pop("PYTHONPATH", None)
env["ROMTOOL_CONFIG"] = os.path.join(HERE, "config.json")
if not os.path.exists(env["ROMTOOL_CONFIG"]):
    sys.exit("run_aoc2_ul: temp config missing: %s" % env["ROMTOOL_CONFIG"])


def read_live():
    path = os.path.join(SH, "pmf_%s.json" % NAME)
    if not os.path.exists(path):
        sys.exit("run_aoc2_ul: live run file missing: %s" % path)
    with open(path) as fh:
        d = json.load(fh)
    for k in KEEP:
        if k not in d:
            sys.exit("run_aoc2_ul: %s has no %s" % (path, k))
    return d


def cmd_auto(args):
    OUT = os.path.join(HERE, "pmf_signalmax_f2_auto_ul.json")
    LOG = OUT[:-5] + ".log"
    cmd = ["uv", "run", "--no-project", "--with", "pillow", "--with", "numpy",
           "python", "-I", PMF, FLOOR_FILE, args["oem"], str(args["port_dbm"]),
           "--ports", str(args["ports"]), "--kmax", str(args["kmax"]),
           "--nmin", "1", "--nmax", str(NMAX), "--thr", str(-103.0),
           "--off", str(-30.8), "--cov", "95.0", "--floors", "3",
           "--bands", ",".join(args["bands"]), "--span", str(args["span_db"]),
           "--step-px", str(STEP_PX), "--min-sqft-per-ant", MIN_SQFT_PER_ANT,
           "--seed", "spread", "--wall-model", "multiwall_free_space",
           "--antenna", ANTENNA,
           "--riser-cable", str(args.get("riser_cable") or "coax_1_2in"),
           "--min-channel-dbm", MIN_CHANNEL_DBM,
           "--remotes-per-floor", "auto", "--rmax", RMAX,
           "--stop-rule", "target", "--max-ants-per-port", MAX_ANTS_PER_PORT,
           "--uplink", "on", "--sectors", "1",
           "--out", OUT]
    for key, flag in (("branch_cable_id", "--branch-cable"), ("splitter_family", "--splitter-family")):
        if (args.get("parts") or {}).get(key):
            cmd += [flag, args["parts"][key]]
    bl = args.get("branch_losses")
    if isinstance(bl, dict):
        for key, flag in BRANCH_KEYS.items():
            if bl.get(key) is not None:
                cmd += [flag, str(bl[key])]
    return OUT, LOG, cmd


def cmd_overlap(args):
    OUT = os.path.join(HERE, "pmf_signalmax_f2_overlap_ul.json")
    LOG = OUT[:-5] + ".log"
    bl = args.get("branch_losses") or {}
    parts = args.get("parts") or {}
    cmd = ["uv", "run", "--no-project", "--with", "pillow", "--with", "numpy",
           "python", "-I", PMF, FLOOR_FILE, args["oem"], str(args["port_dbm"]),
           "--ports", str(args["ports"]), "--kmax", str(args["kmax"]),
           "--nmin", "1", "--nmax", str(NMAX), "--thr", str(-103.0),
           "--off", str(-30.8), "--cov", "95.0", "--floors", "3",
           "--bands", ",".join(args["bands"]), "--span", str(args["span_db"]),
           "--res", str(args.get("res_db") or 0.25),
           "--step-px", str(STEP_PX), "--min-sqft-per-ant", MIN_SQFT_PER_ANT,
           "--min-channel-dbm", MIN_CHANNEL_DBM,
           "--max-ants-per-port", MAX_ANTS_PER_PORT,
           "--overlap-target", OVERLAP_TARGET,
           "--stop-rule", "target",
           "--seed", "overlap",
           "--wall-model", "multiwall_free_space", "--antenna", ANTENNA,
           "--riser-cable", str(args.get("riser_cable") or "coax_1_2in"),
           "--uplink", "on", "--sectors", "1",
           "--out", OUT]
    if parts.get("branch_cable_id"):
        cmd += ["--branch-cable", parts["branch_cable_id"]]
    if parts.get("splitter_family"):
        cmd += ["--splitter-family", parts["splitter_family"]]
    for key, flag in (("connectors", "--branch-connectors"),
                      ("jumpers", "--branch-jumpers"),
                      ("diplexers", "--branch-diplexers")):
        if key in bl and bl.get(key) is not None:
            cmd += [flag, str(bl[key])]
    return OUT, LOG, cmd


def main():
    argv = sys.argv[1:]
    if "--mode" in argv:
        i = argv.index("--mode")
        mode = argv[i + 1] if i + 1 < len(argv) else "auto"
    elif "overlap" in argv:
        mode = "overlap"
    else:
        mode = "auto"
    if mode not in ("auto", "overlap"):
        sys.exit("run_aoc2_ul: --mode auto|overlap")
    args = read_live()
    OUT, LOG, cmd = (cmd_auto if mode == "auto" else cmd_overlap)(args)
    print("run_aoc2_ul(%s): start %s" % (mode, time.strftime("%Y-%m-%d %H:%M:%S")),
          flush=True)
    print("run_aoc2_ul(%s): cmd: %s" % (mode, " ".join(cmd)), flush=True)
    t0 = time.time()
    peak_rss = [0]
    with open(LOG, "w") as fh:
        fh.write("run_aoc2_ul(%s): %s\n" % (mode, " ".join(cmd)))
        fh.flush()
        proc = subprocess.Popen(cmd, cwd=AO, stdout=fh, stderr=subprocess.STDOUT,
                                env=env)
        print("run_aoc2_ul(%s): wrapper pid %d (uv), log %s" % (mode, proc.pid, LOG),
              flush=True)

        def watch():
            parent = psutil.Process(proc.pid)
            while proc.poll() is None:
                total = 0
                try:
                    for p in [parent] + parent.children(recursive=True):
                        try:
                            total = max(total, p.memory_full_info().peak_wset)
                        except psutil.Error:
                            pass
                except psutil.Error:
                    pass
                peak_rss[0] = max(peak_rss[0], total)
                time.sleep(2.0)

        th = threading.Thread(target=watch, daemon=True)
        th.start()
        while True:
            try:
                proc.wait(timeout=10)
                break
            except subprocess.TimeoutExpired:
                _note_45min(t0, mode)
        th.join(timeout=5)
    dt = time.time() - t0
    new = {}
    if os.path.exists(OUT):
        with open(OUT) as fh:
            new = json.load(fh)
    ok = (proc.returncode == 0 and new and new.get("oem") is not None
          and new.get("port_dbm") == args["port_dbm"]
          and new.get("status") != "ENGINE_ERROR" and not new.get("engine_errors"))
    orphan = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            cl = " ".join(p.info["cmdline"] or [])
        except psutil.Error:
            continue
        if "pmf.py" in cl and OUT[:-5] in cl:
            orphan.append(p.info["pid"])
    ul_blk = new.get("uplink") or {}
    row = {"floor": FLOOR, "oem": args["oem"], "mode": mode,
           "port_dbm": args["port_dbm"], "ports": args["ports"],
           "kmax": args["kmax"], "bands": args["bands"], "span_db": args["span_db"],
           "ok": ok, "rc": proc.returncode,
           "status": new.get("status", "missing"),
           "design": [new.get("design_N"), new.get("design_k_fit")],
           "design_meets_target": new.get("design_meets_target"),
           "sqft_source": new.get("sqft_source"), "seed": new.get("seed"),
           "uplink_mode": ul_blk.get("mode"), "sectors": ul_blk.get("sectors"),
           "remote_nf_db": ul_blk.get("remote_nf_db"),
           "funneling": ul_blk.get("funneling"),
           "min_channel_dbm": float(MIN_CHANNEL_DBM), "rmax": int(RMAX),
           "max_ants_per_port": int(MAX_ANTS_PER_PORT),
           "remotes_per_floor": new.get("remotes_per_floor"),
           "engine_errors": new.get("engine_errors") or [],
           "rows_recorded": len(new.get("rows") or []),
           "duration_s": round(dt, 1),
           "limit_exceeded_45min": dt > LIMIT_S,
           "peak_working_set_bytes": peak_rss[0],
           "peak_working_set_mb": round(peak_rss[0] / (1024.0 * 1024.0), 1),
           "orphan_pmf_pids_after_exit": orphan,
           "out": OUT, "log": LOG,
           "brief": "brief 17 Part CD (settings: brief 12/16 + Matt's +7 minimum + uplink on sectors 1)"}
    rep_path = os.path.join(HERE, "signalmax_f2_%s_ul_run_report.json" % mode)
    with open(rep_path, "w") as fh:
        json.dump(row, fh, indent=1)
    print("run_aoc2_ul(%s): done %.1f min  design %s  ok=%s  rc=%s  peak %.1f MB  report %s"
          % (mode, dt / 60.0, row["design"], ok, proc.returncode,
             row["peak_working_set_mb"], rep_path), flush=True)
    if not ok:
        print("run_aoc2_ul(%s): engine errors: %s" % (mode, row["engine_errors"]),
              flush=True)


_notes = {"hit": False, "mode": None}
def _note_45min(t0, mode):
    """Notes when the 45-minute mark passes (once per mode); the single
    attempt keeps running (no coarser rung to rerun at, module note)."""
    if _notes["mode"] != mode:
        _notes["mode"] = mode
        _notes["hit"] = False
    if not _notes["hit"] and time.time() - t0 > LIMIT_S:
        _notes["hit"] = True
        print("run_aoc2_ul(%s): 45-minute mark passed, single attempt continues"
              % mode, flush=True)


if __name__ == "__main__":
    main()
