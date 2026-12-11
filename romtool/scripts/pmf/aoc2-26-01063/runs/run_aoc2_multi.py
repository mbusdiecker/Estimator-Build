"""run_aoc2_multi.py: brief 12 Part AL, Matt Busdiecker 2026-12-01 (drive session on Hermes).

One detached run: pmf signalmax on aoc2_f2_walls.json with --remotes-per-floor
auto and the four Matt design rules (--min-sqft-per-ant 1000, --min-channel-dbm
5, --max-ants-per-port 4, --stop-rule target). Copied from runs/run_aoc2.py
(that file is untouched); the brief 11 run outputs are not reused, the outputs
here are pmf_signalmax_f2_auto.json and .log in this folder. Everything else is
the brief 11 settings: arguments from the LIVE Sugar House pmf_signalmax.json
(the same fields rerun_all.py reads), temp config runs/config.json through
ROMTOOL_CONFIG, antenna westell_cs03_022_822 (ideal circle), wall model
multiwall_free_space, seed spread, thr -103, offset -30.8, coverage 95 on the
minimum band, floors 3, nmin 1, nmax 60, step px 4.

The brief 12 run starts at --step-px 4, so the 45 minute rule (brief 11 AJ.3)
has no coarser rung to raise to; this driver runs the single attempt to
completion and records the wall time (brief 11 attempt-2 policy). An engine
error is a result (exit 2, status ENGINE_ERROR), never 0% coverage.
"""
import json
import os
import subprocess
import sys
import time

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
MIN_CHANNEL_DBM = "5"
RMAX = "16"
MAX_ANTS_PER_PORT = "4"
OUT = os.path.join(HERE, "pmf_signalmax_f2_auto.json")
LOG = OUT[:-5] + ".log"

env = dict(os.environ)
env.pop("PYTHONPATH", None)
env["ROMTOOL_CONFIG"] = os.path.join(HERE, "config.json")
if not os.path.exists(env["ROMTOOL_CONFIG"]):
    sys.exit("run_aoc2_multi: temp config missing: %s" % env["ROMTOOL_CONFIG"])


def read_live():
    path = os.path.join(SH, "pmf_%s.json" % NAME)
    if not os.path.exists(path):
        sys.exit("run_aoc2_multi: live run file missing: %s" % path)
    with open(path) as fh:
        d = json.load(fh)
    for k in KEEP:
        if k not in d:
            sys.exit("run_aoc2_multi: %s has no %s" % (path, k))
    return d


def pmf_cmd(args):
    cmd = ["uv", "run", "--no-project", "--with", "pillow", "--with", "numpy",
           "python", "-I", PMF, FLOOR_FILE, args["oem"], str(args["port_dbm"]),
           "--ports", str(args["ports"]), "--kmax", str(args["kmax"]),
           "--nmin", "1", "--nmax", str(NMAX), "--thr", str(-103.0),
           "--off", str(-30.8), "--cov", "95.0", "--floors", "3",
           "--bands", ",".join(args["bands"]), "--span", str(args["span_db"]),
           "--step-px", str(STEP_PX), "--min-sqft-per-ant", "1000", "--seed", "spread",
           "--wall-model", "multiwall_free_space", "--antenna", ANTENNA,
           "--riser-cable", str(args.get("riser_cable") or "coax_1_2in"),
           "--min-channel-dbm", MIN_CHANNEL_DBM,
           "--remotes-per-floor", "auto", "--rmax", RMAX,
           "--stop-rule", "target", "--max-ants-per-port", MAX_ANTS_PER_PORT,
           "--out", OUT]
    for key, flag in (("branch_cable_id", "--branch-cable"), ("splitter_family", "--splitter-family")):
        if (args.get("parts") or {}).get(key):
            cmd += [flag, args["parts"][key]]
    bl = args.get("branch_losses")
    if isinstance(bl, dict):
        for key, flag in BRANCH_KEYS.items():
            if bl.get(key) is not None:
                cmd += [flag, str(bl[key])]
    return cmd


def main():
    args = read_live()
    cmd = pmf_cmd(args)
    print("run_aoc2_multi: signalmax f2 auto, out %s" % OUT, flush=True)
    print("run_aoc2_multi: cmd: %s" % " ".join(cmd), flush=True)
    t0 = time.time()
    with open(LOG, "w") as fh:
        proc = subprocess.Popen(cmd, cwd=AO, stdout=fh, stderr=subprocess.STDOUT,
                                env=env)
        print("run_aoc2_multi: wrapper pid %d (uv), start %s" % (
            proc.pid, time.strftime("%Y-%m-%d %H:%M:%S")), flush=True)
        proc.wait()                      # single attempt, no stop: step 4 is the last rung
    dt = time.time() - t0
    new = {}
    if os.path.exists(OUT):
        with open(OUT) as fh:
            new = json.load(fh)
    ok = (proc.returncode == 0 and new and new.get("oem") is not None
          and new.get("port_dbm") == args["port_dbm"]
          and new.get("status") != "ENGINE_ERROR" and not new.get("engine_errors"))
    row = {"floor": FLOOR, "oem": args["oem"], "port_dbm": args["port_dbm"],
           "ports": args["ports"], "kmax": args["kmax"], "bands": args["bands"],
           "span_db": args["span_db"], "ok": ok, "rc": proc.returncode,
           "status": new.get("status", "missing"),
           "design": [new.get("design_N"), new.get("design_k_fit")],
           "design_meets_target": new.get("design_meets_target"),
           "sqft_source": new.get("sqft_source"),
           "seed": new.get("seed"), "step_px": STEP_PX,
           "min_channel_dbm": float(MIN_CHANNEL_DBM), "rmax": int(RMAX),
           "max_ants_per_port": int(MAX_ANTS_PER_PORT), "remotes_per_floor": "auto",
           "engine_errors": new.get("engine_errors") or [],
           "rows_recorded": len(new.get("rows") or []),
           "duration_s": round(dt, 1),
           "out": OUT, "log": LOG,
           "brief": "brief 12 Part AL (Settings: brief 11 + Matt 2026-11-30/12-01 rules)"}
    rep_path = os.path.join(HERE, "signalmax_f2_auto_run_report.json")
    with open(rep_path, "w") as fh:
        json.dump(row, fh, indent=1)
    print("run_aoc2_multi: done %.1f min  design %s  ok=%s  rc=%s  report %s" % (
        dt / 60.0, row["design"], ok, proc.returncode, rep_path), flush=True)
    if not ok:
        print("run_aoc2_multi: engine errors: %s" % (row["engine_errors"],), flush=True)


if __name__ == "__main__":
    main()
