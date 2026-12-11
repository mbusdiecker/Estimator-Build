import os, sys, json
PMF, OUT, BINS = sys.argv[1], sys.argv[2], sys.argv[3]
ROOT = os.path.abspath(os.path.join(PMF, "..", ".."))
sys.path.insert(0, ROOT); sys.path.insert(0, PMF)
c = json.load(open(os.path.join(ROOT, "config", "default.json")))
c["coverage_margin"]["body_loss_db"] = 3.0; c["coverage_margin"]["fast_fading_db"] = 5.0
cfgp = os.path.join(OUT, "cfg_m8_dxf.json"); json.dump(c, open(cfgp, "w")); os.environ["ROMTOOL_CONFIG"] = cfgp
import romtool.predict as pr
from romtool.physics import material_wall_loss_db
from romtool.config import load_config
mats = load_config()["wall_materials"]
F = 2145.0
dw, co = material_wall_loss_db(mats["drywall"], F), material_wall_loss_db(mats["concrete"], F)
print("table loss at %.0f MHz: drywall %.3f concrete %.3f" % (F, dw, co))
# test only: the drawn-wall path scales loss_db and ignores the tables; map the sentinels to the table values
table = {-1.0: dw, float(mats["concrete"]["loss_db"]): co}
pr.scale_wall_loss_db = lambda loss, f, ref=2000.0: table.get(float(loss), 0.0)
import compare_ibwave_floor4 as cmp
cmp.BINS_JSON = os.path.join(OUT, BINS)
cmp.FLOOR_JSON = os.path.join(OUT, os.environ.get("FLOOR","floor4_dxf_85ft.json"))
import numpy as np, io, contextlib
cap = {}
_o = cmp.predict_floor
def _w(*a, **k):
    r = _o(*a, **k); cap["r"] = r; return r
cmp.predict_floor = _w
for pat in (True,):
    sys.argv = ["x", "--power", "known", "--wall-model", "multiwall_free_space",
                "--out", os.path.join(OUT, "%s_dxf_cmp_%s.json" % (BINS[:3], "pat" if pat else "nopat"))] + (["--pattern"] if pat else [])
    with contextlib.redirect_stdout(io.StringIO()): cmp.main()
bins = json.load(open(cmp.BINS_JSON)); R, C = 35, 115
v = np.array(cap["r"]["values_dbm"], float).reshape(R, C) - 30.8 - 8.0
bi = np.array(bins["bin_idx"]); ibv = np.full((R, C), np.nan)
for k, cv in enumerate(bins["bin_center_dbm"]): ibv[bi == k] = cv
fl = json.load(open(cmp.FLOOR_JSON))
for rec in fl["clutter_map"]["core_overrides"]:
    r0, r1 = rec["cell_rows"]; c0, c1 = rec["cell_cols"]
    res = (v - ibv)[r0:r1 + 1, c0:c1 + 1]
    print(rec["label"], "rows %d-%d" % (r0, r1), " ".join("%+.0f" % np.nanmean(res[i]) for i in range(res.shape[0])))
