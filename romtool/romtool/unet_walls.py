"""Interior walls from the cadwall UNet R3 model (2026-12-10).

Runs the same steps as the client's drawwalls.py on a floor's stored plan image:
tiles at several sizes, ONNX U-Net, averaged probability map, vectorize, drop
segments outside the building and segments off the drawn linework, then mark
walls around stairs, elevators and shafts as concrete.

The client code and model live outside this repo (config wall_ai.client_dir, or
the ROMTOOL_CADWALL_DIR env var). The heavy dependencies (onnxruntime, opencv,
scikit-image, ezdxf) are optional: without them trace_walls raises
WallAIUnavailable and the rest of ROMtool works as before.

The model skips cubicle partitions and runs walls through doorways, so the web
app stops after this step and lets a person erase, draw and re-type walls before
antenna placement.
"""
import math
import os
import sys
import threading
import time

_LOCK = threading.Lock()
_SESSIONS = {}


class WallAIError(Exception):
    pass


class WallAIUnavailable(WallAIError):
    pass


def settings(config):
    wa = dict(config.get("wall_ai") or {})
    env_dir = os.environ.get("ROMTOOL_CADWALL_DIR")
    if env_dir:
        wa["client_dir"] = env_dir
    return wa


def _client(wa):
    cdir = wa.get("client_dir")
    if not cdir or not os.path.isdir(cdir):
        raise WallAIUnavailable(
            "UNet wall client folder not found (%s). Set wall_ai.client_dir or "
            "ROMTOOL_CADWALL_DIR." % cdir)
    model = os.path.join(cdir, wa.get("model_file", "cadwall-unet-r3.onnx"))
    if not os.path.isfile(model):
        raise WallAIUnavailable("UNet model file not found: %s" % model)
    if cdir not in sys.path:
        sys.path.insert(0, cdir)
    try:
        import numpy as np  # noqa: F401
        import cv2  # noqa: F401
        import onnxruntime as ort
        import drawwalls
        from vec2 import vectorize
        from cores import find_cores
    except ImportError as exc:
        raise WallAIUnavailable(
            "UNet walls need onnxruntime, opencv-python-headless, scikit-image and "
            "ezdxf (%s). Run ROMtool with `uv run --with onnxruntime --with "
            "opencv-python-headless --with scikit-image --with ezdxf ...`." % exc)
    with _LOCK:
        sess = _SESSIONS.get(model)
        if sess is None:
            prov = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider")
                    if p in ort.get_available_providers()]
            sess = ort.InferenceSession(model, providers=prov)
            _SESSIONS[model] = sess
    return sess, drawwalls, vectorize, find_cores


def trace_walls(gray, w, h, outline, config):
    """gray: bytes of w*h 8-bit pixels (the stored plan). outline: [[x, y], ...]
    in floor px, or None to let the client's autocrop find the building.
    Returns {"walls": [{"x1", "y1", "x2", "y2", "concrete"}], "stats": {...}}
    in floor px."""
    wa = settings(config)
    sess, dw, vectorize, find_cores = _client(wa)
    import numpy as np
    import cv2

    t0 = time.time()
    img = np.frombuffer(bytes(gray), np.uint8).reshape(int(h), int(w))
    long_side = max(w, h)
    scale = 1.0
    if long_side < float(wa.get("min_long_px", 4800)):
        scale = float(wa.get("target_long_px", 7000)) / long_side
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    H, W = img.shape

    mask = None
    crop = "whole sheet"
    if outline and len(outline) >= 3:
        mask = np.zeros((H, W), np.uint8)
        pts = np.round(np.array(outline, float) * scale).astype(np.int32)
        cv2.fillPoly(mask, [pts], 255)
        m = int(round(float(wa.get("mask_margin_frac", 0.005)) * max(W, H)))
        if m > 0:
            cv2.polylines(mask, [pts], True, 255, 2 * m + 1)
        crop = "accepted outline"
    else:
        from autocrop import autocrop
        mk, _box, info = autocrop(img)
        if info.get("found"):
            mask, crop = mk, "auto crop"

    fracs = [float(f) for f in wa.get("tile_fracs", [0.12, 0.18, 0.24])]
    page, t, jobs = dw.tiles(img, fracs[0], mask)
    allj = [jobs] + [dw.tiles(img, f, mask)[2] for f in fracs[1:]]
    prob = np.zeros((H, W), np.float32)
    ntiles = 0
    for J in allj:
        pm = np.zeros((H, W), np.float32)
        for i in range(0, len(J), 4):
            B = J[i:i + 4]
            x = np.stack([np.repeat(((cv2.imdecode(np.frombuffer(j["png"], np.uint8), 0)
                                      .astype(np.float32) / 255 - 0.5) / 0.25)[None], 3, 0)
                          for j in B])
            with np.errstate(over="ignore"):   # exp(-large logit) overflows to inf, so pr = 0
                pr = 1 / (1 + np.exp(-sess.run(None, {"image": x})[0][:, 0]))
            for j, q in zip(B, pr):
                x0, y0, x1, y1 = j["box"]
                q = cv2.resize(q, (x1 - x0, y1 - y0), interpolation=cv2.INTER_LINEAR)
                pm[y0:y1, x0:x1] = np.maximum(pm[y0:y1, x0:x1], q)
            ntiles += len(B)
        prob += pm / len(allj)
    if mask is not None:
        prob[mask == 0] = 0
    final = vectorize(prob, t, hi=float(wa.get("hi", 0.4)), lo=float(wa.get("lo", 0.2)))
    if mask is not None:
        final = [s for s in final
                 if mask[int(min(max((s[1] + s[3]) / 2, 0), H - 1)),
                         int(min(max((s[0] + s[2]) / 2, 0), W - 1))] > 0]
    n0 = len(final)
    min_ink = float(wa.get("min_ink", 0.5))
    final = [s for s in final if dw.ink_support(page, s, t) >= min_ink]
    dropped = n0 - len(final)
    cores = []
    if wa.get("concrete_cores", True):
        pieces, cores = find_cores(page, final, t, mask)
    else:
        pieces = [(s, False) for s in final]

    walls = []
    for s, conc in pieces:
        x1, y1, x2, y2 = (float(v) / scale for v in s)
        if math.hypot(x2 - x1, y2 - y1) < 1.0:
            continue
        walls.append({"x1": round(x1, 1), "y1": round(y1, 1), "x2": round(x2, 1),
                      "y2": round(y2, 1), "concrete": bool(conc)})
    return {"walls": walls, "stats": {
        "seconds": round(time.time() - t0, 1), "tiles": ntiles, "work_px": [W, H],
        "scale": round(scale, 4), "crop": crop, "dropped_off_ink": dropped,
        "cores": [k for k, _ in cores]}}
