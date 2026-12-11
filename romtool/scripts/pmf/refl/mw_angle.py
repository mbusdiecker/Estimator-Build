import json, sys, numpy as np
W, H, R, C = 58.82, 17.87, 35, 115
F = 2145.0; EIRP = 13.925; HT, RX = 2.591, 1.5
DW, CO = 4.940, 12.879
fl = json.load(open("floor4_dxf_85ft.json")); bins = json.load(open("cst_nearest.json"))
walls = []
for w in fl["walls"]:
    walls.append((w["x1"]/115*W, H - w["y1"]/35*H, w["x2"]/115*W, H - w["y2"]/35*H, w["material"]))
ants = [(a["fx"]*W, H*(1-a["fy"])) for a in bins["antennas"]]
ib = np.full((R, C), np.nan); bi = np.array(bins["bin_idx"])
for k, cv in enumerate(bins["bin_center_dbm"]): ib[bi == k] = cv
ys = H - (np.arange(R)+0.5)*H/R; xs = (np.arange(C)+0.5)*W/C
X, Y = np.meshgrid(xs, ys)
def seg_cross(ax, ay, X, Y, x1, y1, x2, y2):
    # does segment antenna->cell cross wall segment; returns bool array and |cos| of horizontal incidence
    dx, dy = X-ax, Y-ay; ex, ey = x2-x1, y2-y1
    den = dx*ey - dy*ex
    with np.errstate(divide="ignore", invalid="ignore"):
        t = ((x1-ax)*ey - (y1-ay)*ex)/den
        u = ((x1-ax)*dy - (y1-ay)*dx)/den
    hit = (den != 0) & (t > 0) & (t < 1) & (u >= 0) & (u <= 1)
    L = np.hypot(ex, ey); nx, ny = -ey/L, ex/L
    hd = np.hypot(dx, dy); d3 = np.sqrt(hd**2 + (HT-RX)**2)
    cos3 = np.abs(dx*nx + dy*ny)/np.maximum(d3, 1e-9)
    return hit, cos3
def run(lossfn, pattern=True):
    tot = np.zeros((R, C))
    for ax, ay in ants:
        hd = np.hypot(X-ax, Y-ay); d3 = np.sqrt(hd**2 + (HT-RX)**2)
        fspl = 20*np.log10(d3) + 20*np.log10(F) - 27.55
        th = np.degrees(np.arctan2(HT-RX, hd))
        pat = -np.minimum(12*(th/80.0)**2, 30) if pattern else 0
        wl = np.zeros((R, C))
        for x1, y1, x2, y2, m in walls:
            hit, c3 = seg_cross(ax, ay, X, Y, x1, y1, x2, y2)
            wl += np.where(hit, lossfn(m, c3), 0)
        tot += 10**((EIRP - fspl + pat - wl)/10)
    return 10*np.log10(tot) - 30.8 - 8.0
cores = {r["label"]: r for r in fl["clutter_map"]["core_overrides"]}
def report(name, v):
    res = v - ib; ok = ~np.isnan(ib)
    dmin = np.min([np.hypot(X-a, Y-b) for a, b in ants], axis=0)
    b = [np.nanmean(res[ok & (dmin >= lo) & (dmin < lo+5)]) for lo in (0, 5, 10)]
    cov = 100*np.mean(v[ok] >= -103)
    print("== %s  mean %+.2f rms %.2f bins %+.2f/%+.2f/%+.2f cov %.1f%% (iBwave %.1f%%)" % (name, np.nanmean(res), np.sqrt(np.nanmean(res**2)), *b, cov, 100*np.mean(ib[ok] >= -103)))
    for lab, rec in cores.items():
        r0, r1 = rec["cell_rows"]; c0, c1 = rec["cell_cols"]
        rr = res[r0:r1+1, c0:c1+1]
        print("   %-28s mean %+.1f rows %s" % (lab, np.nanmean(rr), " ".join("%+.0f" % np.nanmean(rr[i]) for i in range(rr.shape[0]))))
    return v
if __name__ == "__main__":
    flat = lambda m, c: DW if m == "drywall" else CO
    report("per wall, flat (engine check)", run(flat))
