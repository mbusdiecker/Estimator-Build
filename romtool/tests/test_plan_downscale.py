"""Large PNG and JPEG plans are shrunk under the 8,000,000 px trace limit on upload."""

import sys

import pytest

from romtool.clutter_map import (DEFAULT_MAX_PIXELS, ClutterMapError, encode_gray_png,
                                 fit_plan_raster)
from tests.test_perimeter import H, W, building


def test_small_plan_is_not_shrunk():
    png = encode_gray_png(W, H, bytes(building()))
    w, h, gray, shrunk = fit_plan_raster(png)
    assert (w, h, shrunk) == (W, H, None)
    assert gray == bytes(building())


def test_large_plan_shrinks_and_keeps_lines():
    pytest.importorskip("PIL")
    src = bytes(building())
    limit = (W * H) // 4
    w, h, gray, shrunk = fit_plan_raster(encode_gray_png(W, H, src), max_pixels=limit)
    assert shrunk == [W, H]
    assert w * h <= limit and len(gray) == w * h
    assert abs(w / h - W / H) < 0.02
    assert min(gray) < 128            # wall lines are still dark after the box filter


def test_transparent_png_composites_over_white():
    PIL = pytest.importorskip("PIL")
    import io
    from PIL import Image
    im = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
    for x in range(50, 350):
        im.putpixel((x, 150), (0, 0, 0, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    w, h, gray, shrunk = fit_plan_raster(buf.getvalue(), max_pixels=200 * 150)
    assert shrunk == [400, 300]
    assert gray[0] == 255                       # transparent area is white, not black
    assert min(gray) < 200                      # the opaque line survives


def test_oversize_without_pillow_says_so(monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)
    png = encode_gray_png(W, H, bytes(building()))
    with pytest.raises(ClutterMapError, match="Pillow"):
        fit_plan_raster(png, max_pixels=(W * H) // 4)


def test_upload_limit_refuses():
    png = encode_gray_png(W, H, bytes(building()))
    with pytest.raises(ClutterMapError, match="upload limit"):
        fit_plan_raster(png, upload_max_pixels=W * H - 1)


def test_plan_route_shrinks_over_limit(client):
    pytest.importorskip("PIL")
    w0, h0 = 3500, 2667                         # 9.33 MP, over the 8 MP limit
    assert w0 * h0 > DEFAULT_MAX_PIXELS
    rows = bytearray(b"\xff" * (w0 * h0))
    for y in (300, h0 - 300):
        rows[y * w0 + 300:y * w0 + w0 - 300] = b"\x00" * (w0 - 600)
    png = encode_gray_png(w0, h0, bytes(rows))
    pid = client.post("/projects", json={"name": "Big plan"}).json()["id"]
    fid = client.post("/projects/%d/floors" % pid,
                      json={"name": "L1"}).json()["floor"]["id"]
    r = client.post("/projects/%d/floors/%s/plan?trace=false" % (pid, fid),
                    files={"file": ("plan.png", png, "image/png")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["downscaled_from"] == [w0, h0]
    fl = body["floor"]
    assert fl["w_px"] * fl["h_px"] <= DEFAULT_MAX_PIXELS
    r = client.post("/projects/%d/floors/%s/perimeter/trace" % (pid, fid), json={})
    assert "limit %d px" % DEFAULT_MAX_PIXELS not in r.text
