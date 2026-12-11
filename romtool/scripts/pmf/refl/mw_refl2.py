import sys, os, json, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mw_angle as M, mw_refl as R
b = json.load(open(sys.argv[1])); M.ib[:] = np.nan
bi = np.array(b["bin_idx"])
for k, cv in enumerate(b["bin_center_dbm"]): M.ib[bi == k] = cv
core = np.zeros(M.X.shape, bool)
fl = json.load(open("floor4_dxf_85ft.json"))
for rec in fl["clutter_map"]["core_overrides"]:
    r0, r1 = rec["cell_rows"]; c0, c1 = rec["cell_cols"]; core[r0:r1+1, c0:c1+1] = True
def floor_bounce():
    X, Y = M.X, M.Y; tot = np.zeros(X.shape)
    for ax, ay in M.ants:
        hd = np.hypot(X-ax, Y-ay); dz = M.HT + M.RX
        d3 = np.sqrt(hd**2 + dz**2)
        fspl = 20*np.log10(d3) + 20*np.log10(M.F) - 27.55
        th = np.degrees(np.arctan2(dz, hd)); pat = -np.minimum(12*(th/80.0)**2, 30)
        cos_i = dz/d3
        rp = R.refl_pow("concrete", cos_i)
        wl = R.wall_loss_grid(ax, ay, X, Y, R.flat)
        tot += 10**((M.EIRP - fspl + pat - wl)/10) * rp
    return tot
v1, _ = R.run(order1=True, thick=0.2012)
lin = 10**((v1 + 38.8)/10) + floor_bounce()
v = 10*np.log10(lin) - 38.8
M.report("walls 1st order (0.20 m slab) + floor bounce", v)
ok = ~np.isnan(M.ib)
for name, vv in (("walls 1st order", v1), ("+ floor bounce", v)):
    print("   %s: coverage without cores model %.1f%%, iBwave %.1f%%" % (name, 100*np.mean(vv[ok & ~core] >= -103), 100*np.mean(M.ib[ok & ~core] >= -103)))
np.save("refl_v.npy", v)
