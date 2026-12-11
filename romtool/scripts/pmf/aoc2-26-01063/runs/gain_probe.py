import os, sys, json, time
HERE = os.path.dirname(os.path.abspath(__file__))
AO = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(AO)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "scripts", "pmf"))
import seed_modes
from romtool.autoplace import _Planner, autoplace_floor, AutoplaceError
from romtool.config import load_config

for label, cfg_path, env in (("gain ON (runs/config.json)", os.path.join(HERE, "config.json"), "C:/Users/MattBusdiecker/Documents/AI Automations/Estimator-Build-physics-ul/romtool/scripts/pmf/aoc2-26-01063/runs/config.json"),):
    pass
def run_case(label, cfg_file):
    os.environ["ROMTOOL_CONFIG"] = cfg_file
    cfg = load_config()
    cfg["wall_materials"]["drywall"]["loss_db"] = -1
    cfg.setdefault("propagation", {})["walls_drawn_model"] = "multiwall_free_space"
    cfg["propagation"]["physics_fold_env_n"] = False
    floor = json.load(open(os.path.join(AO, "aoc2_f2_walls.json")))
    model = {"environment": "office", "building_type": "hotel_residential", "floors": [floor]}
    seed_modes.NE[0] = 1
    _Planner.seed = seed_modes.seed_spread
    _Planner.prune = lambda self: None
    req = {"bands": ["B66_2100"], "threshold_dbm": -103.0, "coverage_target_pct": 95.0,
           "rsrp_offset_db": -30.8, "step_px": 4, "max_antennas": 1, "system_type": "cellular",
           "antenna_id": "westell_cs03_022_822",
           "remotes": {"count": 1, "max_dl_out_dbm": 16.0, "dl_gain_db": 60.0, "operators": 3}}
    t0 = time.time()
    r = autoplace_floor(model, cfg, floor["id"], req)
    cov = (r.get("coverage_pct_by_band") or {}).get("B66_2100")
    print("%s: refl_gain_enabled=%s B66 cov at N=1 = %.1f%% (%.1fs)" % (
        label, (cfg.get("propagation") or {}).get("reflection_gain_enabled"), cov, time.time() - t0), flush=True)

run_case("gain ON  (runs/config.json)", os.path.join(HERE, "config.json"))
run_case("gain OFF (worktree default config)", os.path.join(ROOT, "config", "default.json"))
