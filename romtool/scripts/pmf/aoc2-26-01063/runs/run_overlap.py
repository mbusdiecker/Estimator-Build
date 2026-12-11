"""run_overlap.py: the brief 16 Part BE run -- --seed overlap on
aoc2_f2_walls.json.

The brief 12 SignalMax settings from runs/run_greedy.py (brief 11 settings:
port 17 dBm, ports 4, kmax 4, bands B12_700/B5_850/B2_1900/B66_2100, span 60,
res 0.25, thr -103, offset -30.8, coverage 95 on the minimum band, floors 3,
min-sqft-per-ant 1000, wall-model multiwall_free_space, antenna
westell_cs03_022_822, the Sugar House parts and branch hardware), --step-px 4,
--min-sqft-per-ant 1000, --min-channel-dbm 7 (Matt 2026-12-01, raised from
+5; the brief 16 default in pmf stays None, so it is set here on the command
line only), --max-ants-per-port 4, --stop-rule target, --nmax 60, with
--seed overlap and --overlap-target 0.1333 (the brief 16 BA.3 starting
value, to be fitted). R comes from the seed (brief 16 BA.10: no
--remotes-per-floor passed, pmf refuses auto with --seed overlap). Output in
this folder:
  pmf_signalmax_f2_overlap.json and .log

The temp config runs/config.json reaches the child through ROMTOOL_CONFIG. A
run over 45 minutes is stopped with the WHOLE process tree (the uv wrapper
and the python that runs pmf.py, brief 12 lesson: stopping only the wrapper
leaves an orphan) and the stop is reported. Peak memory of the python child
comes from psutil, polled while it runs.

Usage (from this folder):
  uv run --no-project --with psutil --with pillow --with numpy python -I runs/run_overlap.py
"""
import json
import os
import subprocess
import sys
import threading
import time

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(AO)))
PMF = os.path.join(ROOT, "romtool", "scripts", "pmf", "pmf.py")
if not os.path.exists(PMF):
    PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")
SH = os.path.join(ROOT, "scripts", "pmf", "sugarhouse-26-01038")
FLOOR = os.path.join(AO, "aoc2_f2_walls.json")
CONFIG = os.path.join(HERE, "config.json")
OUT = os.path.join(HERE, "pmf_signalmax_f2_overlap.json")
LOG = OUT[:-5] + ".log"

NAME = "signalmax"
NMAX = 60
STEP_PX = 4
MIN_CHANNEL_DBM = "7"
MAX_ANTS_PER_PORT = "4"
OVERLAP_TARGET = "0.1333"
LIMIT_S = 45 * 60          # brief 16 Part BE: a run over 45 minutes is stopped

env = dict(os.environ)
env.pop("PYTHONPATH", None)
env["ROMTOOL_CONFIG"] = CONFIG


def check_inputs():
    for path, what in ((CONFIG, "temp config"), (FLOOR, "floor file")):
        if not os.path.exists(path):
            sys.exit("run_overlap: missing %s: %s" % (what, path))
    path = os.path.join(SH, "pmf_%s.json" % NAME)
    if not os.path.exists(path):
        sys.exit("run_overlap: live run file missing: %s" % path)
    with open(path) as fh:
        d = json.load(fh)
    for k in ("port_dbm", "ports", "kmax", "thr", "bands", "span_db"):
        if k not in d:
            sys.exit("run_overlap: %s has no %s" % (path, k))
    return d


def cmd_for(d):
    bl = d.get("branch_losses") or {}
    parts = d.get("parts") or {}
    cmd = ["uv", "run", "--no-project", "--with", "pillow", "--with", "numpy",
           "python", "-I", PMF, FLOOR, d["oem"], str(d["port_dbm"]),
           "--ports", str(d["ports"]), "--kmax", str(d["kmax"]),
           "--nmin", "1", "--nmax", str(NMAX), "--thr", str(-103.0),
           "--off", str(-30.8), "--cov", "95.0", "--floors", "3",
           "--bands", ",".join(d["bands"]), "--span", str(d["span_db"]),
           "--res", str(d["res_db"]),
           "--step-px", str(STEP_PX), "--min-sqft-per-ant", "1000",
           "--min-channel-dbm", MIN_CHANNEL_DBM,
           "--max-ants-per-port", MAX_ANTS_PER_PORT,
           "--overlap-target", OVERLAP_TARGET,
           "--stop-rule", "target",
           "--seed", "overlap",
           "--wall-model", "multiwall_free_space",
           "--antenna", "westell_cs03_022_822",
           "--riser-cable", str(d.get("riser_cable") or "coax_1_2in"),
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
    return cmd


DATA = check_inputs()
DATA.setdefault("oem", NAME.title() if NAME != "signalmax" else "SignalMax")
CMD = cmd_for(DATA)
print("run_overlap: starting (limit %d min): %s" % (LIMIT_S // 60, " ".join(CMD)),
      flush=True)
t0 = time.time()
peak_rss = [0]

with open(LOG, "w") as fh:
    fh.write("run_overlap: %s\n" % " ".join(CMD))
    fh.flush()
    proc = subprocess.Popen(CMD, cwd=AO, stdout=fh, stderr=subprocess.STDOUT, env=env)
    stopped = False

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
            if time.time() - t0 > LIMIT_S:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               capture_output=True)
                proc.wait()
                stopped = True
                break
    th.join(timeout=5)

dt = time.time() - t0
new = {}
if os.path.exists(OUT):
    with open(OUT) as fh:
        new = json.load(fh)
ok = (not stopped and proc.returncode == 0 and new
      and new.get("seed") == "overlap" and new.get("status") is None
      and not new.get("engine_errors"))
left = []
for p in psutil.process_iter(["pid", "cmdline"]):
    try:
        cl = " ".join(p.info["cmdline"] or [])
    except psutil.Error:
        continue
    if "pmf.py" in cl and "pmf_signalmax_f2_overlap" in cl:
        left.append(p.info["pid"])
rep = {"ok": ok, "rc": proc.returncode, "duration_s": round(dt, 1),
       "stopped_over_45min": stopped, "peak_working_set_bytes": peak_rss[0],
       "peak_working_set_mb": round(peak_rss[0] / (1024.0 * 1024.0), 1),
       "orphan_pmf_pids_after_exit": left,
       "design": [new.get("design_N"), new.get("design_k_fit")],
       "n_rows": len(new.get("rows") or []),
       "overlap_build_n_antennas": (new.get("overlap_build") or {}).get("n_antennas"),
       "overlap_build_stop_rule": (new.get("overlap_build") or {}).get("stop_rule"),
       "out": OUT, "log": LOG}
rep_path = os.path.join(HERE, "overlap_run_report.json")
with open(rep_path, "w") as fh:
    json.dump(rep, fh, indent=1)
print("run_overlap: %s design %s  %.1f min  peak %.1f MB  orphans %s  report %s"
      % ("ok" if ok else "FAIL", rep["design"], dt / 60.0, rep["peak_working_set_mb"],
         left, rep_path), flush=True)
