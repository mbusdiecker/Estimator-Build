"""Reflection gain by walls crossed (Sugar House 26-01038 floor 4 DXF walls, 2145 MHz).

Direct model: mw_angle.run with the flat wall loss. Reflection model: first-order image-method
wall reflections (0.2012 m slab, ITU-R P.2040-3 Table 3) plus the concrete floor bounce, as in
mw_refl2.py. Prints the median gain (reflection model minus direct, dB) per walls-crossed bin
to the nearest antenna by horizontal distance, with cell counts. Run from this folder.
"""
import sys, os, json, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mw_angle as M, mw_refl as R


def floor_bounce():
    X, Y = M.X, M.Y; tot = np.zeros(X.shape)
    for ax, ay in M.ants:
        hd = np.hypot(X-ax, Y-ay); dz = M.HT + M.RX
        d3 = np.sqrt(hd**2 + dz**2)
        fspl = 20*np.log10(d3) + 20*np.log10(M.F) - 27.55
        th = np.degrees(np.arctan2(dz, hd)); pat = -np.minimum(12*(th/80.0)**2, 30)
        rp = R.refl_pow("concrete", dz/d3)
        wl = R.wall_loss_grid(ax, ay, X, Y, R.flat)
        tot += 10**((M.EIRP - fspl + pat - wl)/10) * rp
    return tot


def walls_to_nearest():
    hd = np.array([np.hypot(M.X-a, M.Y-b) for a, b in M.ants])
    near = np.argmin(hd, axis=0)
    cnt = np.zeros(M.X.shape, int)
    for k, (ax, ay) in enumerate(M.ants):
        n = np.zeros(M.X.shape, int)
        for x1, y1, x2, y2, m in M.walls:
            hit, _ = M.seg_cross(ax, ay, M.X, M.Y, x1, y1, x2, y2)
            n += hit.astype(int)
        cnt = np.where(near == k, n, cnt)
    return cnt


def main(max_bin=7):
    v_dir = M.run(R.flat)
    v1, _ = R.run(order1=True, thick=0.2012)
    lin = 10**((v1 + 38.8)/10) + floor_bounce()
    v_ref = 10*np.log10(lin) - 38.8
    gain = v_ref - v_dir
    cnt = walls_to_nearest()
    print("walls crossed  " + "  ".join("%5d" % k for k in range(max_bin+1)))
    med, n = [], []
    for k in range(max_bin+1):
        s = cnt == k
        n.append(int(s.sum())); med.append(float(np.median(gain[s])) if s.any() else float("nan"))
    print("median gain dB " + "  ".join("%+5.1f" % g for g in med))
    print("cells          " + "  ".join("%5d" % c for c in n))
    print("walls beyond %d: %d cells" % (max_bin, int((cnt > max_bin).sum())))
    print("overall mean gain %+.2f dB" % float(gain.mean()))
    return med, n


if __name__ == "__main__":
    main()
