"""Capture the post-brief-15 hex reference (no byte-reference existed)."""
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")
OUT = os.path.join(HERE, "hex_run_capture.json")
env = dict(os.environ)
env["ROMTOOL_CONFIG"] = os.path.join(ROOT, "config", "default.json")
env.pop("PYTHONPATH", None)
cmd = [sys.executable, "-I", PMF, os.path.join(ROOT, "tests", "reference_seed13", "rect.json"),
       "TESTOEM", "16.0", "--ports", "1", "--kmax", "2", "--nmin", "1",
       "--nmax", "2", "--cov", "98", "--res", "2.0", "--floors", "3",
       "--bands", "B2_1900", "--span", "20", "--seed", "hex",
       "--out", OUT]
rc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900, env=env)
assert rc.returncode == 0, rc.stdout + rc.stderr
run = json.load(open(OUT))
ref = {"run": run,
       "provenance": {
           "captured": "post-brief-15 (greedy seed already added; the hex seed "
                       "paths untouched by the brief 15 edits; the even, spread "
                       "and nested byte-references in reference_seed13 pin the "
                       "shared pmf paths)",
           "cli": " ".join(cmd),
           "floor": "tests/reference_seed13/rect.json (copied here)",
           "md5_pmf": hashlib.md5(open(os.path.join(ROOT, "scripts", "pmf", "pmf.py"),
                                       "rb").read()).hexdigest(),
           "md5_seed_modes": hashlib.md5(open(os.path.join(ROOT, "scripts", "pmf",
                                                           "seed_modes.py"),
                                               "rb").read()).hexdigest()}}
with open(os.path.join(HERE, "hex_ref.json"), "w") as fh:
    json.dump(ref, fh, indent=1)
os.remove(OUT)
print("captured hex_ref.json; run keys:", sorted(run.keys()))
