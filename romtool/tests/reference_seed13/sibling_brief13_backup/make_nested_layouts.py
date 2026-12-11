"""make_nested_layouts.py: brief 13 Part AQ layout plots for the nested seed.

Draws runs/signalmax_f2_nested_0.25_N<n>.png for n = 4, 12 and 24: the nested
layouts at nudge-frac 0.25 over the drawn AOC2 f2 walls, with the same
signalmax settings the pmf_signalmax_f2_nested_0.25.json run used (bands, port,
thr, offset, parts, branch losses, wall model, remotes count 1, step 4). Each
layout is one engine call with seed_modes.seed_nested, so the plotted antennas
are exactly what the engine saw; the call at the run's design N also proves it:
its antenna positions must equal the run JSON's design_antennas. Walls gray,
outline dark, antennas ANS orange (#f37d28) with 1-based labels.

Usage (from this folder):
  uv run --no-project --with numpy --with pillow python -I make_nested_layouts.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(AO)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "pmf"))

os.environ.setdefault("ROMTOOL_CONFIG", os.path.join(HERE, "config.json"))
os.environ.pop("PYTHONPATH", None)

import seed_modes
from romtool.autoplace import _Planner, autoplace_floor
from romtool.config import load_config
from PIL import Image, ImageDraw

WALL_RGB = (120, 120, 120)
OUTLINE_RGB = (60, 60, 60)
ANT_RGB = (243, 125, 40)      # ANS orange #f37d28
SCALE = 4
NS = [4, 12, 24]
FRAC = "0.25"
RUN_JSON = "pmf_signalmax_f2_nested_%s.json" % FRAC
FLOOR = "aoc2_f2_walls.json"


def engine_layout(floor, cfg, n, d):
    """One engine call at N with the run's settings; returns antenna xy and coverage."""
    seed_modes.NE[0] = n
    seed_modes.NUDGE_FRAC[0] = float(FRAC)
    _Planner.seed = seed_modes.seed_nested
    _Planner.fill = lambda self: False
    _Planner.prune = lambda self: None
    cfg2 = dict(cfg)
    cfg2.setdefault("propagation", {})
    wm = (d.get("wall_model") or {}).get("flag")
    cfg2["propagation"]["walls_drawn_model"] = wm or "multiwall_free_space"
    cfg2["propagation"]["physics_fold_env_n"] = False
    model = {"environment": "office", "building_type": "hotel_residential",
             "floors": [floor]}
    req = {"bands": d["bands"], "threshold_dbm": d["thr"], "coverage_target_pct": d["cov_target"],
           "rsrp_offset_db": d["off"], "step_px": d["step_px"], "max_antennas": n,
           "system_type": d.get("system", "cellular"),
           "antenna_id": d["parts"]["antenna_id"],
           "branch_cable_id": d["parts"]["branch_cable_id"],
           "splitter_family": d["parts"]["splitter_family"],
           "branch_losses": d["branch_losses"],
           "remotes": {"count": 1, "max_dl_out_dbm": d["port_dbm"],
                       "dl_gain_db": d["dl_gain_db"], "operators": d["ops"]}}
    r = autoplace_floor(model, cfg2, floor["id"], req)
    return [[a["x_px"], a["y_px"]] for a in (r.get("antennas") or [])]


def draw(floor, ants, path, note):
    ppm = float(floor["ppm"])
    w_px, h_px = int(floor["w_px"]), int(floor["h_px"])
    img = Image.new("RGB", (w_px * SCALE + 16, h_px * SCALE + 30), "white")
    dimg = ImageDraw.Draw(img)
    ox = oy = 8
    out = floor.get("outline")
    if out:
        dimg.line([(ox + p[0] * SCALE, oy + p[1] * SCALE) for p in out],
                  fill=OUTLINE_RGB, width=3)
    for w in floor.get("walls") or []:
        dimg.line([ox + w["x1"] * SCALE, oy + w["y1"] * SCALE,
                   ox + w["x2"] * SCALE, oy + w["y2"] * SCALE], fill=WALL_RGB, width=1)
    r = 7
    for i, (x, y) in enumerate(ants or []):
        cx, cy = ox + x * SCALE, oy + y * SCALE
        dimg.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ANT_RGB,
                     outline=(170, 70, 10), width=2)
        dimg.text((cx + r + 2, cy - 6), str(i + 1), fill=(60, 60, 60))
    dimg.text((ox, h_px * SCALE + 16), note, fill=(20, 20, 20))
    img.save(path)
    return path


def main():
    cfg = load_config()
    cfg["wall_materials"]["drywall"]["loss_db"] = -1
    floor = json.load(open(os.path.join(AO, FLOOR)))
    d = json.load(open(os.path.join(HERE, RUN_JSON)))
    notes = []
    da = d.get("design_antennas") or {}
    if da and da.get("N") in NS:
        # validate the pipeline first at the design N: the engine layout must
        # equal the run JSON's design_antennas; it is also that N's PNG
        n = da["N"]
        got = engine_layout(floor, cfg, n, d)
        want = [[float(p[0]), float(p[1])] for p in da["ant_xy_px"]]
        same = got == want
        print("validation: design N=%d reproduces %s (got %d, want %d antennas)"
              % (n, "exactly" if same else "DIFFERENTLY", len(got), len(want)), flush=True)
        if not same:
            print("  got[:3]: %s" % got[:3], flush=True)
            print("  want[:3]: %s" % want[:3], flush=True)
        notes.append("validation design N=%d: %s" % (n, "exact" if same else "DIFFERS"))
    for n in NS:
        ants = engine_layout(floor, cfg, n, d)
        path = os.path.join(HERE, "signalmax_f2_nested_%s_N%d.png" % (FRAC, n))
        note = ("signalmax f2 nested seed, nudge-frac %s, N=%d; design N=%d k_fit=%s "
                "in pmf_signalmax_f2_nested_%s.json" % (FRAC, n, d.get("design_N"),
                                                        d.get("design_k_fit"), FRAC))
        draw(floor, ants, path, note)
        notes.append("%s -> %d antennas in addition order" % (os.path.basename(path), len(ants)))
        print(notes[-1], flush=True)
    with open(os.path.join(HERE, "nested_layout_notes.json"), "w") as fh:
        json.dump(notes, fh, indent=1)


if __name__ == "__main__":
    main()
