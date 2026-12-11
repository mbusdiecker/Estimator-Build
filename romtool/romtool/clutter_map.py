"""Clutter map: a per-square obstruction class for a floor, scored from a plan image.

A floor plan image (PNG; JPEG needs Pillow; PDF needs PyMuPDF) is laid under a
square grid (default 3 m). Each square is scored by wall-line density and given
a clutter class from config `clutter_map.classes` (open, light office, dense
rooms, core, exterior), each with its own dB/m. Predict and autoplace then
replace the uniform clutter term with the sum over squares of
(dB/m x path length through that square) along the straight antenna-to-point
line.

Image decoding (which one was chosen)
-------------------------------------
PNG is decoded here with the standard library only (zlib + struct): 8-bit and
16-bit gray, gray+alpha, RGB, RGBA and palette images, plus 1/2/4-bit gray and
palette; non-interlaced. JPEG and PDF are optional: Pillow and PyMuPDF are
imported lazily inside decode_image(), and a clear ClutterMapError says what to
install (`uv run --with pillow` / `--with pymupdf`) when they are missing. The
RF core (predict, autoplace, cascade) never imports an image library.

Scoring (per square, all thresholds in config, grade E)
-------------------------------------------------------
1. Dark pixels: gray below `dark_threshold`.
2. Text / hatching suppression: a dark pixel counts as wall only when it lies
   in a straight horizontal or vertical run of at least `min_wall_len_m`
   (text strokes and diagonal hatching break into short runs and are dropped).
3. Wall crossings per metre: along every horizontal and vertical scan line,
   each wall run is one crossing (independent of line thickness). The density is
   the mean of the horizontal and vertical crossings per metre, summed over a
   (2*smooth_cells+1)-square window so a square between two walls is not scored
   as empty.
4. Class: exterior (empty squares connected to the grid border, or outside the
   floor outline) > core (ink fraction >= core_fill_pct: solid poche) > dense
   rooms (density >= dense_cpm) > light office (>= light_cpm) > open.
Stairs, shafts and hatched cores that are not solid ink need a manual override.
"""

import math
import re
import struct
import zlib

from .geometry import point_in_polygon

PNG_SIG = b"\x89PNG\r\n\x1a\n"
DEFAULT_MAX_PIXELS = 8000000
# Zones-only grids (no image): squares outside every zone carry this code and
# take the floor's building type clutter (fallback_db_per_m on the map).
FALLBACK_CODE = "_"
FALLBACK_ID = "building_type"


class ClutterMapError(Exception):
    pass


# ------------------------------------------------------------------ PNG I/O

def _gray_of_palette(plte):
    return bytes((299 * plte[i] + 587 * plte[i + 1] + 114 * plte[i + 2]) // 1000
                 for i in range(0, len(plte) - 2, 3))


def _unpack_bits(line, depth, width):
    """Unpack 1/2/4-bit samples (MSB first) into one byte per sample."""
    per = 8 // depth
    mask = (1 << depth) - 1
    out = bytearray()
    for b in line:
        for k in range(per):
            out.append((b >> (8 - depth * (k + 1))) & mask)
    return bytes(out[:width])


def decode_png(data):
    """Decode a PNG to (width, height, gray) with gray a bytes of w*h values
    (0 black .. 255 white). Transparency is composited over white."""
    if data[:8] != PNG_SIG:
        raise ClutterMapError("not a PNG file")
    pos, idat, plte = 8, [], b""
    w = h = depth = ctype = interlace = None
    while pos + 8 <= len(data):
        ln, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if typ == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
        elif typ == b"PLTE":
            plte = body
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
    if w is None or not idat:
        raise ClutterMapError("PNG has no image data")
    if interlace:
        raise ClutterMapError("interlaced PNG is not supported; re-save it without interlacing")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if channels is None or depth not in (1, 2, 4, 8, 16):
        raise ClutterMapError("unsupported PNG type %s / depth %s" % (ctype, depth))
    if depth < 8 and ctype not in (0, 3):
        raise ClutterMapError("unsupported PNG type %s / depth %s" % (ctype, depth))
    if w * h > DEFAULT_MAX_PIXELS * 2:
        raise ClutterMapError("image is %d x %d px; downscale it first" % (w, h))
    try:
        raw = zlib.decompress(b"".join(idat))
    except zlib.error as exc:
        raise ClutterMapError("corrupt PNG data: %s" % exc)
    bits = channels * depth
    bpp = max(1, bits // 8)
    stride = (w * bits + 7) // 8
    if len(raw) < h * (stride + 1):
        raise ClutterMapError("truncated PNG data")
    pal_gray = _gray_of_palette(plte) if ctype == 3 else None
    gray = bytearray()
    prev = bytearray(stride)
    pos = 0
    for _ in range(h):
        ft = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += stride + 1
        if ft == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif ft == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif ft == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        elif ft != 0:
            raise ClutterMapError("bad PNG filter type %d" % ft)
        prev = line
        if ctype == 0:
            if depth == 8:
                gray += line[:w]
            elif depth == 16:
                gray += line[0::2][:w]
            else:
                scale = 255 // ((1 << depth) - 1)
                gray += bytes(v * scale for v in _unpack_bits(line, depth, w))
        elif ctype == 3:
            idx = line[:w] if depth == 8 else _unpack_bits(line, depth, w)
            gray += bytes(pal_gray[i] if i < len(pal_gray) else 0 for i in idx)
        else:
            step = depth // 8
            pix = [line[k::channels * step] for k in range(channels)] if step == 1 else \
                  [line[k * step::channels * step] for k in range(channels)]
            if ctype == 4:
                g, a = pix[0][:w], pix[1][:w]
                gray += bytes((gv * av + 255 * (255 - av)) // 255 for gv, av in zip(g, a))
            elif ctype == 2:
                gray += bytes((299 * r + 587 * g + 114 * b) // 1000
                              for r, g, b in zip(pix[0][:w], pix[1][:w], pix[2][:w]))
            else:  # RGBA
                gray += bytes(
                    (((299 * r + 587 * g + 114 * b) // 1000) * a + 255 * (255 - a)) // 255
                    for r, g, b, a in zip(pix[0][:w], pix[1][:w], pix[2][:w], pix[3][:w]))
    return w, h, bytes(gray)


def encode_gray_png(width, height, gray):
    """Encode 8-bit gray pixels (bytes of w*h) as a PNG (for tests and tooling)."""
    def chunk(typ, body):
        return (struct.pack(">I", len(body)) + typ + body
                + struct.pack(">I", zlib.crc32(typ + body) & 0xFFFFFFFF))
    rows = b"".join(b"\x00" + gray[y * width:(y + 1) * width] for y in range(height))
    return (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def decode_image(data, floor_w_px=None, pdf_page=0):
    """Decode PNG (stdlib), JPEG (Pillow) or PDF (PyMuPDF) to (w, h, gray)."""
    if data[:8] == PNG_SIG:
        return decode_png(data)
    if data[:2] == b"\xff\xd8":
        try:
            from PIL import Image  # optional
        except ImportError:
            raise ClutterMapError(
                "JPEG needs Pillow, which is not installed. Run ROMtool with "
                "`uv run --with pillow ...` or upload a PNG instead.")
        import io
        img = Image.open(io.BytesIO(data)).convert("L")
        return img.size[0], img.size[1], img.tobytes()
    if data[:5] == b"%PDF-":
        try:
            import fitz  # PyMuPDF, optional
        except ImportError:
            raise ClutterMapError(
                "PDF needs PyMuPDF, which is not installed. Run ROMtool with "
                "`uv run --with pymupdf ...` or export the plan as a PNG.")
        doc = fitz.open(stream=data, filetype="pdf")
        if pdf_page < 0 or pdf_page >= len(doc):
            raise ClutterMapError("pdf_page %d out of range (document has %d pages)"
                                  % (pdf_page, len(doc)))
        page = doc[pdf_page]
        zoom = (float(floor_w_px) / page.rect.width) if floor_w_px else 1.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY,
                              alpha=False)
        return pix.width, pix.height, bytes(pix.samples)
    raise ClutterMapError("unsupported image: need a PNG (JPEG with Pillow, PDF with PyMuPDF)")


def raster_size(data):
    """(width, height) of a PNG (read from IHDR) or JPEG (Pillow) without decoding."""
    if data[:8] == PNG_SIG:
        if len(data) < 24 or data[12:16] != b"IHDR":
            raise ClutterMapError("corrupt PNG: no IHDR chunk")
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":
        try:
            from PIL import Image
        except ImportError:
            raise ClutterMapError(
                "JPEG needs Pillow, which is not installed. Run ROMtool with "
                "`uv run --with pillow ...` or upload a PNG instead.")
        import io
        return Image.open(io.BytesIO(data)).size
    raise ClutterMapError("not a PNG or JPEG image")


def fit_plan_raster(data, max_pixels=DEFAULT_MAX_PIXELS, upload_max_pixels=None):
    """Decode a PNG or JPEG plan to gray and shrink it to at most max_pixels, so the
    perimeter trace and clutter map (both limited to max_pixels) accept it.

    Returns (w, h, gray, from_size) where from_size is None when the image was not
    shrunk, else the original [w, h]. Shrinking keeps the aspect ratio and uses an
    area (box) filter, which keeps thin plan lines as gray rather than dropping them.
    It needs Pillow; without it an oversized image raises a ClutterMapError that says
    so. upload_max_pixels (config perimeter.upload_max_pixels) refuses images too big
    to decode safely."""
    w0, h0 = raster_size(data)
    if upload_max_pixels and w0 * h0 > upload_max_pixels:
        raise ClutterMapError("image is %d x %d px (upload limit %d px): downscale it first"
                              % (w0, h0, upload_max_pixels))
    if w0 * h0 <= max_pixels:
        w, h, gray = decode_image(data)
        return w, h, gray, None
    try:
        from PIL import Image
    except ImportError:
        raise ClutterMapError(
            "image is %d x %d px (limit %d px). Shrinking it needs Pillow: run ROMtool "
            "with `uv run --with pillow ...`, or downscale the plan first"
            % (w0, h0, max_pixels))
    import io
    Image.MAX_IMAGE_PIXELS = max(int(upload_max_pixels or 0), w0 * h0) + 1
    img = Image.open(io.BytesIO(data))
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, rgba)
    img = img.convert("L")
    f = math.sqrt(float(max_pixels) / (w0 * h0))
    w, h = max(1, int(w0 * f)), max(1, int(h0 * f))
    while w * h > max_pixels:
        w, h = max(1, w - 1), max(1, int(h0 * (w - 1) / float(w0)))
    img = img.resize((w, h), Image.BOX)
    return w, h, img.tobytes(), [w0, h0]


def render_pdf_page(data, page=1, dpi=150.0, max_pixels=DEFAULT_MAX_PIXELS):
    """Render one PDF page (1-based) to (w, h, gray, dpi_used) with PyMuPDF.

    The DPI is lowered when the render would exceed max_pixels, so the result is
    the requested DPI or the largest DPI under the cap."""
    try:
        import fitz  # PyMuPDF, optional
    except ImportError:
        raise ClutterMapError(
            "PDF needs PyMuPDF, which is not installed. Run ROMtool with "
            "`uv run --with pymupdf ...` or export the plan as a PNG.")
    doc = fitz.open(stream=data, filetype="pdf")
    if page < 1 or page > len(doc):
        raise ClutterMapError("page %d is out of range (the PDF has %d pages)" % (page, len(doc)))
    pg = doc[page - 1]
    wpt, hpt = float(pg.rect.width), float(pg.rect.height)
    if wpt <= 0 or hpt <= 0:
        raise ClutterMapError("PDF page %d has no size" % page)
    d = float(dpi)
    cap = 72.0 * math.sqrt(float(max_pixels) / (wpt * hpt)) * 0.99   # rounding margin
    if d > cap:
        d = cap
    zoom = d / 72.0
    pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, alpha=False)
    w, h = pix.width, pix.height
    samples = bytes(pix.samples)
    if pix.stride != w:
        samples = b"".join(samples[y * pix.stride:y * pix.stride + w] for y in range(h))
    return w, h, samples, round(d, 2)


# ------------------------------------------------------------------ scoring

def class_table(config):
    """(classes dict, code->id dict) from config clutter_map.classes."""
    cm = config.get("clutter_map") or {}
    classes = cm.get("classes") or {}
    if not classes:
        raise ClutterMapError("config has no clutter_map.classes")
    codes = {}
    for cid, c in classes.items():
        codes[str(c.get("code") or cid[:1])] = cid
    return classes, codes


def clutter_params(config, **over):
    cm = config.get("clutter_map") or {}
    p = {"cell_m": 3.0, "dark_threshold": 128, "min_wall_len_m": 0.9,
         "smooth_cells": 1, "core_fill_pct": 55.0, "light_cpm": 0.05,
         "dense_cpm": 0.20, "exterior_max_dark_pct": 0.1, "detect_exterior": True,
         "wall_merge_m": 0.3, "core_rect_exclusive": False}
    for k in p:
        if k in cm:
            p[k] = cm[k]
    for k, v in over.items():
        if v is not None:
            if k not in p:
                raise ClutterMapError("unknown clutter map option '%s'" % k)
            p[k] = v
    try:
        p["cell_m"] = float(p["cell_m"])
        p["dark_threshold"] = int(p["dark_threshold"])
        p["min_wall_len_m"] = float(p["min_wall_len_m"])
        p["smooth_cells"] = int(p["smooth_cells"])
        p["core_fill_pct"] = float(p["core_fill_pct"])
        p["light_cpm"] = float(p["light_cpm"])
        p["dense_cpm"] = float(p["dense_cpm"])
        p["exterior_max_dark_pct"] = float(p["exterior_max_dark_pct"])
        p["detect_exterior"] = bool(p["detect_exterior"])
        p["wall_merge_m"] = float(p["wall_merge_m"])
        p["core_rect_exclusive"] = bool(p["core_rect_exclusive"])
    except (TypeError, ValueError):
        raise ClutterMapError("clutter map options must be numbers")
    if not 0.5 <= p["cell_m"] <= 50.0:
        raise ClutterMapError("cell_m must be between 0.5 and 50")
    if not 1 <= p["dark_threshold"] <= 254:
        raise ClutterMapError("dark_threshold must be 1..254")
    if p["min_wall_len_m"] <= 0 or p["smooth_cells"] < 0 or p["smooth_cells"] > 5:
        raise ClutterMapError("min_wall_len_m must be > 0 and smooth_cells 0..5")
    if p["light_cpm"] >= p["dense_cpm"]:
        raise ClutterMapError("light_cpm must be below dense_cpm")
    return p


def _bounds(n_cells, cell_px_img, size):
    b = [min(size, int(round(c * cell_px_img))) for c in range(n_cells + 1)]
    b[-1] = size
    return b


def _index_of(bounds, size):
    idx = [0] * size
    for c in range(len(bounds) - 1):
        for v in range(bounds[c], bounds[c + 1]):
            idx[v] = c
    return idx


def build_clutter_map(gray, iw, ih, floor, config, outline=None, **options):
    """Score the plan image under the floor's grid; returns the map dict to
    store on floor["clutter_map"] (with `grid`, `auto_grid`, `overrides`)."""
    classes, codes = class_table(config)
    for need in ("open", "light_office", "dense_rooms", "core", "exterior"):
        if need not in classes:
            raise ClutterMapError("config clutter_map.classes needs '%s'" % need)
    p = clutter_params(config, **options)
    w_px, h_px = int(floor.get("w_px", 0)), int(floor.get("h_px", 0))
    ppm = float(floor.get("ppm", 10.0))
    if w_px <= 0 or h_px <= 0 or ppm <= 0:
        raise ClutterMapError("floor needs w_px, h_px and ppm before a clutter map")
    if iw * ih > DEFAULT_MAX_PIXELS:
        raise ClutterMapError("image is %d x %d px (limit %d px): downscale it"
                              % (iw, ih, DEFAULT_MAX_PIXELS))
    warnings = []
    sx, sy = iw / float(w_px), ih / float(h_px)
    if abs(sx - sy) / max(sx, sy) > 0.02:
        warnings.append("image aspect (%dx%d) differs from the floor (%dx%d); the plan is "
                        "stretched to the floor canvas" % (iw, ih, w_px, h_px))
    cell_px = p["cell_m"] * ppm
    cols = max(1, int(math.ceil(w_px / cell_px)))
    rows = max(1, int(math.ceil(h_px / cell_px)))
    xb = _bounds(cols, cell_px * sx, iw)
    yb = _bounds(rows, cell_px * sy, ih)
    col_of = _index_of(xb, iw)
    row_of = _index_of(yb, ih)

    thr = p["dark_threshold"]
    table = bytes(1 if v < thr else 0 for v in range(256))
    dark = bytes(gray).translate(table)
    run_len = max(2, int(round(p["min_wall_len_m"] * ppm * min(sx, sy))))
    long_run = re.compile(b"\x01{%d,}" % run_len)
    wall = bytearray(iw * ih)
    for y in range(ih):
        base = y * iw
        row = dark[base:base + iw]
        if 1 not in row:
            continue
        for m in long_run.finditer(row):
            s, e = m.span()
            wall[base + s:base + e] = b"\x01" * (e - s)
    for x in range(iw):
        col = dark[x::iw]
        if 1 not in col:
            continue
        for m in long_run.finditer(col):
            s, e = m.span()
            wall[s * iw + x:e * iw + x:iw] = b"\x01" * (e - s)

    any_run = re.compile(b"\x01+")
    # physics count: the two drawn faces of one wall (lines closer than the
    # wall thickness, wall_merge_m) are one crossing, not two
    merge_px = max(1, int(round(p["wall_merge_m"] * ppm * min(sx, sy))))
    wall_run = re.compile(b"\x01+(?:\x00{1,%d}\x01+)*" % merge_px)
    hx = [[0] * cols for _ in range(rows)]
    vx = [[0] * cols for _ in range(rows)]
    hw = [[0] * cols for _ in range(rows)]
    vw = [[0] * cols for _ in range(rows)]
    dk = [[0] * cols for _ in range(rows)]
    for y in range(ih):
        base = y * iw
        r = row_of[y]
        wrow = bytes(wall[base:base + iw])
        if 1 in wrow:
            for m in any_run.finditer(wrow):
                hx[r][col_of[m.start()]] += 1
            for m in wall_run.finditer(wrow):
                hw[r][col_of[m.start()]] += 1
        drow = dark[base:base + iw]
        if 1 in drow:
            for c in range(cols):
                dk[r][c] += drow.count(1, xb[c], xb[c + 1])
    for x in range(iw):
        c = col_of[x]
        wcol = bytes(wall[x::iw])
        if 1 in wcol:
            for m in any_run.finditer(wcol):
                vx[row_of[m.start()]][c] += 1
            for m in wall_run.finditer(wcol):
                vw[row_of[m.start()]][c] += 1

    lines_h = [yb[r + 1] - yb[r] for r in range(rows)]
    lines_v = [xb[c + 1] - xb[c] for c in range(cols)]
    cell_area = [[(xb[c + 1] - xb[c]) * (yb[r + 1] - yb[r]) for c in range(cols)]
                 for r in range(rows)]
    s = p["smooth_cells"]
    ppm_img_x, ppm_img_y = ppm * sx, ppm * sy

    cpm = [[0.0] * cols for _ in range(rows)]
    wpm = [[0.0] * cols for _ in range(rows)]
    wpmx = [[0.0] * cols for _ in range(rows)]
    wpmy = [[0.0] * cols for _ in range(rows)]
    for r in range(rows):
        for c in range(cols):
            hs = vs = hl = vl = ws = wv = 0
            for rr in range(max(0, r - s), min(rows, r + s + 1)):
                for cc in range(max(0, c - s), min(cols, c + s + 1)):
                    hs += hx[rr][cc]
                    vs += vx[rr][cc]
                    ws += hw[rr][cc]
                    wv += vw[rr][cc]
                    hl += lines_h[rr]
                    vl += lines_v[cc]
            ch_h = (hs / hl) / p["cell_m"] if hl else 0.0
            ch_v = (vs / vl) / p["cell_m"] if vl else 0.0
            cpm[r][c] = 0.5 * (ch_h + ch_v)
            wh = (ws / hl) / p["cell_m"] if hl else 0.0
            wvv = (wv / vl) / p["cell_m"] if vl else 0.0
            wpm[r][c] = 0.5 * (wh + wvv)
            # directional wall densities: hw are wall lines seen on horizontal
            # scans (vertical walls, crossed per metre of travel in x) and vw
            # those on vertical scans (horizontal walls, per metre of travel
            # in y), so cpm_x = wh and cpm_y = wvv
            wpmx[r][c] = wh
            wpmy[r][c] = wvv

    empty = [[dk[r][c] <= p["exterior_max_dark_pct"] / 100.0 * cell_area[r][c]
              for c in range(cols)] for r in range(rows)]
    exterior = [[False] * cols for _ in range(rows)]
    if p["detect_exterior"]:
        stack = [(r, c) for r in range(rows) for c in range(cols)
                 if (r in (0, rows - 1) or c in (0, cols - 1)) and empty[r][c]]
        for r, c in stack:
            exterior[r][c] = True
        while stack:
            r, c = stack.pop()
            for rr, cc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                if 0 <= rr < rows and 0 <= cc < cols and empty[rr][cc] \
                        and not exterior[rr][cc]:
                    exterior[rr][cc] = True
                    stack.append((rr, cc))
    if outline:
        for r in range(rows):
            for c in range(cols):
                cx, cy = (c + 0.5) * cell_px, (r + 0.5) * cell_px
                if not point_in_polygon(cx, cy, outline):
                    exterior[r][c] = True

    inv = {v: k for k, v in codes.items()}
    auto = []
    stats = {cid: 0 for cid in classes}
    for r in range(rows):
        line = []
        for c in range(cols):
            fill = 100.0 * dk[r][c] / cell_area[r][c] if cell_area[r][c] else 0.0
            if exterior[r][c]:
                cid = "exterior"
            elif fill >= p["core_fill_pct"]:
                cid = "core"
            elif cpm[r][c] >= p["dense_cpm"]:
                cid = "dense_rooms"
            elif cpm[r][c] >= p["light_cpm"]:
                cid = "light_office"
            else:
                cid = "open"
            stats[cid] += 1
            line.append(inv[cid])
        auto.append("".join(line))
    cmap = {
        "version": 2, "cell_m": p["cell_m"], "cell_px": cell_px, "cols": cols,
        "rows": rows, "ppm": ppm, "codes": dict(codes),
        "grid": list(auto), "auto_grid": list(auto), "overrides": {},
        # measured wall crossings per metre per square (the physics loss mode
        # multiplies these by a wall material loss instead of using class dB/m)
        "cpm": [[round(v, 4) for v in row] for row in wpm],
        # per-direction crossings per metre: cpm_x from horizontal scans (walls
        # crossed per metre of travel in x), cpm_y from vertical scans (per
        # metre of travel in y). Maps from version 1 have only cpm.
        "cpm_x": [[round(v, 4) for v in row] for row in wpmx],
        "cpm_y": [[round(v, 4) for v in row] for row in wpmy],
        # floor canvas in pixels (the metres are floor_px / ppm); used by the
        # core rectangle helper to turn fraction rectangles into cells
        "floor_px": [w_px, h_px],
        "source": {"image_w": iw, "image_h": ih, "options": p, "run_px": run_len},
        "stats": stats, "warnings": warnings,
    }
    return cmap


# ---------------------------------------------------------------- overrides

def _cell_of(cmap, spec, ppm):
    if "row" in spec and "col" in spec:
        return int(spec["row"]), int(spec["col"])
    if "x_m" in spec and "y_m" in spec:
        cs = cmap["cell_px"]
        return int(float(spec["y_m"]) * ppm // cs), int(float(spec["x_m"]) * ppm // cs)
    raise ClutterMapError("an override needs row+col or x_m+y_m")


def _cells_of(cmap, spec, ppm):
    rows, cols = cmap["rows"], cmap["cols"]
    if "rect_m" in spec:
        x0, y0, x1, y1 = [float(v) for v in spec["rect_m"]]
        cs = cmap["cell_px"]
        c0, c1 = int(min(x0, x1) * ppm // cs), int(max(x0, x1) * ppm // cs)
        r0, r1 = int(min(y0, y1) * ppm // cs), int(max(y0, y1) * ppm // cs)
        return [(r, c) for r in range(max(r0, 0), min(r1, rows - 1) + 1)
                for c in range(max(c0, 0), min(c1, cols - 1) + 1)]
    return [_cell_of(cmap, spec, ppm)]


def regrid(cmap, config=None):
    """Rebuild cmap['grid'] from auto_grid plus overrides; refresh stats.

    With config clutter_map.core_rect_exclusive on and core rectangles recorded
    on the map (core_overrides), cells the auto detector classed core outside
    every recorded rectangle lose the core class and go back to 'the class the
    builder gives with core detection off' (dense_rooms / light_office / open
    from the cell's measured cpm). Matt drew the cores from the plan, so
    auto core outside them is crop-edge wall poche, not a core. The adjusted
    cells are recorded on cmap['core_detection_adjust'] with the switch and the
    build options used; running again on an already-adjusted map changes
    nothing."""
    inv = {v: k for k, v in cmap["codes"].items()}
    grid = [list(row) for row in cmap["auto_grid"]]
    for key, cid in cmap["overrides"].items():
        r, c = (int(v) for v in key.split(","))
        if 0 <= r < cmap["rows"] and 0 <= c < cmap["cols"] and cid in inv:
            grid[r][c] = inv[cid]
    _demote_auto_core_outside_rects(cmap, config, grid)
    cmap["grid"] = ["".join(row) for row in grid]
    stats = {cid: 0 for cid in cmap["codes"].values()}
    for row in cmap["grid"]:
        for ch in row:
            stats[cmap["codes"][ch]] += 1
    cmap["stats"] = stats
    return cmap


def _rect_exclusive_on(cmap, config):
    """The core_rect_exclusive switch: config wins, else the map's own build
    options (build_clutter_map stores them); off when neither carries it."""
    for src in ((config or {}).get("clutter_map") or {},
                (cmap.get("source") or {}).get("options") or {}):
        if "core_rect_exclusive" in src:
            return bool(src["core_rect_exclusive"])
    return False


def _coreoff_class(cpm_val, opts):
    """The class the builder gives with core detection off: exterior kept its
    own auto result (these cells were not exterior), core fill is skipped, and
    the density thresholds decide."""
    if cpm_val >= float(opts.get("dense_cpm", 0.20)):
        return "dense_rooms"
    if cpm_val >= float(opts.get("light_cpm", 0.05)):
        return "light_office"
    return "open"


def _demote_auto_core_outside_rects(cmap, config, grid):
    """Apply the core_rect_exclusive rule to the overrides-applied working grid
    and to auto_grid; record what changed. Candidacy is the AUTO class: cells a
    manual override moved into or out of core are left alone."""
    if not _rect_exclusive_on(cmap, config):
        return
    overrides = cmap.get("core_overrides") or []
    if not overrides or not isinstance(cmap.get("cpm"), list):
        return
    core_id = "core"
    cpm = cmap["cpm"]
    rows, cols = int(cmap["rows"]), int(cmap["cols"])
    rects = [(rec.get("cell_rows") or [0, -1], rec.get("cell_cols") or [0, -1])
             for rec in overrides]

    def in_any_rect(r, c):
        for (r0, r1), (c0, c1) in rects:
            if r0 <= r <= r1 and c0 <= c <= c1:
                return True
        return False

    opts = (cmap.get("source") or {}).get("options") or {}
    if not opts and config is not None:
        opts = clutter_params(config)
    char_of = {cid: ch for ch, cid in cmap["codes"].items()}
    demoted = [(r, c) for r in range(rows) for c in range(cols)
               if cmap["codes"][cmap["auto_grid"][r][c]] == core_id
               and "%d,%d" % (r, c) not in cmap["overrides"]
               and not in_any_rect(r, c)]
    classes_of = {}
    auto = [list(row) for row in cmap["auto_grid"]]
    for r, c in demoted:
        cls = _coreoff_class(float(cpm[r][c]), opts)
        classes_of.setdefault(cls, 0)
        classes_of[cls] += 1
        grid[r][c] = char_of[cls]
        auto[r][c] = char_of[cls]
    if demoted:
        cmap["auto_grid"] = ["".join(row) for row in auto]
        cmap.setdefault("core_detection_adjust", []).append({
            "cells": [[r, c] for r, c in demoted],
            "classes": classes_of,
            "rule": "core_rect_exclusive", "from_class": core_id,
            "rects": [rec.get("rect_frac") for rec in overrides],
            "ref": (config or {}).get("clutter_map", {}).get("core_rect_exclusive_ref"),
        })


def apply_overrides(cmap, config, ppm, set_cells=None, clear_cells=None, clear_all=False):
    """Manual per-square overrides. set_cells: [{row,col|x_m,y_m|rect_m, class}];
    a class of null/'auto' clears. clear_cells: [{row,col|x_m,y_m|rect_m}]."""
    classes, _ = class_table(config)
    if clear_all:
        cmap["overrides"] = {}
    for spec in clear_cells or []:
        for r, c in _cells_of(cmap, spec, ppm):
            cmap["overrides"].pop("%d,%d" % (r, c), None)
    for spec in set_cells or []:
        cid = spec.get("class")
        for r, c in _cells_of(cmap, spec, ppm):
            if not (0 <= r < cmap["rows"] and 0 <= c < cmap["cols"]):
                raise ClutterMapError("cell (%d, %d) is outside the %d x %d grid"
                                      % (r, c, cmap["rows"], cmap["cols"]))
            if cid in (None, "", "auto"):
                cmap["overrides"].pop("%d,%d" % (r, c), None)
            else:
                if cid not in classes:
                    raise ClutterMapError("unknown clutter class '%s' (known: %s)"
                                          % (cid, ", ".join(sorted(classes))))
                cmap["overrides"]["%d,%d" % (r, c)] = cid
    return regrid(cmap, config)


def mark_core_rect(cmap, x0, x1, y0, y1, config, ppm=None, label=""):
    """Mark a rectangle as clutter class core and set the core crossing density.

    The rectangle is given as fractions of the floor outline (x0 x1 y0 y1, 0 =
    west/top edge, 1 = east/bottom edge). The squares become core: a square is
    marked when its CENTER lies inside the rectangle (half-open per axis, so a
    center on the east/south edge is out), which snaps the drawn core without
    the touch-oversize of taking every cell the rectangle crosses. Their
    crossing densities come from physics_loss.core_walls_per_crossing (2)
    divided by the core's extent in the travel direction: a path that crosses
    the core in x passes the two concrete faces over the core's x width and a
    path in y over its y height, so cpm_x = 2 / (x width in metres) and
    cpm_y = 2 / (y height in metres). The isotropic cpm keeps 2 / short side
    in metres (the geometric worst case the 2-wall rule is stated against) for
    readers that only carry the mean density. This is geometry, not a fitted
    value. Returns {"cells": [(row, col), ...], "record": {provenance}}; the
    record also lands on cmap["core_overrides"].
    """
    classes, _ = class_table(config)
    if "core" not in classes:
        raise ClutterMapError("config clutter_map.classes needs 'core' to mark a core rectangle")
    try:
        x0, x1 = sorted((float(x0), float(x1)))
        y0, y1 = sorted((float(y0), float(y1)))
    except (TypeError, ValueError):
        raise ClutterMapError("core rectangle fractions must be numbers")
    if not (0.0 <= x0 < x1 <= 1.0) or not (0.0 <= y0 < y1 <= 1.0):
        raise ClutterMapError("core rectangle fractions must span within 0..1 "
                              "(x %.3g..%.3g, y %.3g..%.3g)" % (x0, x1, y0, y1))
    ppm = float(ppm if ppm is not None else cmap.get("ppm", 0.0))
    if ppm <= 0:
        raise ClutterMapError("mark_core_rect needs the floor ppm")
    cs = float(cmap["cell_px"])
    rows, cols = int(cmap["rows"]), int(cmap["cols"])
    fw_px, fh_px = cmap.get("floor_px") or (cols * cs, rows * cs)
    # cell centers sit at (index + 0.5) * cs; first index with center inside
    # the rectangle (>= west/north edge), last with center before the
    # east/south edge; a rectangle covering no center marks no cell
    c_first = max(0, min(cols - 1, int(math.floor(x0 * fw_px / cs + 0.5))))
    c_last = max(-1, min(cols - 1, int(math.ceil(x1 * fw_px / cs - 0.5)) - 1))
    r_first = max(0, min(rows - 1, int(math.floor(y0 * fh_px / cs + 0.5))))
    r_last = max(-1, min(rows - 1, int(math.ceil(y1 * fh_px / cs - 0.5)) - 1))
    cells = [(r, c) for r in range(r_first, r_last + 1)
             for c in range(c_first, c_last + 1)]
    w_m, h_m = fw_px / ppm, fh_px / ppm
    wx_m, hy_m = (x1 - x0) * w_m, (y1 - y0) * h_m
    short_m = min(wx_m, hy_m)
    if short_m <= 0:
        raise ClutterMapError("core rectangle has no short side")
    ph = (config or {}).get("physics_loss") or {}
    core_walls = float(ph.get("core_walls_per_crossing", 2.0))
    cpm_core = round(core_walls / short_m, 4)
    cpm_x_core = round(core_walls / wx_m, 4)
    cpm_y_core = round(core_walls / hy_m, 4)
    for r, c in cells:
        cmap["overrides"]["%d,%d" % (r, c)] = "core"
        if isinstance(cmap.get("cpm"), list):
            cmap["cpm"][r][c] = cpm_core
        if isinstance(cmap.get("cpm_x"), list):
            cmap["cpm_x"][r][c] = cpm_x_core
        if isinstance(cmap.get("cpm_y"), list):
            cmap["cpm_y"][r][c] = cpm_y_core
    rec = {"rect_frac": [x0, x1, y0, y1], "label": label or None, "cells": len(cells),
           "cell_rows": [r_first, r_last], "cell_cols": [c_first, c_last],
           "snap": "center",
           "x_side_m": round(wx_m, 3),
           "y_side_m": round(hy_m, 3), "short_side_m": round(short_m, 3),
           "core_walls_per_crossing": core_walls, "cpm_per_m": cpm_core,
           "cpm_x_per_m": cpm_x_core, "cpm_y_per_m": cpm_y_core,
           "ref": ph.get("core_walls_ref")}
    cmap.setdefault("core_overrides", []).append(rec)
    regrid(cmap, config)
    return {"cells": cells, "record": rec}


# ---------------------------------------------------------------- coverage area

def coverage_area_drop(config, system_type, cmap):
    """Receiver-point drop function for config coverage_area: clutter classes
    listed in coverage_area.exclude_classes[<system_type>] leave that system's
    coverage area. The floor's clutter map final grid (auto classes + overrides
    + core rectangles) decides the class at each receiver point; a floor without
    a clutter map has no classes and keeps the whole floor. Paths still trace
    through the cells exactly as before, only the receiver points leave.
    Returns (drop_fn or None, info dict). drop_fn(x_px, y_px) is True when the
    point's clutter cell carries an excluded class. Raises ClutterMapError when
    the config names a class that is not in config clutter_map.classes."""
    ca = config.get("coverage_area") or {}
    classes = (ca.get("exclude_classes") or {}).get(system_type or "") or []
    info = {"excluded_classes": sorted(classes) if classes else [],
            "applied": False}
    if not classes or not cmap:
        return None, info
    grid = cmap.get("grid")
    codes = cmap.get("codes")
    cell_px = cmap.get("cell_px")
    if not grid or not codes or not cell_px:
        info["note"] = "clutter map carries no class grid; whole floor kept"
        return None, info
    classes_cfg, _ = class_table(config)
    unknown = [c for c in classes if c not in classes_cfg]
    if unknown:
        raise ClutterMapError(
            "coverage_area.exclude_classes names class(es) not in config "
            "clutter_map.classes: %s" % ", ".join(sorted(unknown)))
    chars = {ch for ch, cid in codes.items() if cid in set(classes)}
    if not chars:
        return None, info
    cols, rows = int(cmap["cols"]), int(cmap["rows"])
    cs = float(cell_px)

    def drop(x, y):
        i = min(max(int(x // cs), 0), cols - 1)
        j = min(max(int(y // cs), 0), rows - 1)
        return grid[j][i] in chars

    info["applied"] = True
    return drop, info


# -------------------------------------------------------------------- field

class _Entry:
    """Lazily computed residual loss at the lattice nodes for one antenna."""

    __slots__ = ("field", "ax", "ay", "base", "bx", "by", "vals")

    def __init__(self, field, ax, ay):
        self.field = field
        self.ax = ax
        self.ay = ay
        self.base = field.db_at(ax, ay)
        if field.aniso:
            # the antenna's own square: crossings per metre of travel in x and
            # in y. The linear term |dx|*bx + |dy|*by replaces base * d.
            self.bx, self.by = field.db_dir_at(ax, ay)
        else:
            self.bx = self.by = None
        self.vals = [None] * ((field.cols + 1) * (field.rows + 1))

    def node(self, i, j):
        k = j * (self.field.cols + 1) + i
        v = self.vals[k]
        if v is None:
            f = self.field
            x, y = i * f.cs, j * f.cs
            if f.aniso:
                v = f.trace(self.ax, self.ay, x, y) - (
                    self.bx * abs(x - self.ax) + self.by * abs(y - self.ay)) / f.ppm
            else:
                d_m = math.hypot(x - self.ax, y - self.ay) / f.ppm
                v = f.trace(self.ax, self.ay, x, y) - self.base * d_m
            self.vals[k] = v
        return v


class ClutterField:
    """Path clutter loss (dB) from the stored class grid.

    loss(A -> P) = sum over squares of dB/m(square) x length of the straight
    line A->P inside the square (grid traversal, exact: trace()). For speed the
    exact value is computed at the square-corner lattice nodes only and the
    points in between use  base * d + bilinear(residual), where base is the dB/m of
    the antenna's own square and d the distance: the residual is zero inside
    that square (so a uniform map is exact everywhere) and varies smoothly
    elsewhere. Predict and autoplace both call this class, so they agree.
    """

    _CACHE_MAX = 600

    def __init__(self, cmap, config, ppm, wall_db=None, wall_db_by_class=None):
        """wall_db (physics loss mode): dB per wall crossing. Each square's dB/m
        is then its measured crossings per metre (cmap["cpm"]) x wall_db, and
        exterior squares are 0; the class table is not used. wall_db_by_class:
        per-clutter-class dB per crossing from physics_loss.class_materials
        (a class without an entry uses wall_db; core took concrete before the
        2026-11-30 drywall-cores ruling, drywall after it).
        When the map carries per-direction wall densities (cpm_x/cpm_y) the
        field is directional: dbx is dB per metre of travel in x, dby per metre
        of travel in y; maps without them fall back to the isotropic mean."""
        classes, _ = class_table(config)
        self.cols, self.rows = int(cmap["cols"]), int(cmap["rows"])
        self.cs = float(cmap["cell_px"])
        self.ppm = float(ppm)
        self.aniso = False
        self.faces = []
        self.core_db = 0.0
        self.dbx = self.dby = None
        codes = cmap["codes"]
        if wall_db is not None:
            cpm = cmap.get("cpm")
            if not cpm or len(cpm) != self.rows or any(len(r) != self.cols for r in cpm):
                raise ClutterMapError("physics loss mode needs the measured wall density "
                                      "(cpm) on the clutter map; rebuild the map from the plan")
            cpx, cpy = cmap.get("cpm_x"), cmap.get("cpm_y")
            aniso = (cpx and cpy
                     and len(cpx) == self.rows and len(cpy) == self.rows
                     and all(len(r) == self.cols for r in cpx)
                     and all(len(r) == self.cols for r in cpy))
            if (cpx or cpy) and not aniso:
                raise ClutterMapError("clutter map cpm_x/cpm_y do not match its grid size; "
                                      "rebuild the map")
            self.aniso = bool(aniso)
            by_class = wall_db_by_class or {}
            self.db, live = [], []
            if self.aniso:
                self.dbx, self.dby = [], []
            for ri in range(self.rows):
                row, crow = cmap["grid"][ri], cpm[ri]
                xrow = cpx[ri] if self.aniso else None
                yrow = cpy[ri] if self.aniso else None
                for ci in range(self.cols):
                    cls = codes[row[ci]]
                    wd = 0.0 if cls == "exterior" else float(by_class.get(cls, wall_db))
                    if self.aniso:
                        vx, vy = float(xrow[ci]) * wd, float(yrow[ci]) * wd
                        self.dbx.append(vx)
                        self.dby.append(vy)
                        val = 0.5 * (vx + vy)   # axis mean (seeding stats only)
                    else:
                        val = float(crow[ci]) * wd
                    self.db.append(val)
                    if cls != "exterior":
                        live.append(val)
            self.mean_db = sum(live) / len(live) if live else 0.0
            self.min_db = min(live) if live else 0.0
            self.max_db = max(live) if live else 0.0
            self._cache = {}
            self._core_faces(cmap, config, by_class.get("core", wall_db))
            return
        db = {}
        for ch, cid in codes.items():
            if cid == FALLBACK_ID:
                db[ch] = float(cmap.get("fallback_db_per_m") or 0.0)
                continue
            if cid not in classes:
                raise ClutterMapError("clutter class '%s' is not in config" % cid)
            db[ch] = float(classes[cid].get("db_per_m") or 0.0)
        self.db = []
        live = []
        for row in cmap["grid"]:
            for ch in row:
                self.db.append(db[ch])
                if codes[ch] != "exterior":
                    live.append(db[ch])
        if len(self.db) != self.cols * self.rows:
            raise ClutterMapError("clutter map grid does not match its size")
        self.mean_db = sum(live) / len(live) if live else 0.0
        self.min_db = min(live) if live else 0.0
        self.max_db = max(live) if live else 0.0
        self._cache = {}

    def _core_faces(self, cmap, config, core_db):
        """physics_loss.core_model "faces": each recorded core rectangle
        (cmap core_overrides) becomes its 4 drawn faces, each paying the core
        material loss once per crossing, and its cells carry no density. This is
        how iBwave treats a drawn concrete box: a receiver inside pays one face,
        a receiver behind it pays two (Sugar House floor 4 COST 231 comparison,
        2026-11-30). "density" keeps the prorated 2-crossings-per-width cells."""
        self.faces = []
        self.core_db = float(core_db or 0.0)
        ph = (config or {}).get("physics_loss") or {}
        if (ph.get("core_model") or "density") != "faces":
            return
        recs = cmap.get("core_overrides") or []
        if not recs:
            return
        fw_px, fh_px = cmap.get("floor_px") or (self.cols * self.cs, self.rows * self.cs)
        for rec in recs:
            (r0, r1), (c0, c1) = rec["cell_rows"], rec["cell_cols"]
            for r in range(int(r0), int(r1) + 1):
                for c in range(int(c0), int(c1) + 1):
                    k = r * self.cols + c
                    self.db[k] = 0.0
                    if self.aniso:
                        self.dbx[k] = self.dby[k] = 0.0
            x0, x1, y0, y1 = rec["rect_frac"]
            X0, X1, Y0, Y1 = x0 * fw_px, x1 * fw_px, y0 * fh_px, y1 * fh_px
            self.faces.extend([(X0, Y0, X1, Y0), (X1, Y0, X1, Y1),
                               (X1, Y1, X0, Y1), (X0, Y1, X0, Y0)])
        live = [v for v, ch in zip(self.db, (ch for row in cmap["grid"] for ch in row))
                if cmap["codes"][ch] != "exterior"]
        self.mean_db = sum(live) / len(live) if live else 0.0
        self.min_db = min(live) if live else 0.0
        self.max_db = max(live) if live else 0.0

    def face_loss(self, ax, ay, px, py):
        """Core face loss (dB) on the straight line A->P: core_db per face crossed."""
        if not self.faces:
            return 0.0
        dx, dy = px - ax, py - ay
        n = 0
        for x1, y1, x2, y2 in self.faces:
            ex, ey = x2 - x1, y2 - y1
            den = dx * ey - dy * ex
            if den == 0.0:
                continue
            t = ((x1 - ax) * ey - (y1 - ay) * ex) / den
            u = ((x1 - ax) * dy - (y1 - ay) * dx) / den
            # half-open on u so a ray through a corner pays one face, not two
            if 0.0 < t <= 1.0 and 0.0 <= u < 1.0:
                n += 1
        return n * self.core_db

    def db_at(self, x, y):
        i = min(max(int(x // self.cs), 0), self.cols - 1)
        j = min(max(int(y // self.cs), 0), self.rows - 1)
        return self.db[j * self.cols + i]

    def db_dir_at(self, x, y):
        """(dB per metre of x travel, dB per metre of y travel) in the square
        containing (x, y); directional mode only."""
        i = min(max(int(x // self.cs), 0), self.cols - 1)
        j = min(max(int(y // self.cs), 0), self.rows - 1)
        k = j * self.cols + i
        return self.dbx[k], self.dby[k]

    def trace(self, ax, ay, px, py):
        """Exact path loss of the straight line through the squares.

        Isotropic squares: dB/m x length in the square. Directional squares:
        the x and y densities apply to the segment's x and y extents, so the
        walls a path geometrically crosses are what it pays:
            |dx_seg_m| * dbx + |dy_seg_m| * dby per square."""
        cs = self.cs
        inv = 1.0 / cs
        x0, y0, x1, y1 = ax * inv, ay * inv, px * inv, py * inv
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length <= 0.0:
            return 0.0
        ci, cj = int(math.floor(x0)), int(math.floor(y0))
        inf = float("inf")
        if dx > 0:
            sx, tmx, tdx = 1, (ci + 1 - x0) / dx, 1.0 / dx
        elif dx < 0:
            sx, tmx, tdx = -1, (ci - x0) / dx, -1.0 / dx
        else:
            sx, tmx, tdx = 0, inf, inf
        if dy > 0:
            sy, tmy, tdy = 1, (cj + 1 - y0) / dy, 1.0 / dy
        elif dy < 0:
            sy, tmy, tdy = -1, (cj - y0) / dy, -1.0 / dy
        else:
            sy, tmy, tdy = 0, inf, inf
        cols, rows, db = self.cols, self.rows, self.db
        dbx, dby = self.dbx, self.dby
        adx, ady = abs(dx), abs(dy)
        total = 0.0
        t = 0.0
        for _ in range(cols + rows + 6):
            tn = tmx if tmx < tmy else tmy
            if tn > 1.0:
                tn = 1.0
            if 0 <= ci < cols and 0 <= cj < rows:
                k = cj * cols + ci
                if dbx is not None:
                    total += (dbx[k] * adx + dby[k] * ady) * (tn - t)
                else:
                    total += db[k] * (tn - t)
            if tn >= 1.0:
                break
            t = tn
            if tmx < tmy:
                ci += sx
                tmx += tdx
            else:
                cj += sy
                tmy += tdy
        if dbx is not None:
            # |dx| and |dy| are already extents in cell units (1 unit = cs/ppm m)
            return total * (cs / self.ppm) + self.face_loss(ax, ay, px, py)
        return total * (length * cs / self.ppm) + self.face_loss(ax, ay, px, py)

    def entry(self, ax, ay, cache=True):
        if not cache:
            return _Entry(self, ax, ay)
        key = (round(ax, 1), round(ay, 1))
        ent = self._cache.get(key)
        if ent is None:
            if len(self._cache) >= self._CACHE_MAX:
                self._cache.clear()
            ent = self._cache[key] = _Entry(self, ax, ay)
        return ent

    def loss_at(self, ent, x, y, d_m):
        """Interpolated path loss (dB) from the entry's antenna to (x, y)."""
        inv = 1.0 / self.cs
        u = x * inv
        v = y * inv
        cols, rows = self.cols, self.rows
        if u < 0.0:
            u = 0.0
        elif u > cols:
            u = float(cols)
        if v < 0.0:
            v = 0.0
        elif v > rows:
            v = float(rows)
        i = int(u)
        j = int(v)
        if i >= cols:
            i = cols - 1
        if j >= rows:
            j = rows - 1
        fu, fv = u - i, v - j
        node = ent.node
        r = ((1.0 - fu) * (1.0 - fv) * node(i, j) + fu * (1.0 - fv) * node(i + 1, j)
             + (1.0 - fu) * fv * node(i, j + 1) + fu * fv * node(i + 1, j + 1))
        if self.aniso:
            # linear term uses the antenna's own square's directional densities:
            # |dx| * bx + |dy| * by (zero residual inside that square, so a
            # uniform map is exact everywhere)
            return (ent.bx * abs(x - ent.ax) + ent.by * abs(y - ent.ay)) / self.ppm + r
        return ent.base * d_m + r

    def loss_list(self, ent, xs, ys):
        """Path loss (dB) from the entry's antenna to each (x, y)."""
        ax, ay, ppm = ent.ax, ent.ay, self.ppm
        hyp = math.hypot
        la = self.loss_at
        return [la(ent, x, y, hyp(x - ax, y - ay) / ppm) for x, y in zip(xs, ys)]
