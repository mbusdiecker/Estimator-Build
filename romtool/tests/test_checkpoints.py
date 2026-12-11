"""Floor checkpoints (outline, then walls, then autoplace), UNet walls route,
half-wall height_m on the wall routes and the batch wall delete."""

import importlib.util
import os

import pytest

from romtool import unet_walls
from romtool.clutter_map import encode_gray_png
from romtool.config import load_config
from tests.test_perimeter import H, W, building


def _floor_with_plan(client, name="Checkpoints"):
    pid = client.post("/projects", json={"name": name}).json()["id"]
    fid = client.post("/projects/%d/floors" % pid,
                      json={"name": "L1", "ppm": 10}).json()["floor"]["id"]
    base = "/projects/%d/floors/%s" % (pid, fid)
    png = encode_gray_png(W, H, bytes(building()))
    r = client.post(base + "/plan", files={"file": ("plan.png", png, "image/png")})
    assert r.status_code == 200, r.text
    assert r.json()["floor"]["checkpoints"] == {"outline": False, "walls": False}
    return pid, fid, base


def test_wall_height_on_add_and_patch(client):
    pid, fid, base = _floor_with_plan(client, "Half wall API")
    r = client.post(base + "/walls", json={"walls": [
        {"x1": 0, "y1": 0, "x2": 50, "y2": 0, "material": "drywall", "height_m": 1.2},
        {"x1": 0, "y1": 10, "x2": 50, "y2": 10, "material": "glass"}]})
    assert r.status_code == 200, r.text
    half, full = r.json()["walls"]
    assert half["height_m"] == 1.2 and "height_m" not in full
    r = client.patch("/projects/%d/walls/%s" % (pid, full["id"]), json={"height_m": 2.0})
    assert r.json()["wall"]["height_m"] == 2.0
    r = client.patch("/projects/%d/walls/%s" % (pid, full["id"]), json={"height_m": None})
    assert "height_m" not in r.json()["wall"]
    for bad in (0, -1, "x"):
        r = client.post(base + "/walls", json={"x1": 0, "y1": 0, "x2": 5, "y2": 5,
                                               "material": "drywall", "height_m": bad})
        assert r.status_code in (400, 422), bad


def test_batch_delete(client):
    pid, fid, base = _floor_with_plan(client, "Batch delete")
    ws = client.post(base + "/walls", json={"walls": [
        {"x1": 0, "y1": i, "x2": 9, "y2": i, "material": "drywall"} for i in range(4)]}
    ).json()["walls"]
    r = client.post(base + "/walls/delete", json={"ids": [ws[0]["id"], ws[2]["id"], "nope"]})
    assert r.json()["deleted"] == 2
    left = [w["id"] for w in client.get(base + "/walls").json()["walls"]]
    assert left == [ws[1]["id"], ws[3]["id"]]


def test_checkpoint_order_and_autoplace_gate(client):
    pid, fid, base = _floor_with_plan(client, "Gate")
    r = client.post(base + "/checkpoint", json={"stage": "walls", "accepted": True})
    assert r.status_code in (400, 422)  # outline first
    r = client.post(base + "/autoplace", json={})
    assert r.status_code == 409
    assert client.post(base + "/checkpoint",
                       json={"stage": "outline"}).json()["checkpoints"]["outline"] is True
    assert client.post(base + "/checkpoint",
                       json={"stage": "walls"}).json()["checkpoints"]["walls"] is True
    r = client.post(base + "/autoplace", json={"dry_run": True})
    assert r.status_code != 409
    # an outline edit takes both checks back
    r = client.patch(base + "/perimeter", json={"points": [[50, 50], [350, 50], [350, 250],
                                                          [50, 250]]})
    assert r.status_code == 200
    proj = client.get("/projects/%d" % pid).json()
    fl = [f for f in proj["model"]["floors"] if f["id"] == fid][0]
    assert fl["checkpoints"] == {"outline": False, "walls": False}
    assert client.post(base + "/autoplace", json={"dry_run": True}).status_code == 409
    assert client.post(base + "/autoplace",
                       json={"dry_run": True, "force": True}).status_code != 409


def test_floor_without_checkpoints_is_not_gated(client):
    pid = client.post("/projects", json={"name": "Legacy"}).json()["id"]
    fid = client.post("/projects/%d/floors" % pid,
                      json={"name": "L1", "ppm": 10}).json()["floor"]["id"]
    r = client.post("/projects/%d/floors/%s/autoplace" % (pid, fid), json={"dry_run": True})
    assert r.status_code != 409


def test_unet_route_unavailable_is_503(client, monkeypatch):
    pid, fid, base = _floor_with_plan(client, "UNet missing")
    monkeypatch.setenv("ROMTOOL_CADWALL_DIR", os.path.join(os.path.dirname(__file__),
                                                           "no-such-dir"))
    r = client.post(base + "/walls/unet", json={})
    assert r.status_code == 503 and "not found" in r.json()["detail"]


def test_unet_route_replaces_model_walls_only(client, monkeypatch):
    pid, fid, base = _floor_with_plan(client, "UNet fake")
    client.post(base + "/walls", json={"x1": 1, "y1": 1, "x2": 9, "y2": 1,
                                       "material": "glass"})
    seen = {}

    def fake(gray, w, h, outline, config):
        seen["size"] = (w, h, len(gray))
        seen["outline"] = outline
        return {"walls": [{"x1": 60, "y1": 100, "x2": 340, "y2": 100, "concrete": False},
                          {"x1": 60, "y1": 60, "x2": 60, "y2": 90, "concrete": True}],
                "stats": {"seconds": 0.0}}

    monkeypatch.setattr(unet_walls, "trace_walls", fake)
    client.post(base + "/checkpoint", json={"stage": "outline"})
    for _ in range(2):  # a rerun replaces the model's walls, not the drawn one
        r = client.post(base + "/walls/unet", json={})
        assert r.status_code == 200, r.text
    body = r.json()
    assert seen["size"] == (W, H, W * H) and len(seen["outline"]) >= 3
    mats = sorted(w["material"] for w in body["all_walls"])
    assert mats == ["concrete", "drywall", "glass"]
    assert body["checkpoints"]["walls"] is False and body["checkpoints"]["outline"] is True
    r = client.post(base + "/walls/unet", json={"replace": "all"})
    assert len(r.json()["all_walls"]) == 2


_HAVE_UNET = all(importlib.util.find_spec(m) for m in ("onnxruntime", "cv2", "skimage",
                                                         "ezdxf"))


@pytest.mark.skipif(not _HAVE_UNET, reason="UNet deps not installed")
def test_unet_real_model_on_synthetic_box():
    cfg = load_config()
    try:
        unet_walls._client(unet_walls.settings(cfg))
    except unet_walls.WallAIUnavailable as exc:
        pytest.skip(str(exc))
    outline = [[50, 50], [350, 50], [350, 250], [50, 250]]
    res = unet_walls.trace_walls(bytes(building()), W, H, outline, cfg)
    walls = res["walls"]
    assert walls, res["stats"]
    for w in walls:  # every segment lies in the floor px frame, near the box
        for x, y in ((w["x1"], w["y1"]), (w["x2"], w["y2"])):
            assert 40 <= x <= 360 and 40 <= y <= 260, w
