"""A-57 alone, 15.7 dBm EIRP, reflgain off, same flags as runs/run_ibwave_f2_a57.py.
Imports that script's helpers (no edit). argv: runs_dir, unet_json, out_json"""
import json, math, sys, os, copy
RUNS, UNET, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, RUNS)
import run_ibwave_f2_a57 as R  # sets sys.path to physics-ul romtool

sc = json.load(open(R.SURECALL_RUN))
port = float(sc["port_dbm"])
jumper = float(R.load_config(path=R.CONFIG_OFF)["branch_hardware"]["jumper"]["loss_db"])
print("port %.2f jumper %.2f" % (port, jumper))
u = json.load(open(UNET))
d = os.path.dirname(UNET)


def variant(name, fn):
    f = copy.deepcopy(u)
    f["walls"] = [fn(w) for w in u["walls"] if fn(w) is not None]
    p = os.path.join(d, "aoc2_f2_unet_%s.json" % name)
    json.dump(f, open(p, "w"))
    m = sum(math.hypot(w["x2"] - w["x1"], w["y2"] - w["y1"]) for w in f["walls"]) / f["ppm"]
    return p, len(f["walls"]), round(m, 1)


def ortho(w):
    a = math.degrees(math.atan2(w["y2"] - w["y1"], w["x2"] - w["x1"])) % 90
    return w if (a < 5 or a > 85) else None


def conc(w):
    w = dict(w)
    if w.get("unet_concrete"):
        w["material"] = "concrete"
    return w


runs = {}
cases = [("ibw_walls", R.IBW_FLOOR, R.A57_IBW_PX, None, None),
         ("old_traced_walls", R.OLD_FLOOR, R.A57_OLD_PX, None, None)]
for name, fn in [("unet_drywall", lambda w: w), ("unet_cores_concrete", conc), ("unet_ortho_only", ortho)]:
    p, n, m = variant(name, fn)
    cases.append((name, p, R.A57_OLD_PX, n, m))
for label, path, px, n, m in cases:
    r = R.run_one_floor(path, px, R.CONFIG_OFF, label, "reflgain_off", port, jumper)
    r["walls"] = n if n is not None else len(json.load(open(path))["walls"])
    r["wall_m"] = m
    runs[label] = r
json.dump({"a57_eirp_dbm": port - jumper, "runs": runs}, open(OUT, "w"), indent=1)
print("wrote", OUT)
