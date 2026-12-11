"""Half walls (walls with height_m): a wall blocks a point only when the
straight ray from the antenna (h_ant) down to the point (h_rx) crosses the
wall line below the wall top. Hand-worked numbers, no fitted values."""
import pytest

from romtool import raycache
from romtool.raycache import WallRays

# antenna at x = 0, wall line at x = 200 px (20 m at 10 px/m), 4.0 m antenna,
# 1.5 m radio. Ray height at the wall: z = 4.0 - 2.5 * t, t = 200 / x_point.
WALL = {"id": "h1", "x1": 200, "y1": -500, "x2": 200, "y2": 500,
        "material": "drywall"}


def _rays(height):
    w = dict(WALL)
    if height is not None:
        w["height_m"] = height
    return WallRays([w])


def test_full_wall_unchanged():
    raycache.clear_ray_cache()
    wr = _rays(None)
    assert not wr.half
    c = wr.counts(0, 0, [210, 300, 100], [0, 0, 0])
    assert list(c["drywall"]) == [1, 1, 0]


def test_half_wall_blocks_only_close_behind():
    raycache.clear_ray_cache()
    wr = _rays(2.0)
    # x=210: t=0.952, z=1.62 < 2.0 -> blocked
    # x=300: t=0.667, z=2.33 > 2.0 -> clear
    # x=100: no crossing
    c = wr.counts(0, 0, [210, 300, 100], [0, 0, 0], h_ant=4.0, h_rx=1.5)
    assert list(c["drywall"]) == [1, 0, 0]


def test_wall_below_radio_height_never_blocks():
    raycache.clear_ray_cache()
    wr = _rays(1.2)  # the ray never drops below h_rx = 1.5 m
    c = wr.counts(0, 0, [201, 210, 300], [0, 0, 0], h_ant=4.0, h_rx=1.5)
    assert list(c.get("drywall", [0, 0, 0])) == [0, 0, 0]


def test_slow_path_matches_counts():
    raycache.clear_ray_cache()
    wr = _rays(2.0)
    xs = [205, 210, 240, 250, 260, 300, 100]
    ys = [0, 30, -40, 0, 10, 0, 0]
    c = wr.counts(0, 0, xs, ys, h_ant=4.0, h_rx=1.5)
    fast = list(c.get("drywall", [0] * len(xs)))
    slow = [len(wr.half_crossings((0, 0), (x, y), 4.0, 1.5))
            for x, y in zip(xs, ys)]
    assert fast == slow


def test_half_and_full_add():
    raycache.clear_ray_cache()
    full = dict(WALL, id="f1", x1=100, x2=100)
    half = dict(WALL, height_m=2.0)
    wr = WallRays([full, half])
    c = wr.counts(0, 0, [210, 300], [0, 0], h_ant=4.0, h_rx=1.5)
    assert list(c["drywall"]) == [2, 1]


def test_heights_required_with_half_walls():
    raycache.clear_ray_cache()
    wr = _rays(2.0)
    with pytest.raises(ValueError):
        wr.counts(0, 0, [210], [0])


def test_bad_height_rejected():
    with pytest.raises(ValueError):
        _rays(0.0)


def test_predict_half_wall_by_hand():
    """predict_floor: antenna at (0, 0), 4.0 m base height (no zones), radio
    1.5 m. A 2.0 m drywall half wall at x = 100 px blocks the point at
    x = 105 px (ray at 1.62 m there) like a full wall, and clears the point
    at x = 150 px (ray at 2.33 m), which is one wall loss stronger."""
    from romtool.config import load_config
    from romtool.physics import material_wall_loss_db_cal
    from romtool.predict import predict_floor
    from test_autoplace import _one_antenna_model

    cfg = load_config()
    assert cfg["rx_height_m"]["value"] == 1.5
    assert cfg["autoplace"]["floor_height_m"] == 4.0
    wall = {"id": "w", "x1": 100, "y1": -10, "x2": 100, "y2": 90,
            "material": "drywall"}
    full = predict_floor(_one_antenna_model(walls=[wall]), cfg, "f1",
                         "B2_1900", step_px=1)["values_dbm"]
    half = predict_floor(_one_antenna_model(walls=[dict(wall, height_m=2.0)]),
                         cfg, "f1", "B2_1900", step_px=1)["values_dbm"]
    f = next(b["freq_mhz"] for b in cfg["bands"] if b["id"] == "B2_1900")
    # the engine prices drywall from the iBwave material table plus the calibration
    # offset (Matt 2026-12-01: offset 0.0), not from loss_db scaling
    wall_db = material_wall_loss_db_cal("drywall", cfg["wall_materials"]["drywall"], f, cfg)
    assert half[105] == pytest.approx(full[105], abs=0.01)
    assert half[150] - full[150] == pytest.approx(wall_db, abs=0.11)
    assert half[50] == pytest.approx(full[50], abs=0.01)  # in front of the wall
