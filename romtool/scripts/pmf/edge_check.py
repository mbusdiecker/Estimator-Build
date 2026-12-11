"""edge_check.py: confirm an edge floor by running its coverage (owner, 2026-11-30).

P_min in a pmf run is the top of a bisection step (--res, 0.25 dB), and coverage
is counted on grid points, so it moves in steps. A floor whose loss misses P_min
by less than one step can still reach the target. combine_oems.py and
stack_check.py call edge_passes() for those floors instead of rejecting them on
arithmetic alone. The engine call uses the same inputs as the pmf run: the even
seed at N with prune off, the iBwave drywall table, the run's parts, branch
losses, threshold, offset, operators and coverage-area system type, and the
config coverage margin.
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
FLOOR = os.path.join(HERE, "sugarhouse-26-01038", "floor4_soup.json")

_ENGINE = {}
_CACHE = {}


def _engine():
    if not _ENGINE:
        for p in (ROOT, HERE):
            if p not in sys.path:
                sys.path.insert(0, p)
        from romtool.config import load_config
        import romtool.autoplace as ap
        import ibwloss  # noqa: F401  (iBwave drywall table, as in pmf.py)
        ne = [4]

        def seed_even(self):
            xs = self.grid.xs; ys = self.grid.ys
            x0, x1 = min(xs), max(xs); yc = 0.5 * (min(ys) + max(ys))
            for i in range(ne[0]):
                x, y = self._nearest_point(x0 + (i + 0.5) * (x1 - x0) / ne[0], yc)
                self.add(x, y)
            self.seed_n = ne[0]
        ap._Planner.seed = seed_even
        ap._Planner.prune = lambda self: None  # fixed layout, same as pmf.py
        cfg = load_config()
        cfg["wall_materials"]["drywall"]["loss_db"] = -1
        _ENGINE.update(ap=ap, cfg=cfg, ne=ne)
    return _ENGINE


def edge_coverage(run, n, delivered_dbm, floor_path=FLOOR):
    """Minimum band coverage (%) on one floor at N antennas fed at delivered_dbm."""
    key = (id(run), n, round(delivered_dbm, 2))
    if key in _CACHE:
        return _CACHE[key]
    e = _engine()
    e["ne"][0] = n
    floor = json.load(open(floor_path))
    model = {"environment": "office", "building_type": "hotel_residential", "floors": [floor]}
    req = {"bands": run["bands"], "threshold_dbm": run["thr"], "coverage_target_pct": run["cov_target"],
           "rsrp_offset_db": run["off"], "step_px": run.get("step_px", 2), "max_antennas": n,
           "branch_losses": run.get("branch_losses", False), **(run.get("parts") or {}),
           # the run's coverage-area system type decides which classes leave the area
           "system_type": run.get("system"),
           "remotes": {"count": 1, "max_dl_out_dbm": round(delivered_dbm, 2),
                       "dl_gain_db": run.get("dl_gain_db", 60.0), "operators": run["ops"]}}
    r = e["ap"].autoplace_floor(model, e["cfg"], floor["id"], req)
    cov = min((r.get("coverage_pct_by_band") or {"none": 0.0}).values())
    _CACHE[key] = cov
    return cov


def edge_passes(run, n, p_min, loss_db, floor_path=FLOOR):
    """True when a floor with this loss reaches the run's coverage target.
    Clear passes and misses by one bisection step or more are decided by
    arithmetic; a miss inside one step is decided by running the coverage."""
    head = run["port_dbm"] - p_min
    if loss_db <= head + 1e-9:
        return True
    if loss_db - head >= float(run.get("res_db", 0.25)):
        return False
    return edge_coverage(run, n, run["port_dbm"] - loss_db, floor_path) >= run["cov_target"] - 1e-9
