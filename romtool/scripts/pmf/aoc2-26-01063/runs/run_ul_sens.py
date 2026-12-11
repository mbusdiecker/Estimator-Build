"""run_ul_sens.py: brief 17 Part CE's uplink sensitivity at the design N.

For one run mode (auto / overlap), reads that run's UL output
(pmf_signalmax_f2_<mode>_ul.json) to get the design N and the design row,
then re-runs pmf at the design state once per uplink config move:

  edge_rbs   3 and 9   (+/- half of the config's 6)
  ul_sinr_db 3 and -3  (+/- 3 dB)
  margin_db  3 and -3  (+/- 3 dB)

one move at a time, everything else the run's own settings. Each move gets
its own temp config (runs/config_sens_<case>.json, a copy of runs/config.json
with one uplink value moved and a note). pmf runs --uplink on --sectors 1 at
--nmin/--nmax = design N with the recorded remote count fixed
(--remotes-per-floor R for the auto run; the overlap run keeps its seed).
Outputs ul_sens_<mode>_<case>.json plus a summary
(signalmax_f2_<mode>_ul_sens_report.json) carrying, per case, the row's
ul_cov_by_band / ul_cov_min / ul_max_pl_db / system_nf_db.

No prices. No tuning: every moved value is the delta the brief asks for,
applied to the config value, and recorded.
"""
import json
import os
import subprocess
import sys
import time

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(AO)))
SH = os.path.join(ROOT, "scripts", "pmf", "sugarhouse-26-01038")
PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")
NAME, FLOOR = "signalmax", 2
KEEP = ("port_dbm", "ports", "kmax", "thr", "bands", "span_db")
FLOOR_FILE = "aoc2_f2_walls.json"
ANTENNA = "westell_cs03_022_822"
STEP_PX = 4
MIN_CHANNEL_DBM = "7"
MAX_ANTS_PER_PORT = "4"
OVERLAP_TARGET = "0.1333"

CASES = [
    ("edge_3", "edge_rbs", 3, "+/- half of the config edge_rbs 6"),
    ("edge_9", "edge_rbs", 9, "+/- half of the config edge_rbs 6"),
    ("sinr_3", "ul_sinr_db", 3.0, "+/- 3 dB"),
    ("sinr_m3", "ul_sinr_db", -3.0, "+/- 3 dB"),
    ("margin_3", "margin_db", 3.0, "+/- 3 dB"),
    ("margin_m3", "margin_db", -3.0, "+/- 3 dB"),
]


def read_live():
    path = os.path.join(SH, "pmf_%s.json" % NAME)
    with open(path) as fh:
        d = json.load(fh)
    for k in KEEP:
        if k not in d:
            sys.exit("run_ul_sens: %s has no %s" % (path, k))
    return d


def main():
    argv = sys.argv[1:]
    mode = "overlap" if "overlap" in argv else "auto"
    src = os.path.join(HERE, "pmf_signalmax_f2_%s_ul.json" % mode)
    if not os.path.exists(src):
        sys.exit("run_ul_sens: run JSON missing: %s" % src)
    with open(src) as fh:
        runj = json.load(fh)
    design_n = runj.get("design_N")
    rows = runj.get("rows") or []
    drow = next((r for r in rows if r["N"] == design_n), None) if design_n else None
    if not design_n or drow is None:
        print("run_ul_sens(%s): no design_N in %s; sensitivity skipped"
              % (mode, os.path.basename(src)), flush=True)
        return
    fixed_r = drow.get("remotes_per_floor")
    args = read_live()
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    base_cfg = os.environ.get("ROMTOOL_CONFIG") or os.path.join(HERE, "config.json")
    if not os.path.exists(base_cfg):
        sys.exit("run_ul_sens: temp config missing: %s" % base_cfg)
    cases = []
    for tag, key, newval, rule in CASES:
        with open(base_cfg) as fh:
            cfg = json.load(fh)
        old = cfg["uplink"].get(key)
        if old is None:
            sys.exit("run_ul_sens: config %s has no uplink.%s" % (base_cfg, key))
        cfg["uplink"][key] = newval
        cfg["uplink"]["sens_note"] = ("brief 17 CE sensitivity: uplink.%s moved %s -> %s "
                                      "(one move at a time, everything else the run's "
                                      "own config)" % (key, rule, newval))
        cpath = os.path.join(HERE, "config_sens_%s.json" % tag)
        with open(cpath, "w") as fh:
            json.dump(cfg, fh, indent=1)
        env["ROMTOOL_CONFIG"] = cpath
        out = os.path.join(HERE, "ul_sens_%s_%s.json" % (mode, tag))
        cmd = ["uv", "run", "--no-project", "--with", "pillow", "--with", "numpy",
               "python", "-I", PMF, FLOOR_FILE, args["oem"], str(args["port_dbm"]),
               "--ports", str(args["ports"]), "--kmax", str(args["kmax"]),
               "--nmin", str(design_n), "--nmax", str(design_n),
               "--thr", str(-103.0), "--off", str(-30.8), "--cov", "95.0",
               "--floors", "3", "--bands", ",".join(args["bands"]),
               "--span", str(args["span_db"]), "--step-px", str(STEP_PX),
               "--min-sqft-per-ant", "1000", "--wall-model", "multiwall_free_space",
               "--antenna", ANTENNA,
               "--riser-cable", str(args.get("riser_cable") or "coax_1_2in"),
               "--min-channel-dbm", MIN_CHANNEL_DBM,
               "--stop-rule", "target", "--max-ants-per-port", MAX_ANTS_PER_PORT,
               "--uplink", "on", "--sectors", "1", "--out", out]
        if mode == "auto":
            cmd += ["--remotes-per-floor", str(fixed_r), "--seed", "spread"]
        else:
            cmd += ["--seed", "overlap", "--overlap-target", OVERLAP_TARGET,
                    "--res", str(args.get("res_db") or 0.25)]
        parts = args.get("parts") or {}
        if parts.get("branch_cable_id"):
            cmd += ["--branch-cable", parts["branch_cable_id"]]
        if parts.get("splitter_family"):
            cmd += ["--splitter-family", parts["splitter_family"]]
        bl = args.get("branch_losses") or {}
        for key2, flag in (("connectors", "--branch-connectors"),
                           ("jumpers", "--branch-jumpers"),
                           ("diplexers", "--branch-diplexers")):
            if key2 in bl and bl.get(key2) is not None:
                cmd += [flag, str(bl[key2])]
        print("run_ul_sens(%s): %s = %s (was %s): %s" % (mode, key, newval, old,
                                                         " ".join(cmd[14:])), flush=True)
        t0 = time.time()
        peak = [0]
        proc = subprocess.Popen(cmd, cwd=AO, stdout=subprocess.DEVNULL,
                                stderr=subprocess.STDOUT, env=env)
        parent = psutil.Process(proc.pid)
        while proc.poll() is None:
            try:
                for p in [parent] + parent.children(recursive=True):
                    try:
                        peak[0] = max(peak[0], p.memory_full_info().peak_wset)
                    except psutil.Error:
                        pass
            except psutil.Error:
                pass
            time.sleep(1.0)
        dt = time.time() - t0
        row = None
        if os.path.exists(out):
            with open(out) as fh:
                new = json.load(fh)
            row = next((r for r in (new.get("rows") or []) if r["N"] == design_n), None)
        cases.append({"case": tag, "key": key, "old": old, "moved_to": newval,
                      "rule": rule, "rc": proc.returncode,
                      "duration_s": round(dt, 1),
                      "peak_working_set_mb": round(peak[0] / (1024 * 1024), 1),
                      "row": row,
                      "out": out, "config": cpath})
        print("run_ul_sens(%s): %s done rc %s  %.1f s" % (mode, tag,
                                                          proc.returncode, dt), flush=True)
    rep = {"mode": mode, "source_run": src, "design_N": design_n,
           "remotes_per_floor": fixed_r,
           "design_row": {k: drow.get(k) for k in
                          ("cov_by_band", "cov_confirmed", "ul_cov_by_band",
                           "ul_cov_min", "ul_max_pl_db", "system_nf_db",
                           "nf_m", "ul_ok", "limiting", "confirmed", "k_fit")},
           "cases": cases,
           "note": ("each case re-runs pmf at the design state with one uplink "
                    "config value moved; ul_cov_min here compares against the "
                    "design row's base value in the main run")}
    rep_path = os.path.join(HERE, "signalmax_f2_%s_ul_sens_report.json" % mode)
    with open(rep_path, "w") as fh:
        json.dump(rep, fh, indent=1)
    print("run_ul_sens(%s): report %s" % (mode, rep_path), flush=True)


if __name__ == "__main__":
    main()
