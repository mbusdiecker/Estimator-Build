"""Scratch: first-order wall reflections (image method, ITU-R P.2040 Fresnel) on the DXF walls."""
import sys, os, json, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mw_angle as M
F_GHZ = M.F / 1000.0
# ITU-R P.2040-3 Table 3: eps' = a f^b, sigma = c f^d (f in GHz)
P2040 = {"concrete": (5.24, 0.0, 0.0462, 0.7822), "drywall": (2.73, 0.0, 0.0085, 0.9395)}
def eps(m):
    a, b, c, d = P2040[m]
    return a * F_GHZ**b - 1j * 17.98 * c * F_GHZ**d / F_GHZ
LAM = 0.299792458 / F_GHZ
def refl_pow(m, cos_i, thick=None):
    e = eps(m); s2 = 1 - cos_i**2
    root = np.sqrt(e - s2)
    gte = (cos_i - root) / (cos_i + root)
    gtm = (e * cos_i - root) / (e * cos_i + root)
    out = []
    for g in (gte, gtm):
        if thick:
            q = 2 * np.pi * thick / LAM * root
            ph = np.exp(-2j * q)
            g = g * (1 - ph) / (1 - g * g * ph)
        out.append(np.abs(g)**2)
    return 0.5 * (out[0] + out[1])
def wall_loss_grid(ax, ay, X, Y, lossfn):
    wl = np.zeros_like(X)
    for x1, y1, x2, y2, m in M.walls:
        hit, c3 = M.seg_cross(ax, ay, X, Y, x1, y1, x2, y2)
        wl += np.where(hit, lossfn(m, c3), 0)
    return wl
flat = lambda m, c: M.DW if m == "drywall" else M.CO
def run(order1=True, thick=None, pattern=True):
    X, Y = M.X, M.Y
    tot = np.zeros(X.shape); refl_share = np.zeros(X.shape)
    for ax, ay in M.ants:
        def leg(hd):
            d3 = np.sqrt(hd**2 + (M.HT - M.RX)**2)
            fspl = 20*np.log10(np.maximum(d3, 0.1)) + 20*np.log10(M.F) - 27.55
            th = np.degrees(np.arctan2(M.HT - M.RX, hd))
            pat = -np.minimum(12*(th/80.0)**2, 30) if pattern else 0
            return fspl - pat, d3
        hd = np.hypot(X-ax, Y-ay)
        pl, _ = leg(hd)
        direct = 10**((M.EIRP - pl - wall_loss_grid(ax, ay, X, Y, flat))/10)
        tot += direct
        if not order1:
            continue
        for wi, (x1, y1, x2, y2, m) in enumerate(M.walls):
            ex, ey = x2-x1, y2-y1; L = np.hypot(ex, ey)
            if L < 0.3: continue
            nx, ny = -ey/L, ex/L
            s = (ax-x1)*nx + (ay-y1)*ny
            ix, iy = ax - 2*s*nx, ay - 2*s*ny          # image antenna
            # receiver must be on the antenna's side of the wall
            sr = (X-x1)*nx + (Y-y1)*ny
            same = np.sign(sr) == np.sign(s)
            hit, _ = M.seg_cross(ix, iy, X, Y, x1, y1, x2, y2)
            ok = hit & same
            if not ok.any(): continue
            # reflection point
            dx, dy = X-ix, Y-iy
            den = dx*ey - dy*ex
            with np.errstate(divide="ignore", invalid="ignore"):
                t = ((x1-ix)*ey - (y1-iy)*ex)/den
            rx, ry = ix + t*dx, iy + t*dy
            hd = np.hypot(dx, dy)
            plr, d3 = leg(hd)
            cos_i = np.abs(dx*nx + dy*ny)/np.maximum(d3, 1e-9)
            rp = refl_pow(m, np.clip(cos_i, 1e-3, 1), thick)
            # walls crossed on each leg (excluding the reflecting wall itself)
            wl = np.zeros(X.shape)
            for wj, (u1, v1, u2, v2, mm) in enumerate(M.walls):
                if wj == wi: continue
                h1, _ = M.seg_cross(ax, ay, rx, ry, u1, v1, u2, v2)
                h2, _ = M.seg_cross(rx, ry, X, Y, u1, v1, u2, v2)
                lw = M.DW if mm == "drywall" else M.CO
                wl += (h1.astype(float) + h2) * lw
            p = np.where(ok, 10**((M.EIRP - plr - wl)/10) * rp, 0.0)
            tot += p; refl_share += p
    v = 10*np.log10(tot) - 30.8 - 8.0
    return v, refl_share/tot
if __name__ == "__main__":
    import json as _j
    which = sys.argv[1] if len(sys.argv) > 1 else "new_nearest.json"
    b = _j.load(open(which)); M.ib[:] = np.nan
    bi = np.array(b["bin_idx"])
    for k, cv in enumerate(b["bin_center_dbm"]): M.ib[bi == k] = cv
    v0, _ = run(order1=False); M.report("direct only vs " + which, v0)
    v1, sh = run(order1=True); M.report("direct + 1st order walls (half-space)", v1)
    print("   reflected share of power: median %.0f%%" % (100*np.median(sh)))
    v2, sh2 = run(order1=True, thick=0.2012); M.report("direct + 1st order walls (0.20 m slab)", v2)
    print("   reflected share of power: median %.0f%%" % (100*np.median(sh2)))
