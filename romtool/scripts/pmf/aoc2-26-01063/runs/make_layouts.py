"""make_layouts.py: q4000c antenna layouts over the AOC2 walls (brief 11 Part AK).

Draws runs/q4000c_f<N>_layout.png for floors 1, 2, 3. When the run JSON has a
design (design_antennas), those antennas are drawn. When it does not (the run
never reached 95% on the minimum band at any N up to nmax at port power), the
script re-runs the engine once at N = nmax at port power with the same spread
seed and draws that layout, which the report labels as the no-design layout.
Walls are the drawn AOC2 walls (all drywall, gray); antennas are ANS orange.

Usage (from this folder):
  ROMTOOL_CONFIG=config.json uv run --no-project --with numpy --with pillow \
      python -I make_layouts.py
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
from romtool.autoplace import AutoplaceError, _Planner, autoplace_floor
from romtool.config import load_config
from PIL import Image, ImageDraw

WALL_RGB = (120, 120, 120)
OUTLINE_RGB = (60, 60, 60)
ANT_RGB = (243, 125, 40)      # ANS orange #f37d28
SCALE = 4


def engine_layout(floor, cfg, n, port_dbm, bands, run_json):
    branch = (run_json.get("branch_losses") if isinstance(run_json, dict) else None)
    """One engine call at (N, port) with the same settings the run used."""
    seed_modes.NE[0] = n
    _Planner.seed = seed_modes.seed_spread
    _Planner.fill = lambda self: False
    _Planner.prune = lambda self: None
    wall_model = ((run_json.get("wall_model") or {}).get("resolved") or "multiwall_free_space")
    cfg2 = dict(cfg)
    cfg2.setdefault("propagation", {})
    cfg2["propagation"]["walls_drawn_model"] = wall_model
    cfg2["propagation"]["physics_fold_env_n"] = False
    model = {"environment": "office", "building_type": "hotel_residential",
             "floors": [floor]}
    req = {"bands": bands, "threshold_dbm": -103.0, "coverage_target_pct": 95.0,
           "rsrp_offset_db": -30.8, "step_px": 2, "max_antennas": n,
           "system_type": "cellular",
           "antenna_id": "westell_cs03_022_822",
           "branch_cable_id": "ica12_50jpl",
           "splitter_family": "westell_cs04_07x",
           "branch_losses": branch,
           "remotes": {"count": 1, "max_dl_out_dbm": port_dbm,
                       "dl_gain_db": 60.0, "operators": 3}}
    r = autoplace_floor(model, cfg2, floor["id"], req)
    cov = r.get("coverage_pct_by_band") or {}
    return [[a["x_px"], a["y_px"]] for a in (r.get("antennas") or [])], cov


def draw(floor, ants, path, note):
    ppm = float(floor["ppm"])
    w_px, h_px = int(floor["w_px"]), int(floor["h_px"])
    img = Image.new("RGB", (w_px * SCALE + 16, h_px * SCALE + 30), "white")
    d = ImageDraw.Draw(img)
    ox = oy = 8
    out = floor.get("outline")
    if out:
        d.line([(ox + p[0] * SCALE, oy + p[1] * SCALE) for p in out],
               fill=OUTLINE_RGB, width=3)
    for w in floor.get("walls") or []:
        d.line([ox + w["x1"] * SCALE, oy + w["y1"] * SCALE,
                ox + w["x2"] * SCALE, oy + w["y2"] * SCALE], fill=WALL_RGB, width=1)
    r = 7
    for i, (x, y) in enumerate(ants or []):
        cx, cy = ox + x * SCALE, oy + y * SCALE
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ANT_RGB, outline=(170, 70, 10), width=2)
        d.text((cx + r + 2, cy - 6), str(i + 1), fill=(60, 60, 60))
    d.text((ox, h_px * SCALE + 16), note, fill=(20, 20, 20))
    img.save(path)
    return path


def main():
    cfg = load_config()
    cfg["wall_materials"]["drywall"]["loss_db"] = -1
    floors = {1: "aoc2_f1_walls.json", 2: "aoc2_f2_walls.json", 3: "aoc2_f3_walls.json"}
    notes = []
    for fl, ffile in floors.items():
        floor = json.load(open(os.path.join(AO, ffile)))
        rj_path = os.path.join(HERE, "pmf_q4000c_f%d.json" % fl)
        rj = json.load(open(rj_path)) if os.path.exists(rj_path) else None
        da = (rj or {}).get("design_antennas")
        bands = (rj or {}).get("bands") or ["B12_700", "B5_850", "B2_1900", "B66_2100"]
        port = (rj or {}).get("port_dbm", 16.0)
        nmax = (rj or {}).get("nmax", 60)
        if da and da.get("ant_xy_px"):
            ants = [tuple(p) for p in da["ant_xy_px"]]
            note = "q4000c f%d design N=%d, delivered %.2f dBm per antenna" % (
                fl, da["N"], da["delivered_dbm"] or 0.0)
        else:
            ants, cov = engine_layout(floor, cfg, nmax, port, bands, rj or {})
            note = ("q4000c f%d: no design reaches 95%% on the minimum band "
                    "(cov at N=%d at %.1f dBm port: %s); layout shown at N=%d, port" % (
                        fl, nmax, port, {b: round(v, 1) for b, v in cov.items()}, nmax))
        path = os.path.join(HERE, "q4000c_f%d_layout.png" % fl)
        draw(floor, ants, path, note)
        notes.append("%s -> %d antennas [%s]" % (os.path.basename(path), len(ants), note))
        print(notes[-1], flush=True)
    with open(os.path.join(HERE, "q4000c_layout_notes.json"), "w") as fh:
        json.dump(notes, fh, indent=1)


if __name__ == "__main__":
    main()
