"""Engine vs iBwave on Sugar House 26-01038 floor 4, with the reflection gain on or off.

Derived from core_dxf_f.py with the scale_wall_loss_db patch removed (the engine uses the
material tables itself). Runs compare_ibwave_floor4.py at margin 8 (body 3, fading 5), known
power, the multiwall_free_space wall model and the SC-528W pattern, through a temp config that
sets propagation.reflection_gain_enabled. Prints one row of metrics.

  python compare_refl.py --floor floor4_dxf_85ft.json --bins cst_nearest.json --gain on
Run it from anywhere; the floor and bin files are read from this folder.

Brief 9 Part AD switches (defaults keep the brief 7/8 runs identical):
  --fading F      temp config coverage_margin.fast_fading_db; body stays 3.0 and the config
                  calibration_db carries over. Default 5.0 (margin 8). Part AD passes
                  --fading 3 (margin 6, body 3 + fading 3, iBwave ruling 2026-11-30).
  --power P       forward to compare_ibwave_floor4 --power (known = linear mean of the boxed
                  EIRP values at every antenna; sensitivity = the four values west to east,
                  per antenna). Default known.
  --ibwave-set S  forward to compare_ibwave_floor4 --ibwave-set (sc528w / cs03). With cs03
                  the bins file still comes from --bins (compare_refl.py passes it through;
                  the compare script itself defaults cs03 to refl/cs03_cst_nearest.json).
                  Default sc528w.
  --no-pattern    drop compare_ibwave_floor4's --pattern flag (the Westell CS03 is an ideal
                  circle, no vertical pattern). Default keeps the pattern on.
"""
import argparse, contextlib, io, json, os, sys, tempfile
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PMF = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(PMF, "..", ".."))
ap = argparse.ArgumentParser()
ap.add_argument("--floor", default="floor4_dxf_85ft.json")
ap.add_argument("--bins", default="cst_nearest.json")
ap.add_argument("--gain", choices=["on", "off"], default="off", help="propagation.reflection_gain_enabled")
ap.add_argument("--fading", type=float, default=5.0,
                help="temp config coverage_margin.fast_fading_db (body fixed 3.0; default 5.0 = margin 8)")
ap.add_argument("--power", choices=["known", "sensitivity"], default="known",
                help="compare_ibwave_floor4 --power mode (known = boxed EIRP mean, sensitivity = per antenna)")
ap.add_argument("--ibwave-set", choices=["sc528w", "cs03"], default="sc528w",
                help="config power block and bins family (brief 9)")
ap.add_argument("--no-pattern", action="store_true",
                help="run compare_ibwave_floor4 without --pattern (ideal-circle antenna)")
ap.add_argument("--by-order", action="store_true",
                help="forward --sensitivity-by-order to compare_ibwave_floor4: assign the "
                "config block's boxed EIRPs west to east by order when the bins file's "
                "labels differ (the Westell EIRP on the SC-528W map, brief 10 AH.3)")
ap.add_argument("--out", default=None, help="folder for the temp config and the compare JSON")
ap.add_argument("--dump", default=None, help="write the model RSRP grid (35 x 115) to this .npy path")
ap.add_argument("--quiet", action="store_true")
args = ap.parse_args()
OUT = args.out or tempfile.mkdtemp(prefix="compare_refl_")
os.makedirs(OUT, exist_ok=True)
sys.path.insert(0, ROOT); sys.path.insert(0, PMF)
c = json.load(open(os.path.join(ROOT, "config", "default.json")))
c["coverage_margin"]["body_loss_db"] = 3.0; c["coverage_margin"]["fast_fading_db"] = args.fading
MARGIN = (3.0 + args.fading
          + float((c["coverage_margin"].get("calibration_db") or 0.0)))
c.setdefault("propagation", {})["reflection_gain_enabled"] = (args.gain == "on")
cfgp = os.path.join(OUT, "cfg_refl_%s.json" % args.gain)
json.dump(c, open(cfgp, "w")); os.environ["ROMTOOL_CONFIG"] = cfgp
import compare_ibwave_floor4 as cmp
cmp.BINS_JSON = os.path.join(HERE, args.bins)
cmp.FLOOR_JSON = os.path.join(HERE, args.floor)
if args.ibwave_set == "cs03":
    # the cs03 set resolves its bins file itself; run it through --bins anyway
    cmp.IBWAVE_SETS["cs03"] = dict(cmp.IBWAVE_SETS["cs03"], bins=cmp.BINS_JSON)
cap = {}
_o = cmp.predict_floor
def _w(*a, **k):
    r = _o(*a, **k); cap["r"] = r; return r
cmp.predict_floor = _w
pat_flag = [] if args.no_pattern else ["--pattern"]
order_flag = ["--sensitivity-by-order"] if args.by_order else []
sys.argv = ["x", "--power", args.power, "--wall-model", "multiwall_free_space",
            "--ibwave-set", args.ibwave_set] + pat_flag + order_flag + \
           ["--out", os.path.join(OUT, "cmp_%s_%s_%s_%s_%s%s%s.json"
                                  % (args.floor[:12], args.bins[:14], args.gain,
                                     args.power, args.ibwave_set,
                                     "" if args.no_pattern else "_pat",
                                     "_byord" if args.by_order else ""))]
buf = io.StringIO()
with contextlib.redirect_stdout(buf): cmp.main()
if not args.quiet:
    for ln in buf.getvalue().splitlines():
        if ln.startswith(("config margin", "wall model", "known power", "sensitivity",
                          "engine n_exponent")): print("  " + ln)
r = cap["r"]
vp = r.get("vertical_pattern") or {}
print("  engine: ceiling_height_m %s, receiver_height_m %s, antenna height above plane %s, reflection_gain %s"
      % (cmp.json.load(open(cmp.FLOOR_JSON)).get("ceiling_height_m"), vp.get("receiver_height_m"),
         vp.get("antenna_height_above_plane_m", vp.get("h_above_m")), (r.get("reflection_gain") or {}).get("applied")))
bins = json.load(open(cmp.BINS_JSON)); R, C = bins["grid"]["rows"], bins["grid"]["cols"]; cell = bins["grid"]["cell_m"]
v = np.array(r["values_dbm"], float).reshape(R, C) + cmp.RSRP_OFFSET - MARGIN
if args.dump: np.save(args.dump, v)
bi = np.array(bins["bin_idx"]); ib = np.full((R, C), np.nan)
for k, cv in enumerate(bins["bin_center_dbm"]): ib[bi == k] = cv
fl = json.load(open(cmp.FLOOR_JSON))
core = np.zeros((R, C), bool)
for rec in fl["clutter_map"]["core_overrides"]:
    r0, r1 = rec["cell_rows"]; c0, c1 = rec["cell_cols"]; core[r0:r1 + 1, c0:c1 + 1] = True
ok = ~np.isnan(ib) & ~np.isnan(v)
res = v - ib
rr, cc = np.mgrid[0:R, 0:C]
x = (cc + 0.5) * cell; y = (rr + 0.5) * cell
dmin = np.min([np.hypot(x - a["fx"] * C * cell, y - a["fy"] * R * cell) for a in bins["antennas"]], axis=0)
b = [float(np.mean(res[ok & (dmin >= lo) & (dmin < lo + 5)])) for lo in (0, 5, 10)]
cov = lambda m, arr: 100.0 * float(np.mean(arr[m] >= -103.0))
print("ROW floor=%s bins=%s gain=%s margin=%.1f power=%s set=%s pattern=%s: mean %+.2f rms %.2f bins %+.2f/%+.2f/%+.2f cov model %.1f%% iBwave %.1f%% | outside cores model %.1f%% iBwave %.1f%% (n %d)"
      % (args.floor, args.bins, args.gain, MARGIN, args.power, args.ibwave_set,
         "on" if not args.no_pattern else "off", float(res[ok].mean()), float(np.sqrt((res[ok] ** 2).mean())), *b,
         cov(ok, v), cov(ok, ib), cov(ok & ~core, v), cov(ok & ~core, ib), int(ok.sum())))
for rec in fl["clutter_map"]["core_overrides"]:
    r0, r1 = rec["cell_rows"]; c0, c1 = rec["cell_cols"]
    rs = res[r0:r1 + 1, c0:c1 + 1]
    print("   core %-26s rows %d-%d: %s" % (rec["label"], r0, r1, " ".join("%+.0f" % np.nanmean(rs[i]) for i in range(rs.shape[0]))))
