"""Automatic antenna placement for one floor.

Given a floor (canvas rectangle or an optional outline polygon), target bands,
an antenna type, a source/repeater configuration and a coverage target, place
as few antennas as practical, build the splitter/cable distribution chain for
them, and leave everything in the model so the existing cascade solver, predict
endpoint and BOM generator work on it unchanged.

Algorithm (deterministic: no randomness, fixed iteration and tie-break order)
-----------------------------------------------------------------------------
Planning runs on a coarse planning grid (at most `max_plan_points` points; the
requested step when the floor is small). For one assumed per-band antenna EIRP:

1. Seed: a hex lattice centred on the floor, with node spacing set from the
   link budget (radius where one antenna alone reaches the threshold, using the
   floor's loss model, most demanding band wins).
2. Fill: while a requirement is unmet, evaluate candidate positions (the
   worst-covered point, a sample of uncovered points, and the local centroid of
   the uncovered points around each) and add the one that newly covers the most
   uncovered points (area-fraction weighted across unmet requirements).
3. Prune: try removing antennas, fewest best-server points first, keeping every
   requirement met.

Because the antenna count decides the splitter tree and therefore each
antenna's EIRP, an outer loop builds the real chain (source -> repeater ->
splitter tree -> antennas, spatially clustered, Manhattan cable lengths), runs
the cascade solver, and re-plans with the 25th-percentile EIRP of the solved
antennas until the solved layout meets the target. The final layout is then
verified at the requested grid step with the same arithmetic predict_floor uses.

Requirements: cellular bands need `threshold_dbm` over `coverage_target_pct` of
the floor; public safety bands (config autoplace.public_safety_band_ids, or all
bands with nfpa=true) use the NFPA two-tier preset (tier 1 whole floor, tier 2
critical-area polygons, or the whole floor when none are drawn).
"""

import copy
import hashlib
import json
import math
import time
from array import array

from . import config as cfgmod
from .cascade import (antenna_gain_db, remote_max_out_dbm, remote_operators_sharing,
                      remote_per_operator_split, solve_cascade)
from .clutter_map import ClutterField, ClutterMapError, coverage_area_drop
from .lossmodel import (LossModelError, active_system_type, floor_clutter_map,
                        resolve_loss_model, system_types)
from .zones import height_offset_fn, height_offset_range, resolve_zones, wall_heights, zone_at
from .physics import (antenna_height_above_plane_m, material_wall_loss_db,
                      material_wall_loss_db_cal, scale_wall_loss_db,
                      uplink_max_path_loss_db, vertical_pattern_db,
                      vertical_pattern_for)
from .predict import element_pattern_spec
from .geometry import ray_wall_crossings
from . import raycache
from .raycache import WallRays
from . import reflgain

AUTO_FLAG = "auto"

DEFAULTS = {
    "public_safety_band_ids": ["VHF_150", "UHF_450", "PS700", "PS800"],
    "max_antennas": 300,
    "max_outer_iterations": 6,
    "max_plan_points": 6000,
    "verify_max_points": 100000,
    "plan_margin_pct": 0.5,
    "min_radius_m": 2.0,
    "min_antenna_port_dbm": 0.0,
    "max_split_ways": 4,
    "trunk_cable_id": "coax_7_8in",
    "branch_cable_id": "coax_1_2in",
    "donor_cable_id": "lmr400",
    "donor_feeder_length_m": 2.0,
    "slack_m_per_run": 3.0,
    "floor_height_m": 4.0,
    "max_remotes": 16,
    "fiber_cable_id": "fiber_sm",
    "tap_min_gain_db": 0.5,
}

SOURCE_KEYS = ("subtype", "donor_gain_db", "feeder_loss_db", "injection_dbm",
               "ambient_dbm")
REPEATER_KEYS = ("dl_gain_db", "max_dl_out_dbm", "ports", "dl_gain_db_per_band")
REMOTE_KEYS = ("dl_gain_db", "max_dl_out_dbm", "max_dl_out_dbm_per_band", "ports")
TOPOLOGIES = ("auto", "star", "trunk4", "trunk2", "best")
# trunk4 taps: common commercial tapper ratios (dB coupled to the antenna);
# the through loss follows from the split, 10*log10(1/(1-10^(-tap/10))), plus
# TRUNK_TAP_EXCESS_DB of insertion loss (grade E estimate). Each antenna on a
# trunk takes the ratio nearest its equal share, 10*log10(antennas left).
TRUNK_TAP_RATIOS_DB = (3.0, 4.8, 6.0, 7.0, 8.0, 10.0, 13.0, 15.0, 20.0)
TRUNK_TAP_EXCESS_DB = 0.3
UPLINK_KEYS = ("handset_tx_dbm", "edge_rbs", "rb_bw_hz", "ul_sinr_db",
               "system_noise_figure_db", "margin_db")

_FILL_SAMPLES = 24
_MIN_CRIT_POINTS = 12


class AutoplaceError(Exception):
    """Bad request or an infeasible link budget; .errors lists the details."""

    def __init__(self, errors):
        if isinstance(errors, str):
            errors = [errors]
        super().__init__("; ".join(errors))
        self.errors = list(errors)


# ------------------------------------------------------------------ helpers

def _ap_cfg(config):
    out = dict(DEFAULTS)
    out.update(config.get("autoplace") or {})
    return out


def _num(value, name):
    try:
        return float(value)
    except (TypeError, ValueError):
        raise AutoplaceError("%s must be a number, got %r" % (name, value))


def _percentile25(vals):
    if not vals:  # no auto antennas (existing ones already meet the target)
        return 0.0
    s = sorted(vals)
    return s[max(0, int(math.ceil(0.25 * len(s))) - 1)]


def _prep_poly(points):
    return [(float(p[0]), float(p[1])) for p in points]


def _inside(px, py, pts):
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        x1, y1 = pts[j]
        x2, y2 = pts[i]
        if (y2 > py) != (y1 > py):
            if px < x2 + (py - y2) * (x1 - x2) / (y1 - y2):
                inside = not inside
        j = i
    return inside


def _poly_area(pts):
    a = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return abs(a) / 2.0


# ---------------------------------------------------------------- grid + bands

class _Grid:
    """Compact list of evaluation points: the full canvas grid at `step`
    (identical coordinates to predict_floor), or only the points inside the
    outline polygon. `area_drop`, when given, leaves the receiver points config
    coverage_area excludes for this system type out of the point set (they are
    not evaluated and not counted in n); the count is kept in `excluded`."""

    def __init__(self, floor, step, outline, crit_polys, area_drop=None):
        self.step = step
        self.excluded = 0
        w_px, h_px = int(floor["w_px"]), int(floor["h_px"])
        self.cols = max(1, int(math.ceil(w_px / step)))
        self.rows = max(1, int(math.ceil(h_px / step)))
        self.xs = []
        self.ys = []
        for ri in range(self.rows):
            y = ri * step
            for ci in range(self.cols):
                x = ci * step
                if area_drop is not None and area_drop(x, y):
                    self.excluded += 1
                    continue
                if outline is None or _inside(x, y, outline):
                    self.xs.append(float(x))
                    self.ys.append(float(y))
        self.n = len(self.xs)
        self.crit_idx = None
        self.crit_counts = []
        if crit_polys:
            union = []
            self.crit_counts = [0] * len(crit_polys)
            for i in range(self.n):
                hit = False
                for k, poly in enumerate(crit_polys):
                    if _inside(self.xs[i], self.ys[i], poly):
                        self.crit_counts[k] += 1
                        hit = True
                if hit:
                    union.append(i)
            self.crit_idx = union
        self.max_x = (self.cols - 1) * step
        self.max_y = (self.rows - 1) * step


class _Band:
    """Per-band propagation constants for the grid floor."""

    def __init__(self, model, config, floor, band_id, env, ppm, field=None,
                 system_type=None):
        try:
            band = cfgmod.get_band(config, band_id)
        except KeyError:
            raise AutoplaceError("unknown band '%s'" % band_id)
        self.id = band_id
        self.h_base, self.h_rx = wall_heights(config)
        self.label = band.get("label", band_id)
        self.f = float(band["freq_mhz"])
        self.const20 = 20.0 * math.log10(self.f)
        try:
            self.loss = resolve_loss_model(model, config, floor, band, env,
                                           system_type=system_type)
        except LossModelError as exc:
            raise AutoplaceError(str(exc))
        self.n = self.loss["n"]
        self.clutter = self.loss["clutter_db_per_m"]
        # physics loss mode: a per-band field from measured wall density x the
        # frequency-scaled wall loss replaces the shared class-based field
        if self.loss.get("physics_wall_db") is not None:
            try:
                field = ClutterField(self.loss["clutter_map"], config, ppm,
                                     wall_db=self.loss["physics_wall_db"],
                                     wall_db_by_class=self.loss.get("physics_wall_db_by_class"))
            except ClutterMapError as exc:
                raise AutoplaceError(str(exc))
        # clutter map: the per-square field replaces the uniform clutter term;
        # seeding uses the map mean dB/m, candidate windows the smallest class
        self.field = field if self.loss.get("clutter_map") else None
        self.clutter = self.loss["clutter_db_per_m"]
        self.clutter_min = self.clutter
        if self.field is not None:
            self.clutter = self.field.mean_db
            self.clutter_min = self.field.min_db
        # loss-model notes (e.g. the isotropic fallback when the map has no
        # per-direction wall densities)
        self.warnings = list(self.loss.get("warnings") or [])
        self.expo = -self.n / 10.0
        wall_scale = float(band.get("wall_loss_scale_db") or 0.0)
        ref = float(config.get("wall_loss_ref_mhz", 2000.0))
        # material iBwave loss table when present, else loss_db scaled to the band,
        # plus the flat physics_loss.material_calibration_db offset per material
        self.mats = {mid: material_wall_loss_db_cal(mid, m, self.f, config, ref) + wall_scale
                     for mid, m in config["wall_materials"].items()}
        self.floor_loss = float(config.get("floor_loss_db_per_floor", 15.4))
        self.ppm = ppm
        self.band = band
        # vertical pattern (config vertical_pattern): (v_bw, tilt, sla) from the
        # run's antenna spec, attached per run in autoplace_floor; None keeps
        # today's behavior (peak gain in every direction)
        self.pat = None
        self.h_above_at = None
        # reflection gain per wall crossed (config propagation.reflection_gain_*):
        # None when the switch is off, so nothing changes
        try:
            self.refl = reflgain.build(config, self.loss, ppm)
        except reflgain.ReflectionGainError as exc:
            raise AutoplaceError(str(exc))
        # zone ceiling heights: dv_at(x, y) in metres (None = no zones), and the
        # floor's range of dv used for the seed radius (max) and the window (min)
        self.dv_at = None
        self.dv_min = 0.0
        self.dv_max = 0.0

    def k_lin(self, eirp, extra_db=0.0):
        """Linear mW received at d = 1 m (before the distance and clutter terms)."""
        return 10.0 ** ((eirp - self.const20 + 28.0 - extra_db) / 10.0)

    def radius_m(self, eirp, thr_dbm, clutter=None, dv=0.0):
        """Distance (no walls) where one antenna's RSSI falls to thr_dbm. dv is
        the antenna's height offset (m); the N term uses the slant distance."""
        clutter = self.clutter if clutter is None else clutter
        dv2 = dv * dv

        def level(d):
            d3 = math.sqrt(d * d + dv2) if dv2 else d
            return (eirp - self.const20 - self.n * math.log10(d3)
                    - clutter * d + 28.0)
        if level(0.01) < thr_dbm:
            return 0.0
        lo, hi = 0.01, 3000.0
        if level(hi) >= thr_dbm:
            return hi
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if level(mid) >= thr_dbm:
                lo = mid
            else:
                hi = mid
        return lo

    def radius_from_pl(self, pl_db, clutter=None, dv=0.0):
        """Distance where the band's propagation loss reaches pl_db (no walls).
        A link-budget limit (downlink EIRP - threshold, or the uplink formula)
        becomes a coverage radius through this same model.

        radius_m(eirp, thr) solves eirp - PL(d) = thr; with eirp = pl_db and
        thr = 0 that is exactly PL(d) = pl_db."""
        return self.radius_m(float(pl_db), 0.0, clutter=clutter, dv=dv)


def _pat_factor(pat, h_above, d_m):
    """Linear factor 10**(A_v/10) of the vertical pattern at the horizontal
    distance d_m from an antenna whose height above the receiver plane is
    h_above (m); 1.0 when the antenna has no pattern (peak gain everywhere)."""
    if not pat:
        return 1.0
    phi = math.degrees(math.atan2(h_above, d_m))
    return 10.0 ** (vertical_pattern_db(phi, pat[0], pat[1], pat[2]) / 10.0)


def _contrib(grid, b, ax, ay, eirp, extra_db, walls, dv=None,
             pat=None, h_above=None, same_floor=True):
    """Linear mW contribution of one antenna at every grid point (same math as
    predict_floor: P.1238 distance term, clutter, wall crossings or floor loss).
    dv is the antenna's zone height offset in metres; None takes it from the
    band's zone field at (ax, ay), 0.0 means no height offset (other floors).
    pat = (v_bw_deg, tilt_deg, sla_db) of the antenna's vertical pattern with
    h_above its height above the receiver plane: every point multiplies by the
    pattern factor at its angle below the horizon (None = peak gain
    everywhere, today's behavior). With the band's reflection gain on, a
    same_floor antenna's path gets the gain for the walls it crosses."""
    ppm = b.ppm
    k = b.k_lin(eirp, extra_db)
    expo = b.expo
    if dv is None:
        dv = b.dv_at(ax, ay) if b.dv_at is not None else 0.0
    dv2 = dv * dv
    hyp = math.hypot
    xs, ys = grid.xs, grid.ys
    # horizontal distance in m (clutter path); the N term uses the slant distance
    dist = [max(hyp(x - ax, y - ay) / ppm, 0.01) for x, y in zip(xs, ys)]
    if dv2:
        pw = [(d * d + dv2) ** (0.5 * expo) for d in dist]
    else:
        pw = [d ** expo for d in dist]
    if b.field is not None:
        cl = b.field.loss_list(b.field.entry(ax, ay), xs, ys)
        out = [k * p * 10.0 ** (-c / 10.0) for p, c in zip(pw, cl)]
    elif walls is not None:
        out = []
        mats = b.mats
        cl = -b.clutter / 10.0
        # crossing counts (cached, loss-independent) instead of per-point ray
        # loops; the loss per point is sum(count[m] * loss_db[m]) of the wall
        # materials, the same additions the old loop made in wall order
        counts = None
        h_ant = b.h_base + dv
        if hasattr(walls, "counts") and not raycache.slow_rays():
            counts = walls.counts(ax, ay, xs, ys, h_ant=h_ant, h_rx=b.h_rx)
            counts = list(counts.items()) if counts else None
        if counts is not None:
            for k2, (x, y, p, d) in enumerate(zip(xs, ys, pw, dist)):
                loss = 0.0
                for m, carr in counts:
                    n = carr[k2]
                    if n:
                        loss += n * mats[m]
                v = k * p * 10.0 ** (-loss / 10.0)
                if cl:
                    v *= 10.0 ** (cl * d)
                out.append(v)
        else:
            idx = walls.index if hasattr(walls, "index") else walls
            for x, y, p, d in zip(xs, ys, pw, dist):
                loss = 0.0
                for w in ray_wall_crossings(idx, (ax, ay), (x, y)):
                    loss += mats[w[8]["material"]]
                if hasattr(walls, "half_crossings"):
                    for w in walls.half_crossings((ax, ay), (x, y), h_ant, b.h_rx):
                        loss += mats[w[8]["material"]]
                v = k * p * 10.0 ** (-loss / 10.0)
                if cl:
                    v *= 10.0 ** (cl * d)
                out.append(v)
    elif b.field is None:
        cl = -b.clutter / 10.0
        out = [k * p * 10.0 ** (cl * d) for p, d in zip(pw, dist)]
    refl = getattr(b, "refl", None)
    if refl is not None and same_floor:
        # reflection gain by walls crossed, before the antennas combine
        g = refl.path_gain_db(walls, ax, ay, xs, ys, ppm)
        out = [v * 10.0 ** (gi / 10.0) for v, gi in zip(out, g)]
    if pat and h_above is not None:
        # the antenna's vertical pattern takes its per-point cut at the ray
        # angle below the horizon (the N-term distance above and the clutter
        # path stay horizontal, as before)
        out = [v * _pat_factor(pat, h_above, d) for v, d in zip(out, dist)]
    return out


class _Req:
    """One coverage requirement: a band, a threshold, an area share, a scope."""

    def __init__(self, band_id, tier, scope, thr_dbm, min_pct, idx, n_in):
        self.band = band_id
        self.tier = tier
        self.scope = scope
        self.thr_dbm = thr_dbm
        # predict_floor rounds the composite to 0.1 dB before comparing
        self.thr_lin = 10.0 ** ((thr_dbm - 0.05) / 10.0)
        self.min_pct = min_pct
        self.idx = idx            # None = whole grid, else list of grid indices
        self.n_in = n_in


def _count(req, lin_b, n):
    t = req.thr_lin
    if req.idx is None:
        return sum(map(t.__le__, lin_b))
    return sum(1 for i in req.idx if lin_b[i] >= t)


def _pct(cov, n_in):
    return round(100.0 * cov / n_in, 2) if n_in else None


# ---------------------------------------------------------- branch hardware

def _parse_branch_losses(config, raw, n_bands):
    """`branch_losses`: omitted/false (off, the default), true (counts and
    losses from config branch_hardware), or {connectors, jumpers, diplexers,
    connector_loss_db, jumper_loss_db, diplexer_loss_db}. Returns the
    per-antenna allowance and its parts."""
    if raw is None or raw is False:
        return {"enabled": False}
    if raw is True:
        raw = {}
    if not isinstance(raw, dict):
        raise AutoplaceError("branch_losses must be true or an object")
    if raw.get("enabled") is False:
        return {"enabled": False}
    hw = config.get("branch_hardware") or {}
    if not hw:
        raise AutoplaceError("config has no branch_hardware block")
    allowed = ("connectors", "jumpers", "diplexers", "connector_loss_db",
               "jumper_loss_db", "diplexer_loss_db", "enabled")
    for k in raw:
        if k not in allowed:
            raise AutoplaceError("branch_losses option '%s' not allowed (use %s)"
                                 % (k, ", ".join(allowed[:-1])))
    parts, total, detail = {}, 0.0, {}
    for key in ("connector", "jumper", "diplexer"):
        spec = hw.get(key) or {}
        loss = _num(raw.get(key + "_loss_db", spec.get("loss_db", 0.0)),
                    key + "_loss_db")
        if key == "diplexer":
            default_n = (int(spec.get("per_branch", 1))
                         if n_bands > int(spec.get("when_bands_gt", 1)) else 0)
        else:
            default_n = int(spec.get("per_branch", 0))
        n = int(_num(raw.get(key + "s", default_n), key + "s"))
        if n < 0 or loss < 0:
            raise AutoplaceError("branch_losses counts and losses must be >= 0")
        parts[key + "s"] = n
        detail[key] = {"each_db": loss, "count": n, "db": round(n * loss, 4)}
        total += n * loss
    return {"enabled": True, "total_db": round(total, 4), "parts": parts,
            "detail": detail}


# ------------------------------------------------------------- tap planning

def _tap_devices(config):
    """Tap and coupler parts from config: (kind, part_id, through_il_db,
    branch_loss_db), sorted for determinism."""
    parts = config.get("parts") or {}
    out = []
    for kind, group, bkey in (("tapper", "tappers", "tap_loss_db"),
                              ("coupler", "couplers", "coupled_loss_db")):
        for pid in sorted(parts.get(group) or {}):
            d = parts[group][pid]
            try:
                out.append((kind, pid, float(d["through_il_db"]), float(d[bkey])))
            except (KeyError, TypeError, ValueError):
                continue
    return out


def _equal_loss(n, ways, spl):
    """(worst_db, best_db) device loss of the equal-splitter tree the chain
    builder makes over n antennas (same bottom-up grouping, on abstract
    nodes in index order)."""
    items = [{"x": float(i), "y": 0.0, "id": i, "wb": (0.0, 0.0)} for i in range(n)]
    while len(items) > ways:
        groups = _partition(items, int(math.ceil(len(items) / float(ways))), ways)
        nxt = []
        for grp in groups:
            if len(grp) == 1:
                nxt.append(grp[0])
                continue
            il = spl[len(grp)]
            nxt.append({"x": sum(g["x"] for g in grp) / len(grp), "y": 0.0,
                        "id": min(g["id"] for g in grp),
                        "wb": (il + max(g["wb"][0] for g in grp),
                               il + min(g["wb"][1] for g in grp))})
        items = nxt
    if len(items) == 1:
        return items[0]["wb"]
    il = spl[len(items)]
    return (il + max(g["wb"][0] for g in items), il + min(g["wb"][1] for g in items))


def _tap_table(config, ways, nmax, min_gain_db, use_taps=True):
    """Best distribution stage for a tree over n antennas, n = 1..nmax.

    Entry n is (worst_db, best_db, plan): the highest and lowest device loss
    from the tree input to any antenna (cable loss is not in the choice; the
    cascade adds it afterwards). plan is ("leaf",), ("equal",) for the
    equal-splitter tree the builder makes today, or ("tap", kind, part_id, m):
    a tap/coupler whose coupled port feeds m antennas (a sub-tree) and whose
    through port feeds the other n - m. An equal splitter costs the same loss
    per branch however many antennas hang below it, so a coupler stage wins
    when it feeds a light branch and passes most of the power on to a heavy
    one: it lowers the worst port (the budget limit) and the spread. A tap
    stage replaces the equal tree only when it lowers the worst loss by
    min_gain_db, or ties it (within 0.05 dB) and lowers the spread by
    min_gain_db; otherwise the layout is the existing equal-splitter tree.
    Deterministic: fixed iteration and tie-break order."""
    spl = {}
    for w in range(2, ways + 1):
        spl[w] = float(config["parts"]["splitters"]["%dway" % w]["il_db"])
    devs = _tap_devices(config) if use_taps else []
    tbl = [None, (0.0, 0.0, ("leaf",))]
    for n in range(2, nmax + 1):
        ew, eb = _equal_loss(n, ways, spl)
        best_s = (None, (ew, eb, ("equal",)))
        best_t = None
        for kind, pid, thr, cpl in devs:
            for m in range(1, n // 2 + 1):
                a, b = tbl[m], tbl[n - m]
                worst = max(cpl + a[0], thr + b[0])
                best = min(cpl + a[1], thr + b[1])
                key = (round(worst, 6), round(worst - best, 6), kind, pid, m)
                if best_t is None or key < best_t[0]:
                    best_t = (key, (worst, best, ("tap", kind, pid, m)))
        pick = best_s[1]
        if best_t is not None:
            sw, ss = pick[0], pick[0] - pick[1]
            tw, ts = best_t[1][0], best_t[1][0] - best_t[1][1]
            if tw <= sw - min_gain_db + 1e-9 or (
                    tw <= sw + 0.05 and ts <= ss - min_gain_db + 1e-9):
                pick = best_t[1]
        tbl.append(pick)
    return tbl


def _parse_taps(config, ap, raw, ways, nmax):
    """`taps`: omitted/false (off, the default), true, or {min_gain_db}."""
    if raw is None or raw is False:
        return {"enabled": False}
    if raw is True:
        raw = {}
    if not isinstance(raw, dict):
        raise AutoplaceError("taps must be true or an object")
    if raw.get("enabled") is False:
        return {"enabled": False}
    for k in raw:
        if k not in ("min_gain_db", "enabled"):
            raise AutoplaceError("taps option '%s' not allowed (use min_gain_db)" % k)
    gain = _num(raw.get("min_gain_db", ap["tap_min_gain_db"]), "taps.min_gain_db")
    if gain < 0:
        raise AutoplaceError("taps.min_gain_db must be >= 0")
    if not _tap_devices(config):
        raise AutoplaceError("config parts has no tappers or couplers to use")
    return {"enabled": True, "min_gain_db": gain,
            "table": _tap_table(config, ways, nmax, gain),
            "equal": _tap_table(config, ways, nmax, gain, use_taps=False)}


# ------------------------------------------------------------------ requests

def _parse_remotes(config, ap, raw, feed_element_id):
    """`remotes`: omitted/false (off, the default), true (auto-size), an int
    (fixed count) or a dict {count, max_count, fiber_cable_id, dl_gain_db,
    max_dl_out_dbm, max_dl_out_dbm_per_band, ports, operators,
    max_antennas_per_unit, enabled}.

    `operators` (optional) is how many operators (carriers) share each
    remote's COMPOSITE per-band output. Omitted = 1 operator, which is exactly
    the old behaviour (the rating is used as one operator's power). `true`
    takes the standing assumption from config remote.operators_sharing; a
    number sets it directly. The per-operator cap used for coverage is
    rated_dbm - 10*log10(operators) per band.

    `max_antennas_per_unit` (optional integer >= 1) caps the antennas the
    sizer puts on one remote: the count search never starts below
    ceil(antennas / cap), and the request errors when a fixed count cannot
    fit under it."""
    if raw is None or raw is False:
        return {"enabled": False}
    if raw is True:
        raw = {}
    elif isinstance(raw, int) and not isinstance(raw, bool):
        raw = {"count": raw}
    if not isinstance(raw, dict):
        raise AutoplaceError("remotes must be true, a count, or an object")
    if raw.get("enabled") is False:
        return {"enabled": False}
    if not isinstance(config.get("remote"), dict):
        raise AutoplaceError("config has no 'remote' element block")
    if feed_element_id:
        raise AutoplaceError("remotes need their own head-end: feed_element_id "
                             "cannot be combined with remotes")
    count = raw.get("count")
    if count is not None:
        count = int(_num(count, "remotes.count"))
        if count < 1:
            raise AutoplaceError("remotes.count must be >= 1")
    max_count = int(_num(raw.get("max_count", ap["max_remotes"]), "remotes.max_count"))
    if max_count < 1:
        raise AutoplaceError("remotes.max_count must be >= 1")
    per_unit = raw.get("max_antennas_per_unit")
    if per_unit is not None:
        per_unit = int(_num(per_unit, "remotes.max_antennas_per_unit"))
        if per_unit < 1:
            raise AutoplaceError("remotes.max_antennas_per_unit must be >= 1")
    fiber = raw.get("fiber_cable_id") or ap["fiber_cable_id"]
    if fiber not in config.get("cables", {}):
        raise AutoplaceError("fiber_cable_id '%s' is not in config cables" % fiber)
    ops_raw = raw.get("operators")
    if ops_raw is None or ops_raw is False:
        operators = 1.0
    elif ops_raw is True:
        ops_cfg = config["remote"].get("operators_sharing")
        if ops_cfg is None:
            raise AutoplaceError("remotes.operators=true needs config "
                                 "remote.operators_sharing")
        operators = _num(ops_cfg, "remote.operators_sharing")
    else:
        operators = _num(ops_raw, "remotes.operators")
    if operators < 1.0:
        raise AutoplaceError("remotes.operators must be >= 1")
    element = {}
    for k in REMOTE_KEYS:
        if k in raw:
            element[k] = raw[k]
    for k in raw:
        if k not in REMOTE_KEYS + ("count", "max_count", "fiber_cable_id",
                                   "enabled", "operators",
                                   "max_antennas_per_unit"):
            raise AutoplaceError("remotes option '%s' not allowed (use %s)"
                                 % (k, ", ".join(REMOTE_KEYS + ("count", "max_count",
                                                                "fiber_cable_id"))))
    return {"enabled": True, "count": count, "max_count": max_count,
            "fiber": fiber, "element": element, "operators": float(operators),
            "max_antennas_per_unit": per_unit}


def _parse_uplink(config, raw):
    """`uplink` request key: omitted (on, config uplink values, the default),
    false (the check is off), true, or an object overriding select config
    uplink values. Returns {"enabled", "params" | None}."""
    base = dict(config.get("uplink") or {})
    enabled = True
    if raw is None:
        raw = {}
    if isinstance(raw, bool):
        enabled, raw = bool(raw), {}
    if not isinstance(raw, dict):
        raise AutoplaceError("uplink must be omitted, false, true or an object")
    if raw.get("enabled") is False:
        enabled = False
    for k in raw:
        if k not in UPLINK_KEYS + ("enabled",):
            raise AutoplaceError("uplink option '%s' not allowed (use %s)"
                                 % (k, ", ".join(UPLINK_KEYS)))
    if not enabled:
        return {"enabled": False, "params": None}
    params = {}
    for k in UPLINK_KEYS:
        v = raw.get(k, base.get(k))
        if v is None:
            raise AutoplaceError("uplink.%s must be set in config 'uplink' or "
                                 "the request" % k)
        params[k] = _num(v, "uplink.%s" % k)
    if params["edge_rbs"] < 1.0 or params["rb_bw_hz"] <= 0.0:
        raise AutoplaceError("uplink.edge_rbs must be >= 1 and uplink.rb_bw_hz > 0")
    if params["handset_tx_dbm"] < 0.0:
        raise AutoplaceError("uplink.handset_tx_dbm must be >= 0")
    return {"enabled": True, "params": params}


def _parse_topology(raw):
    """`topology`: "auto" (the default, the existing splitter/tap trees),
    "star" / "trunk4" / "trunk2" (distribution topology per remote), or
    "best": build trunk2 and trunk4, keep the one whose worst antenna port is
    higher (ties: fewer elements). Returns the parsed value; the concrete
    variants to build live in p["topology_variants"]."""
    if raw is None:
        raw = "auto"
    if raw not in TOPOLOGIES:
        raise AutoplaceError("topology must be one of %s" % ", ".join(TOPOLOGIES))
    return raw


WALL_INSET_M = 0.5


def _wall_bbox_outline(floor):
    """Placement outline for a floor that has walls and no outline: the walls'
    bounding box, inset by WALL_INSET_M. None when the floor has no walls or
    the inset leaves no area."""
    walls = floor.get("walls") or []
    if not walls:
        return None
    xs = [float(w[k]) for w in walls for k in ("x1", "x2")]
    ys = [float(w[k]) for w in walls for k in ("y1", "y2")]
    inset = WALL_INSET_M * float(floor.get("ppm") or 10.0)
    x0, x1 = min(xs) + inset, max(xs) - inset
    y0, y1 = min(ys) + inset, max(ys) - inset
    if x1 <= x0 or y1 <= y0:
        return None
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def _parse_request(model, config, floor, request):
    ap = _ap_cfg(config)
    req = request or {}
    bands = req.get("bands")
    if isinstance(bands, str):
        bands = [b.strip() for b in bands.split(",") if b.strip()]
    if not bands or not isinstance(bands, list):
        raise AutoplaceError("bands is required: a list of band ids to cover")
    seen, ids = set(), []
    for b in bands:
        if b not in seen:
            seen.add(b)
            ids.append(b)
    known = {b["id"] for b in config.get("bands", [])}
    for b in ids:
        if b not in known:
            raise AutoplaceError("unknown band '%s'" % b)

    ants = config.get("antennas", {})
    antenna_id = req.get("antenna_id") or ("omni_das" if "omni_das" in ants
                                           else (sorted(ants)[0] if ants else None))
    if antenna_id not in ants:
        raise AutoplaceError("unknown antenna_id '%s'" % antenna_id)
    band_freq = {b["id"]: float(b["freq_mhz"]) for b in config.get("bands", [])}
    unrated = [b for b in ids if antenna_gain_db(ants[antenna_id], band_freq[b]) is None]
    if unrated:
        raise AutoplaceError("antenna_id '%s' has no datasheet gain at %s"
                             % (antenna_id, ", ".join(unrated)))

    single = (config.get("kpi_presets") or {}).get("single_tier", {})
    thr = _num(req.get("threshold_dbm", single.get("threshold_dbm", -95.0)),
               "threshold_dbm")
    pct = _num(req.get("coverage_target_pct", single.get("min_area_pct", 95.0)),
               "coverage_target_pct")
    if not 0.0 < pct <= 100.0:
        raise AutoplaceError("coverage_target_pct must be in (0, 100]")
    rsrp_offset = _num(req.get("rsrp_offset_db", 0.0), "rsrp_offset_db")
    # coverage margin (dB) added to every threshold: body loss + fast fading +
    # calibration_db (fit to the owner's iBwave designs) from
    # config coverage_margin; request key coverage_margin_db overrides (0 = off)
    cm = config.get("coverage_margin") or {}
    margin_parts = {"body_loss_db": _num(cm.get("body_loss_db", 0.0), "body_loss_db"),
                    "fast_fading_db": _num(cm.get("fast_fading_db", 0.0), "fast_fading_db"),
                    "calibration_db": _num(cm.get("calibration_db", 0.0), "calibration_db")}
    if req.get("coverage_margin_db") is not None:
        margin = _num(req.get("coverage_margin_db"), "coverage_margin_db")
        margin_src = "request"
    else:
        margin = sum(margin_parts.values())
        margin_src = "config"
    if margin < 0:
        raise AutoplaceError("coverage margin must be >= 0 dB")
    verify_max = int(_num(req.get("verify_max_points", ap["verify_max_points"]),
                          "verify_max_points"))
    nfpa = req.get("nfpa", None)
    if nfpa not in (None, True, False):
        raise AutoplaceError("nfpa must be true, false or omitted (auto)")
    step = int(_num(req.get("step_px", req.get("step", 1)), "step_px"))
    if step < 1:
        raise AutoplaceError("step_px must be >= 1")
    cap = int(_num(req.get("max_antennas", ap["max_antennas"]), "max_antennas"))
    if cap < 1:
        raise AutoplaceError("max_antennas must be >= 1")

    src = {}
    for k, v in (req.get("source") or {}).items():
        if k not in SOURCE_KEYS:
            raise AutoplaceError("source override '%s' not allowed (use %s)"
                                 % (k, ", ".join(SOURCE_KEYS)))
        src[k] = v
    rep = {}
    for k, v in (req.get("repeater") or {}).items():
        if k not in REPEATER_KEYS:
            raise AutoplaceError("repeater override '%s' not allowed (use %s)"
                                 % (k, ", ".join(REPEATER_KEYS)))
        rep[k] = v

    cables = config.get("cables", {})
    trunk = req.get("trunk_cable_id") or ap["trunk_cable_id"]
    branch = req.get("branch_cable_id") or ap["branch_cable_id"]
    donor = req.get("donor_cable_id") or ap["donor_cable_id"]
    for nm, cid in (("trunk_cable_id", trunk), ("branch_cable_id", branch),
                    ("donor_cable_id", donor)):
        if cid not in cables:
            raise AutoplaceError("%s '%s' is not in config cables" % (nm, cid))

    parts = (config.get("parts") or {}).get("splitters", {})
    max_ways = 1
    for w in (2, 3, 4):
        if "%dway" % w in parts:
            max_ways = w
        else:
            break
    if max_ways < 2:
        raise AutoplaceError("config parts.splitters needs at least a 2way entry")
    ways = min(int(_num(req.get("max_split_ways", ap["max_split_ways"]),
                        "max_split_ways")), max_ways)
    if ways < 2:
        raise AutoplaceError("max_split_ways must be >= 2")

    outline = req.get("outline")
    if outline is None:
        outline = floor.get("outline")
    if outline:
        try:
            outline = _prep_poly(outline)
        except (TypeError, ValueError, IndexError):
            raise AutoplaceError("outline must be a list of [x, y] points")
        if len(outline) < 3:
            raise AutoplaceError("outline needs at least 3 points")
    else:
        outline = None
    if outline is None and req.get("outline") is None:
        outline = _wall_bbox_outline(floor)

    head = req.get("headend") or {}
    remotes = _parse_remotes(config, ap, req.get("remotes"), req.get("feed_element_id"))
    topology = _parse_topology(req.get("topology"))
    # "best" builds both trunk variants and keeps the better one; every other
    # value builds exactly one chain (the existing behaviour)
    variants = ("trunk2", "trunk4") if topology == "best" else (topology,)
    uplink = _parse_uplink(config, req.get("uplink"))
    taps = _parse_taps(config, ap, req.get("taps"), ways, max(cap, 2))
    if taps["enabled"] and topology != "auto":
        raise AutoplaceError("taps apply to the 'auto' topology only; choose "
                             "taps or topology='%s'" % topology)
    branch_hw = _parse_branch_losses(config, req.get("branch_losses"), len(ids))
    st = req.get("system_type") or None
    if st is not None and st not in system_types(config):
        raise AutoplaceError("unknown system_type '%s' (known: %s)"
                             % (st, ", ".join(system_types(config)) or "none"))
    return {
        "system_type": st,
        "ap": ap, "bands": ids, "antenna_id": antenna_id,
        "threshold_dbm": thr, "coverage_target_pct": pct, "nfpa": nfpa,
        "ul_map": bool(req.get("ul_map", False)),
        "rsrp_offset_db": rsrp_offset, "verify_max": verify_max,
        "margin_db": margin, "margin_parts": margin_parts, "margin_src": margin_src,
        "step": step, "cap": cap, "source": src, "rep": rep,
        "use_repeater": bool(req.get("use_repeater", True)),
        "trunk": trunk, "branch": branch, "donor": donor, "ways": ways,
        "outline": outline, "headend": head, "remotes": remotes, "taps": taps,
        "topology": topology, "topology_variants": variants, "uplink": uplink,
        "branch_hw": branch_hw,
        "feed_element_id": req.get("feed_element_id"),
    }


def _build_requirements(config, floor, grid, bands, p):
    """Per-band requirement list on `grid`."""
    ap = p["ap"]
    ps_ids = set(ap.get("public_safety_band_ids") or [])
    tiers = (config.get("kpi_presets") or {}).get("nfpa_two_tier", [])
    has_cas = grid.crit_idx is not None
    reqs, nfpa_bands, notes = [], [], []
    for bid in bands:
        use_nfpa = p["nfpa"] if p["nfpa"] is not None else (bid in ps_ids)
        if use_nfpa and tiers:
            nfpa_bands.append(bid)
            for ti, tier in enumerate(tiers):
                scope = tier.get("scope")
                if scope not in ("whole_floor", "critical_areas"):
                    scope = "critical_areas" if (ti > 0 and has_cas) else "whole_floor"
                idx = grid.crit_idx if (scope == "critical_areas" and has_cas) else None
                n_in = len(idx) if idx is not None else grid.n
                if n_in == 0:
                    notes.append("band %s tier %s: scope has no grid points; skipped"
                                 % (bid, tier.get("tier", ti + 1)))
                    continue
                reqs.append(_Req(bid, tier.get("tier", ti + 1), scope,
                                 float(tier.get("threshold_dbm", -95.0)) + p.get("margin_db", 0.0),
                                 float(tier.get("min_area_pct", 95.0)), idx, n_in))
        else:
            # RSRP = composite + rsrp_offset_db, so the composite threshold is
            # threshold_dbm - rsrp_offset_db (offset 0: same domain as predict)
            reqs.append(_Req(bid, 1, "whole_floor",
                             p["threshold_dbm"] - p["rsrp_offset_db"] + p.get("margin_db", 0.0),
                             p["coverage_target_pct"], None, grid.n))
    return reqs, nfpa_bands, notes


def _plan_step(floor, p, outline, crit_polys):
    """Planning step: requested step for small floors, coarser for big ones;
    refined until each critical polygon has enough points."""
    w_px, h_px = int(floor["w_px"]), int(floor["h_px"])
    area = _poly_area(outline) if outline else float(w_px * h_px)
    max_pts = int(p["ap"]["max_plan_points"])
    step = max(p["step"], int(math.ceil(math.sqrt(max(area, 1.0) / max(max_pts, 1)))))
    return step


def _verify_step(floor, p, outline):
    """Step for the final verification: the requested step, coarsened only
    when that grid would exceed verify_max_points (0 = never coarsen)."""
    w_px, h_px = int(floor["w_px"]), int(floor["h_px"])
    area = _poly_area(outline) if outline else float(w_px * h_px)
    limit = p["verify_max"]
    if limit and area / float(p["step"] * p["step"]) > limit:
        return max(p["step"], int(math.ceil(math.sqrt(area / limit))))
    return p["step"]


# --------------------------------------------------------------- chain build

def route_points(frm, to, axis="x"):
    """Orthogonal (L-shaped) route between two points: one leg along `axis`
    first, then the perpendicular leg. Returns [[x, y], ...] with one bend
    point (none when the points share a row/column). Points are rounded to
    0.1 px, the same resolution as element coordinates."""
    x1, y1 = round(float(frm[0]), 1), round(float(frm[1]), 1)
    x2, y2 = round(float(to[0]), 1), round(float(to[1]), 1)
    pts = [[x1, y1]]
    bend = [x2, y1] if axis == "x" else [x1, y2]
    if bend != pts[0] and bend != [x2, y2]:
        pts.append(bend)
    pts.append([x2, y2])
    return pts


def route_length_px(route):
    """Sum of the segment lengths of an orthogonal route, in px."""
    return sum(abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(route, route[1:]))


def _partition(items, groups, ways):
    """Split items into `groups` spatially compact groups of size <= ways."""
    if groups <= 1:
        return [items]
    n = len(items)
    xs = [it["x"] for it in items]
    ys = [it["y"] for it in items]
    axis = "x" if (max(xs) - min(xs)) >= (max(ys) - min(ys)) else "y"
    other = "y" if axis == "x" else "x"
    srt = sorted(items, key=lambda it: (it[axis], it[other], it["id"]))
    g_l = groups // 2
    g_r = groups - g_l
    lo = max(g_l, n - g_r * ways)
    hi = min(g_l * ways, n - g_r)
    left = int(round(n * g_l / float(groups)))
    left = min(max(left, lo), hi)
    return (_partition(srt[:left], g_l, ways)
            + _partition(srt[left:], g_r, ways))


class _Chain:
    """Elements for one planned layout."""

    def __init__(self, floor, ppm, p, config):
        self.fid = p["_prefix"]
        self.ppm = ppm
        self.p = p
        self.config = config
        self.slack = float(p["ap"]["slack_m_per_run"])
        self.elements = []
        self.counts = {"antenna": 0, "splitter": 0, "run": 0, "remote": 0,
                       "fiber_run": 0, "tapper": 0, "coupler": 0}
        self.tree_stats = []      # per distribution tree: (antennas, plan entry)
        self.remote_info = []
        self.fiber_m = 0.0
        self._cur_coax = None     # set while walking one remote's distribution

    def _run(self, frm, to, cable_id, fiber=False, port=None):
        route = route_points((frm["x"], frm["y"]), (to["x"], to["y"]),
                             self.p.get("_axis", "x"))
        length = round(route_length_px(route) / self.ppm + self.slack, 2)
        self.counts["run"] += 1
        if fiber:
            self.counts["fiber_run"] += 1
            self.fiber_m += length
        elif getattr(self, "_cur_coax", None) is not None:
            self._cur_coax += length
        run = {
            "id": "%s_auto_r%d" % (self.fid, self.counts["run"]),
            "type": "cable_run", "label": "AR%d" % self.counts["run"],
            "from_id": frm["id"], "to_id": to["id"], "cable_id": cable_id,
            "length_m": length, "route": route, AUTO_FLAG: True}
        if port:
            run["port"] = port
        self.elements.append(run)
        return length

    def _cable_for(self, node):
        return self.p["branch"] if node["kind"] == "antenna" else self.p["trunk"]

    def antenna(self, x, y):
        self.counts["antenna"] += 1
        n = self.counts["antenna"]
        el = {"id": "%s_auto_a%d" % (self.fid, n), "type": "antenna",
              "label": "AP%d" % n, "antenna_id": self.p["antenna_id"],
              "x": x, "y": y, AUTO_FLAG: True}
        bh = self.p["branch_hw"]
        if bh["enabled"] and bh["total_db"]:
            el["branch_loss_db"] = bh["total_db"]
            el["branch_parts"] = dict(bh["parts"])
        self.elements.append(el)
        return {"id": el["id"], "x": x, "y": y, "kind": "antenna"}

    def splitter(self, x, y, ways):
        self.counts["splitter"] += 1
        n = self.counts["splitter"]
        el = {"id": "%s_auto_s%d" % (self.fid, n), "type": "splitter",
              "label": "ASP%d" % n, "ways": ways, "x": round(x, 1),
              "y": round(y, 1), AUTO_FLAG: True}
        self.elements.append(el)
        return {"id": el["id"], "x": el["x"], "y": el["y"], "kind": "splitter"}

    def remote(self, x, y):
        self.counts["remote"] += 1
        n = self.counts["remote"]
        el = {"id": "%s_auto_u%d" % (self.fid, n), "type": "remote",
              "label": "RU%d" % n, "x": round(x, 1), "y": round(y, 1),
              AUTO_FLAG: True}
        el.update(copy.deepcopy(self.p["remotes"]["element"]))
        # the per-operator split: the composite rating is shared by the
        # operators on the remote, so the element carries how many share it
        ops = self.p["remotes"]["operators"]
        if ops > 1.0:
            el["operators_sharing"] = ops
        self.elements.append(el)
        return {"id": el["id"], "x": el["x"], "y": el["y"], "kind": "remote"}

    def tap_device(self, kind, part_id, x, y):
        self.counts[kind] += 1
        n = self.counts[kind]
        el = {"id": "%s_auto_%s%d" % (self.fid, "t" if kind == "tapper" else "c", n),
              "type": kind, "label": ("ATP%d" if kind == "tapper" else "ACP%d") % n,
              "part_id": part_id, "x": round(x, 1), "y": round(y, 1), AUTO_FLAG: True}
        self.elements.append(el)
        return {"id": el["id"], "x": el["x"], "y": el["y"], "kind": kind}

    def tree(self, ants, feed_xy=None):
        """Distribution over antenna nodes; returns its root node (the single
        antenna when only one). The topology decides the shape:

        - "auto": equal splitters, or the tap-aware plan when the request asks
          for taps (the existing behaviour, unchanged);
        - "star": splitter stages stacked at the feed, one home run per antenna;
        - "trunk4": a splitter at the feed (4-way when four trunks leave it)
          feeding orthogonal coax trunks that tap off at each antenna;
        - "trunk2": a 2-way splitter at the feed, one trunk per side of the
          remote along the floor's long axis, tapping off in order.
        """
        topo = self.p["topology"]
        if len(ants) == 1:
            return ants[0]
        if topo != "auto":
            if topo == "star":
                return self.tree_star(ants, feed_xy)
            if topo == "trunk2":
                return self.tree_trunk2(ants, feed_xy)
            return self.tree_trunk4(ants, feed_xy)
        taps = self.p["taps"]
        if taps["enabled"] and len(ants) > 1:
            if feed_xy is None:
                feed_xy = (sum(a["x"] for a in ants) / len(ants),
                           sum(a["y"] for a in ants) / len(ants))
            self.tree_stats.append((len(ants), taps["table"][len(ants)],
                                    taps["equal"][len(ants)]))
            return self._node(list(ants), feed_xy)
        return self.tree_equal(ants)

    def _feed_xy(self, feed_xy, ants):
        if feed_xy is None:
            return (sum(a["x"] for a in ants) / len(ants),
                    sum(a["y"] for a in ants) / len(ants))
        return feed_xy

    def tree_star(self, ants, feed_xy):
        """Spoke and wheel per remote: every splitter stage is stacked at the
        remote (2/3/4-way parts from config), and each antenna gets one home
        run of coax from its splitter. Loss to an antenna = the splitter ILs
        on its path + its own run length x cable loss per metre at the band
        (the cascade computes exactly that from the elements). Grouping uses
        the same <=ways-groups recursion as the auto tree, only the splitter
        positions change."""
        fx, fy = self._feed_xy(feed_xy, ants)
        ways = self.p["ways"]
        cur = list(ants)
        while len(cur) > 1:
            groups = _partition(cur, int(math.ceil(len(cur) / float(ways))), ways)
            nxt = []
            for grp in groups:
                if len(grp) == 1:
                    nxt.append(grp[0])
                    continue
                sp = self.splitter(fx, fy, len(grp))
                for c in grp:
                    if c["kind"] == "splitter":
                        # stage-to-stage jumper between two splitters at the remote
                        self._run(sp, c, self.p["trunk"])
                    else:
                        self._run(sp, c, self._cable_for(c))   # the home run
                nxt.append(sp)
            cur = nxt
        return cur[0] if len(cur) == 1 else self.splitter(fx, fy, 2)

    def tree_trunk2(self, ants, feed_xy):
        """A 2-way splitter at the remote feeds two coax runs along the floor's
        long axis, one on each side of the remote; each run taps off at its
        antennas in order (nearest first) with the same equal-share rule
        trunk4 uses (_tap_chain), and each trunk end feeds its last antenna
        directly with no tap device. Antennas go to the run on their side of
        the remote along the long axis (ties at exactly the remote go left).
        Loss to an antenna = splitter loss + tap coupling loss + through
        losses of earlier taps + run length x cable loss per metre - all
        computed by the cascade from the real elements."""
        fx, fy = self._feed_xy(feed_xy, ants)
        axis = self.p.get("_axis", "x")
        f = fx if axis == "x" else fy
        groups = {"lo": [], "hi": []}
        for a in ants:
            d = a[axis] - f
            (groups["lo"] if d <= 0 else groups["hi"]).append(a)
        trunks = []
        for name in ("lo", "hi"):
            grp = sorted(groups[name],
                         key=lambda a: ((a["x"] - fx) ** 2 + (a["y"] - fy) ** 2,
                                        a["id"]))
            if grp:
                trunks.append((name, grp))
        if not trunks:
            raise AutoplaceError("topology trunk2 needs antenna(s) around the "
                                 "feed point")
        return self._trunk_feed(trunks, fx, fy)

    # trunk trunking -------------------------------------------------------

    def _trunk_feed(self, trunks, fx, fy):
        """Shared tail of the trunk topologies: a splitter at the feed with
        one output per trunk (reduced to a 2-way part when fewer trunks leave
        it; the p["ways"] ceiling applies), each trunk tapping off its
        antennas in order. A single trunk has no hub at all: the feed run
        goes straight into its first tap device."""
        devs = self._sorted_tap_devices()
        if not devs:
            raise AutoplaceError("config parts has no tappers or couplers for "
                                 "the trunk topologies")
        if len(trunks) > 1:
            ways = min(max(len(trunks), 2), self.p["ways"])
            hub = self.splitter(fx, fy, ways)
            for _name, grp in trunks:
                self._tap_chain(grp, hub, devs)
            return hub
        return self._tap_chain(trunks[0][1], None, devs)

    def tree_trunk4(self, ants, feed_xy):
        """A splitter at the remote feeds orthogonal coax trunks (north, east,
        south, west of the remote); each trunk taps off at its antennas in
        order, using the tap/coupler parts in config, so the tap values
        equalise antenna power along the trunk. Loss to an antenna = splitter
        loss + tap coupling loss + through losses of earlier taps + trunk
        length x cable loss per metre - all computed by the cascade from the
        real elements."""
        fx, fy = self._feed_xy(feed_xy, ants)
        trunks = self._trunk_dirs(ants, fx, fy)
        return self._trunk_feed(trunks, fx, fy)

    def _trunk_dirs(self, ants, fx, fy):
        """Antennas grouped onto the four orthogonal trunk directions from the
        feed (north/east/south/west by the larger delta; ties go to N/S),
        each trunk's antennas in order from the trunk head outward."""
        groups = {"N": [], "E": [], "S": [], "W": []}
        for a in ants:
            dx, dy = a["x"] - fx, a["y"] - fy
            if abs(dy) >= abs(dx):
                groups["N" if dy <= 0 else "S"].append(a)
            else:
                groups["E" if dx > 0 else "W"].append(a)
        out = []
        for name in ("N", "E", "S", "W"):
            grp = sorted(groups[name], key=lambda a: ((a["x"] - fx) ** 2
                                                      + (a["y"] - fy) ** 2, a["id"]))
            if grp:
                out.append((name, grp))
        return out

    def _sorted_tap_devices(self):
        """Tap/coupler inventory (the same device list _tap_table builds its
        plans from), ascending by coupled loss."""
        return sorted(_tap_devices(self.config), key=lambda d: (d[3], d[0], d[1]))

    def _pick_tap_device(self, devs, need):
        """Device whose coupled loss comes smallest to `need` from below (ties:
        kind, part_id). None stays available; callers handle an empty list."""
        return min(devs, key=lambda d: (max(d[3] - need, 0.0), d[3], d[0], d[1]))

    def _tap_chain(self, grp, head, devs):
        """Tappers/couplers along one trunk, in trunk order. With m antennas
        left on the trunk (this one included), the antenna takes its equal
        share: a tapper at the standard ratio closest to 10*log10(m) dB, and
        the through port carries the rest on. The last antenna takes the
        trunk end directly, with no device, so a one-antenna trunk is a plain
        run. Returns the trunk's first node (a device, or the antenna itself
        when the trunk has one antenna)."""
        prev, first = head, None
        m = len(grp)
        for i, ant in enumerate(grp):
            left = m - i
            if left == 1:   # trunk end: straight into the antenna
                if prev is not None:
                    self._run(prev, ant, self._cable_for(ant), port="through" if i else None)
                return first if first is not None else ant
            need = 10.0 * math.log10(left)
            tap_db = min(TRUNK_TAP_RATIOS_DB, key=lambda r: (abs(r - need), r))
            kind, pid = "tapper", "default"
            node = self.tap_device(kind, pid, ant["x"], ant["y"])
            el = next(e for e in reversed(self.elements) if e["id"] == node["id"])
            el["tap_loss_db"] = tap_db
            el["through_il_db"] = round(-10.0 * math.log10(1.0 - 10.0 ** (-tap_db / 10.0))
                                        + TRUNK_TAP_EXCESS_DB, 2)
            if first is None:
                first = node
            if prev is not None:
                self._run(prev, node, self.p["trunk"], port="through" if i else None)
            self._run(node, ant, self._cable_for(ant),
                      port="tap" if kind == "tapper" else "coupled")
            prev = node
        return first

    def tree_trunk4(self, ants, feed_xy):
        """A splitter at the remote feeds orthogonal coax trunks (north, east,
        south, west of the remote); each trunk taps off at its antennas in
        order, using the tap/coupler parts in config, so the tap values
        equalise antenna power along the trunk. Loss to an antenna = splitter
        loss + tap coupling loss + through losses of earlier taps + trunk
        length x cable loss per metre - all computed by the cascade from the
        real elements."""
        fx, fy = self._feed_xy(feed_xy, ants)
        trunks = self._trunk_dirs(ants, fx, fy)
        return self._trunk_feed(trunks, fx, fy)

    def _node(self, items, feed_xy):
        n = len(items)
        if n == 1:
            return items[0]
        plan = self.p["taps"]["table"][n][2]
        if plan[0] == "equal":
            return self.tree_equal(items)
        _, kind, pid, m = plan
        fx, fy = feed_xy
        order = sorted(items, key=lambda c: (abs(c["x"] - fx) + abs(c["y"] - fy),
                                             c["x"], c["y"], c["id"]))
        dev = self.tap_device(kind, pid, order[0]["x"], order[0]["y"])
        coupled = self._node(order[:m], (dev["x"], dev["y"]))
        through = self._node(order[m:], (dev["x"], dev["y"]))
        self._run(dev, coupled, self._cable_for(coupled),
                  port="tap" if kind == "tapper" else "coupled")
        self._run(dev, through, self._cable_for(through), port="through")
        return dev

    def tree_equal(self, ants):
        """Equal-split splitter tree over antenna nodes; returns its root
        node (the single antenna when only one)."""
        ways = self.p["ways"]
        cur = list(ants)
        while len(cur) > ways:
            groups = _partition(cur, int(math.ceil(len(cur) / float(ways))), ways)
            nxt = []
            for grp in groups:
                if len(grp) == 1:
                    nxt.append(grp[0])
                    continue
                sp = self.splitter(sum(c["x"] for c in grp) / len(grp),
                                   sum(c["y"] for c in grp) / len(grp), len(grp))
                for c in grp:
                    self._run(sp, c, self._cable_for(c))
                nxt.append(sp)
            cur = nxt
        if len(cur) == 1:
            return cur[0]
        root = self.splitter(sum(c["x"] for c in cur) / len(cur),
                             sum(c["y"] for c in cur) / len(cur), len(cur))
        for c in cur:
            self._run(root, c, self._cable_for(c))
        return root

    def _head(self, headend_xy, n_remotes=0):
        """Source (+ repeater) at the head-end; returns (source element,
        the node the first run hangs from)."""
        p = self.p
        hx, hy = headend_xy
        src_el = {"id": "%s_auto_src" % self.fid, "type": "source", "label": "ASRC",
                  "x": hx, "y": hy, AUTO_FLAG: True}
        src_el.update(copy.deepcopy(p["source"]))
        self.elements.append(src_el)
        head = {"id": src_el["id"], "x": hx, "y": hy, "kind": "source"}
        if p["use_repeater"]:
            rep_el = {"id": "%s_auto_rep" % self.fid, "type": "repeater",
                      "label": "ARPTR", "x": hx, "y": hy, AUTO_FLAG: True}
            rep_el.update(copy.deepcopy(p["rep"]))
            if n_remotes and "ports" not in p["rep"]:
                rep_el["ports"] = max(n_remotes, 2)  # one fiber port per remote
            self.elements.append(rep_el)
            self.counts["run"] += 1
            self.elements.append({
                "id": "%s_auto_r%d" % (self.fid, self.counts["run"]),
                "type": "cable_run", "label": "AR%d" % self.counts["run"],
                "from_id": src_el["id"], "to_id": rep_el["id"],
                "cable_id": p["donor"],
                "length_m": float(p["ap"]["donor_feeder_length_m"]),
                AUTO_FLAG: True})
            head = {"id": rep_el["id"], "x": hx, "y": hy, "kind": "repeater"}
        return src_el, head

    def build(self, positions, headend_xy, feed):
        """Tree of splitters over `positions`. `feed` is None (build a
        source + repeater head-end) or an existing element dict to feed from."""
        p = self.p
        cur = [self.antenna(x, y) for x, y in positions]
        root = self.tree(cur, headend_xy)
        root_cable = self._cable_for(root)

        hx, hy = headend_xy
        info = {}
        if feed is not None:
            fx, fy = float(feed.get("x", hx)), float(feed.get("y", hy))
            route = route_points((fx, fy), (root["x"], root["y"]),
                                 self.p.get("_axis", "x"))
            extra = abs(int(feed["_level"]) - int(self.p["_level"])) * float(
                p["ap"]["floor_height_m"])
            self.counts["run"] += 1
            self.elements.append({
                "id": "%s_auto_r%d" % (self.fid, self.counts["run"]),
                "type": "cable_run", "label": "AR%d" % self.counts["run"],
                "from_id": feed["id"], "to_id": root["id"], "cable_id": p["trunk"],
                "length_m": round(route_length_px(route) / self.ppm + self.slack
                                  + extra, 2),
                "route": route, AUTO_FLAG: True})
            info["feed"] = feed["id"]
            return root, info

        src_el, head = self._head(headend_xy)
        self._run(head, root, root_cable)
        info["source"] = src_el["id"]
        return root, info

    def build_remotes(self, positions, headend_xy, n_remotes):
        """Head-end (source + repeater) at one location, `n_remotes` remote
        units fed by fiber, each with its own splitter tree over a zone of
        antennas. Zones come from the same recursive bisection as the
        splitter clustering; each remote sits at its zone's load centre (the
        centroid of the zone's antennas; the nearest antenna when an outline
        excludes the centroid)."""
        p = self.p
        ants = [self.antenna(x, y) for x, y in positions]
        n_remotes = max(1, min(int(n_remotes), len(ants)))
        # brief 16 Part BB (Matt 2026-12-01): the request may carry
        # "antenna_zones" -- one [x_px, y_px, zone_number] entry per placed
        # antenna -- and the zones then come from it instead of _partition.
        # The hook only applies when it describes exactly this call's placed
        # antennas (every entry matched by position, the count included): the
        # engine's own EIRP-estimate stub chains carry other antenna sets and
        # split their zones the ordinary way. A matched assignment with zone
        # numbers other than 1..remotes.count is a caller bug and raises.
        if n_remotes == 1:
            zones = [ants]
        elif p.get("_antenna_zone_assignment") is None:
            zones = _partition(ants, n_remotes,
                               int(math.ceil(len(ants) / float(n_remotes))))
        else:
            _zq = p.get("_antenna_zone_assignment")
            _by_xy = {}
            for _a in ants:
                _by_xy[(round(float(_a["x"]), 3), round(float(_a["y"]), 3))] = _a
            _zoned = {}
            _ok = len(_zq) == len(ants)
            if _ok:
                try:
                    for _q in _zq:
                        _a = _by_xy[(round(float(_q[0]), 3), round(float(_q[1]), 3))]
                        _zoned.setdefault(int(_q[2]), []).append(_a)
                except (KeyError, IndexError, TypeError, ValueError):
                    _ok = False
            if not _ok:
                zones = _partition(ants, n_remotes,
                                   int(math.ceil(len(ants) / float(n_remotes))))
            else:
                if sorted(_zoned) != list(range(1, n_remotes + 1)):
                    raise AutoplaceError(
                        "antenna_zones zone numbers must be 1..remotes.count: got %s "
                        "for %d remote zone(s)" % (sorted(_zoned), n_remotes))
                zones = [_zoned[_z] for _z in sorted(_zoned)]
        _, head = self._head(headend_xy, n_remotes)
        for zone in zones:
            cx = sum(a["x"] for a in zone) / len(zone)
            cy = sum(a["y"] for a in zone) / len(zone)
            ol = p["outline"]
            if ol is not None and not _inside(cx, cy, ol):
                near = min(zone, key=lambda a: ((a["x"] - cx) ** 2 + (a["y"] - cy) ** 2,
                                                a["id"]))
                cx, cy = near["x"], near["y"]
            ru = self.remote(cx, cy)
            self._cur_coax = 0.0                      # this zone's coax footage
            root = self.tree(zone, (ru["x"], ru["y"]))
            self._run(ru, root, self._cable_for(root))
            zone_coax, self._cur_coax = self._cur_coax, None
            fiber_len = self._run(head, ru, p["remotes"]["fiber"], fiber=True)
            self.remote_info.append({
                "element_id": ru["id"], "label": "RU%d" % self.counts["remote"],
                "x_px": ru["x"], "y_px": ru["y"],
                "x_m": round(ru["x"] / self.ppm, 2),
                "y_m": round(ru["y"] / self.ppm, 2),
                "antennas": len(zone), "fiber_length_m": fiber_len,
                "coax_m": round(zone_coax, 2),
                "antenna_ids": [a["id"] for a in zone]})
        return head


# ------------------------------------------------------------------- planner

class _Planner:
    def __init__(self, grid, bands, reqs, eirp, fixed_lin, margin, cap, ppm,
                 outline, walls, min_radius_m, ul_pl=None):
        self.grid = grid
        self.bands = bands                      # id -> _Band
        self.reqs = reqs
        self.eirp = eirp                        # id -> uniform planning EIRP
        self.margin = margin
        self.cap = cap
        self.ppm = ppm
        self.outline = outline
        self.walls = walls
        self.lin = {bid: list(fixed_lin[bid]) for bid in bands}
        self.ants = []                          # [{"x","y","c": {bid: array}}]
        self.tgt = [min(100.0, r.min_pct + margin) for r in reqs]
        self.fill_adds = 0
        self.seed_n = 0
        self.pruned = 0
        self.min_radius_m = min_radius_m
        self.ul_pl = dict(ul_pl or {})          # id -> uplink max path loss (dB)
        # coverage radius from the link budget (no walls), most demanding req.
        # Per band the downlink and uplink limits each give a radius (the same
        # propagation model inverts both); coverage planning uses the smaller.
        self.radius_m = None
        self.cut_m = {}
        self.dl_radius_m = {}
        self.ul_radius_m = {}
        for r in reqs:
            b = bands[r.band]
            # seed spacing uses the lowest-reaching height (max dv); the window
            # bound uses the highest-reaching one (min dv) so no contribution is cut
            rad = b.radius_m(eirp[r.band], r.thr_dbm, dv=b.dv_max)
            cut = b.radius_m(eirp[r.band], r.thr_dbm - 10.0, clutter=b.clutter_min,
                             dv=b.dv_min)
            self.dl_radius_m[r.band] = rad
            if r.band in self.ul_pl:
                ul = b.radius_from_pl(self.ul_pl[r.band], dv=b.dv_max)
                ul_cut = b.radius_from_pl(self.ul_pl[r.band] - 10.0,
                                          clutter=b.clutter_min, dv=b.dv_min)
                self.ul_radius_m[r.band] = ul
                rad = min(rad, ul)
                cut = min(cut, ul_cut)
            self.radius_m = rad if self.radius_m is None else min(self.radius_m, rad)
            self.cut_m[r.band] = max(self.cut_m.get(r.band, 0.0), cut)
        self.k = {bid: bands[bid].k_lin(eirp[bid]) for bid in bands}

    # coverage bookkeeping -------------------------------------------------
    def counts(self):
        return [_count(r, self.lin[r.band], self.grid.n) for r in self.reqs]

    def met(self, counts=None):
        counts = counts if counts is not None else self.counts()
        return all(r.n_in == 0 or 100.0 * c / r.n_in >= t - 1e-9
                   for r, c, t in zip(self.reqs, counts, self.tgt))

    # antenna add/remove ---------------------------------------------------
    def add(self, x, y):
        c = {}
        for bid, b in self.bands.items():
            vals = _contrib(self.grid, b, x, y, self.eirp[bid], 0.0, self.walls,
                            pat=b.pat,
                            h_above=(b.h_above_at(x, y) if b.pat else None))
            c[bid] = array("d", vals)
            self.lin[bid] = [a + v for a, v in zip(self.lin[bid], vals)]
        self.ants.append({"x": x, "y": y, "c": c})

    def remove(self, k):
        a = self.ants.pop(k)
        for bid in self.bands:
            self.lin[bid] = [max(0.0, v - w) for v, w in zip(self.lin[bid], a["c"][bid])]

    # seed -----------------------------------------------------------------
    def seed(self):
        g = self.grid
        if self.met():
            return
        if self.radius_m < self.min_radius_m:
            ul_tight = [bid for bid in self.bands
                        if self.ul_radius_m.get(bid) is not None
                        and self.ul_radius_m[bid] is not None
                        and self.ul_radius_m[bid] < self.dl_radius_m.get(bid, 1e9)]
            extra = (" the uplink budget sets the smallest radius (band %s)"
                     % ", ".join(ul_tight)) if ul_tight else ""
            raise AutoplaceError(
                "link budget supports only a %.1f m coverage radius (minimum %.1f m): "
                "per-antenna EIRP is too low for the threshold%s. Raise the repeater "
                "gain / injection level or lower the split count before placing."
                % (self.radius_m, self.min_radius_m, extra))
        r_px = self.radius_m * self.ppm
        xs = g.xs
        ys = g.ys
        minx, maxx = min(xs), max(xs)
        miny, maxy = min(ys), max(ys)
        cx, cy = 0.5 * (minx + maxx), 0.5 * (miny + maxy)
        s = math.sqrt(3.0) * r_px
        row_h = 1.5 * r_px
        pts = []
        nrow = int(math.ceil((maxy - miny) / row_h)) + 2
        ncol = int(math.ceil((maxx - minx) / s)) + 2
        for row in range(-nrow, nrow + 1):
            y = cy + row * row_h
            if y < miny - 1e-9 or y > maxy + 1e-9:
                continue
            off = 0.5 * s if row % 2 else 0.0
            for col in range(-ncol, ncol + 1):
                x = cx + off + col * s
                if x < minx - 1e-9 or x > maxx + 1e-9:
                    continue
                if self.outline is not None and not _inside(x, y, self.outline):
                    continue
                pts.append((round(x, 1), round(y, 1)))
        if not pts:
            pts = [self._nearest_point(cx, cy)]
        pts = sorted(set(pts), key=lambda t: (t[1], t[0]))
        if len(pts) + len(self.ants) > self.cap:
            raise AutoplaceError(
                "link budget would need about %d antennas (> max_antennas %d) at a "
                "%.1f m coverage radius; raise max_antennas or the per-antenna EIRP"
                % (len(pts), self.cap, self.radius_m))
        for x, y in pts:
            self.add(x, y)
        self.seed_n = len(pts)

    def _nearest_point(self, x, y):
        g = self.grid
        best, bi = None, 0
        for i in range(g.n):
            d = (g.xs[i] - x) ** 2 + (g.ys[i] - y) ** 2
            if best is None or d < best:
                best, bi = d, i
        return (g.xs[bi], g.ys[bi])

    # fill -----------------------------------------------------------------
    def fill(self):
        g = self.grid
        stalled = False
        while len(self.ants) < self.cap:
            counts = self.counts()
            if self.met(counts):
                break
            unmet = [(r, c) for r, c, t in zip(self.reqs, counts, self.tgt)
                     if r.n_in and 100.0 * c / r.n_in < t - 1e-9]
            unc = {}
            ratio = {}
            for r, _ in unmet:
                arr = self.lin[r.band]
                thr = r.thr_lin
                idx = r.idx if r.idx is not None else range(g.n)
                lst = [i for i in idx if arr[i] < thr]
                unc[id(r)] = lst
                for i in lst:
                    q = thr / (arr[i] + 1e-30)
                    if q > ratio.get(i, 0.0):
                        ratio[i] = q
            allu = sorted(ratio)
            if not allu:
                break
            worst = max(allu, key=lambda i: (ratio[i], -i))
            stride = max(1, len(allu) // _FILL_SAMPLES)
            sample = allu[::stride][:_FILL_SAMPLES]
            if worst not in sample:
                sample.append(worst)
            r_px = max(self.radius_m * self.ppm, 1.0)
            cands, seen = [], set()
            for i in sample:
                px, py = g.xs[i], g.ys[i]
                for pt in (self._centroid(allu, px, py, r_px), (px, py)):
                    key = (round(pt[0], 1), round(pt[1], 1))
                    if key not in seen:
                        seen.add(key)
                        cands.append(key)
            best_g, best_c = -1.0, None
            for cx, cy in cands:
                gain = self._gain(cx, cy, unmet, unc)
                if gain > best_g + 1e-12:
                    best_g, best_c = gain, (cx, cy)
            if best_c is None or best_g <= 0.0:
                best_c = (g.xs[worst], g.ys[worst])
            before = sum(len(v) for v in unc.values())
            self.add(*best_c)
            self.fill_adds += 1
            after = 0
            for r, _ in unmet:
                arr = self.lin[r.band]
                thr = r.thr_lin
                idx = r.idx if r.idx is not None else range(g.n)
                after += sum(1 for i in idx if arr[i] < thr)
            if after >= before:
                stalled = True
                break
        return stalled

    def _centroid(self, allu, px, py, r_px):
        g = self.grid
        sx = sy = 0.0
        n = 0
        r2 = r_px * r_px
        for i in allu:
            dx = g.xs[i] - px
            dy = g.ys[i] - py
            if dx * dx + dy * dy <= r2:
                sx += g.xs[i]
                sy += g.ys[i]
                n += 1
        if not n:
            return (px, py)
        cx, cy = sx / n, sy / n
        if self.outline is not None and not _inside(cx, cy, self.outline):
            return (px, py)
        return (cx, cy)

    def _gain(self, ax, ay, unmet, unc):
        g = self.grid
        xs, ys = g.xs, g.ys
        ppm = self.ppm
        hyp = math.hypot
        total = 0.0
        ent = None
        counts = None
        b0 = next(iter(self.bands.values()))
        h_ant = b0.h_base + (b0.dv_at(ax, ay) if b0.dv_at is not None else 0.0)
        if self.walls and hasattr(self.walls, "counts") and not raycache.slow_rays():
            counts = self.walls.counts(ax, ay, xs, ys, h_ant=h_ant, h_rx=b0.h_rx)
            counts = list(counts.items())
        refl_cache = {}
        for r, _ in unmet:
            b = self.bands[r.band]
            rg = None
            if getattr(b, "refl", None) is not None:
                rg = refl_cache.get(r.band)
                if rg is None:
                    rg = refl_cache[r.band] = b.refl.path_gain_db(
                        self.walls, ax, ay, xs, ys, ppm)
            k = self.k[r.band]
            expo = b.expo
            fld = b.field
            if fld is not None and ent is None:
                ent = fld.entry(ax, ay, cache=False)
            dv = b.dv_at(ax, ay) if b.dv_at is not None else 0.0
            dv2 = dv * dv
            pat = b.pat
            h_above = b.h_above_at(ax, ay) if pat else None
            cl = 0.0 if fld is not None else -b.clutter / 10.0
            cut_px = self.cut_m[r.band] * ppm
            arr = self.lin[r.band]
            thr = r.thr_lin
            cnt = 0
            for i in unc[id(r)]:
                dx = xs[i] - ax
                if dx > cut_px or dx < -cut_px:
                    continue
                dy = ys[i] - ay
                if dy > cut_px or dy < -cut_px:
                    continue
                d = hyp(dx, dy) / ppm
                if d < 0.01:
                    d = 0.01
                if dv2:
                    v = k * (d * d + dv2) ** (0.5 * expo)
                else:
                    v = k * d ** expo
                if cl:
                    v *= 10.0 ** (cl * d)
                if fld is not None:
                    v *= 10.0 ** (-fld.loss_at(ent, xs[i], ys[i], d) / 10.0)
                if self.walls:
                    if counts is not None:
                        loss = 0.0
                        for m, carr in counts:
                            n = carr[i]
                            if n:
                                loss += n * b.mats[m]
                        v *= 10.0 ** (-loss / 10.0)
                    else:
                        loss = 0.0
                        for w in ray_wall_crossings(
                                self.walls.index
                                if hasattr(self.walls, "index") else self.walls,
                                (ax, ay), (xs[i], ys[i])):
                            loss += b.mats[w[8]["material"]]
                        if hasattr(self.walls, "half_crossings"):
                            for w in self.walls.half_crossings(
                                    (ax, ay), (xs[i], ys[i]), h_ant, b0.h_rx):
                                loss += b.mats[w[8]["material"]]
                        v *= 10.0 ** (-loss / 10.0)
                if rg is not None:
                    v *= 10.0 ** (rg[i] / 10.0)
                if pat:
                    v *= _pat_factor(pat, h_above, d)
                if arr[i] + v >= thr:
                    cnt += 1
            total += cnt / float(r.n_in)
        return total

    # prune ----------------------------------------------------------------
    def prune(self):
        if not self.ants:
            return
        g = self.grid
        lead = self.reqs[0].band if self.reqs else next(iter(self.bands))
        best_cnt = [0] * len(self.ants)
        cs = [a["c"][lead] for a in self.ants]
        for i in range(g.n):
            bk, bv = 0, -1.0
            for k, c in enumerate(cs):
                if c[i] > bv:
                    bk, bv = k, c[i]
            best_cnt[bk] += 1
        order = sorted(range(len(self.ants)), key=lambda k: (best_cnt[k], k))
        keys = [(self.ants[k]["x"], self.ants[k]["y"]) for k in order]
        for key in keys:
            k = next((j for j, a in enumerate(self.ants)
                      if (a["x"], a["y"]) == key), None)
            if k is None:
                continue
            if self._removable(k):
                self.remove(k)
                self.pruned += 1

    def _removable(self, k):
        a = self.ants[k]
        g = self.grid
        for r, t in zip(self.reqs, self.tgt):
            if not r.n_in:
                continue
            arr = self.lin[r.band]
            c = a["c"][r.band]
            thr = r.thr_lin
            cov = _count(r, arr, g.n)
            need = int(math.ceil(t * r.n_in / 100.0 - 1e-9))
            allowed = cov - need
            if allowed < 0:
                return False
            lose = 0
            idx = r.idx if r.idx is not None else range(g.n)
            for i in idx:
                v = arr[i]
                if v >= thr and v - c[i] < thr:
                    lose += 1
                    if lose > allowed:
                        return False
        return True

    def positions(self):
        return [(a["x"], a["y"]) for a in self.ants]


# ------------------------------------------------------------- orchestration

def _eirps_from_solve(sol, band_ids):
    """{band: {element_id: (eirp_dbm, in_dbm, capped)}}"""
    out = {}
    for bid in band_ids:
        bd = sol["bands"].get(bid)
        if bd is None:
            raise AutoplaceError("band '%s' was not solved" % bid)
        out[bid] = {a["element_id"]: (a["eirp_dbm"],
                                  a.get("port_uncapped_dbm", a["in_dbm"]), a["capped"])
                    for a in bd["antennas"]}
    return out


def _unit_out_dbm(sol, band_ids, remotes_on):
    """Out of the floor's feeding active unit per band (dBm): the remote units
    when remotes are on, else the repeater, else the source. The uplink check
    takes the passive distribution loss the downlink sees from this level."""
    out = {}
    for bid in band_ids:
        bd = sol["bands"].get(bid)
        if bd is None:
            raise AutoplaceError("band '%s' was not solved" % bid)
        node = None
        if remotes_on:
            node = next((n for n in bd["nodes"] if n["type"] == "remote"), None)
        if node is None:
            node = next((n for n in bd["nodes"] if n["type"] == "repeater"), None)
        if node is None:
            node = next((n for n in bd["nodes"] if n["type"] == "source"), None)
        out[bid] = node["out_dbm"] if node else None
    return out


def _uplink_plan_limits(uplink, bands, e_plan, unit_out, ant_gain):
    """Per-band uplink maximum path loss used for planning: the handset's
    power per resource block must get through the same passive distribution
    loss the downlink planning assumed (the solved unit output minus the
    per-antenna planning port). None entries: band skipped."""
    if not (uplink or {}).get("enabled"):
        return None
    out = {}
    for bid, b in bands.items():
        e, u = e_plan.get(bid), (unit_out or {}).get(bid)
        if e is None or u is None:
            continue
        g = float(ant_gain[bid])
        dist = max(float(u) - (float(e) - g), 0.0)
        out[bid] = uplink_max_path_loss_db(uplink["params"], g, dist)
    return out or None


def _fixed_antennas(model, floor, base_elements):
    """Non-auto antennas anywhere in the model: [(element, floor_dict)]."""
    out = []
    for fl in model.get("floors", []):
        els = base_elements if fl is floor else fl.get("elements", [])
        for el in els:
            if el.get("type") == "antenna" and not el.get(AUTO_FLAG):
                out.append((el, fl))
    return out


def _lin_from(grid, bands, floor, fixed, eirps, auto_ants=(), config=None,
              auto_pat=None):
    """Composite linear power per band from fixed + auto antennas using each
    antenna's own solved EIRP. auto_ants: [(element_id, x, y)].
    config/auto_pat carry the vertical pattern (config vertical_pattern):
    fixed elements resolve their own spec (element fields, else the config
    antennas entry of the element's antenna_id); auto antennas use auto_pat,
    the run's antenna spec. Antennas without a pattern keep today's numbers."""
    lin = {bid: [0.0] * grid.n for bid in bands}
    raw_walls = floor.get("walls", [])
    walls = WallRays(raw_walls) if raw_walls else None
    grid_level = floor.get("level", 0)
    fh_m = float((config or {}).get("autoplace", {}).get("floor_height_m", 4.0)
                 ) if config else 0.0
    dv_fn = height_offset_fn(floor, config) if (config and not raw_walls) else None
    allants = []
    for el, fl in fixed:
        same = fl is floor
        extra = 0.0
        if not same:
            extra = abs(int(fl.get("level", 0) or 0) - int(grid_level or 0))
        pat = element_pattern_spec(config, el) if config else None
        h_above = None
        if pat:
            dv = 0.0
            if dv_fn is not None and same:
                dv = dv_fn(float(el.get("x", 0)), float(el.get("y", 0))) or 0.0
            h_above = antenna_height_above_plane_m(floor, config, dv)
            if not same:
                h_above = h_above + extra * fh_m
        allants.append((el["id"], float(el.get("x", 0)), float(el.get("y", 0)),
                        same, extra, pat, h_above))
    for aid, x, y in auto_ants:
        h_above = None
        if auto_pat:
            dv = 0.0
            if dv_fn is not None:
                dv = dv_fn(float(x), float(y)) or 0.0
            h_above = antenna_height_above_plane_m(floor, config, dv)
        allants.append((aid, float(x), float(y), True, 0.0, auto_pat, h_above))
    for aid, x, y, same, dlevel, pat, h_above in allants:
        for bid, b in bands.items():
            eirp = eirps[bid].get(aid)
            if eirp is None:
                continue
            extra_db = 0.0 if same else b.floor_loss * dlevel
            vals = _contrib(grid, b, x, y, eirp[0], extra_db,
                            walls if same else None, dv=None if same else 0.0,
                            pat=pat, h_above=h_above, same_floor=same)
            lin[bid] = [a + v for a, v in zip(lin[bid], vals)]
    return lin


def _fixed_lin(grid, bands, floor, fixed, eirps, config=None, auto_pat=None):
    return _lin_from(grid, bands, floor, fixed, eirps, config=config,
                     auto_pat=auto_pat)


def _summarize(reqs, lin, grid):
    rows = {}
    ok_all = True
    for r in reqs:
        cov = _count(r, lin[r.band], grid.n)
        pct = _pct(cov, r.n_in)
        ok = bool(pct is not None and pct >= r.min_pct)
        ok_all = ok_all and ok
        rows.setdefault(r.band, []).append({
            "tier": r.tier, "scope": r.scope, "threshold_dbm": r.thr_dbm,
            "min_area_pct": r.min_pct, "n_points": r.n_in, "n_covered": cov,
            "covered_pct": pct, "pass": ok})
    return rows, ok_all


def _limiting_report(p, uplink, bands, eirps, sol, chain, ant_gain, thr_dl,
                     unit_out):
    """Per-band downlink and uplink maximum path loss (dB) and coverage radius
    (m) on the final layout, the direction that limits each band, and the one
    band + direction that sets antenna spacing (the smallest radius).

    Downlink max path loss = per-antenna EIRP - the RSRP threshold (the same
    basis the coverage planning uses). Uplink max path loss = the config
    uplink formula with, per antenna, L_dist = the passive loss between the
    feeding active unit and the antenna (unit output - arrival at the
    antenna, plus the antenna's branch hardware). Both limits become radii
    through the band's propagation model, exactly as planning inverts them."""
    ids = [e["id"] for e in chain.elements if e["type"] == "antenna"]
    branch = {e["id"]: float(e.get("branch_loss_db") or 0.0)
              for e in chain.elements if e["type"] == "antenna"}
    per_band = {}
    top = None
    for bid in p["bands"]:
        b = bands[bid]
        in_dbm = {a["element_id"]: float(a["in_dbm"])
                  for a in sol["bands"][bid]["antennas"]}
        dl_pl = ul_pl = dl_r = ul_r = None
        direction = radius = None
        if ids:
            dl_pl = min(eirps[bid][a][0] - thr_dl for a in ids if a in eirps[bid])
            dl_r = b.radius_from_pl(dl_pl)
            if uplink["enabled"] and (unit_out or {}).get(bid) is not None:
                uls = [uplink_max_path_loss_db(
                           uplink["params"], float(ant_gain[bid]),
                           float(unit_out[bid]) - in_dbm[a] + branch.get(a, 0.0))
                       for a in ids if a in in_dbm]
                if uls:
                    ul_pl = min(uls)
                    ul_r = b.radius_from_pl(ul_pl)
            if ul_r is None or dl_r <= ul_r:
                direction, radius = "downlink", dl_r
            else:
                direction, radius = "uplink", ul_r
            radius = dl_r if ul_r is None else min(dl_r, ul_r)
        per_band[bid] = {
            "downlink_max_path_loss_db": (round(dl_pl, 2) if dl_pl is not None else None),
            "uplink_max_path_loss_db": (round(ul_pl, 2) if ul_pl is not None else None),
            "downlink_radius_m": (round(dl_r, 2) if dl_r is not None else None),
            "uplink_radius_m": (round(ul_r, 2) if ul_r is not None else None),
            "limiting": direction,
            "radius_m": (round(radius, 2) if radius is not None else None)}
        if radius is not None and (top is None or radius < top[2]):
            top = (bid, direction, radius)
    return {
        "uplink_enabled": bool(uplink["enabled"]),
        "downlink_basis": "per-antenna EIRP minus the RSRP threshold",
        "uplink_basis": ("handset power per resource block through the same "
                         "passive loss as the downlink, against the "
                         "base-station noise floor and required SINR"
                         if uplink["enabled"] else None),
        "bands": per_band,
        "limiting_band": top[0] if top else None,
        "limiting_direction": top[1] if top else None,
        "radius_m": (round(top[2], 2) if top is not None and top[2] is not None
                     else None),
    }


def _uplink_map(p, uplink, bands, floor, grid, reqs, final, sol, ant_gain,
                unit_out, config, auto_pat):
    """Per-band uplink coverage map on the same verification grid the
    requested downlink coverage was read on.

    A grid point passes a band when the one-way path loss from at least one
    antenna to it is no more than that antenna's uplink maximum path loss,
    where that limit is computed exactly the way `_limiting_report` computes
    it (uplink_max_path_loss_db with the antenna's own L_dist = the solved
    unit output minus the antenna's input plus the antenna's branch
    hardware). The path loss itself is the downlink map's own path: the
    per-antenna linear field of `_lin_from` evaluated at 0 dBm EIRP, so
    distance term, clutter, wall crossings, floor/level handling, the
    vertical pattern and reflection gain are all the same numbers the
    downlink coverage used, and the path is read in the reverse direction
    only. A point's own pass is per antenna (any one antenna serving it),
    not the composite sum of all of them.

    Counted over the same grid points the band's first requirement counts
    (its scope, n_in and idx), so the percentage is comparable with the
    downlink coverage_pct_of the same call. Returns None when the engine's
    uplink check is off or the request did not ask for the map
    (p["ul_map"]); the coverage of every band is {n_points, n_covered,
    covered_pct}."""
    if not (uplink or {}).get("enabled"):
        return None
    if not p.get("ul_map"):
        return None
    idx_of = {}
    for r in reqs:
        if r.band not in idx_of:
            idx_of[r.band] = r
    elements = [e for e in final["chain"].elements if e["type"] == "antenna"]
    pos = {e["id"]: (float(e["x"]), float(e["y"])) for e in elements}
    branch = {e["id"]: float(e.get("branch_loss_db") or 0.0)
              for e in elements}
    per_band = {}
    for bid in p["bands"]:
        r = idx_of.get(bid)
        in_dbm = {a["element_id"]: float(a["in_dbm"])
                  for a in sol["bands"][bid]["antennas"]}
        uo = (unit_out or {}).get(bid)
        lims = {}
        for aid, in_db in in_dbm.items():
            if aid not in pos or uo is None:
                continue
            lims[aid] = uplink_max_path_loss_db(
                uplink["params"], float(ant_gain[bid]),
                float(uo) - in_db + branch.get(aid, 0.0))
        if r is None or r.n_in == 0 or not lims:
            per_band[bid] = None
            continue
        mask = bytearray(grid.n)
        auto_ids = {a[0] for a in (final["auto_xy"] or [])}
        # one antenna at a time: its own per-band contribution, not the sum
        # (the point passes when ANY one antenna's path loss is within its
        # own limit). Each call reuses _lin_from so the path (walls, clutter,
        # level handling, vertical pattern, reflection) is exactly the
        # downlink map's path for that antenna. pmf layouts are all auto
        # antennas; a fixed antenna would be limited with the run's own
        # antenna pattern rather than its element spec.
        for aid, lim in lims.items():
            x, y = pos[aid]
            lin0 = _lin_from(grid, bands, floor, [],
                             {b2: {aid: (0.0,)} for b2 in p["bands"]},
                             [(aid, x, y)], config=config, auto_pat=auto_pat)
            b0 = lin0[bid]
            for i, v in enumerate(b0):
                if v > 0.0 and -10.0 * math.log10(v) <= lim:
                    mask[i] = 1
        cov = (sum(1 for i in range(grid.n) if mask[i]) if r.idx is None
               else sum(1 for i in r.idx if mask[i]))
        per_band[bid] = {"n_points": r.n_in, "n_covered": cov,
                         "covered_pct": _pct(cov, r.n_in)}
    return {"basis": ("one-way path loss from each antenna to the verify "
                      "grid point (the downlink map's own path), against "
                      "that antenna's uplink maximum path loss; any one "
                      "antenna serving the point passes"),
            "bands": per_band}


def _headend_xy(p, outline, grid, ppm):
    h = p["headend"]
    if "x_px" in h and "y_px" in h:
        return (round(_num(h["x_px"], "headend.x_px"), 1),
                round(_num(h["y_px"], "headend.y_px"), 1))
    inset = 2.0 * ppm
    if outline:
        minx = min(q[0] for q in outline)
        maxy = max(q[1] for q in outline)
    else:
        minx, maxy = 0.0, grid.max_y
    return (round(minx + inset, 1), round(max(maxy - inset, 0.0), 1))


def _stub_positions(grid, outline, ppm, n0, bands_first):
    """Lattice with about n0 nodes, used only to estimate the first EIRP."""
    xs, ys = grid.xs, grid.ys
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    area = max((maxx - minx) * (maxy - miny), 1.0)
    s = math.sqrt(2.0 * area / (math.sqrt(3.0) * max(n0, 1)))
    row_h = s * math.sqrt(3.0) / 2.0
    cx, cy = 0.5 * (minx + maxx), 0.5 * (miny + maxy)
    pts = []
    nrow = int(math.ceil((maxy - miny) / max(row_h, 1e-6))) + 1
    ncol = int(math.ceil((maxx - minx) / max(s, 1e-6))) + 1
    for row in range(-nrow, nrow + 1):
        y = cy + row * row_h
        if y < miny or y > maxy:
            continue
        off = 0.5 * s if row % 2 else 0.0
        for col in range(-ncol, ncol + 1):
            x = cx + off + col * s
            if x < minx or x > maxx:
                continue
            if outline is not None and not _inside(x, y, outline):
                continue
            pts.append((round(x, 1), round(y, 1)))
    pts = sorted(set(pts), key=lambda t: (t[1], t[0]))
    if not pts:
        pts = [(round(cx, 1), round(cy, 1))]
    return pts


def _apply_splitter_family(config, name):
    """`splitter_family`: omitted (config parts.splitters) or the id of a
    config parts.splitter_families entry. The family's datasheet insertion
    loss per way count replaces parts.splitters il_db in a copy of the config,
    so planning, the cascade and the BOM all use the same part. Way counts
    the family lacks are dropped, so the planner never builds a splitter the
    family does not make."""
    if not name:
        return config, None
    fams = (config.get("parts") or {}).get("splitter_families") or {}
    if name not in fams:
        raise AutoplaceError("unknown splitter_family '%s' (known: %s)"
                             % (name, ", ".join(sorted(fams)) or "none"))
    fam = fams[name]
    cfg = copy.deepcopy(config)
    spl = {}
    for key, row in (fam.get("ways") or {}).items():
        spl[key] = {"label": "%s %s" % (fam.get("label", name), key),
                    "il_db": float(row["il_db"])}
    if "2way" not in spl:
        raise AutoplaceError("splitter_family '%s' needs a 2way entry" % name)
    cfg["parts"]["splitters"] = spl
    return cfg, name


# ---------------------------------------------------------------- nested seed
# Brief 13 (Matt 2026-12-01) Part AN.1: the reach of seed_nested needs the
# per-antenna planning EIRP at the run DL for n antennas on the remote. The
# engine produces per-antenna EIRP only through a chain solve, so the helper
# below runs the planner's own stub path (the same _stub_positions +
# install-and-solve machinery the first EIRP estimate uses) with n antennas
# and reports the p25 EIRP per band, cached per (model, config content,
# request content) and per solved DL cap. Any lower DL in the same request
# shifts the solved unit output to the cap exactly (the distribution tree's
# losses do not depend on the cap), so one solve per antenna count serves a
# whole pmf run; a DL above every solved cap is solved fresh (with the chain
# rebuilt at that cap). autoplace_floor attaches eirp_for_n, the run DL
# (nested_dl_dbm) and the model fingerprint (nested_fp) to every planner it
# builds; seed_nested (scripts/pmf/seed_modes.py) consumes them for its
# walls-aware reach and caches its layout sequences per (fingerprint, DL,
# nudge mode).

_NESTED_EIRP_CACHE = {}


def _nested_chain_fp(request):
    """Fingerprint of the request parts a chain solve depends on: everything
    except max_antennas and step_px (the antenna count and the verify step do
    not change the chain's per-antenna loss) and remotes.max_dl_out_dbm(_per_band)
    (the cap only shifts the unit output). `remotes` may also be true or an int
    (the engine's own auto-size forms); they carry no caps to strip."""
    req = dict(request or {})
    req.pop("max_antennas", None)
    req.pop("step_px", None)
    rem = req.get("remotes")
    if isinstance(rem, dict):
        rem = {k: v for k, v in rem.items()
               if k not in ("max_dl_out_dbm", "max_dl_out_dbm_per_band")}
    req["remotes"] = rem
    return hashlib.sha1(json.dumps(req, sort_keys=True, default=str)
                        .encode("utf-8")).hexdigest()


def _nested_cfg_fp(config):
    return hashlib.sha1(json.dumps(config, sort_keys=True, default=str)
                        .encode("utf-8")).hexdigest()[:16]


def _nested_model_fp(bands, raw_walls, grid):
    """Fingerprint of the engine model the reach math depends on: wall
    geometry, per-band propagation constants and material losses, and the
    exact coverage grid."""
    h = hashlib.sha1()
    h.update(raycache.wall_geometry_hash(raw_walls) if raw_walls else b"no-walls")
    for bid in sorted(bands):
        b = bands[bid]
        h.update(repr((bid, round(b.f, 3), round(b.n, 6), round(b.clutter, 6),
                       round(b.expo, 9),
                       sorted((m, round(v, 6)) for m, v in b.mats.items()),
                       round(float(getattr(b, "floor_loss", 0.0) or 0.0), 6),
                       round(float(b.dv_min or 0.0), 6),
                       round(float(b.dv_max or 0.0), 6),
                       b.refl is not None, b.field is not None,
                       b.pat is not None)).encode("utf-8"))
    h.update(("%d:%d:" % (grid.step, grid.n)).encode("utf-8"))
    h.update(array("d", grid.xs).tobytes() + array("d", grid.ys).tobytes())
    return h.hexdigest()


def autoplace_floor(model, config, floor_id, request):
    """Place antennas on one floor and build the chain. Mutates `model`
    (previous auto-placed elements on this floor are replaced). Returns the
    result dict; raises AutoplaceError for bad input or an infeasible budget."""
    t0 = time.time()
    floor = None
    for fl in model.get("floors", []):
        if fl.get("id") == floor_id:
            floor = fl
    if floor is None:
        raise AutoplaceError("unknown floor '%s'" % floor_id)
    w_px, h_px = int(floor.get("w_px", 0)), int(floor.get("h_px", 0))
    if w_px <= 0 or h_px <= 0:
        raise AutoplaceError("floor '%s' has no grid size (w_px/h_px) set" % floor_id)
    ppm = float(floor.get("ppm", 10.0))
    if ppm <= 0:
        raise AutoplaceError("floor '%s' has an invalid ppm scale" % floor_id)
    env = model.get("environment", config.get("default_environment", "office"))
    if env not in config.get("environments", {}):
        raise AutoplaceError("unknown environment '%s'" % env)

    config, splitter_family = _apply_splitter_family(config, request.get("splitter_family"))
    p = _parse_request(model, config, floor, request)
    p["_level"] = floor.get("level", 0)
    # brief 16 Part BB (Matt 2026-12-01): an optional one-zone-per-antenna
    # assignment rides the request as "antenna_zones"; build_remotes uses it
    # instead of _partition when it is present. Without the key the request
    # and every result are exactly as before.
    p["_antenna_zone_assignment"] = request.get("antenna_zones")
    ap = p["ap"]
    warnings = []

    base_elements = [e for e in floor.get("elements", []) if not e.get(AUTO_FLAG)]
    floor["elements"] = list(base_elements)
    # ids must not collide with elements kept from an earlier (un-flagged) run
    used_ids = {el.get("id") for fl in model.get("floors", [])
                for el in (fl.get("elements", []))}
    prefix, k = "%s_auto" % floor_id, 1
    while any(str(i).startswith(prefix + "_") for i in used_ids):
        k += 1
        prefix = "%s_auto%d" % (floor_id, k)
    p["_prefix"] = prefix

    feed = None
    if p["feed_element_id"]:
        fid_ = p["feed_element_id"]
        for fl in model.get("floors", []):
            els = base_elements if fl is floor else fl.get("elements", [])
            for el in els:
                if el.get("id") == fid_ and not el.get(AUTO_FLAG):
                    feed = dict(el)
                    feed["_level"] = fl.get("level", 0)
        if feed is None:
            raise AutoplaceError("feed_element_id '%s' not found (auto-placed "
                                 "elements cannot be feed points)" % fid_)
        if feed["type"] not in ("source", "repeater", "splitter"):
            raise AutoplaceError("feed_element_id must be a source, repeater or splitter")
        used = sum(1 for fl in model.get("floors", [])
                   for e in (base_elements if fl is floor else fl.get("elements", []))
                   if e.get("type") == "cable_run" and e.get("from_id") == fid_)
        if feed["type"] == "repeater":
            free = int(float(feed.get("ports", config.get("repeater", {}).get("ports", 2)))) - used
        elif feed["type"] == "splitter":
            free = int(feed.get("ways", 2)) - used
        else:
            free = 1 - used
        if free < 1:
            raise AutoplaceError("feed element '%s' has no free output port" % fid_)

    crit = floor.get("critical_areas") or []
    crit_polys = [_prep_poly(ca.get("points", [])) for ca in crit
                  if len(ca.get("points", [])) >= 3]

    field = None
    cmap = floor_clutter_map(model, config, floor, p["system_type"])
    if cmap and len(floor.get("walls") or []) < max(1, int(config.get("building_types_min_walls", 1))):
        try:
            field = ClutterField(cmap, config, ppm)
        except ClutterMapError as exc:
            raise AutoplaceError(str(exc))
    # coverage-area exclusion (config coverage_area): classes listed for the
    # floor's effective system type leave the receiver point set, so the
    # coverage area (and every percent built on it) is that floor minus them.
    # Requires the floor's clutter map; walls-drawn floors keep the whole floor.
    sys_eff = active_system_type(model, floor, p["system_type"])
    try:
        area_drop, area_info = coverage_area_drop(config, sys_eff, cmap)
    except ClutterMapError as exc:
        raise AutoplaceError(str(exc))
    bands = {bid: _Band(model, config, floor, bid, env, ppm, field,
                        system_type=p["system_type"]) for bid in p["bands"]}
    # zone ceiling heights for this floor's antennas (None when no zones)
    dv_fn = height_offset_fn(floor, config)
    dv_lo, dv_hi = height_offset_range(floor, config)
    for b in bands.values():
        b.dv_at, b.dv_min, b.dv_max = dv_fn, dv_lo, dv_hi
    # vertical pattern (config vertical_pattern): the run's antenna spec; the
    # angle below the horizon per point uses each antenna's height above the
    # receiver plane (zone ceiling where it sits in one). Antennas without a
    # spec v_bw_3db_deg keep today's numbers (peak gain in every direction).
    _acfg = (config.get("antennas") or {}).get(p["antenna_id"]) or {}
    _pat = vertical_pattern_for(config, _acfg) if _acfg else None
    for b in bands.values():
        b.pat = _pat
        if _pat:
            b.h_above_at = (lambda ax, ay, _b=b: antenna_height_above_plane_m(
                floor, config, _b.dv_at(ax, ay) if _b.dv_at is not None else 0.0))
    from .predict import _model_validity_warnings  # same validity note as predict
    for bid in p["bands"]:
        _model_validity_warnings(config, bands[bid].band, warnings)
    # loss-model notes per band (isotropic fallback on maps without
    # per-direction wall densities), deduped across bands
    seen_loss_notes = set()
    for bid in p["bands"]:
        for w in bands[bid].warnings:
            if w not in seen_loss_notes:
                seen_loss_notes.add(w)
                warnings.append(w)

    plan_step = _plan_step(floor, p, p["outline"], crit_polys)
    grid_plan = _Grid(floor, plan_step, p["outline"], crit_polys, area_drop=area_drop)
    while (plan_step > p["step"] and crit_polys
           and min(grid_plan.crit_counts or [0]) < _MIN_CRIT_POINTS):
        plan_step = max(p["step"], plan_step // 2)
        grid_plan = _Grid(floor, plan_step, p["outline"], crit_polys, area_drop=area_drop)
    if grid_plan.n == 0:
        raise AutoplaceError("outline contains no grid points at step %d" % plan_step)
    # trunk direction: runs travel the floor's long axis first, then the other
    p["_axis"] = ("x" if (grid_plan.max_x >= grid_plan.max_y) else "y")
    vstep = _verify_step(floor, p, p["outline"])
    grid_final = grid_plan if plan_step <= vstep else None

    reqs_plan, nfpa_bands, notes = _build_requirements(config, floor, grid_plan,
                                                       bands, p)
    warnings.extend(notes)
    if not reqs_plan:
        raise AutoplaceError("no coverage requirement could be built for this floor")

    headend_xy = _headend_xy(p, p["outline"], grid_plan, ppm)
    raw_walls = floor.get("walls", [])
    walls = WallRays(raw_walls) if raw_walls else None
    area_m2 = ((_poly_area(p["outline"]) if p["outline"] else float(w_px * h_px))
               / (ppm * ppm))

    def solve_chain(ch):
        floor["elements"] = list(base_elements) + ch.elements
        sol = solve_cascade(model, config)
        if sol["errors"]:
            raise AutoplaceError(["cascade: " + e for e in sol["errors"]])
        return sol

    def min_port_dbm(ch, sol):
        ids = {e["id"] for e in ch.elements if e["type"] == "antenna"}
        vals = [a.get("port_uncapped_dbm", a["in_dbm"])
                for bid in p["bands"] for a in sol["bands"][bid]["antennas"]
                if a["element_id"] in ids]
        return min(vals) if vals else None

    def build_chain(topo, positions, remotes_n=None):
        """One chain under topology `topo` (p["topology"] is switched for the
        build and restored), solved through the real cascade. remotes_n set
        builds a remote zone layout; otherwise the source/repeater head-end
        or requested feed element is used."""
        save = p["topology"]
        p["topology"] = topo
        try:
            ch = _Chain(floor, ppm, p, config)
            if remotes_n is not None:
                ch.build_remotes(positions, headend_xy, remotes_n)
            elif positions:
                ch.build(positions, headend_xy, feed)
        finally:
            p["topology"] = save
        sol = solve_chain(ch)
        worst = min_port_dbm(ch, sol)
        ch.topology_name = topo
        return ch, sol, worst

    def install_chains(positions, remotes_n=None):
        """Build every topology in p["topology_variants"] and solve each
        through the cascade. One variant (every value except "best") is
        exactly the previous behaviour. With "best", trunk2 and trunk4 are
        both built and the one whose worst antenna port is higher is kept
        (ties, to 0.01 dB: fewer elements); the chosen chain reports the
        candidates."""
        built = [build_chain(t, positions, remotes_n)
                 for t in p["topology_variants"]]
        if len(built) == 1:
            ch, sol, worst = built[0]
            return ch, sol, worst
        def _key(t):
            worst = t[2]
            return (round(worst, 2) if worst is not None else -1e9,
                    -len(t[0].elements))
        ch, sol, _worst = max(built, key=_key)
        ch.topology_candidates = {
            cand.topology_name: {"worst_antenna_port_dbm": (
                round(w, 2) if w is not None else None),
                "elements": len(cand.elements)}
            for cand, _s, w in built}
        return ch, sol, _worst

    def install_remotes(positions):
        """Smallest remote count (zones) whose link budget closes: every
        antenna port at or above min_antenna_port_dbm on every band. A fixed
        remotes.count skips the search. Each count is solved through the real
        cascade (both trunk variants when topology is "best" -- the better
        worst port wins per search step), so the per-operator cap (when
        remotes.operators is set) and the distribution topology carry into
        the size. remotes.max_antennas_per_unit caps the antennas on one
        unit: the search starts at ceil(antennas / cap) and the request
        errors when a fixed count cannot fit under the cap. Lower counts
        leave more antennas per remote (deeper splits, less power each), so
        the search grows the count until the budget closes; if no count
        closes (for example a head-end level that is too low), the smallest
        count whose worst port is within 0.25 dB of the best is kept."""
        rem = p["remotes"]
        n = len(positions)
        cap = rem.get("max_antennas_per_unit")
        if cap:
            if rem["count"] and rem["count"] * cap < n:
                raise AutoplaceError(
                    "remotes.count %d x remotes.max_antennas_per_unit %d = %d "
                    "is fewer than the %d antenna(s) on the floor: allow more "
                    "remotes or a larger cap" % (rem["count"], cap,
                                                 rem["count"] * cap, n))
            need = int(math.ceil(n / float(cap)))
        else:
            need = 1
        floor_dbm = float(ap["min_antenna_port_dbm"])
        r_lo = min(rem["count"] or max(1, need), n)
        r_hi = r_lo if rem["count"] else max(r_lo, min(rem["max_count"], n))
        if not rem["count"] and need > min(rem["max_count"], n):
            raise AutoplaceError(
                "remotes.max_antennas_per_unit %d needs %d remote(s) for %d "
                "antenna(s), above max_count %d: raise max_count or the cap"
                % (cap, need, n, rem["max_count"]))
        tried = []
        for r in range(r_lo, r_hi + 1):
            ch, sol, worst = install_chains(positions, remotes_n=r)
            ch.closed = worst is None or worst >= floor_dbm - 1e-9
            ch.worst_port_dbm = worst
            if ch.closed or rem["count"]:
                return ch, sol
            tried.append((ch, sol, worst))
        best = max(t[2] for t in tried)
        ch, sol, _ = next(t for t in tried if t[2] >= best - 0.25)
        floor["elements"] = list(base_elements) + ch.elements
        return ch, sol

    def install_and_solve(positions):
        if positions and p["remotes"]["enabled"]:
            return install_remotes(positions)
        ch, sol, _worst = install_chains(positions)
        return ch, sol

    # Brief 13: seed_nested support (see the comments at _NESTED_EIRP_CACHE).
    # The run DL is the request cap; _parse_remotes routes remote overrides
    # into p["remotes"]["element"], which is what the chain reads.
    _nested_fp = _nested_model_fp(bands, raw_walls, grid_plan)
    _run_dl = None
    if p["remotes"]["enabled"]:
        _cap = p["remotes"]["element"].get("max_dl_out_dbm")
        if _cap is not None:
            _run_dl = round(float(_cap), 2)
    _ckey = (id(model), _nested_cfg_fp(config), _nested_chain_fp(request))
    _cent = _NESTED_EIRP_CACHE.setdefault(
        _ckey, {"model": model, "config": config, "refs": {}})

    def _stub_positions_for(n):
        """The engine's own stub lattice with at least n nodes: the stub is
        used with 'about n' nodes for the EIRP estimate; the nested seed's
        reach needs an n-antenna chain, so the lattice is refined until it
        holds n antennas."""
        pos = _stub_positions(grid_plan, p["outline"], ppm, n, None)
        tries = 0
        n_eff = n
        while len(pos) < n and tries < 3 and len(pos) > 0:
            n_eff = max(n_eff + 1, int(math.ceil(n * float(n_eff) / len(pos))))
            tries += 1
            pos = _stub_positions(grid_plan, p["outline"], ppm, n_eff, None)
        return pos

    def _shifted(base, unit, dlq):
        return {bid: (base[bid] + (min(dlq, unit[bid]) - unit[bid])
                      if unit.get(bid) is not None else base[bid])
                for bid in base}

    def eirp_for_n(n, dl=None):
        """Per-antenna planning EIRP (dBm) per band for n antennas on the
        remote at remote DL `dl` (this request's cap when None)."""
        n = max(1, int(n))
        dlq = None if dl is None else round(float(dl), 2)
        refs = _cent["refs"]
        if dlq is None:
            ent = refs.get(None)
            if ent and ent.get(n):
                return dict(ent[n]["base"])
        else:
            usable = [r for r in refs if r is not None and r >= dlq and n in refs[r]]
            if usable:
                got = refs[min(usable)][n]
                return _shifted(got["base"], got["unit"], dlq)
        # solve fresh at this cap: one stub chain with n antennas. The chain
        # reads the cap from p["remotes"]["element"]; a higher-than-solved cap
        # is applied for the solve, then restored.
        cap_ref = _run_dl if dlq is None else dlq
        old = None
        if dlq is not None and _run_dl is not None and dlq != _run_dl:
            old = p["remotes"]["element"].get("max_dl_out_dbm")
            p["remotes"]["element"]["max_dl_out_dbm"] = dlq
        try:
            pos = _stub_positions_for(n)
            ch, sol = install_and_solve(pos)
        finally:
            if old is not None:
                p["remotes"]["element"]["max_dl_out_dbm"] = old
        eirps = _eirps_from_solve(sol, p["bands"])
        unit_out = _unit_out_dbm(sol, p["bands"], p["remotes"]["enabled"])
        ids = [e["id"] for e in ch.elements if e["type"] == "antenna"]
        base = {bid: _percentile25([eirps[bid][a][0] for a in ids])
                for bid in p["bands"]}
        refs.setdefault(cap_ref, {})[n] = {"base": base, "unit": dict(unit_out)}
        if dlq is None:
            return dict(base)
        return _shifted(base, unit_out, dlq)

    # brief 16 Part BB.2 (Matt 2026-12-01): the weakest antenna's per-band
    # EIRP for n antennas on the remote, from the same stub path and cache
    # keys as eirp_for_n with the p25 replaced by the minimum over the same
    # solved antennas. `eirp_for_n` is unchanged and keeps returning the p25.
    def eirp_weakest_for_n(n, dl=None):
        """Per-band EIRP of the WEAKEST antenna (dBm) for n antennas on the
        remote at remote DL `dl` (this request's cap when None)."""
        n = max(1, int(n))
        dlq = None if dl is None else round(float(dl), 2)
        mrefs = _cent.setdefault("min_refs", {})
        if dlq is None:
            ment = mrefs.get(None)
            if ment and ment.get(n):
                return dict(ment[n]["base"])
        else:
            usable = [r for r in mrefs
                      if r is not None and r >= dlq and n in mrefs[r]]
            if usable:
                got = mrefs[min(usable)][n]
                return _shifted(got["base"], got["unit"], dlq)
        cap_ref = _run_dl if dlq is None else dlq
        old = None
        if dlq is not None and _run_dl is not None and dlq != _run_dl:
            old = p["remotes"]["element"].get("max_dl_out_dbm")
            p["remotes"]["element"]["max_dl_out_dbm"] = dlq
        old_count = p["remotes"].get("count")
        try:
            # brief 16 Part BA/BB.2: the port model is ONE port feeding n
            # antennas, so the estimate always solves a one-remote chain with
            # n antennas, whatever the request's remotes count happens to be
            # at the call (the seed's build must not depend on it).
            p["remotes"]["count"] = 1
            pos = _stub_positions_for(n)
            ch, sol = install_and_solve(pos)
        finally:
            p["remotes"]["count"] = old_count
            if old is not None:
                p["remotes"]["element"]["max_dl_out_dbm"] = old
        eirps = _eirps_from_solve(sol, p["bands"])
        unit_out = _unit_out_dbm(sol, p["bands"], p["remotes"]["enabled"])
        ids = [e["id"] for e in ch.elements if e["type"] == "antenna"]
        base = {bid: (min(eirps[bid][a][0] for a in ids) if ids else 0.0)
                for bid in p["bands"]}
        mrefs.setdefault(cap_ref, {})[n] = {"base": base, "unit": dict(unit_out)}
        if dlq is None:
            return dict(base)
        return _shifted(base, unit_out, dlq)

    # brief 19 Part FB.1 (Matt 2026-12-02): a closure that solves ONE port
    # (one remote, remotes.count 1, restored in a finally like the brief 16
    # hook above) feeding EXACTLY the given antenna positions -- the seed's
    # own tight-spaced port layout, not the engine's spread-out stub lattice
    # -- and returns the weakest antenna's EIRP per band. The port start
    # (headend_xy, read only by build_chain's remotes.units path) is
    # overridden to the floor's own riser mark when the floor has one, read
    # the same way pmf.py reads seed marks (dict x/y or a 2-element list),
    # restored in the same finally. Added beside eirp_weakest_for_n; that
    # function and eirp_for_n are untouched.
    def eirp_weakest_for_positions(positions, dl=None):
        """Per-band EIRP of the WEAKEST antenna (dBm) for a port feeding
        exactly `positions` ((x, y) px pairs), at remote DL `dl` (this
        request's cap when None). Same parts, splitter family, connectors,
        jumpers and coax as the run (it calls the run's own install_and_solve)."""
        nonlocal headend_xy
        dlq = None if dl is None else round(float(dl), 2)
        old_headend = headend_xy
        _riser = floor.get("riser")
        if isinstance(_riser, dict) and "x" in _riser and "y" in _riser:
            _riser = [_riser["x"], _riser["y"]]
        if isinstance(_riser, (list, tuple)) and len(_riser) == 2:
            headend_xy = (round(float(_riser[0]), 1), round(float(_riser[1]), 1))
        cap_old = None
        if dlq is not None and _run_dl is not None and dlq != _run_dl:
            cap_old = p["remotes"]["element"].get("max_dl_out_dbm")
            p["remotes"]["element"]["max_dl_out_dbm"] = dlq
        count_old = p["remotes"].get("count")
        try:
            p["remotes"]["count"] = 1
            pos = [(float(x), float(y)) for x, y in positions]
            ch, sol = install_and_solve(pos)
        finally:
            p["remotes"]["count"] = count_old
            if cap_old is not None:
                p["remotes"]["element"]["max_dl_out_dbm"] = cap_old
            headend_xy = old_headend
        eirps = _eirps_from_solve(sol, p["bands"])
        unit_out = _unit_out_dbm(sol, p["bands"], p["remotes"]["enabled"])
        ids = [e["id"] for e in ch.elements if e["type"] == "antenna"]
        base = {bid: (min(eirps[bid][a][0] for a in ids) if ids else 0.0)
                for bid in p["bands"]}
        if dlq is None:
            return dict(base)
        return _shifted(base, unit_out, dlq)

    fixed = _fixed_antennas(model, floor, base_elements)

    # the placed antenna is the model default for this request (never a
    # directional type): its gain enters both link budgets
    # per band: an antenna with datasheet gain_db_by_freq has a different gain per band
    _acfg = (config.get("antennas") or {}).get(p["antenna_id"]) or {}
    _bf = {b["id"]: float(b["freq_mhz"]) for b in config.get("bands", [])}
    ant_gain = {bid: antenna_gain_db(_acfg, _bf[bid]) for bid in p["bands"]}
    uplink = p["uplink"]

    # --- iteration 0: stub chain to estimate per-antenna EIRP --------------
    n0 = max(1, int(math.ceil(area_m2 / 300.0)))
    stub_pos = _stub_positions(grid_plan, p["outline"], ppm, n0, None)
    ch0, sol0 = install_and_solve(stub_pos)
    eirps = _eirps_from_solve(sol0, p["bands"])
    unit_out = _unit_out_dbm(sol0, p["bands"], p["remotes"]["enabled"])
    auto_ids = [e["id"] for e in ch0.elements if e["type"] == "antenna"]
    e_plan = {bid: _percentile25([eirps[bid][a][0] for a in auto_ids])
              for bid in p["bands"]}

    margin = float(ap["plan_margin_pct"])
    history = []
    final = None
    stalled_flag = False
    outer_total = 0
    for attempt in range(3):
        best = None
        last = None
        for it in range(int(ap["max_outer_iterations"])):
            outer_total += 1
            fixed_lin = _fixed_lin(grid_plan, bands, floor, fixed, eirps,
                                   config=config, auto_pat=_pat)
            ul_pl = _uplink_plan_limits(uplink, bands, e_plan, unit_out, ant_gain)
            pl = _Planner(grid_plan, bands, reqs_plan, e_plan, fixed_lin, margin,
                          p["cap"], ppm, p["outline"], walls, float(ap["min_radius_m"]),
                          ul_pl=ul_pl)
            # brief 13: seed_nested reach support (per-antenna EIRP at the run
            # DL per antenna count, the run DL, and the model fingerprint);
            # brief 16 Part BB.2: the weakest-antenna variant of the same hook
            pl.eirp_for_n = eirp_for_n
            pl.eirp_weakest_for_n = eirp_weakest_for_n
            # brief 19 Part FB.1 (Matt 2026-12-02): the seed's-own-positions
            # EIRP hook, attached beside eirp_weakest_for_n (neither of the
            # brief 13/16 hooks above is modified)
            pl.eirp_weakest_for_positions = eirp_weakest_for_positions
            pl.nested_dl_dbm = _run_dl
            pl.nested_fp = _nested_fp
            pl.seed()
            stalled = pl.fill()
            pl.prune()
            positions = pl.positions()
            if not positions and not fixed:
                raise AutoplaceError("planner produced no antennas")
            if len(positions) > p["cap"]:
                positions = positions[:p["cap"]]
            ch, sol = install_and_solve(positions)
            eirps = _eirps_from_solve(sol, p["bands"])
            unit_out = _unit_out_dbm(sol, p["bands"], p["remotes"]["enabled"])
            ids = [e["id"] for e in ch.elements if e["type"] == "antenna"]
            auto_xy = [(e["id"], e["x"], e["y"]) for e in ch.elements
                       if e["type"] == "antenna"]
            lin = _lin_from(grid_plan, bands, floor, fixed, eirps, auto_xy,
                            config=config, auto_pat=_pat)
            tgt_met = True
            for r in reqs_plan:
                if r.n_in and 100.0 * _count(r, lin[r.band], grid_plan.n) / r.n_in \
                        < min(100.0, r.min_pct + margin) - 1e-9:
                    tgt_met = False
            rec = {"outer": outer_total, "n": len(ids), "e_plan": dict(e_plan),
                   "met": tgt_met, "seed": pl.seed_n, "fill": pl.fill_adds,
                   "pruned": pl.pruned, "stalled": stalled}
            history.append(rec)
            cur = {"positions": positions, "chain": ch, "sol": sol,
                   "eirps": eirps, "n": len(ids), "met": tgt_met,
                   "stats": rec, "auto_xy": auto_xy}
            last = cur
            if tgt_met and (best is None or cur["n"] <= best["n"]):
                best = cur
            new_e = {bid: _percentile25([eirps[bid][a][0] for a in ids])
                     for bid in p["bands"]}
            if tgt_met:
                if all(new_e[bid] - e_plan[bid] <= 0.5 for bid in p["bands"]):
                    break
                e_plan = new_e
            else:
                e_plan = {bid: (new_e[bid] if new_e[bid] < e_plan[bid] - 0.1
                                else e_plan[bid] - 1.0) for bid in p["bands"]}
                if stalled:
                    stalled_flag = True
                    break
        final = best or last
        if best is None:
            break
        # --- verify at the requested step with the exact predict arithmetic
        if grid_final is None:
            grid_final = _Grid(floor, vstep, p["outline"], crit_polys, area_drop=area_drop)
        reqs_final, _, _ = _build_requirements(config, floor, grid_final, bands, p)
        lin_f = _lin_from(grid_final, bands, floor, fixed, final["eirps"],
                          final["auto_xy"], config=config, auto_pat=_pat)
        rows, ok_all = _summarize(reqs_final, lin_f, grid_final)
        final["verify"] = (rows, ok_all, grid_final, reqs_final)
        if ok_all:
            break
        short = max((r["min_area_pct"] - (r["covered_pct"] or 0.0))
                    for rs in rows.values() for r in rs if not r["pass"])
        margin += max(0.5, short + 0.5)
        # restore the chain on the model for the next attempt's planning state
        e_plan = {bid: _percentile25([final["eirps"][bid][a][0]
                                      for a in [x[0] for x in final["auto_xy"]]])
                  for bid in p["bands"]}
        final["verify"] = (rows, ok_all, grid_final, reqs_final)

    if final is None:
        raise AutoplaceError("planner produced no layout")

    # leave the model on the chosen layout
    floor["elements"] = list(base_elements) + final["chain"].elements
    sol = final["sol"]
    eirps = final["eirps"]

    if "verify" not in final:
        if grid_final is None:
            grid_final = _Grid(floor, vstep, p["outline"], crit_polys, area_drop=area_drop)
        reqs_final, _, _ = _build_requirements(config, floor, grid_final, bands, p)
        lin_f = _lin_from(grid_final, bands, floor, fixed, eirps, final["auto_xy"],
                          config=config, auto_pat=_pat)
        rows, ok_all = _summarize(reqs_final, lin_f, grid_final)
    else:
        rows, ok_all, grid_final, reqs_final = final["verify"]

    # cascade report for the target bands
    ids = [x[0] for x in final["auto_xy"]]
    min_port = float(ap["min_antenna_port_dbm"])
    min_in, capped_n = {}, {}
    for bid in p["bands"]:
        vals = [eirps[bid][a][1] for a in ids]
        min_in[bid] = round(min(vals), 2) if vals else None
        capped_n[bid] = sum(1 for a in ids if eirps[bid][a][2])
        if vals and min(vals) < min_port:
            warnings.append(
                "band %s: lowest antenna port power %.1f dBm is below the %.1f dBm "
                "budget; the head-end cannot feed this many antennas at this "
                "split depth (raise gain/injection or add a second head-end)"
                % (bid, min(vals), min_port))
        if capped_n[bid]:
            warnings.append("band %s: %d antenna port(s) capped at the antenna "
                            "maximum port power" % (bid, capped_n[bid]))
    if stalled_flag or final["stats"].get("stalled"):
        warnings.append("fill stopped: adding antennas no longer improved coverage "
                        "(unreachable points: raise EIRP or check walls)")
    if len(ids) >= p["cap"] and not ok_all:
        warnings.append("stopped at max_antennas=%d before the target was met" % p["cap"])
    if grid_final.step > p["step"]:
        warnings.append(
            "final coverage was verified on a %d px grid (requested %d px) to bound "
            "runtime; pass verify_max_points=0 to verify at the requested step"
            % (grid_final.step, p["step"]))
    if not ok_all:
        warnings.append("target not met on the verification grid")

    ant_rows = []
    zones_r = resolve_zones(floor.get("zones") or [], config)
    base_h = float(ap["floor_height_m"])
    for e in final["chain"].elements:
        if e["type"] != "antenna":
            continue
        z = zone_at(zones_r, e["x"], e["y"]) if zones_r else None
        ant_rows.append({
            "element_id": e["id"], "label": e["label"], "x_px": e["x"], "y_px": e["y"],
            "x_m": round(e["x"] / ppm, 2), "y_m": round(e["y"] / ppm, 2),
            "zone_id": z["id"] if z else None,
            "zone_name": z["name"] if z else None,
            "zone_class": z["class"] if z else None,
            "ceiling_height_m": (z["ceiling_height_m"] if z else base_h),
            "height_band": z["height_band"] if z else None,
            "pathway": z["pathway"] if z else None,
            "height_offset_m": (round(z["ceiling_height_m"] - base_h, 2) if z else 0.0),
            "v_bw_3db_deg": (_pat[0] if _pat else None),
            "downtilt_deg": (_pat[1] if _pat else None),
            "height_above_plane_m": (round(
                antenna_height_above_plane_m(
                    floor, config,
                    (dv_fn(e["x"], e["y"]) or 0.0) if dv_fn is not None else 0.0), 2)
                if _pat else None),
            "eirp_dbm": {bid: eirps[bid][e["id"]][0] for bid in p["bands"]}})

    counts = {"antennas": final["chain"].counts["antenna"],
              "splitters": final["chain"].counts["splitter"],
              "cable_runs": final["chain"].counts["run"]}
    taps_out = None
    if p["taps"]["enabled"]:
        ch = final["chain"]
        counts["tappers"] = ch.counts["tapper"]
        counts["couplers"] = ch.counts["coupler"]
        stats = ch.tree_stats
        used = {}
        for e in ch.elements:
            if e["type"] in ("tapper", "coupler"):
                key = "%ss.%s" % (e["type"], e["part_id"])
                used[key] = used.get(key, 0) + 1
        taps_out = {
            "enabled": True, "min_gain_db": p["taps"]["min_gain_db"],
            "trees": len(stats), "parts_used": used,
            "device_worst_loss_db": {
                "tapped": round(max((s[1][0] for s in stats), default=0.0), 2),
                "equal_splitters": round(max((s[2][0] for s in stats), default=0.0), 2)},
            "device_spread_db": {
                "tapped": round(max((s[1][0] - s[1][1] for s in stats), default=0.0), 2),
                "equal_splitters": round(max((s[2][0] - s[2][1] for s in stats),
                                             default=0.0), 2)},
            "note": "device losses only (cable loss is added by the cascade)"}
    remotes_out = None
    if p["remotes"]["enabled"]:
        ch = final["chain"]
        counts["remotes"] = ch.counts["remote"]
        counts["fiber_runs"] = ch.counts["fiber_run"]
        counts.update({k: v for k, v in (("tappers", ch.counts["tapper"]),
                                         ("couplers", ch.counts["coupler"])) if v})
        rem_el = {e["id"]: e for e in ch.elements if e["type"] == "remote"}
        ops = p["remotes"]["operators"]
        units = []
        for ri in ch.remote_info:
            u = dict(ri)
            u.pop("antenna_ids", None)
            u["out_dbm"] = {bid: next((n["out_dbm"] for n in sol["bands"][bid]["nodes"]
                                       if n["element_id"] == ri["element_id"]), None)
                            for bid in p["bands"]}
            u["max_dl_out_dbm"] = {
                bid: remote_max_out_dbm(rem_el[ri["element_id"]],
                                        config.get("remote", {}), bid)
                for bid in p["bands"]}
            u["operators_sharing"] = ops
            u["per_operator_out_dbm"] = {
                bid: (round(remote_per_operator_split(v, ops), 2)
                      if v is not None else None)
                for bid, v in u["max_dl_out_dbm"].items()}
            units.append(u)
        closed = getattr(ch, "closed", True)
        remotes_out = {
            "count": ch.counts["remote"], "fixed_count": p["remotes"]["count"],
            "max_antennas_per_unit": p["remotes"].get("max_antennas_per_unit"),
            "fiber_m": round(ch.fiber_m, 2), "fiber_cable_id": p["remotes"]["fiber"],
            "head_end": {"x_px": headend_xy[0], "y_px": headend_xy[1]},
            "operators_sharing": ops,
            "budget_closed": bool(closed),
            "worst_antenna_port_dbm": (round(ch.worst_port_dbm, 2)
                                       if getattr(ch, "worst_port_dbm", None) is not None
                                       else None),
            "units": units}
        if not closed:
            warnings.append(
                "remotes: the link budget does not close at %d remote(s) "
                "(worst antenna port %.1f dBm < %.1f dBm); raise the head-end "
                "level or the remote output, or allow more remotes"
                % (ch.counts["remote"], ch.worst_port_dbm, min_port))
    elif final["chain"].counts["tapper"] or final["chain"].counts["coupler"]:
        counts.update({k: v for k, v in (("tappers", final["chain"].counts["tapper"]),
                                         ("couplers", final["chain"].counts["coupler"]))
                       if v})
    total_ants = sum(1 for fl in model.get("floors", [])
                     for el in fl.get("elements", []) if el.get("type") == "antenna")

    loss_info = {bid: {"source": bands[bid].loss["source"],
                       "building_type": bands[bid].loss["building_type"],
                       "clutter_source": bands[bid].loss["clutter_source"],
                       "system_type": bands[bid].loss["system_type"],
                       "n": bands[bid].n,
                       "clutter_db_per_m": (0.0 if bands[bid].field is not None
                                            else bands[bid].clutter),
                       "clutter_map_mean_db_per_m": (round(bands[bid].clutter, 4)
                                                     if bands[bid].field is not None else None),
                       "grade_n": bands[bid].loss["grade_n"],
                       "grade_clutter": bands[bid].loss["grade_clutter"]}
                 for bid in p["bands"]}
    coverage = {bid: (rows[bid][0]["covered_pct"] if bid in rows and rows[bid] else None)
                for bid in p["bands"]}

    # limiting band and direction (downlink EIRP - RSRP threshold vs the
    # uplink budget, per band, on the final solved layout)
    thr_dl = p["threshold_dbm"] - p["rsrp_offset_db"] + p["margin_db"]
    unit_out_final = _unit_out_dbm(sol, p["bands"], p["remotes"]["enabled"])
    limiting = _limiting_report(p, uplink, bands, eirps, sol, final["chain"],
                                ant_gain, thr_dl, unit_out_final)
    uplink_coverage = _uplink_map(p, uplink, bands, floor, grid_final,
                                  reqs_final, final, sol, ant_gain,
                                  unit_out_final, config, _pat)
    lb, ld = limiting["limiting_band"], limiting["limiting_direction"]
    limit_row = (limiting["bands"][lb] if lb else None)
    limit_pl = (limit_row["downlink_max_path_loss_db" if ld == "downlink"
                            else "uplink_max_path_loss_db"]
                if limit_row else None)
    if remotes_out is not None:
        u0 = remotes_out["units"][0] if remotes_out["units"] else None
        rem_txt = ("remotes %d" % remotes_out["count"])
        if u0:
            avg = sum(u0["antennas"] for u0 in remotes_out["units"]) / len(remotes_out["units"])
            rem_txt += " (%.1f antennas/remote, %.1f m coax/remote)" % (
                avg, sum(u["coax_m"] for u in remotes_out["units"])
                / max(len(remotes_out["units"]), 1))
        rated = next(iter(u0["max_dl_out_dbm"].values()), None) if u0 else None
        perop = next(iter(u0["per_operator_out_dbm"].values()), None) if u0 else None
        if rated is not None and remotes_out["operators_sharing"] > 1:
            rem_txt += "; rated %.1f dBm/band = %.1f dBm per operator (%s sharing)" % (
                rated, perop, remotes_out["operators_sharing"])
    else:
        rem_txt = "head-end fed"
    summary = (
        "placed %d antenna(s) (omni %s), %s; coverage target %s; "
        "limiting radio: band %s on the %s link, %.1f dB max path loss, %.2f m "
        "coverage radius"
        % (counts["antennas"], p["antenna_id"], rem_txt,
           "met" if ok_all else "NOT met",
           lb or "-", ld or "-", limit_pl if limit_pl is not None else 0.0,
           limit_row["radius_m"] if limit_row else 0.0))

    chosen_topology = getattr(final["chain"], "topology_name", None) or p["topology"]
    topo_choice = None
    if p["topology"] == "best":                    # trunk2 vs trunk4 was built
        topo_choice = {"requested": "best", "chosen": chosen_topology,
                       "rule": "worst antenna port; ties (0.01 dB) to fewer elements",
                       "candidates": getattr(final["chain"], "topology_candidates",
                                             None)}

    return {
        "floor_id": floor_id,
        "target_met": bool(ok_all),
        "antenna_count": counts["antennas"],
        "total_antennas_on_floor": total_ants,
        "fixed_antennas_counted": sum(1 for _, _ in fixed),
        "antenna_id": p["antenna_id"],
        "splitter_family": splitter_family,
        "branch_cable_id": p["branch"],
        "targets": {"bands": p["bands"], "threshold_dbm": p["threshold_dbm"],
                    "coverage_target_pct": p["coverage_target_pct"],
                    "rsrp_offset_db": p["rsrp_offset_db"],
                    "coverage_margin_db": p["margin_db"],
                    "coverage_margin_parts": p["margin_parts"] if p["margin_src"] == "config" else None,
                    "coverage_margin_source": p["margin_src"],
                    "coverage_area": dict(area_info,
                                          system_type=sys_eff,
                                          n_points_excluded=int(getattr(grid_final, "excluded", 0))),
                    "nfpa_bands": nfpa_bands,
                    "outline": "polygon" if p["outline"] else "canvas rectangle"},
        "achieved": rows,
        "coverage_pct_by_band": coverage,
        "grid": {"step_px": p["step"], "verify_step_px": grid_final.step,
                 "n_points": grid_final.n,
                 "plan_step_px": plan_step, "plan_n_points": grid_plan.n},
        "iterations": {
            "outer": outer_total, "seed_antennas": final["stats"]["seed"],
            "fill_added": final["stats"]["fill"],
            "pruned": final["stats"]["pruned"],
            "plan_margin_pct": round(margin, 2),
            "history": history},
        "planning_eirp_dbm": {bid: round(v, 2) for bid, v in e_plan.items()},
        "vertical_pattern": {"applied": bool(_pat),
                             "v_bw_3db_deg": (_pat[0] if _pat else None),
                             "downtilt_deg": (_pat[1] if _pat else None),
                             "sla_db": (_pat[2] if _pat else None),
                             "receiver_height_m": float(
                                 (config.get("vertical_pattern") or {}).get(
                                     "receiver_height_m", 1.5)),
                             "antenna_ceiling_m": (float(floor["ceiling_height_m"])
                                                   if floor.get("ceiling_height_m") is not None
                                                   else float(ap["floor_height_m"])),
                             "ref": "config vertical_pattern (3GPP TR 38.901 Table 7.3-1 form)"},
        "antennas": ant_rows,
        "topology": chosen_topology,
        "topology_choice": topo_choice,
        "uplink": ({"enabled": True, "params": uplink["params"]}
                   if uplink["enabled"] else {"enabled": False}),
        "uplink_coverage": uplink_coverage,
        "limiting": limiting,
        "summary": summary,
        "elements_added": counts,
        "routing": {"trunk_axis": p["_axis"], "bend": "L-shaped, one bend point",
                    "length_rule": "sum of segment lengths / ppm + slack_m_per_run"},
        "remotes": remotes_out,
        "taps": taps_out,
        "branch_losses": ({"enabled": True, "per_antenna_db": p["branch_hw"]["total_db"],
                           "parts_per_antenna": p["branch_hw"]["parts"],
                           "detail": p["branch_hw"]["detail"]}
                          if p["branch_hw"]["enabled"] else None),
        "headend": {"x_px": headend_xy[0], "y_px": headend_xy[1],
                    "feed_element_id": p["feed_element_id"]},
        "cascade": {"min_antenna_port_dbm": min_in,
                    "capped_antennas": capped_n,
                    "min_antenna_port_budget_dbm": min_port},
        "loss_model": loss_info,
        "warnings": warnings,
        "runtime_s": round(time.time() - t0, 2),
    }


def clear_autoplaced(floor):
    """Remove every auto-placed element from a floor; returns how many."""
    before = len(floor.get("elements", []))
    floor["elements"] = [e for e in floor.get("elements", []) if not e.get(AUTO_FLAG)]
    return before - len(floor["elements"])
