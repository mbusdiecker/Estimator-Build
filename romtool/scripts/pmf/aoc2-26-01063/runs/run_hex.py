"""run_hex.py: the brief 14 Part AT run -- --seed hex on aoc2_f2_walls.json.

The brief 11 signalmax settings, unchanged (port 17 dBm, ports 4, kmax 4,
bands B12_700/B5_850/B2_1900/B66_2100, span 60, res 0.25, thr -103, offset
-30.8, coverage 95 on the minimum band, floors 3, min-sqft-per-ant 1000,
wall-model multiwall_free_space, antenna westell_cs03_022_822, the Sugar
House parts and branch hardware), with --step-px 4, --remotes-per-floor 1,
--nmax 60, --nmin 1, no channel minimum, no port cap and the default stop
rule, with --seed hex. Output in this folder:
  pmf_signalmax_f2_hex.json and .log

The temp config runs/config.json reaches the child through ROMTOOL_CONFIG. A
run over 45 minutes is stopped with the WHOLE process tree (the uv wrapper
and the python that runs pmf.py, brief 12 lesson: stopping only the wrapper
leaves an orphan) and the stop is reported. Peak memory of the python child
comes from psutil (PeakWorkingSetSize from GetProcessMemoryInfo), polled
while it runs, so the driver can report the AR.2 / AU peak.

Usage (from this folder):
  uv run --no-project --with psutil python -I runs/run_hex.py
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
SPREAD_RUN = os.path.join(HERE, "pmf_signalmax_f2.json")
FLOOR = os.path.join(AO, "aoc2_f2_walls.json")
CONFIG = os.path.join(HERE, "config.json")
OUT = os.path.join(HERE, "pmf_signalmax_f2_hex.json")
LOG = OUT[:-5] + ".log"

LIMIT_S = 45 * 60          # brief 14 Part AT: a run over 45 minutes is stopped

env = dict(os.environ)
env.pop("PYTHONPATH", None)
env["ROMTOOL_CONFIG"] = CONFIG


def check_inputs():
    for path, what in ((CONFIG, "temp config"), (FLOOR, "floor file"),
                       (SPREAD_RUN, "brief 11 run")):
        if not os.path.exists(path):
            sys.exit("run_hex: missing %s: %s" % (what, path))
    with open(SPREAD_RUN) as fh:
        d = json.load(fh)
    guard = {"oem": "SignalMax", "port_dbm": 17.0, "ports": 4, "kmax": 4,
             "span_db": 60.0, "res_db": 0.25, "cov_target": 95.0, "thr": -103.0,
             "off": -30.8, "nmax": 60, "floors": 3}
    for k, v in guard.items():
        if d.get(k) != v:
            sys.exit("run_hex: brief 11 signalmax run drifted (%s=%r, want %r)"
                     % (k, d.get(k), v))
    return d


def cmd_for(d):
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
           "--seed", "hex",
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
CMD = cmd_for(DATA)
print("run_hex: starting (limit %d min): %s" % (LIMIT_S // 60, " ".join(CMD)), flush=True)
t0 = time.time()
peak_rss = [0]

with open(LOG, "w") as fh:
    fh.write("run_hex: %s\n" % " ".join(CMD))
    fh.flush()
    proc = subprocess.Popen(CMD, cwd=AO, stdout=fh, stderr=subprocess.STDOUT, env=env)
    stopped = False

    def watch():
        """Poll the whole child tree's peak + current working set."""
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
                # stop the whole tree: the uv wrapper AND the python that
                # runs pmf.py (brief 12 lesson: the wrapper alone leaves an
                # orphan python that overwrites finished results)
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
      and new.get("seed") == "hex" and new.get("status") is None
      and not new.get("engine_errors"))
# verify no orphan pmf.py process for this output file is left over
left = []
for p in psutil.process_iter(["pid", "cmdline"]):
    try:
        cl = " ".join(p.info["cmdline"] or [])
    except psutil.Error:
        continue
    if "pmf.py" in cl and "pmf_signalmax_f2_hex" in cl:
        left.append(p.info["pid"])
rep = {"ok": ok, "rc": proc.returncode, "duration_s": round(dt, 1),
       "stopped_over_45min": stopped, "peak_working_set_bytes": peak_rss[0],
       "peak_working_set_mb": round(peak_rss[0] / (1024.0 * 1024.0), 1),
       "orphan_pmf_pids_after_exit": left,
       "design": [new.get("design_N"), new.get("design_k_fit")],
       "n_rows": len(new.get("rows") or []),
       "out": OUT, "log": LOG}
rep_path = os.path.join(HERE, "hex_run_report.json")
with open(rep_path, "w") as fh:
    json.dump(rep, fh, indent=1)
print("run_hex: %s design %s  %.1f min  peak %.1f MB  orphans %s  report %s"
      % ("ok" if ok else "FAIL", rep["design"], dt / 60.0, rep["peak_working_set_mb"],
         left, rep_path), flush=True)
