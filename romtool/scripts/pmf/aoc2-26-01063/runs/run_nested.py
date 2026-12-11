"""run_nested.py: the brief 13 Part AP runs -- --seed nested on aoc2_f2_walls.json.

Two runs, two at a time at most (two workers, so both at once here): the brief
11 signalmax settings, unchanged (port 17 dBm, ports 4, kmax 4, bands
B12_700/B5_850/B2_1900/B66_2100, span 60, res 0.25, thr -103, offset -30.8,
coverage 95 on the minimum band, floors 3, min-sqft-per-ant 1000,
wall-model multiwall_free_space, antenna westell_cs03_022_822, the Sugar
House parts and branch hardware), with --step-px 4, --remotes-per-floor 1,
--nmax 60, --nmin 1, no channel minimum, no port cap and the default stop
rule, once each with --nudge off and --nudge edge. Outputs in this folder:
  pmf_signalmax_f2_nested_<nudge>.json and .log

The temp config runs/config.json reaches the children through ROMTOOL_CONFIG.
A run over 45 minutes is stopped with the WHOLE process tree (the uv wrapper
and the python that runs pmf.py, brief 12 lesson: stopping only the wrapper
leaves an orphan) and the stop is reported; the brief fixes --step-px 4, so
there is no coarser-step rerun.

Usage (from this folder):
  uv run --no-project --with pillow --with numpy python -I runs/run_nested.py
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(AO)))
PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")
SPREAD_RUN = os.path.join(HERE, "pmf_signalmax_f2.json")
FLOOR = os.path.join(AO, "aoc2_f2_walls.json")
CONFIG = os.path.join(HERE, "config.json")

NUDGES = ["off", "edge"]
LIMIT_S = 45 * 60          # brief 13 Part AP: a run over 45 minutes is stopped
WORKERS = 2                # brief 13 Part AP: two runs at a time at most

env = dict(os.environ)
env.pop("PYTHONPATH", None)
env["ROMTOOL_CONFIG"] = CONFIG

lock = threading.Lock()
report = {}


def check_inputs():
    for path, what in ((CONFIG, "temp config"), (FLOOR, "floor file"),
                       (SPREAD_RUN, "brief 11 run")):
        if not os.path.exists(path):
            sys.exit("run_nested: missing %s: %s" % (what, path))
    with open(SPREAD_RUN) as fh:
        d = json.load(fh)
    guard = {"oem": "SignalMax", "port_dbm": 17.0, "ports": 4, "kmax": 4,
             "span_db": 60.0, "res_db": 0.25, "cov_target": 95.0, "thr": -103.0,
             "off": -30.8, "nmax": 60, "floors": 3}
    for k, v in guard.items():
        if d.get(k) != v:
            sys.exit("run_nested: brief 11 signalmax run drifted (%s=%r, want %r)"
                     % (k, d.get(k), v))
    return d


def cmd_for(nudge, d):
    bl = d.get("branch_losses") or {}
    parts = d.get("parts") or {}
    cmd = ["uv", "run", "--no-project", "--with", "pillow", "--with", "numpy",
           "python", "-I", PMF, FLOOR, d["oem"], str(d["port_dbm"]),
           "--ports", str(d["ports"]), "--kmax", str(d["kmax"]),
           "--nmin", "1", "--nmax", "60", "--thr", str(-103.0),
           "--off", str(-30.8), "--cov", "95.0", "--floors", "3",
           "--bands", ",".join(d["bands"]), "--span", str(d["span_db"]),
           "--res", str(d["res_db"]),
           "--step-px", "4", "--min-sqft-per-ant", "1000",
           "--remotes-per-floor", "1",
           "--seed", "nested", "--nudge", nudge,
           "--wall-model", "multiwall_free_space",
           "--antenna", "westell_cs03_022_822",
           "--riser-cable", str(d.get("riser_cable") or "coax_1_2in"),
           "--out", os.path.join(HERE, "pmf_signalmax_f2_nested_%s.json" % nudge)]
    if parts.get("branch_cable_id"):
        cmd += ["--branch-cable", parts["branch_cable_id"]]
    if parts.get("splitter_family"):
        cmd += ["--splitter-family", parts["splitter_family"]]
    for key, flag in (("connectors", "--branch-connectors"),
                      ("jumpers", "--branch-jumpers"),
                      ("diplexers", "--branch-diplexers")):
        if key in bl and bl.get(key) is not None:
            cmd += [flag, str(bl[key])]
    return cmd


def run_one(nudge):
    out = os.path.join(HERE, "pmf_signalmax_f2_nested_%s.json" % nudge)
    log = out[:-5] + ".log"
    cmd = cmd_for(nudge, DATA)
    t0 = time.time()
    with open(log, "w") as fh:
        fh.write("run_nested: %s\n" % " ".join(cmd))
        fh.flush()
        proc = subprocess.Popen(cmd, cwd=AO, stdout=fh, stderr=subprocess.STDOUT, env=env)
        stopped = False
        while True:
            try:
                proc.wait(timeout=10)
                break
            except subprocess.TimeoutExpired:
                if time.time() - t0 > LIMIT_S:
                    # stop the whole tree: the uv wrapper AND the python that
                    # runs pmf.py (brief 12 lesson: the wrapper alone leaves an
                    # orphan python that overwrites finished results)
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                   capture_output=True)
                    proc.wait()
                    stopped = True
                    break
    dt = time.time() - t0
    new = {}
    if os.path.exists(out):
        with open(out) as fh:
            new = json.load(fh)
    ok = (not stopped and proc.returncode == 0 and new
          and new.get("seed") == "nested" and new.get("nudge") == nudge
          and new.get("status") is None and not new.get("engine_errors"))
    row = {"nudge": nudge, "ok": ok, "rc": proc.returncode,
           "duration_s": round(dt, 1), "stopped_over_45min": stopped,
           "step_px": new.get("step_px"), "run_seed": new.get("seed"),
           "run_nudge": new.get("nudge"),
           "design": [new.get("design_N"), new.get("design_k_fit")],
           "n_rows": len(new.get("rows") or []),
           "circle_r_first": ((new.get("rows") or [{}])[0].get("circle_r_m")),
           "circle_r_last": ((new.get("rows") or [{}])[-1].get("circle_r_m")),
           "out": out, "log": log}
    with lock:
        report["nested_%s" % nudge] = row
        print("run_nested: nudge %-4s %s design %s  %.1f min  circle_r_m %s..%s" % (
            nudge, "ok" if ok else "FAIL", row["design"], dt / 60.0,
            row["circle_r_first"], row["circle_r_last"]), flush=True)


DATA = check_inputs()
print("run_nested: %d runs (%s), %d workers, limit %d min, floor aoc2_f2_walls.json"
      % (len(NUDGES), "/".join(NUDGES), WORKERS, LIMIT_S // 60), flush=True)
threads = [threading.Thread(target=run_one, args=(n,)) for n in NUDGES]
running = []
for t in threads:                    # two-at-a-time gate on the queue
    while len([r for r in running if r.is_alive()]) >= WORKERS:
        time.sleep(5)
    t.start()
    running.append(t)
for t in running:
    t.join()
rep_path = os.path.join(HERE, "nested_run_report.json")
with open(rep_path, "w") as fh:
    json.dump({"runs": report, "limit_s_per_run": LIMIT_S,
               "floor": FLOOR, "config": CONFIG}, fh, indent=1)
print("run_nested: report written: %s" % rep_path, flush=True)
bad = [k for k, r in report.items() if not r["ok"]]
print(("run_nested: FAILED RUNS: %s" % ", ".join(bad)) if bad
      else "run_nested: all %d runs completed" % len(report), flush=True)
