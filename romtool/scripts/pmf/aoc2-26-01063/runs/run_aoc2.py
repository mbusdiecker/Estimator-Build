"""run_aoc2.py: first pmf runs on the AOC2 (26-01063 Comnet GM Financial) drawn-wall
floors. Brief 11 Parts AI/AJ, Matt Busdiecker 2026-11-30.

Nine runs, two at a time at most: the 7 OEM suites against aoc2_f2_walls.json
(the typical floor) and q4000c against floors 1 and 3. Every run's arguments
come from the LIVE Sugar House pmf_<name>.json (the same fields rerun_all.py
reads), except the antenna, which is westell_cs03_022_822 (ideal circle) for
all: wall-model multiwall_free_space, seed spread, threshold -103, coverage
target 95 on the minimum band, offset -30.8, floors 3, nmax 60, nmin 1,
min-sqft-per-ant 1000. The temp config runs/config.json (a copy of
config/default.json with propagation.reflection_gain_enabled true) reaches the
children through ROMTOOL_CONFIG. The Sugar House folder is read-only here.

A run that passes 45 minutes is stopped and rerun at --step-px 4 (brief 11
AJ.3); the report records it. An engine error is a result (exit 2, status
ENGINE_ERROR), never 0% coverage.

Usage (from this folder):
  uv run --no-project --with pillow --with numpy python -I runs/run_aoc2.py
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))          # .../aoc2-26-01063/runs
AO = os.path.dirname(HERE)                                 # .../aoc2-26-01063
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(AO)))  # worktree root
SH = os.path.join(ROOT, "scripts", "pmf", "sugarhouse-26-01038")
PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")

RUNS = [("q4000c", 2), ("signalmax", 2), ("comba_mruc", 2), ("adxv_lpr_lo", 2),
        ("adxv_lpr_hi", 2), ("adxv_mid37", 2), ("sdrc_only", 2), ("q4000c", 1),
        ("q4000c", 3)]
KEEP = ("port_dbm", "ports", "kmax", "thr", "bands", "span_db")
BRANCH_KEYS = {"connectors": "--branch-connectors", "jumpers": "--branch-jumpers",
               "diplexers": "--branch-diplexers"}
FLOOR_FILES = {1: "aoc2_f1_walls.json", 2: "aoc2_f2_walls.json", 3: "aoc2_f3_walls.json"}
ANTENNA = "westell_cs03_022_822"
NMAX = 60
LIMIT_S = 45 * 60          # brief AJ.3: stop a run over 45 minutes, rerun at step 4
WORKERS = 2                # brief AJ.2: two at a time at most

env = dict(os.environ)
env.pop("PYTHONPATH", None)
env["ROMTOOL_CONFIG"] = os.path.join(HERE, "config.json")
if not os.path.exists(env["ROMTOOL_CONFIG"]):
    sys.exit("run_aoc2: temp config missing: %s" % env["ROMTOOL_CONFIG"])

report = {}
lock = threading.Lock()


def read_live(name):
    path = os.path.join(SH, "pmf_%s.json" % name)
    if not os.path.exists(path):
        sys.exit("run_aoc2: live run file missing: %s" % path)
    with open(path) as fh:
        d = json.load(fh)
    for k in KEEP:
        if k not in d:
            sys.exit("run_aoc2: %s has no %s" % (path, k))
    return d


def pmf_cmd(name, args, floor_file, step_px, out, log):
    cmd = ["uv", "run", "--no-project", "--with", "pillow", "--with", "numpy",
           "python", "-I", PMF, floor_file, args["oem"], str(args["port_dbm"]),
           "--ports", str(args["ports"]), "--kmax", str(args["kmax"]),
           "--nmin", "1", "--nmax", str(NMAX), "--thr", str(-103.0),
           "--off", str(-30.8), "--cov", "95.0", "--floors", "3",
           "--bands", ",".join(args["bands"]), "--span", str(args["span_db"]),
           "--step-px", str(step_px), "--min-sqft-per-ant", "1000", "--seed", "spread",
           "--wall-model", "multiwall_free_space", "--antenna", ANTENNA,
           "--riser-cable", str(args.get("riser_cable") or "coax_1_2in"),
           "--out", out]
    for key, flag in (("branch_cable_id", "--branch-cable"), ("splitter_family", "--splitter-family")):
        if (args.get("parts") or {}).get(key):
            cmd += [flag, args["parts"][key]]
    bl = args.get("branch_losses")
    if isinstance(bl, dict):
        for key, flag in BRANCH_KEYS.items():
            if bl.get(key) is not None:
                cmd += [flag, str(bl[key])]
    return cmd


def run_one(name, fl):
    """One engine run; on a >45 min first attempt, stop and rerun at step 4."""
    args = read_live(name)
    floor_file = FLOOR_FILES[fl]
    out = os.path.join(HERE, "pmf_%s_f%d.json" % (name, fl))
    log = out[:-5] + ".log"
    attempts = []
    for step_px in (2, 4):
        cmd = pmf_cmd(name, args, floor_file, step_px, out, log)
        t0 = time.time()
        with open(log, "w") as fh:
            proc = subprocess.Popen(cmd, cwd=AO, stdout=fh, stderr=subprocess.STDOUT,
                                    env=env)
            stopped = False
            while True:
                try:
                    proc.wait(timeout=10)
                    break
                except subprocess.TimeoutExpired:
                    if step_px == 2 and time.time() - t0 > LIMIT_S:
                        proc.terminate()
                        proc.wait()
                        stopped = True
                        break
        dt = time.time() - t0
        attempts.append({"step_px": step_px, "duration_s": round(dt, 1),
                         "stopped_over_45min": stopped, "rc": proc.returncode})
        if not stopped:
            break
    new = {}
    if os.path.exists(out):
        with open(out) as fh:
            new = json.load(fh)
    ok = (attempts[-1]["rc"] == 0 and new and new.get("oem") is not None
          and new.get("port_dbm") == args["port_dbm"]
          and new.get("status") != "ENGINE_ERROR" and not new.get("engine_errors"))
    row = {"floor": fl, "oem": args["oem"], "port_dbm": args["port_dbm"],
           "ports": args["ports"], "kmax": args["kmax"], "bands": args["bands"],
           "span_db": args["span_db"], "ok": ok,
           "status": new.get("status", "missing"),
           "design": [new.get("design_N"), new.get("design_k_fit")],
           "seed": new.get("seed"), "attempts": attempts,
           "engine_errors": new.get("engine_errors") or [],
           "duration_s": sum(a["duration_s"] for a in attempts),
           "step_px_final": attempts[-1]["step_px"],
           "out": out, "log": log}
    with lock:
        report["%s_f%d" % (name, fl)] = row
        print("run_aoc2: %-18s %s  design %s  %.1f min  step %s" % (
            "%s_f%d" % (name, fl), "ok" if ok else "FAIL", row["design"],
            row["duration_s"] / 60.0, row["step_px_final"]), flush=True)


def main():
    live_sdrc = read_live("sdrc_only")
    if live_sdrc.get("port_dbm") != 15.77 or live_sdrc.get("ports") != 3:
        sys.exit("run_aoc2: live SDRC args drifted (port_dbm=%r ports=%r)" % (
            live_sdrc.get("port_dbm"), live_sdrc.get("ports")))
    print("run_aoc2: %d runs, %d workers, limit %d min per attempt" % (
        len(RUNS), WORKERS, LIMIT_S // 60), flush=True)
    threads = [threading.Thread(target=run_one, args=(n, fl)) for n, fl in RUNS]
    running = []
    for t in threads:                    # simple two-at-a-time gate on the queue
        while len([r for r in running if r.is_alive()]) >= WORKERS:
            time.sleep(5)
        t.start()
        running.append(t)
    for t in running:
        t.join()
    rep_path = os.path.join(HERE, "aoc2_run_report.json")
    with open(rep_path, "w") as fh:
        json.dump({"runs": report, "antenna": ANTENNA, "nmax": NMAX,
                   "limit_s_per_attempt": LIMIT_S}, fh, indent=1)
    bad = [k for k, r in report.items() if not r["ok"]]
    print("run_aoc2: report written: %s" % rep_path, flush=True)
    if bad:
        print("run_aoc2: FAILED RUNS: %s" % ", ".join(bad), flush=True)
    else:
        print("run_aoc2: all %d runs completed" % len(report), flush=True)


if __name__ == "__main__":
    main()
