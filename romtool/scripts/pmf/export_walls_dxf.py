import json, re, sys
import numpy as np
from PIL import Image
from scipy import ndimage
import ezdxf
src, out = sys.argv[1], sys.argv[2]
m = json.load(open(src + "/floor4_soup.json")); cm = m["clutter_map"]; opt = cm["source"]["options"]
g = np.array(Image.open(src + "/floor4_crop.png").convert("L"))
ih, iw = g.shape
dark = g < opt["dark_threshold"]
run = 18
def runs_mask(a):
    out = np.zeros_like(a)
    for i in range(a.shape[0]):
        row = a[i]; j = 0; n = len(row)
        while j < n:
            if row[j]:
                k = j
                while k < n and row[k]: k += 1
                if k - j >= run: out[i, j:k] = True
                j = k
            else: j += 1
    return out
hw = runs_mask(dark); vw = runs_mask(dark.T).T
# true building size (brief 1 crop: 58.82 x 17.87 m)
SX, SY = 58.82 / iw, 17.87 / ih
rects = [c["rect_frac"] for c in cm["core_overrides"]]
def in_core(xf, yf):
    return any(r[0] <= xf <= r[1] and r[2] <= yf <= r[3] for r in rects)
merge = 6  # px, wall_merge_m 0.3 m at 20 px/m
segs = []
for mask, vertical in ((vw, True), (hw, False)):
    # close the gap between the two faces of one wall, then take each component's centreline
    st = np.ones((1, merge + 1), bool) if vertical else np.ones((merge + 1, 1), bool)
    closed = ndimage.binary_closing(mask, structure=st)
    lab, n = ndimage.label(closed)
    for sl in ndimage.find_objects(lab):
        ys, xs = sl
        h = ys.stop - ys.start; w = xs.stop - xs.start
        if vertical:
            if h < run: continue
            xc = (xs.start + xs.stop - 1) / 2.0; a = (xc, ys.start); b = (xc, ys.stop - 1)
        else:
            if w < run: continue
            yc = (ys.start + ys.stop - 1) / 2.0; a = (xs.start, yc); b = (xs.stop - 1, yc)
        mx, my = (a[0] + b[0]) / 2 / iw, (a[1] + b[1]) / 2 / ih
        if in_core(mx, my): continue
        segs.append((a, b))
doc = ezdxf.new("R2018"); doc.header["$INSUNITS"] = 6
doc.layers.add("IBW_DRYWALL", color=30); doc.layers.add("IBW_CONCRETE", color=1)
msp = doc.modelspace()
P = lambda x, y: (round(x * SX, 4), round((ih - y) * SY, 4))
for a, b in segs:
    msp.add_line(P(*a), P(*b), dxfattribs={"layer": "IBW_DRYWALL"})
for r in rects:
    x0, x1, y0, y1 = r[0] * iw, r[1] * iw, r[2] * ih, r[3] * ih
    msp.add_lwpolyline([P(x0, y0), P(x1, y0), P(x1, y1), P(x0, y1)], close=True, dxfattribs={"layer": "IBW_CONCRETE"})
doc.saveas(out)
tot = sum(((b[0]-a[0])*SX)**2 + ((b[1]-a[1])*SY)**2 for a, b in segs)
print("drywall segments", len(segs), "core boxes", len(rects), "drywall length m", round(sum((((b[0]-a[0])*SX)**2 + ((b[1]-a[1])*SY)**2) ** 0.5 for a, b in segs), 1))
