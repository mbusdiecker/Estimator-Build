"""seed_modes.py: antenna seed placements for the pmf.py fixed-layout runs.

pmf.py holds the antenna count in NE (a one-element list, so the placement
functions read the current N at each engine call) and binds
romtool.autoplace._Planner.seed to one of the functions here:

- seed_even: the behavior pmf.py has always had (N antennas in one row along
  the floor's mid-height line), kept exactly.
- seed_spread (brief 11 Part AI, Matt 2026-11-30): N antennas spread over the
  coverage grid points inside the floor outline, for non-rectangular floors
  where the mid-height line runs outside the usable area (AOC2 26-01063 is a
  Z of two 95 x 32 m wings: the mid-height line crosses the core and falls
  outside the wings). Deterministic farthest-point sampling picks N starting
  grid points, then 20 Lloyd (k-means) iterations sharpen the spread. No
  randomness anywhere: every tie resolves to the lowest grid index.
- seed_nested (brief 13, Matt 2026-12-01): a nested antenna layout built from
  the edge of the building inward, one antenna at a time, so the layout for
  N+1 keeps the antennas of N and adds one. Reach of one antenna (brief 13
  Part AN.1): the radius of the circle with the same area as the set of
  coverage grid points where that antenna alone meets the run's own composite
  thresholds (thr, rsrp offset and the config coverage margin, exactly as the
  engine's requirements carry them) on the worst band for that antenna at
  that N, computed with the planner's own propagation
  (romtool.autoplace._contrib, floor walls included, reflection gain and the
  vertical pattern where the run has them) at the per-antenna EIRP the engine
  reports for the current antenna count on the remote
  (autoplace_floor's eirp_for_n: the planner's own stub chain solved with n
  antennas at the run DL, cached for the run), so an antenna in an open area
  reaches farther than one among walls and every cell shrinks as antennas
  are added. Packing (AN.2): neighbouring centers target sqrt(3)/2 * (r_i +
  r_j), the tight honeycomb spacing for two circles. Antenna 1 (AN.3): the
  grid point nearest to the farthest-from-centroid start (the seed_spread
  start) whose distance to the outline is at least sqrt(3)/2 of its own
  reach, else the grid point deepest inside the outline. Antennas 2 to N
  (AN.4): take the uncovered point nearest to any existing antenna (each
  antenna covering its reach circle) and place the new antenna at the free
  grid point near it whose spacing to its nearest existing neighbour is
  closest to the pair's target spacing, never tighter than the target by
  more than one grid step, and that covers the most uncovered points with
  its reach circle; reaches are evaluated only at candidate points within
  one target spacing of that nearest uncovered point (the disk bound uses
  the nearest existing antenna's reach and the largest existing reach), so
  the seed stays fast. Each addition (AN.5) first recomputes every antenna's
  reach at the new per-antenna EIRP, then nudges the older antennas toward
  the edge of the building: an antenna moves only when its circle at the
  previous reach touched the outline, and then along the line to its nearest
  outline point until its distance to the outline is sqrt(3)/2 of its new
  reach, never farther from where it was than its previous reach, always
  onto a free grid point inside the outline, as far as those limits allow.
  --nudge off (AN.6) is strictly nested: no antenna ever moves. The layout
  for N is built from 1 every time, so it depends only on N, the grid, the
  run DL, the engine model and --nudge (AN.7); the growing sequence is
  cached on exactly those keys and every N reads its prefix. Per-N
  diagnostics (AN.8) ride with each build (reach_m per antenna in antenna
  order, nudge_max_m, seed_gap_pct, circle_r_m) and pmf reads them through
  nested_info right after the port-DL engine run. No randomness: every tie
  resolves to the lowest grid index.

- seed_hex (brief 14, Matt 2026-12-01): a fresh hex packing built for each N
  at the reach that N itself gives (it never keeps antennas chosen for a
  smaller or larger N, which is what locked the brief 13 nested layout into
  its N=1 spot). Reach (AR.1): the brief 13 engine `_NestedReach`, reused
  unchanged, so the reach is the same worst-band, equal-area radius from
  `autoplace._contrib` at the per-antenna EIRP `eirp_for_n` gives at the run
  DL for N antennas. Speed (AR.2): the propagation shape of one antenna does
  not depend on N, so it is cached once per (engine-model fingerprint, band,
  position) in the module shape memo the brief 13 seed already keeps; the
  reach at any N is a lookup of that memo plus one per-band threshold count,
  and the reach results themselves are cached per (grid index, N). No level
  histogram is needed (its <=0.25 dB bins would make the hex reaches differ
  from the nested reaches they reuse) and no sub-lattice is used (full-grid
  step, recorded as None); the peak memory of the whole process is checked
  by the run driver against the 1 GB the brief allows. Fill (AR.3): at a
  spacing scale s the cells s*r cover the floor from the building edge
  inward: the uncovered grid point closest to the outline (ties: nearest the
  last site placed, then the lowest grid index) sends its site to the free
  grid point nearest to it that meets the setback s*sqrt(3)/2*r and keeps
  every existing site at least s*sqrt(3)/2*(r_i + r_j) minus one grid step
  away; when nothing meets both, the setback drops first and the same rule
  applies with the spacing alone (nearest to u; this is u itself before any
  site exists), and when nothing even clears the spacing rule the site goes
  to the free point farthest from all sites. N (AR.4) is hit by bisecting s
  (30 steps at most, bounds walked
  out from the floor) until the fill yields exactly N; otherwise the
  smallest s tried with M(s) <= N is kept and the missing sites are added
  one at a time at the point farthest from all sites, or, when M(s) > N at
  every s tried (tiny reaches make every spacing legal), the first N sites
  of the fill at the largest s tried are kept. Deterministic, no randomness
  (AR.5); each row records reach_m in site order and the s = 1 gap
  (AR.6).

- seed_overlap (brief 16, Matt 2026-12-01): overlap-target placement port by
  port. Each antenna's map on each band is the cached k = 1 shape at its grid
  point (the brief 13 `_contrib_k1`, which calls `autoplace._contrib`) shifted
  by the EIRP of the WEAKEST antenna on the port for the port's current size
  (the brief 16 Part BB.2 engine hook `eirp_weakest_for_n`; walls count, no
  reach circles). A grid point is in an antenna's passing area when that
  antenna alone meets every requirement on the worst band (the same test the
  brief 13 reach uses). A pair's overlap is the shared passing area divided
  by the smaller of the two passing areas, and a new antenna on a port goes
  on the free grid point whose largest overlap with any placed antenna is
  closest to --overlap-target (0.1333 to start, to be fitted) without going
  over it, and that overlaps at least one antenna on its own port, ties to
  the point nearest the port's antenna centroid then the lowest grid index.
  The first port opens on a floor mark or on the grid point whose single map
  at one antenna per port covers the most; every other port opens on the
  free grid point nearest the covered area that meets the same overlap rule
  against all placed antennas. When a port goes from n to n + 1 antennas
  every antenna on it loses EIRP, so its antennas are rebuilt in their order
  at the new EIRP with the first kept fixed (brief 16 BA.6). A port closes at
  the union peak (the n + 1 rebuild gives a union no larger than n), the port
  cap, the channel minimum checked at the weakest-EIRP hook like pmf checks
  it, or the floor's --min-sqft-per-ant area rule. Ports group into remotes
  of --ports each; the floor stops at --cov on the seed's union (the min
  band's union share) or when no free grid point meets the overlap rule.
  pmf reads the seed's state after each placement (positions and port
  numbers after any re-place), hands the port assignment to the engine as
  the request key antenna_zones (brief 16 Part BB), and stops its rows at
  the build length; the seed caps the planner at its own count so fill()
  never adds antennas. Deterministic: no randomness, every tie resolves to
  the lowest grid index. Quantities (brief 16 Part BC) ride with the state
  as Manhattan coax/fiber estimates; romtool.bom.generate_bom gives the
  engine's splitter/tapper counts per row (quantities only, no prices).

The engine wiring the reach and the overlap hooks need lives in
autoplace.py: autoplace_floor attaches eirp_for_n and eirp_weakest_for_n
(the per-antenna planning EIRP at the run DL for n antennas on the remote;
the engine only produces per-antenna EIRP through a chain solve), nested_dl_dbm
(the run DL) and nested_fp (a fingerprint of the engine model) to every
planner. The request key antenna_zones tells build_remotes to group the
placed antennas by the assignment instead of _partition. Without
eirp_weakest_for_n, seed_overlap stops with an AutoplaceError that says what
it would need.
"""
import math
import os
import time
from collections import OrderedDict

import numpy as np

from romtool import autoplace as A
from romtool.autoplace import AutoplaceError

NE = [4]          # antenna count holder; pmf.py sets NE[0] = N before each engine run
NUDGE = ["edge"]  # --nudge edge|off (brief 13 Part AN.6); pmf.py sets NUDGE[0] once per run
NESTED = {}       # N -> the last nested build recorded for that N (pmf reads it, brief 13 AN.8)
_INFO_DL = {}     # (N, run DL) -> that build's record: the reaches, nudge and gap
                  # of the seed layout the engine built at that DL, so pmf reads
                  # the record at the run DL it gives the N (the port DL minus
                  # the split loss), not at whatever DL a probe happened to use

_SQ3H = math.sqrt(3.0) / 2.0   # the honeycomb pair factor for target spacing

# _contrib's k = 1 result per (engine-model fingerprint, band, antenna
# position), memoized because it does not depend on the antenna count or the
# run DL. The memo holds sorted-free float32 arrays; the LRU only saves repeat
# calls and every query recomputes on an eviction, so results never depend on it.
_SHAPES = OrderedDict()
_SHAPES_KEPT = max(4, int(os.environ.get("ROMTOOL_NESTED_SHAPES", "20000")))

# the nested sequences of this process: (engine fingerprint, run DL, nudge) -> seq
_SEQS = OrderedDict()
_SEQS_KEPT = max(8, int(os.environ.get("ROMTOOL_NESTED_SEQS", "32")))


def seed_even(self):
    xs = self.grid.xs; ys = self.grid.ys; x0, x1 = min(xs), max(xs); yc = 0.5 * (min(ys) + max(ys)); N = NE[0]
    for i in range(N):
        x, y = self._nearest_point(x0 + (i + 0.5) * (x1 - x0) / N, yc); self.add(x, y)
    self.seed_n = N


def _sqdist(P, Q):
    """n x m matrix of squared distances between rows of P (n,2) and Q (m,2)."""
    return (P * P).sum(axis=1)[:, None] + (Q * Q).sum(axis=1)[None, :] - 2.0 * (P @ Q.T)


def seed_spread(self):
    """N antennas on the coverage grid points inside the outline: farthest-point
    sampling then 20 Lloyd (k-means) iterations, all deterministic."""
    g = self.grid
    N = max(1, int(NE[0]))
    if g.n == 0:
        self.seed_n = 0
        return
    P = np.column_stack([np.asarray(g.xs, dtype=float), np.asarray(g.ys, dtype=float)])
    n = len(P)
    # farthest-point sampling start: the grid point farthest from the grid's
    # centroid (argmax ties break to the lowest index), then the point farthest
    # from everything chosen so far, repeated
    d0 = _sqdist(P, P.mean(axis=0)[None, :])[:, 0]
    first = int(d0.argmax())
    chosen = [first]
    dmin = _sqdist(P, P[first:first + 1])[:, 0]
    for _ in range(min(N, n) - 1):
        j = int(dmin.argmax())
        chosen.append(j)
        np.minimum(dmin, _sqdist(P, P[j:j + 1])[:, 0], out=dmin)
    C = P[chosen].copy()
    # 20 Lloyd (k-means) iterations: assign each grid point to its nearest
    # center, move each center to its cluster mean, snap the mean back onto
    # the nearest grid point, stop early when nothing moves
    for _ in range(20):
        labels = _sqdist(P, C).argmin(axis=1)
        newC = C.copy()
        for k in range(len(C)):
            m = labels == k
            if m.any():
                mean = P[m].mean(axis=0)
                newC[k] = P[int(_sqdist(P, mean[None, :])[:, 0].argmin())]
        if np.array_equal(newC, C):
            break
        C = newC
    # snapped centers can collide; keep one each and refill by farthest point
    seen = set()
    kept = []
    for p in C:
        key = (round(float(p[0]), 6), round(float(p[1]), 6))
        if key not in seen:
            seen.add(key)
            kept.append((float(p[0]), float(p[1])))
    while len(kept) < N and len(kept) < n:
        Q = np.array(kept, dtype=float) if len(kept) > 1 else C[:1]
        dj = _sqdist(P, Q).min(axis=1)
        j = int(dj.argmax())
        key = (round(float(P[j][0]), 6), round(float(P[j][1]), 6))
        if key in seen:
            break
        seen.add(key)
        kept.append((float(P[j][0]), float(P[j][1])))
    for x, y in kept:
        self.add(x, y)
    self.seed_n = len(kept)


# ================================================================== brief 13

def _outline_depth_px(points, outline):
    """Distance from each point (n,2 px array) to the outline polygon
    boundary in px. Covers every segment, with the index wrapped."""
    P = np.asarray(points, dtype=float)
    out = np.full(len(P), float("inf"))
    n = len(outline)
    for i in range(n):
        ax, ay = float(outline[i - 1][0]), float(outline[i - 1][1])
        bx, by = float(outline[i][0]), float(outline[i][1])
        abx, aby = bx - ax, by - ay
        denom = abx * abx + aby * aby
        if denom <= 0.0:
            continue
        t = np.clip(((P[:, 0] - ax) * abx + (P[:, 1] - ay) * aby) / denom, 0.0, 1.0)
        qx, qy = ax + t * abx, ay + t * aby
        out = np.minimum(out, np.hypot(P[:, 0] - qx, P[:, 1] - qy))
    return out


def _nearest_outline_point(x, y, outline):
    """The point of the outline polygon nearest to (x, y) in px: ((qx, qy), d)."""
    best = None
    n = len(outline)
    for i in range(n):
        ax, ay = float(outline[i - 1][0]), float(outline[i - 1][1])
        bx, by = float(outline[i][0]), float(outline[i][1])
        abx, aby = bx - ax, by - ay
        denom = abx * abx + aby * aby
        t = 0.0 if denom <= 0.0 else max(0.0, min(1.0, ((x - ax) * abx + (y - ay) * aby) / denom))
        qx, qy = ax + t * abx, ay + t * aby
        d = math.hypot(x - qx, y - qy)
        if best is None or d < best[1]:
            best = ((qx, qy), d)
    return best


def _canvas_outline(g):
    """The canvas rectangle when the floor has no outline polygon."""
    xs, ys = g.xs, g.ys
    return [[float(min(xs)), float(min(ys))], [float(max(xs)), float(min(ys))],
            [float(max(xs)), float(max(ys))], [float(min(xs)), float(max(ys))]]


def _grid_step_px(xs):
    """The grid step in px: the smallest positive spacing between distinct
    grid x values (the coverage grid is a regular lattice)."""
    arr = np.unique(np.asarray(xs, dtype=float))
    d = np.diff(arr)
    d = d[d > 1e-9]
    return float(d.min()) if d.size else 1.0


class _NestedReach(object):
    """The walls-aware reach engine for one nested sequence (brief 13 AN.1).

    The band objects, requirements, walls and grid come from the planner of
    the first engine call that built the sequence; the sequence fingerprint
    (nested_fp) pins those values, so a later call on the same run (same
    floors, walls, bands, thresholds, run DL) resolves to the same sequence
    and the same values."""

    def __init__(self, pl, fp=None):
        g = self.g = pl.grid
        self.n_pts = g.n
        self.ppm = float(pl.ppm)
        self.bands = dict(pl.bands)
        self.band_ids = [bid for bid in pl.bands]           # run band order
        self.reqs_by_band = {bid: [r for r in pl.reqs if r.band == bid]
                             for bid in self.band_ids}
        self._scope = {}
        self.walls = pl.walls
        self.outline = [(float(p[0]), float(p[1])) for p in
                        (pl.outline or _canvas_outline(g))]
        self.P = np.column_stack([np.asarray(g.xs, dtype=float),
                                  np.asarray(g.ys, dtype=float)])
        self.depth_m = _outline_depth_px(self.P, self.outline) / self.ppm
        self.step_px = _grid_step_px(g.xs)
        self.fp = fp or ""
        self._pos_ix = {}
        for i in range(self.n_pts):
            self._pos_ix[(round(float(self.P[i][0]), 3), round(float(self.P[i][1]), 3))] = i
        self.eirp_for_n = getattr(pl, "eirp_for_n", None)
        self.dl = getattr(pl, "nested_dl_dbm", None)
        self._eirps = {}      # n -> {band: per-antenna EIRP dBm at the run DL}
        self._reach = {}      # (grid index, n) -> radius in metres

    def index_of(self, p):
        """Grid index of a stored position (exact grid point)."""
        ix = self._pos_ix.get((round(float(p[0]), 3), round(float(p[1]), 3)))
        if ix is None:
            d = (self.P - np.asarray(p, dtype=float)) ** 2
            ix = int((d.sum(axis=1)).argmin())
        return int(ix)

    # --------------------------------------------------------------- eirp
    def eirps_for(self, n):
        """Per-antenna EIRP (dBm) per band for n antennas on the remote, from
        the engine's own chain solve."""
        e = self._eirps.get(n)
        if e is None:
            if self.eirp_for_n is None:
                raise AutoplaceError(
                    "seed_nested cannot reach the run DL or the engine model: its "
                    "reach needs the per-antenna planning EIRP at the run DL for n "
                    "antennas on the remote, which the engine gives only through a "
                    "chain solve per antenna count, and the run DL itself. "
                    "autoplace_floor must attach eirp_for_n, nested_dl_dbm and "
                    "nested_fp to the planner before seed_nested runs.")
            e = self._eirps[n] = {bid: float(v) for bid, v in
                                  (self.eirp_for_n(n, self.dl) or {}).items()}
        return e

    # -------------------------------------------------------------- shapes
    def _contrib_k1(self, b, ax, ay):
        """One antenna's linear mW at every grid point with the planner's own
        contribution function at k = 1: romtool.autoplace._contrib is called
        for every case (clutter-field floors, vertical patterns, slow-ray
        mode, drawn walls), with eirp 0.0 and extra_db 28 - b.const20 so that
        k_lin(0.0, extra_db) is exactly 1. No path loss arithmetic is copied
        here. The k = 1 shape does not depend on the antenna count or the run
        DL, so the call is memoized per (engine-model fingerprint, band,
        position) in a bounded LRU; an eviction only re-pays the call."""
        key = (self.fp, b.id, ax, ay)
        vals = _SHAPES.get(key)
        if vals is None:
            vals = np.asarray(
                A._contrib(self.g, b, ax, ay, 0.0, 28.0 - b.const20, self.walls,
                           pat=b.pat,
                           h_above=(b.h_above_at(ax, ay) if b.pat else None),
                           same_floor=True), dtype=np.float32)
            _SHAPES[key] = vals
            _SHAPES.move_to_end(key)
            while len(_SHAPES) > _SHAPES_KEPT:
                _SHAPES.popitem(last=False)
        return vals

    # ---------------------------------------------------------------- reach
    def _scope_mask(self, req):
        s = self._scope.get(id(req))
        if s is None:
            s = np.zeros(self.n_pts, dtype=bool)
            s[np.asarray(list(req.idx), dtype=int)] = True
            self._scope[id(req)] = s
        return s

    def reach(self, idx, n):
        """The reach radius in metres of the antenna at grid index idx when n
        antennas are on the remote: the worst band for this antenna at this
        count (the smallest meeting set), ties to the first band of the run's
        band order."""
        key = (idx, n)
        r = self._reach.get(key)
        if r is not None:
            return r
        e = self.eirps_for(n)
        x, y = float(self.P[idx][0]), float(self.P[idx][1])
        best = None
        for bid in self.band_ids:
            b = self.bands[bid]
            shape = self._contrib_k1(b, x, y)
            k = b.k_lin(e[bid])
            vals = shape * k
            m = np.ones(self.n_pts, dtype=bool)
            scope = np.zeros(self.n_pts, dtype=bool)
            for rq in self.reqs_by_band[bid]:
                ok = vals >= rq.thr_lin
                if rq.idx is not None:
                    s = self._scope_mask(rq)
                    m &= ~s | ok        # outside the scope there is no requirement
                    scope |= s
                else:
                    m &= ok
                    scope[:] = True
            m &= scope
            cnt = int(m.sum())
            if best is None or cnt < best[0]:
                best = (cnt, bid)
        r_px = self.g.step * math.sqrt(best[0] / math.pi)
        r = self._reach[key] = r_px / self.ppm
        return r


def _nested_fill(xs, ys, ppm, outline, reach_fn, n_out, nudge):
    """The deterministic nested build over the grid points, in metres-aware
    pixels. reach_fn(idx, n) is the reach radius in metres of the antenna at
    grid index idx when n antennas are on the remote. Returns positions in
    build order, the largest nudge move per step (metres), and a per-step
    trace. Every tie resolves to the lowest grid index. No randomness."""
    P = np.column_stack([np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)])
    n_pts = len(P)
    if n_pts == 0:
        return {"positions": np.zeros((0, 2)), "step_moves_m": [], "trace": []}
    ppm = float(ppm)
    depth_m = _outline_depth_px(P, outline) / ppm
    idx = np.arange(n_pts)
    reach_cache = {}

    def reach_of(i, n):
        key = (i, n)
        r = reach_cache.get(key)
        if r is None:
            r = reach_cache[key] = float(reach_fn(i, n))
        return r

    held = []                      # antenna k -> grid index
    step_moves = []
    trace = []
    for n in range(1, n_out + 1):
        step = {"n": n, "reach_m": None, "nudge_max_m": 0.0, "nudges": 0,
                "moves": [], "chosen": None, "fallback": False, "covered": None}
        if n == 1:
            # antenna 1 (AN.3): the grid point nearest to the farthest-from-
            # centroid start whose distance to the outline is at least
            # sqrt(3)/2 of its own reach; else the deepest point
            c = P.mean(axis=0)
            d0 = (P[:, 0] - c[0]) ** 2 + (P[:, 1] - c[1]) ** 2
            first = int(d0.argmax())
            d_start = (P[:, 0] - P[first][0]) ** 2 + (P[:, 1] - P[first][1]) ** 2
            pick = None
            for c_idx in np.lexsort((idx, d_start)):
                c_idx = int(c_idx)
                if depth_m[c_idx] >= _SQ3H * reach_of(c_idx, 1) - 1e-12:
                    pick = c_idx
                    break
            if pick is None:
                pick = int(depth_m.argmax())
            held.append(pick)
            step["chosen"] = pick
        else:
            k = n
            d2_all = _sqdist(P, P[held])                    # (n_pts, len(held))
            i_near_all = d2_all.argmin(axis=1)
            d_near_all = np.sqrt(np.maximum(d2_all.min(axis=1), 0.0))
            cov = np.zeros(n_pts, dtype=bool)               # reach circles (AN.4)
            for j, h_idx in enumerate(held):
                r_px = reach_of(h_idx, n) * ppm
                cov |= d2_all[:, j] <= r_px * r_px + 1e-12
            unc = ~cov
            uncovered = np.flatnonzero(unc)
            if uncovered.size == 0:
                trace.append(step)
                step_moves.append(step["nudge_max_m"])
                break                    # every grid point inside some circle
            j_star = int(uncovered[int(d_near_all[uncovered].argmin())])
            i_star = int(i_near_all[j_star])
            r_star = reach_of(held[i_star], n)
            r_bound = max(reach_of(h_idx, n) for h_idx in held)
            held_mask = np.zeros(n_pts, dtype=bool)
            held_mask[held] = True
            disk_px = _SQ3H * (r_star + r_bound) * ppm
            d2_to_j = (P[:, 0] - P[j_star][0]) ** 2 + (P[:, 1] - P[j_star][1]) ** 2
            cand = np.flatnonzero((d2_to_j <= disk_px * disk_px + 1e-12) & ~held_mask)
            if cand.size == 0:
                trace.append(step)
                step_moves.append(step["nudge_max_m"])
                break
            step_px = _grid_step_px(xs)
            best = None
            fb = None
            import sys as _sys
            _dbg = os.environ.get("ROMTOOL_SEED_DEBUG") in ("1", "true")
            viol0 = 0
            for c_idx in cand:
                c_idx = int(c_idx)
                r_c = reach_of(c_idx, n)
                d_px = np.sqrt(np.maximum(d2_all[c_idx], 0.0))[:len(held)]
                target = np.array([_SQ3H * (reach_of(h_idx, n) + r_c) * ppm
                                   for h_idx in held], dtype=float)
                viol = int((d_px < target - step_px + 1e-12).sum())
                viol0 += (viol == 0)
                i_near_c = int(d_px.argmin())
                s1 = abs(float(d_px[i_near_c]) - float(target[i_near_c]))
                d2c = ((P[:, 0] - float(P[c_idx][0])) ** 2
                       + (P[:, 1] - float(P[c_idx][1])) ** 2)
                cov_pts = int((d2c <= (r_c * ppm) ** 2 + 1e-12)[unc].sum())
                if _dbg and c_idx == int(cand[0]):
                    print("seed dbg k=%d n_cand=%d c0 d_px[:3]=%s target[:3]=%s viol=%d "
                          "r_c=%.3f r_star=%.3f r_bound=%.3f step_px=%.1f"
                          % (n, cand.size, np.round(d_px[:3], 1),
                             np.round(target[:3], 1), viol, r_c, r_star, r_bound,
                             step_px), file=_sys.stderr)
                if viol == 0 and (best is None or (s1, cov_pts, c_idx) < best[0]):
                    best = ((s1, cov_pts, c_idx), c_idx)
                # the brief's placement ranking is the spacing to the nearest
                # existing neighbour first, coverage second; the disk also keeps
                # candidates that violate the one-grid-step floor when nothing
                # inside the disk can satisfy it, and they are ranked by the
                # same rule, so a full step never packs tight when the disk
                # still holds points spaced near the pairs' targets
                if fb is None or (s1, cov_pts, c_idx) < fb[0]:
                    fb = ((s1, cov_pts, c_idx), c_idx)
            if _dbg:
                print("seed dbg k=%d n_cand=%d viol0=%d best=%s fb=%s step_px=%.1f"
                      % (n, cand.size, viol0,
                         None if best is None else best[0],
                         None if fb is None else fb[0], step_px), file=_sys.stderr)
            if best is not None:
                pick = best[1]
            else:
                if fb is None:
                    trace.append(step)
                    step_moves.append(step["nudge_max_m"])
                    break
                step["fallback"] = True
                pick = fb[1]
            held.append(pick)
            step["chosen"] = pick
            step["covered"] = int(cov.sum())
        if nudge == "edge" and n >= 2:
            for k_i in range(len(held) - 1):
                h_idx = held[k_i]
                r_prev = reach_of(h_idx, n - 1)
                d_now = float(depth_m[h_idx])
                if d_now > r_prev + 1e-12:
                    continue   # its previous circle did not reach the outline
                r_new = reach_of(h_idx, n)
                target_d = _SQ3H * r_new
                if d_now <= target_d + 1e-12:
                    continue   # the cell already reaches the edge again
                near, _d = _nearest_outline_point(float(P[h_idx][0]), float(P[h_idx][1]), outline)
                vx = near[0] - float(P[h_idx][0])
                vy = near[1] - float(P[h_idx][1])
                vlen = math.hypot(vx, vy)
                if vlen <= 1e-12:
                    continue
                ux, uy = vx / vlen, vy / vlen
                move_px = (d_now - target_d) * ppm
                tx, ty = float(P[h_idx][0]) + ux * move_px, float(P[h_idx][1]) + uy * move_px
                held_mask = np.zeros(n_pts, dtype=bool)
                held_mask[held] = True
                prev_px = r_prev * ppm
                cand2 = np.flatnonzero(~held_mask & (depth_m < d_now - 1e-12))
                if cand2.size == 0:
                    continue
                dx = P[cand2, 0] - float(P[h_idx][0])
                dy = P[cand2, 1] - float(P[h_idx][1])
                keep = ((dx * ux + dy * uy) > 1e-12) & \
                       ((dx * dx + dy * dy) <= prev_px * prev_px + 1e-9)
                cand2 = cand2[keep]
                if cand2.size == 0:
                    continue
                dt = np.abs(depth_m[cand2] - target_d)
                dT = np.hypot(P[cand2, 0] - tx, P[cand2, 1] - ty)
                order2 = np.lexsort((np.arange(dT.size), dT, dt))
                g_idx = int(cand2[int(order2[0])])
                if g_idx == h_idx:
                    continue
                mv = float(math.hypot(float(P[g_idx][0]) - float(P[h_idx][0]),
                                      float(P[g_idx][1]) - float(P[h_idx][1])) / ppm)
                step["moves"].append({"antenna": k_i, "from_index": h_idx,
                                      "to_index": g_idx, "move_m": round(mv, 4)})
                step["nudges"] += 1
                step["nudge_max_m"] = max(step["nudge_max_m"], round(mv, 4))
                held[k_i] = g_idx
        step["reach_m"] = [round(reach_of(h_idx, n), 4) for h_idx in held]
        trace.append(step)
        step_moves.append(step["nudge_max_m"])
        reach_cache.clear()      # per step: reaches carry into engine caching when real
    out = np.asarray([P[h_idx] for h_idx in held], dtype=float) if held \
        else np.zeros((0, 2))
    return {"positions": out, "step_moves_m": step_moves, "trace": trace}


class _NestedSeq(object):
    """One growing nested sequence for (engine fingerprint, run DL, nudge).
    Holds its own reach engine, positions in build order, and the per-N
    records pmf reads (brief 13 AN.8)."""

    def __init__(self, fp, dl, nudge, pl):
        self.fp = fp
        self.dl = dl
        self.nudge = nudge
        self.reach = _NestedReach(pl, fp)
        self.positions = np.zeros((0, 2), dtype=float)   # build order, px
        self.stats = {}          # n -> {"reach_m", "nudge_max_m", "seed_gap_pct",
                                 #       "circle_r_m", "xy_px", "grid_n"}

    def len_to(self):
        return len(self.positions)

    def extend_to(self, target_n):
        n_out = min(target_n, self.reach.n_pts)
        while self.len_to() < n_out:
            self._step(self.len_to() + 1)

    def _step(self, n):
        """Build the layout for exactly n antennas: the same deterministic
        sequence rebuilt from 1 (brief 13 AN.7: built from 1 each time), with
        an exactness check against the stored prefix."""
        eng = self.reach
        build = _nested_fill(eng.g.xs, eng.g.ys, eng.ppm, eng.outline,
                             eng.reach, n, self.nudge)
        pos = np.asarray(build["positions"], dtype=float)
        prefix = self.positions
        # with nudges off the layout for N is exactly the first N of the
        # layout for N+1; with edge nudges the older antennas legitimately
        # move between N and N+1, so only the off case pins the prefix
        if (self.nudge == "off" and len(prefix)
                and not np.array_equal(pos[:len(prefix)], prefix)):
            raise AutoplaceError(
                "seed_nested: the stored prefix does not match the rebuilt "
                "sequence at N=%d (nested layouts must be strictly nested)" % n)
        self.positions = pos
        self._record_from(build, n)

    def _record_from(self, build, n):
        eng = self.reach
        pos = self.positions[:n]
        trace_last = build["trace"][n - 1] if len(build["trace"]) >= n else {}
        reach = [float(v) for v in (trace_last.get("reach_m") or [])]
        # grid gap (AN.8): the share of grid points outside every antenna's
        # reach circle at this N, next to the engine's row coverage in pmf
        cov = np.zeros(eng.n_pts, dtype=bool)
        for p in pos:
            i = eng.index_of(p)
            r_px = eng.reach(i, n) * eng.ppm
            cov |= ((eng.P[:, 0] - p[0]) ** 2 + (eng.P[:, 1] - p[1]) ** 2
                    <= r_px * r_px + 1e-12)
        gap = 100.0 * int((~cov).sum()) / eng.n_pts
        self.stats[n] = {
            "reach_m": [round(v, 3) for v in reach],
            "radii_m": [round(v, 3) for v in reach],
            "circle_r_m": (round(float(sorted(reach)[len(reach) // 2]), 3)
                           if reach else None),
            "nudge_max_m": round(float(trace_last.get("nudge_max_m") or 0.0), 3),
            "nudges": int(trace_last.get("nudges") or 0),
            "seed_gap_pct": round(gap, 2),
            "xy_px": [(float(p[0]), float(p[1])) for p in pos],
            "grid_n": eng.n_pts,
        }


# ---------------------------------------------------------------- plumbing

def seed_nested(self):
    """N antennas nested from the edge inward (brief 13, Matt 2026-12-01).

    The layout for N is the first N antennas of one growing sequence cached
    per (engine model, run DL, nudge mode) and built from 1 every time, so it
    depends only on N, the grid, the run DL, the engine model and --nudge
    (Part AN.7). Records the per-N reach diagnostics read by pmf (AN.8). No
    randomness."""
    g = self.grid
    N = max(1, int(NE[0]))
    if g.n == 0:
        self.seed_n = 0
        return
    if getattr(self, "eirp_for_n", None) is None:
        raise AutoplaceError(
            "seed_nested cannot reach the run DL or the engine model: its reach "
            "needs the per-antenna planning EIRP at the run DL for n antennas on "
            "the remote, which the engine gives only through a chain solve per "
            "antenna count, and the run DL itself. autoplace_floor must attach "
            "eirp_for_n, nested_dl_dbm and nested_fp to the planner before "
            "seed_nested runs.")
    mode = NUDGE[0] if NUDGE[0] in ("edge", "off") else "edge"
    gk = (g.step, g.n, min(g.xs), max(g.xs), min(g.ys), max(g.ys))
    fp = getattr(self, "nested_fp", None) or ("gk:%s" % (repr(gk),))
    dl = getattr(self, "nested_dl_dbm", None)
    key = (fp, dl, mode)
    seq = _SEQS.get(key)
    if seq is None or seq.reach.g is not g:
        seq = _SEQS[key] = _NestedSeq(fp, dl, mode, self)
        _SEQS.move_to_end(key)
        while len(_SEQS) > _SEQS_KEPT:
            _SEQS.popitem(last=False)
    seq.extend_to(N)
    n_eff = min(N, len(seq.positions))
    for x, y in seq.positions[:n_eff]:
        self.add(float(x), float(y))
    self.seed_n = n_eff
    st = seq.stats.get(N) or {}
    NESTED[N] = {
        "reach_m": list(st.get("reach_m") or []),
        "radii_m": list(st.get("radii_m") or []),
        "circle_r_m": st.get("circle_r_m"),
        "nudge_max_m": st.get("nudge_max_m", 0.0),
        "nudges": st.get("nudges", 0),
        "seed_gap_pct": st.get("seed_gap_pct"),
        "seed_ant_xy_px": [[float(x), float(y)] for x, y in seq.positions[:n_eff]],
        "nudge": mode,
        "grid_n": seq.reach.n_pts,
        "dl_dbm": dl,
    }
    _INFO_DL[(N, None if dl is None else round(float(dl), 2))] = NESTED[N]


def nested_info_at(N, dl):
    """The build record for N at the given run DL (brief 13 AN.1/AN.8): the
    reach, nudge and gap of the layout the engine built at the DL pmf gives
    that N. Returns None when no engine call ran at that exact DL."""
    return _INFO_DL.get((max(1, int(N)),
                         None if dl is None else round(float(dl), 2)))


def nested_info(N):
    """The build info the last seed_nested call recorded for N (brief 13
    AN.8): reach_m per antenna in antenna order, nudge_max_m, seed_gap_pct,
    circle_r_m, seed_ant_xy_px and the nudge mode; pmf.py reads it right
    after the port-DL engine run."""
    return NESTED.get(max(1, int(N)))


def reset_nested_info():
    """Drop the recorded builds (tests call it so runs stay independent)."""
    NESTED.clear()
    _INFO_DL.clear()


def clear_nested_caches():
    """Drop the recorded builds and the sequence/reach caches (tests use this
    to force a rebuild from 1)."""
    NESTED.clear()
    _INFO_DL.clear()
    _SEQS.clear()
    _SHAPES.clear()


# ================================================================== brief 14
# Matt 2026-12-01: the hex-per-N seed. The packing is rebuilt fresh for each N
# at the reach that N's own per-antenna EIRP gives, so nothing is carried over
# from another N; the honeycomb is filled from the building edge inward at a
# spacing scale bisected until exactly N sites come out. The reach engine and
# the engine hook are the brief 13 ones, reused unchanged.

HEX = {}          # N -> the last hex build recorded for that N (pmf reads it)
_HEX_DL = {}      # (N, run DL) -> that build's record at that DL (like _INFO_DL)
_HEX_SEQS = OrderedDict()
_HEX_SEQS_KEPT = max(8, int(os.environ.get("ROMTOOL_HEX_SEQS", "32")))


def _hex_fill(xs, ys, ppm, outline, reach_m, s):
    """One edge-inward hex fill at spacing scale s (brief 14 Part AR.3).

    reach_m(idx) is the reach radius in metres of the antenna at grid index
    idx at the fixed antenna count of this build (the caller caches per
    index). Everything scales with s: the target spacing between sites i and
    j is s * sqrt(3)/2 * (r_i + r_j), the setback from the outline is
    s * sqrt(3)/2 * r(p), and a grid point is covered when it lies within
    s * r_i of some site i. Order from the edge inward: the uncovered grid
    point closest to the outline (ties: nearest the last site placed, then
    the lowest grid index) gets its site at the free grid point nearest to
    away; when nothing meets both, the setback drops first and the primary
    rule applies again (the free point nearest to it that keeps the spacing;
    the spacing is vacuous before any site exists, so that is u itself when
    even the setback is unreachable anywhere); and when nothing even clears
    the spacing rule, the site goes to the free point farthest from all
    existing sites. Every tie resolves to the
    lowest grid index; no randomness.
    """
    P = np.column_stack([np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)])
    n_pts = len(P)
    out = {"positions": np.zeros((0, 2)), "radii_m": [], "held_idx": [],
           "trace": [], "uncovered_left": 0, "sites": 0}
    if n_pts == 0:
        return out
    ppm = float(ppm)
    depth_px = _outline_depth_px(P, outline)
    step_px = _grid_step_px(xs)
    rcache = {}

    def r_px_of(i):
        v = rcache.get(i)
        if v is None:
            v = rcache[i] = float(reach_m(i)) * ppm
        return v

    # every fill step's masks need the reach at every grid point; reach_m is
    # cached per index by the caller (the engine's per-(idx, N) cache), so
    # this pass repeats only cheap lookups after the first fill of a build
    r_px = np.array([r_px_of(i) for i in range(n_pts)])
    held = []
    held_mask = np.zeros(n_pts, dtype=bool)
    cov = np.zeros(n_pts, dtype=bool)
    # A[c] = min over placed sites j of (dist(c, j) - (s*sqrt(3)/2*r_j - step_px)):
    # the spacing rule "no closer to any existing site than the target spacing
    # minus one grid step" holds exactly when A[c] >= s*sqrt(3)/2*r_c, so one
    # running minimum serves every candidate without a per-candidate scan.
    A = np.full(n_pts, np.inf)
    Dmin = np.full(n_pts, np.inf)   # min distance from each grid point to any placed site
    trace = []
    radii = []
    while len(held) < n_pts:
        unc = np.flatnonzero(~cov)
        if unc.size == 0:
            break
        mn = depth_px[unc].min()
        if held:
            cands = np.flatnonzero(np.abs(depth_px[unc] - mn) <= 1e-12)
            if cands.size == 1:
                u = int(unc[cands[0]])
            else:
                d2_unc = ((P[unc] - P[held[-1]]) ** 2).sum(axis=1)
                o = cands[int(np.lexsort((unc[cands], d2_unc[cands]))[0])]
                u = int(unc[o])
        else:
            u = int(unc[depth_px[unc] <= mn + 1e-12].min())
        setback_u = s * _SQ3H * r_px[u]
        stage = 1
        # fast path: an uncovered point is never a held site, so it is free,
        # and it is trivially the point nearest to itself; when it clears the
        # setback and the spacing rule it is the stage-1 pick with no scan
        if depth_px[u] >= setback_u - 1e-9 and A[u] >= setback_u - 1e-9:
            pick = u
        else:
            setback_px = s * _SQ3H * r_px
            m1 = (~held_mask) & (depth_px >= setback_px - 1e-9) & (A >= setback_px - 1e-9)
            pick = None
            if m1.any():
                d2_u = ((P - P[u]) ** 2).sum(axis=1)
                c1 = np.flatnonzero(m1)
                pick = int(c1[int(np.lexsort((c1, d2_u[c1]))[0])])
            else:
                # the setback drops first (the brief relaxes its constraints in
                # order): the primary rule again, nearest to u, holding only the
                # spacing; with no sites yet the spacing is vacuous, so this is
                # u itself when even the setback is unreachable anywhere
                m2 = (~held_mask) & (A >= setback_px - 1e-9)
                stage = 2
                if m2.any():
                    d2_u = ((P - P[u]) ** 2).sum(axis=1)
                    c2 = np.flatnonzero(m2)
                    pick = int(c2[int(np.lexsort((c2, d2_u[c2]))[0])])
                else:
                    # nothing clears the spacing rule anywhere: the site goes
                    # to the free grid point farthest from all existing sites
                    # (this is what keeps the fill moving; ties lowest index)
                    stage = 3
                    m3 = ~held_mask
                    if m3.any():
                        c3 = np.flatnonzero(m3)
                        mx = Dmin[c3].max()
                        c4 = c3[Dmin[c3] >= mx - 1e-12]
                        pick = int(c4.min())
        if pick is None:
            out["uncovered_left"] = int(unc.size)
            break
        r_pick = float(r_px[pick])
        held.append(int(pick))
        held_mask[pick] = True
        radii.append(r_pick / ppm)
        cov |= (((P[:, 0] - P[pick][0]) ** 2 + (P[:, 1] - P[pick][1]) ** 2)
                <= (s * r_pick) ** 2 + 1e-12)
        dist_col = np.sqrt(((P - P[pick]) ** 2).sum(axis=1))
        np.minimum(Dmin, dist_col, out=Dmin)
        np.minimum(A, dist_col - (s * _SQ3H * r_pick - step_px), out=A)
        trace.append({"n": len(held), "u": u, "chosen": int(pick), "stage": stage,
                      "depth_m": round(float(depth_px[pick]) / ppm, 4),
                      "setback_m": round(s * _SQ3H * r_pick / ppm, 4)})
    out["uncovered_left"] = out["uncovered_left"] if not cov.all() else 0
    out["positions"] = np.asarray([P[i] for i in held], dtype=float) if held \
        else np.zeros((0, 2))
    out["radii_m"] = radii
    out["held_idx"] = held
    out["trace"] = trace
    out["sites"] = len(held)
    return out


def _hex_gap_pct(P, held_idx, radii_m, ppm):
    """The share of grid points no site covers at s = 1, its own reach
    (brief 14 Part AR.6)."""
    n = len(P)
    if n == 0:
        return 0.0
    cov = np.zeros(n, dtype=bool)
    for i, rm in zip(held_idx, radii_m):
        rp = float(rm) * ppm
        cov |= (((P[:, 0] - P[i][0]) ** 2 + (P[:, 1] - P[i][1]) ** 2)
                <= rp * rp + 1e-12)
    return 100.0 * int((~cov).sum()) / n


def _hex_build(xs, ys, ppm, outline, reach_m, n_out):
    """The fresh-per-N hex build (brief 14 Part AR.3/AR.4): bisect the
    spacing scale s until the fill yields exactly n_out sites (30 bisection
    steps at most, the bounds walked out from the floor: scale 1 first,
    halved while the fill still wants more sites, doubled while it still
    yields more than n_out; M(s) falls to 1 as s grows because the coverage
    circles s*r grow with s). When no tried s gives exactly n_out: the
    smallest tried s with M(s) <= n_out is kept and the missing sites are
    added one at a time at the grid point farthest from all sites; when
    M(s) > n_out at every s tried, the first n_out sites of the fill at the
    largest tried s are kept. Returns the record the seed and pmf read.
    Deterministic; every tie resolves to the lowest grid index."""
    P = np.column_stack([np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)])
    n_pts = len(P)
    rec = {"N": int(n_out), "hex_scale": None, "hex_fill_sites": 0,
           "hex_added": 0, "hex_rule": "empty", "hex_cover_complete": True,
           "reach_m": [],
           "seed_gap_pct": None, "seed_ant_xy_px": [], "held_idx": [],
           "trace": []}
    if n_pts == 0:
        return rec
    n_eff = min(max(1, int(n_out)), n_pts)
    cache = {}

    def rget(i):
        v = cache.get(i)
        if v is None:
            v = cache[i] = float(reach_m(i))
        return v

    fills = {}

    def fill_at(s):
        key = round(float(s), 12)
        b = fills.get(key)
        if b is None:
            b = fills[key] = _hex_fill(xs, ys, ppm, outline, rget, s)
        return b

    def pack(s, b, added, rule, held_override=None, add_trace=()):
        held = list(b["held_idx"]) if held_override is None else list(held_override)
        radii = [round(rget(i), 4) for i in held]
        entries = list(b["trace"][:len(held)]) + list(add_trace)
        rec.update({
            "hex_scale": round(float(s), 6),
            "hex_fill_sites": int(len(b["held_idx"])),
            "hex_added": int(added),
            "hex_rule": rule,
            "hex_cover_complete": bool(b["uncovered_left"] == 0),
            "reach_m": [round(v, 3) for v in radii],
            "seed_gap_pct": round(_hex_gap_pct(P, held, radii, ppm), 2),
            "seed_ant_xy_px": [[float(P[i][0]), float(P[i][1])] for i in held],
            "held_idx": [int(i) for i in held],
            "trace": entries,
        })
        return rec

    tried = []
    low = 1.0
    mlow = len(fill_at(low)["held_idx"])
    tried.append((low, mlow))
    for _ in range(40):
        if mlow >= n_eff:
            break
        low *= 0.5
        mlow = len(fill_at(low)["held_idx"])
        tried.append((low, mlow))
    if mlow == n_eff:
        return pack(low, fill_at(low), 0, "exact")
    high = low
    mhigh = mlow
    for _ in range(40):
        if mhigh <= n_eff:
            break
        high *= 2.0
        mhigh = len(fill_at(high)["held_idx"])
        tried.append((high, mhigh))
    if mhigh == n_eff:
        return pack(high, fill_at(high), 0, "exact")
    for _ in range(30):
        mid = 0.5 * (low + high)
        bmid = fill_at(mid)
        mmid = len(bmid["held_idx"])
        tried.append((mid, mmid))
        if mmid == n_eff:
            return pack(mid, bmid, 0, "exact")
        if mmid >= n_eff:
            low = mid
        else:
            high = mid
    under = [s for s, m in tried if m <= n_eff]
    if under:
        s_star = min(under)
        b = fill_at(s_star)
        held = list(b["held_idx"])
        held_mask = np.zeros(n_pts, dtype=bool)
        held_mask[held] = True
        Dmin = np.full(n_pts, np.inf)
        for h in held:
            np.minimum(Dmin, np.sqrt(((P - P[h]) ** 2).sum(axis=1)), out=Dmin)
        adds = []
        while len(held) < n_eff:
            free = np.flatnonzero(~held_mask)
            if free.size == 0:
                break
            mx = Dmin[free].max()
            c3 = free[Dmin[free] >= mx - 1e-12]
            pick = int(c3.min())
            held.append(pick)
            held_mask[pick] = True
            adds.append(pick)
            np.minimum(Dmin, np.sqrt(((P - P[pick]) ** 2).sum(axis=1)), out=Dmin)
        add_trace = [{"n": len(held) - len(adds) + k + 1, "u": None,
                      "chosen": pick, "stage": "add", "depth_m": None,
                      "setback_m": None,
                      "far_m": round(float(Dmin[pick]) / ppm, 4)}
                     for k, pick in enumerate(adds)]
        return pack(s_star, b, len(adds), "add", held, add_trace)
    s_big = max(s for s, _m in tried)
    return pack(s_big, fill_at(s_big), 0, "trim",
                list(fill_at(s_big)["held_idx"])[:n_eff])


class _HexSeq(object):
    """One fresh-per-N hex builder for (engine fingerprint, run DL): it holds
    the brief 13 reach engine unchanged (_NestedReach) and the records of
    every N built from it. No layout is ever shared between two N values."""

    def __init__(self, fp, dl, pl):
        self.fp = fp
        self.dl = dl
        self.reach = _NestedReach(pl, fp)   # the brief 13 engine, reused untouched
        self.builds = {}

    def build(self, n_out):
        rec = self.builds.get(n_out)
        if rec is not None:
            return rec
        eng = self.reach
        eng.eirps_for(n_out)                # per-antenna EIRP at the run DL (brief 13 hook)
        rec = _hex_build(eng.g.xs, eng.g.ys, eng.ppm, eng.outline,
                         lambda i: eng.reach(i, n_out), n_out)
        rec["dl_dbm"] = self.dl
        rec["grid_n"] = eng.n_pts
        self.builds[n_out] = rec
        return rec


def seed_hex(self):
    """N antennas in a fresh hex packing built at the reach this N gives
    (brief 14 Part AR, Matt 2026-12-01). The fill runs from the building
    edge inward at a spacing scale bisected until it yields exactly N
    sites, so the antennas of N are never positions kept from another N.
    The reach is the brief 13 engine's walls-aware equal-area reach at the
    run DL EIRP for N antennas. Deterministic; no randomness."""
    g = self.grid
    N = max(1, int(NE[0]))
    if g.n == 0:
        self.seed_n = 0
        return
    if getattr(self, "eirp_for_n", None) is None:
        raise AutoplaceError(
            "seed_hex cannot reach the run DL or the engine model: its reach "
            "needs the per-antenna planning EIRP at the run DL for n antennas "
            "on the remote, which the engine gives only through a chain solve "
            "per antenna count, and the run DL itself. autoplace_floor must "
            "attach eirp_for_n, nested_dl_dbm and nested_fp to the planner "
            "before seed_hex runs.")
    gk = (g.step, g.n, min(g.xs), max(g.xs), min(g.ys), max(g.ys))
    fp = getattr(self, "nested_fp", None) or ("gk:%s" % (repr(gk),))
    dl = getattr(self, "nested_dl_dbm", None)
    key = (fp, dl)
    seq = _HEX_SEQS.get(key)
    if seq is None or seq.reach.g is not g:
        seq = _HEX_SEQS[key] = _HexSeq(fp, dl, self)
        _HEX_SEQS.move_to_end(key)
        while len(_HEX_SEQS) > _HEX_SEQS_KEPT:
            _HEX_SEQS.popitem(last=False)
    rec = seq.build(N)
    n_eff = len(rec["seed_ant_xy_px"])
    for x, y in rec["seed_ant_xy_px"]:
        self.add(float(x), float(y))
    self.seed_n = n_eff
    pub = {"N": N,
           "hex_scale": rec["hex_scale"],
           "hex_fill_sites": rec["hex_fill_sites"],
           "hex_added": rec["hex_added"],
           "hex_rule": rec["hex_rule"],
           "hex_cover_complete": rec["hex_cover_complete"],
           "reach_m": list(rec["reach_m"]),
           "seed_gap_pct": rec["seed_gap_pct"],
           "seed_ant_xy_px": [[float(x), float(y)] for x, y in rec["seed_ant_xy_px"]],
           "dl_dbm": dl,
           "grid_n": rec["grid_n"],
           "hist_bin_db": None,           # AR.2: no level histogram used
           "sub_lattice_step_px": None}   # AR.2: shapes on the full grid
    HEX[N] = pub
    _HEX_DL[(N, None if dl is None else round(float(dl), 2))] = pub


def hex_info_at(N, dl):
    """The hex build record for N at the given run DL (brief 14 AR.1/AR.6),
    mirroring nested_info_at: None when no engine call ran at that exact DL."""
    return _HEX_DL.get((max(1, int(N)),
                        None if dl is None else round(float(dl), 2)))


def hex_info(N):
    """The build info the last seed_hex call recorded for N (brief 14
    AR.6): hex_scale, hex_fill_sites, hex_added, reach_m in site order,
    seed_gap_pct, seed_ant_xy_px and the run DL; pmf.py reads it right
    after the port-DL engine run."""
    return HEX.get(max(1, int(N)))


def reset_hex_info():
    """Drop the recorded hex builds (tests call it so runs stay independent)."""
    HEX.clear()
    _HEX_DL.clear()


def clear_hex_caches():
    """Drop the recorded builds and the per-(fingerprint, DL) hex sequences
    (tests use this to force a rebuild). The shared shape memo is left for
    the brief 13 seed's fixtures."""
    HEX.clear()
    _HEX_DL.clear()
    _HEX_SEQS.clear()


def hex_cache_info():
    """The AR.2 cache settings this build used, for the run JSON and the
    report: the shapes are the brief 13 module memo (propagation shape does
    not depend on N), no level histogram is applied, and no sub-lattice is
    used, so the hex reach equals the nested reach it reuses."""
    return {"shape_memo": ("brief 13 _contrib_k1 shapes: module LRU keyed "
                           "(engine model, band, position); a shape does not "
                           "depend on N, so it is computed at most once per "
                           "grid point for the whole run"),
            "shape_memo_kept": _SHAPES_KEPT,
            "shapes_cached": len(_SHAPES),
            "reach_memo": "_NestedReach._reach per (grid index, N)",
            "hist_bin_db": None,
            "sub_lattice_step_px": None,
            "env_ROMTOOL_NESTED_SHAPES": os.environ.get("ROMTOOL_NESTED_SHAPES"),
            "env_ROMTOOL_HEX_SEQS": os.environ.get("ROMTOOL_HEX_SEQS")}


# ================================================================== brief 15
# Matt 2026-12-01: seed_greedy -- contiguous greedy placement, one remote at a
# time (brief 15 Part AV). Every antenna is scored with the engine's own
# field: the level at each planning-grid point on each band is the linear sum
# of each antenna's k = 1 shape (the brief 13 `_NestedReach._contrib_k1`,
# which calls `autoplace._contrib`) times the k factor of that antenna's
# per-antenna EIRP from `eirp_for_n` at the run DL, and a grid point is
# covered when every requirement on every band is met, the same test the
# brief 13 reach uses. One remote is opened at a time (a mark in the floor
# JSON, else the grid point farthest from the grid centroid -- the
# `seed_spread` start -- for remote 1; later remotes on the uncovered point
# nearest the covered area); its next antenna goes on the frontier point that
# raises the floor's min-band coverage the most; small swap passes fix local
# placement; close rules and the floor stop follow the brief. The full build
# is the run's design: one ordered list of antennas with a remote number on
# each, and pmf's row N is the first N antennas of that list (AV.9).
# Deterministic: no randomness; ties resolve to the lowest grid index, then
# the fixed neighbour/frontier order. Shapes come from the shared brief 13
# memo, so repeated evaluations only cost the field arithmetic.
#
# Judgment calls this brief records (for the review):
# - The port-cap close rule (AV.6b) is read under the zone-per-port model
#   brief 12 fixed (floors_per_remote = k*ports/R: one remote port feeds one
#   zone), so a seed remote IS one port's zone and closes when the next
#   antenna would put more than --max-ants-per-port antennas on its port.
#   Reading "antennas per remote over ports" with pmf's --ports as ports per
#   zone-port would let one zone grow to ports x cap antennas, which fails
#   the brief 12 row check (largest zone x k <= cap) at every large N.
# - The frontier of a remote (AV.3) is the free grid points that are not
#   covered by the floor yet and that touch (8-neighbour) a point the
#   remote's own antennas cover, so each remote grows one contiguous area
#   ("a remote covers one area with no gaps").
# - A remote closes at birth (its start antenna would break a close rule)
#   with zero antennas; the drop-and-stop rule then applies exactly as
#   written, except for remote 1, whose start antenna is kept with a
#   "kept_empty_guard" note, because the seed must never hand the engine an
#   empty layout.

GREEDY_OPTS = {}   # set once per run by pmf.py (brief 15 AV): {"marks": [...],
                   # "min_channel_dbm", "max_ants_per_port", "advance_pts",
                   # "cov", "ports"}
GREEDY_OUT = {}    # N -> the last greedy record published for that N (pmf reads it)
_GREEDY_DL = {}    # (N, run DL) -> that record, mirrors _INFO_DL and _HEX_DL
_GREEDY_BUILDS = OrderedDict()   # engine fingerprint -> the canonical build
_GREEDY_BUILDS_KEPT = max(4, int(os.environ.get("ROMTOOL_GREEDY_BUILDS", "8")))

# fixed 8-neighbour offset order (determinism: the first improving swap in
# this order wins, and neighbour lists are built in this order)
_GREEDY_NEI = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1),
               (1, -1), (1, 0), (1, 1))
_MARK_KEYS = ("riser", "idf", "mdf", "equipment_room")   # brief 15 AV.2 order


class _GreedyBuild(object):
    """One deterministic greedy build (brief 15 Part AV).

    Holds the brief 13 reach engine unchanged (shapes from `_contrib_k1`,
    per-antenna EIRP from the engine's `eirp_for_n` at the run DL), the
    ordered antenna list with each antenna's remote number, the per-remote
    records, and the per-N published records pmf reads."""

    def __init__(self, fp, dl, pl):
        self.fp, self.dl = fp, dl
        self.eng = _NestedReach(pl, fp)    # the brief 13 engine, reused unchanged
        eng = self.eng
        self.g = eng.g
        self.n_pts = eng.n_pts
        self.P = eng.P
        self.opts = dict(GREEDY_OPTS or {})
        self.minc = self.opts.get("min_channel_dbm")
        self.maxapp = self.opts.get("max_ants_per_port")
        self.advance = float(self.opts.get("advance_pts") or 5.0)
        self.cov_target = float(self.opts.get("cov") or 100.0)
        self.rems = []          # per remote: {"start", "ants", "close_rule", ...}
        self._S = []            # per remote, per band: linear-mW shape sum
        self._k = []            # per remote, per band: k factor of its EIRP
        self.order = []         # build order: {"idx", "remote", "gain", ...}
        self._occ = np.zeros(self.n_pts, dtype=bool)
        # cached state (invalidated on every change; recomputed lazily)
        self._F = None          # per band: full floor field (linear mW)
        self._cnts = None       # per band: covered count on the band's reqs
        self._masks = None      # per band: the band's covered mask
        self._cover = None      # all bands: the floor's covered mask
        self._score_v = None    # min-band share of grid points, percent
        self.stop_rule = None
        self.stop_note = None
        self.time_s = None
        self.build_len = 0
        self._pub_keys = []
        self._neighbours()

    # ------------------------------------------------------------ geometry
    def _neighbours(self):
        """The 8-neighbour index lattice: grid points only exist inside the
        outline, so a neighbour is a real grid point one lattice step away,
        listed in the fixed _GREEDY_NEI order."""
        g = self.eng.g
        xs = np.unique(np.asarray(g.xs, dtype=float))
        ys = np.unique(np.asarray(g.ys, dtype=float))
        xr = {round(float(v), 3): i for i, v in enumerate(xs)}
        yr = {round(float(v), 3): i for i, v in enumerate(ys)}
        rank = []
        for i in range(self.n_pts):
            rank.append((xr[round(float(self.P[i][0]), 3)],
                         yr[round(float(self.P[i][1]), 3)]))
        slot = {(xi, yi): i for i, (xi, yi) in enumerate(rank)}
        self._nbr = []
        for i, (xi, yi) in enumerate(rank):
            lst = []
            for dx, dy in _GREEDY_NEI:
                j = slot.get((xi + dx, yi + dy))
                if j is not None and j != i:
                    lst.append(j)
            self._nbr.append(lst)
        self._nb_arr = []
        for dx, dy in _GREEDY_NEI:
            arr = np.full(self.n_pts, -1, dtype=np.int64)
            has = np.zeros(self.n_pts, dtype=bool)
            for i, (px, py) in enumerate(rank):
                j = slot.get((px + dx, py + dy))
                if j is not None and j != i:
                    arr[i] = j
                    has[i] = True
            self._nb_arr.append((arr, has))

    def _index_near(self, x, y):
        """Index of the grid point nearest to (x, y) px, ties to the lowest
        index (AV.2: 'the grid point nearest to it')."""
        d2 = (self.P[:, 0] - float(x)) ** 2 + (self.P[:, 1] - float(y)) ** 2
        return int(np.lexsort((np.arange(self.n_pts), d2))[0])

    # ------------------------------------------------------------ coverage
    def _mask_of(self, fvals, bid):
        m = np.ones(self.n_pts, dtype=bool)
        scope = np.zeros(self.n_pts, dtype=bool)
        any_scoped = False
        for rq in self.eng.reqs_by_band[bid]:
            ok = fvals >= rq.thr_lin
            if rq.idx is not None:
                s = self.eng._scope_mask(rq)
                m &= ~s | ok             # outside the scope there is no requirement
                scope |= s
                any_scoped = True
            else:
                m &= ok
                scope[:] = True
                any_scoped = True
        if not any_scoped:
            return np.zeros(self.n_pts, dtype=bool)
        m &= scope
        return m

    def _k_of(self, n):
        """Per-band k factor for n antennas on one remote (brief 15 AV.1:
        eirp_for_n at the run DL, cached by the brief 13 engine)."""
        e = self.eng.eirps_for(n)
        return {bid: float(self.eng.bands[bid].k_lin(e[bid])) for bid in self.eng.band_ids}

    def _cnt_for(self, v, bid):
        """The covered count for one band's field values, the same count
        `_NestedReach.reach` and `_count` use. One requirement per band (the
        normal case) counts its meeting points directly; several requirements
        per band take the conjunction over all of them through the mask."""
        reqs = self.eng.reqs_by_band[bid]
        if len(reqs) == 1:
            rq = reqs[0]
            okm = v >= rq.thr_lin
            if rq.idx is not None:
                s = self.eng._scope_mask(rq)
                return int((okm & s).sum())
            return int(okm.sum())
        return int(self._mask_of(v, bid).sum())

    def _recompute(self):
        """Full field, per-band masks and counts, the floor's covered mask and
        the score, from every remote's shapes and current k factors."""
        F = {bid: np.zeros(self.n_pts, dtype=float) for bid in self.eng.band_ids}
        for j, r in enumerate(self.rems):
            if r.get("dropped") or not r["ants"]:
                continue
            k = self._k[j]
            S = self._S[j]
            for bid in self.eng.band_ids:
                F[bid] += k[bid] * S[bid]
        cnts = []
        masks = []
        cover = np.ones(self.n_pts, dtype=bool)
        for bid in self.eng.band_ids:
            mk = self._mask_of(F[bid], bid)
            masks.append(mk)
            cover &= mk
            cnts.append(int(mk.sum()))
        self._F, self._masks, self._cnts, self._cover = F, masks, cnts, cover
        self._score_v = 100.0 * (min(cnts) / self.n_pts) if self.n_pts else 0.0

    def state(self):
        if self._score_v is None:
            self._recompute()
        return self

    def score(self):
        self.state()
        return self._score_v

    def _score_with(self, j, extra=None, k_new=None):
        """Score of the field with remote j's k swapped to `k_new` and the
        extra per-band shape sums `extra` added to it (the candidate addition
        evaluation), without touching the cached state."""
        self.state()
        eng = self.eng
        ko = self._k[j]
        kn = ko if k_new is None else k_new
        S = self._S[j]
        out = None
        for bid in eng.band_ids:
            Sb = S[bid]
            ko_b = float(ko.get(bid, 0.0))
            kn_b = float(kn.get(bid, 0.0))
            v = self._F[bid] + (kn_b - ko_b) * Sb
            if extra is not None:
                v = v + kn_b * extra[bid]
            cnt = self._cnt_for(v, bid)
            if out is None or cnt < out:
                out = cnt
        return 100.0 * (out / self.n_pts) if self.n_pts else 0.0

    def _remote_cover(self, j):
        """The mask the remote's own antennas cover on every band (its own
        field, requirements folded in); cached on the remote."""
        r = self.rems[j]
        c = r.get("cover")
        if c is None:
            eng = self.eng
            k = self._k[j]
            S = self._S[j]
            c = np.ones(self.n_pts, dtype=bool)
            empty = not r["ants"]
            for bid in eng.band_ids:
                if empty:
                    f = np.zeros(self.n_pts, dtype=float)
                else:
                    f = k[bid] * S[bid]
                c &= self._mask_of(f, bid)
                if empty:
                    c[:] = False
                    break
            r["cover"] = c
        return c

    def _drop_cover(self, j):
        """Drop the remote's cached cover mask (it changes with its antennas)."""
        self.rems[j]["cover"] = None

    # -------------------------------------------------------------- builds
    def build(self, n_target=None):
        """The deterministic greedy build to the floor stop (or `n_target`
        antennas, used by the prefix tests). Returns the build record."""
        if self.n_pts == 0:
            self.stop_rule = "empty_grid"
            self.build_len = 0
            return self.design_record()
        t0 = time.perf_counter()
        self._recompute()
        self.stop_rule = None
        self.stop_note = None
        while True:
            if self.score() >= self.cov_target - 1e-9:
                if self.rems and self.rems[-1].get("close_rule") is None:
                    self.rems[-1]["close_rule"] = "cov_reached"
                self.stop_rule = "cov"
                break
            if n_target is not None and len(self.order) >= n_target:
                self.stop_rule = "n_target"
                break
            if (self.rems and self.rems[-1].get("close_rule") is None
                    and not self.rems[-1].get("dropped")):
                j = len(self.rems) - 1        # the remote is still open
            else:
                j = self._open_remote()
                if j is None:
                    self.stop_rule = "cover_complete"
                    break
            r = self.rems[j]
            n_r = len(r["ants"])
            if n_r == 0:
                gain = self._gain_add(j, r["start"])
                rule = self._close_rule(1, gain)
                if rule is not None:
                    if j == 0:
                        # the seed never returns an empty layout: remote 1
                        # keeps its start antenna even when a close rule
                        # fires at birth
                        self._add(j, r["start"], gain, note="kept_empty_guard")
                        r["start_kept"] = True
                        self._swap_rounds(j)
                    r["close_rule"] = rule
                    self._after_close(j)
                    if self.stop_rule:
                        break
                    continue
                self._add(j, r["start"], gain)
            else:
                cand, gain = self._best_frontier(j)
                rule = self._close_rule(n_r + 1,
                                        None if cand is None else gain)
                if rule is not None:
                    r["close_rule"] = rule
                    self._after_close(j)
                    if self.stop_rule:
                        break
                    continue
                self._add(j, cand, gain)
            self._swap_rounds(j)
        self.time_s = round(time.perf_counter() - t0, 3)
        self.build_len = len(self.order)
        return self.design_record()

    def _open_remote(self):
        """Open the next remote on its start point (brief 15 AV.2/AV.7).
        Returns the remote index, or None when the floor has no uncovered
        free point left (everything is covered but the target is not met;
        guarded anyway)."""
        j = len(self.rems)
        pick = self._next_start(j)
        if pick is None:
            return None
        idx, origin = pick
        r = {"start": int(idx), "ants": [], "close_rule": None,
             "origin": origin, "start_xy_px": [float(self.P[idx][0]),
                                               float(self.P[idx][1])],
             "opened_score": self.score(), "total_gain": 0.0,
             "moves": 0, "keeps": 0}
        self.rems.append(r)
        self._S.append({bid: np.zeros(self.n_pts, dtype=float)
                        for bid in self.eng.band_ids})
        self._k.append({})
        return j

    def _next_start(self, j):
        """The start point of remote j (grid index, origin string)."""
        eng = self.eng
        if j == 0:
            for mk in (self.opts.get("marks") or []):
                key = mk[0] if isinstance(mk, (list, tuple)) else mk
                xy = mk[1:3] if isinstance(mk, (list, tuple)) and len(mk) >= 3 else None
                if not key or xy is None:
                    continue
                idx = self._index_near(xy[0], xy[1])
                return idx, "mark:%s" % key
            c = self.P.mean(axis=0)
            d2 = (self.P[:, 0] - c[0]) ** 2 + (self.P[:, 1] - c[1]) ** 2
            first = int(d2.argmax())          # ties break to the lowest index
            return first, "farthest_from_centroid"
        self.state()
        cov = self._cover
        unc = np.flatnonzero(~cov)
        if unc.size == 0:
            return None
        cov_idx = np.flatnonzero(cov)
        d2 = np.full(self.n_pts, np.inf)
        for a in range(0, cov_idx.size, 256):
            pc = self.P[cov_idx[a:a + 256]]
            v = ((self.P[:, 0][:, None] - pc[None, :, 0]) ** 2
                 + (self.P[:, 1][:, None] - pc[None, :, 1]) ** 2).min(axis=1)
            np.minimum(d2, v, out=d2)
        o = np.lexsort((unc, d2[unc]))[0]
        return int(unc[int(o)]), "nearest_uncovered"

    def _frontier(self, j):
        """The frontier of remote j (AV.3): free grid points that are not
        covered by the floor yet and that touch (8-neighbour) a point the
        remote's own antennas cover."""
        self.state()
        cov_r = self._remote_cover(j)
        free_unc = (~self._cover) & (~self._occ)
        dil = np.zeros(self.n_pts, dtype=bool)
        for arr, has in self._nb_arr:
            if not arr.any():
                continue
            sel = has & (arr >= 0)
            dil[sel] |= cov_r[arr[sel]]
        return np.flatnonzero(free_unc & dil)

    def _ant_shapes(self, idx):
        """Per band: the k = 1 shape of one antenna at grid index idx (the
        brief 13 memo; float64 copies for the field sums)."""
        eng = self.eng
        x, y = float(self.P[idx][0]), float(self.P[idx][1])
        return {bid: np.asarray(eng._contrib_k1(eng.bands[bid], x, y),
                                dtype=float) for bid in eng.band_ids}

    def _gain_add(self, j, idx):
        """Floor coverage (min-band share) with one more antenna on remote j
        at grid index idx, every antenna on it at eirp_for_n(n_r + 1), minus
        the current score (brief 15 AV.4)."""
        n_r = len(self.rems[j]["ants"])
        k_new = self._k_of(n_r + 1)
        extra = self._ant_shapes(idx)
        return self._score_with(j, extra=extra, k_new=k_new) - self.score()

    def _best_frontier(self, j):
        """The frontier point of remote j that raises floor coverage the most
        with one more antenna on it; ties to the point nearest the remote's
        antenna centroid, then to the lowest grid index (AV.4). Returns
        (grid index, gain); (None, None) with no frontier point."""
        r = self.rems[j]
        fr = self._frontier(j)
        if fr.size == 0:
            return None, None
        n_r = len(r["ants"])
        k_new = self._k_of(n_r + 1)
        ants = np.asarray([self.P[i] for i in r["ants"]], dtype=float)
        cx, cy = ants[:, 0].mean(), ants[:, 1].mean()
        best = None
        for idx in fr:
            gain = self._gain_add(j, int(idx))
            d2c = (float(self.P[idx][0]) - cx) ** 2 + (float(self.P[idx][1]) - cy) ** 2
            key = (-gain, d2c, int(idx))
            if best is None or key < best[0]:
                best = (key, int(idx), gain)
        return best[1], best[2]

    def _close_rule(self, n_after, gain):
        """The close rule the next antenna would fire (AV.6), or None when
        the addition is allowed. Order: channel minimum, port cap, no
        frontier, knee."""
        if self.minc is not None:
            e = self.eng.eirps_for(n_after)
            worst = min(float(e[bid]) for bid in self.eng.band_ids)
            if worst < float(self.minc) - 1e-9:
                return "channel"
        if self.maxapp is not None and n_after > int(self.maxapp):
            return "port_cap"
        if gain is None:
            return "no_frontier"
        if gain < self.advance - 1e-9:
            return "knee"
        return None

    def _add(self, j, idx, gain, note=None):
        """One antenna on remote j at grid index idx (in build order)."""
        eng = self.eng
        r = self.rems[j]
        # the frontier measurement happens before the mutation: how many of
        # the new antenna's 8 neighbours the remote's own antennas already
        # covered (0 for a remote's first antenna, whose cover is empty)
        front = None
        if r["ants"]:
            cov_r = self._remote_cover(j)
            front = int(sum(1 for nb in self._nbr[int(idx)] if cov_r[nb]))
        shapes = self._ant_shapes(int(idx))
        S = self._S[j]
        for bid in eng.band_ids:
            S[bid] += shapes[bid]
        r["ants"].append(int(idx))
        self._occ[int(idx)] = True
        self._k[j] = self._k_of(len(r["ants"]))
        ent = {"idx": int(idx), "placed_idx": int(idx), "remote": j + 1,
               "frontier_nbrs": front,
               "gain": round(float(gain), 4) if gain is not None else None,
               "score": round(self.score(), 4)}
        if note:
            ent["note"] = note
        self.order.append(ent)
        if gain is not None:
            r["total_gain"] = round(self.score() - r["opened_score"], 4)
        r["cover"] = None
        self._F = self._cnts = self._masks = self._cover = self._score_v = None

    def _move(self, j, pslot, nb):
        """Slot pslot's antenna of remote j moves to grid index nb (a swap
        pass move; AV.5). The count n_r is unchanged, so its EIRP is too."""
        eng = self.eng
        r = self.rems[j]
        a_idx = int(r["ants"][pslot])
        old = self._ant_shapes(a_idx)
        new = self._ant_shapes(int(nb))
        S = self._S[j]
        for bid in eng.band_ids:
            S[bid] += new[bid] - old[bid]
        r["ants"][pslot] = int(nb)
        self._occ[a_idx] = False
        self._occ[int(nb)] = True
        for e in self.order:
            if e["remote"] == j + 1 and e["idx"] == a_idx:
                e["idx"] = int(nb)
                e["moved_from"] = a_idx
                break
        r["moves"] = int(r.get("moves", 0)) + 1
        r["total_gain"] = round(self.score() - r["opened_score"], 4)
        r.pop("cover", None)
        self._F = self._cnts = self._masks = self._cover = self._score_v = None

    def _score_with_move(self, j, pslot, nb):
        """Score with slot pslot's antenna moved to nb (no state change)."""
        a_idx = int(self.rems[j]["ants"][pslot])
        old = self._ant_shapes(a_idx)
        new = self._ant_shapes(int(nb))
        self.state()
        eng = self.eng
        k = self._k[j]
        out = None
        for bid in eng.band_ids:
            v = self._F[bid] + k[bid] * (new[bid] - old[bid])
            cnt = self._cnt_for(v, bid)
            if out is None or cnt < out:
                out = cnt
        return 100.0 * (out / self.n_pts) if self.n_pts else 0.0

    def _swap_rounds(self, j):
        """At most 2 rounds (brief 15 AV.5): try moving each antenna of the
        open remote to each of its 8 neighbour grid points that is free and
        covered by that remote; keep a move only when floor coverage rises.
        Returns the number of moves."""
        r = self.rems[j]
        total = 0
        for _round in range(2):
            any_move = False
            n_ants = len(r["ants"])
            for pslot in range(n_ants):
                a_idx = int(r["ants"][pslot])
                cov_r = self._remote_cover(j)
                for nb in self._nbr[a_idx]:
                    if self._occ[nb] or not cov_r[nb]:
                        continue
                    if self._score_with_move(j, pslot, nb) > self.score() + 1e-12:
                        self._move(j, pslot, nb)
                        self.state()
                        total += 1
                        any_move = True
                        break
            if not any_move:
                break
        return total

    def _after_close(self, j):
        """The floor's stop test on a freshly closed remote (brief 15 AV.8):
        when the remote added less than --advance-pts points in total, it is
        dropped from the layout and the floor stops ('advance'); remote 1 is
        never dropped (the seed never returns an empty layout)."""
        r = self.rems[j]
        total = self.score() - r["opened_score"]
        r["total_gain"] = round(total, 4)
        if total < self.advance - 1e-9:
            if j >= 1:
                self._drop_remote(j)
            else:
                self.stop_note = "remote_1_kept"
            self.stop_rule = "advance"

    def _drop_remote(self, j):
        """Remove the remote's antennas from the layout (brief 15 AV.8)."""
        r = self.rems[j]
        for a_idx in r["ants"]:
            self._occ[a_idx] = False
        r["dropped"] = True
        self.order = [e for e in self.order if e["remote"] != j + 1]
        self._S[j] = {bid: np.zeros(self.n_pts, dtype=float)
                      for bid in self.eng.band_ids}
        self._k[j] = {}
        r["ants"] = []
        r["cover"] = None
        self._F = self._cnts = self._masks = self._cover = self._score_v = None

    # ------------------------------------------------------------- records
    def _prefix_state(self, n):
        """Field, masks and counts for the first n antennas of the layout at
        their final positions, with each remote at its prefix antenna count
        (pmf's row N reads this; AV.9)."""
        n = max(0, min(int(n), len(self.order)))
        rem_of = [e["remote"] for e in self.order[:n]]
        rem_ids = sorted(set(rem_of))
        counts = {rid: rem_of.count(rid) for rid in rem_ids}
        F = {bid: np.zeros(self.n_pts, dtype=float) for bid in self.eng.band_ids}
        for rid in rem_ids:
            j = rid - 1
            r = self.rems[j]
            c = counts[rid]
            k = self._k_of(c)
            take = r["ants"][:c]
            for bid in self.eng.band_ids:
                if take:
                    acc = np.zeros(self.n_pts, dtype=float)
                    for a_idx in take:
                        acc += self._ant_shapes(a_idx)[bid]
                    F[bid] += k[bid] * acc
        cnts = []
        masks = []
        cover = np.ones(self.n_pts, dtype=bool)
        for bid in self.eng.band_ids:
            mk = self._mask_of(F[bid], bid)
            masks.append(mk)
            cover &= mk
            cnts.append(int(mk.sum()))
        return rem_of, counts, masks, cnts, cover

    def record_for(self, n):
        """The published per-N record (brief 15 AV.9/AZ): the prefix's remote
        structure, its predicted coverage, and the covered grid indexes."""
        n = max(1, int(n))
        n_eff = min(n, len(self.order)) if self.order else 0
        rem_of, counts, masks, cnts, cover = self._prefix_state(n_eff)
        rem = [{"r": rid, "count": counts[rid],
                "start_index": self.rems[rid - 1]["start"]}
               for rid in sorted(counts)]
        rec = {
            "N": n, "beyond_build": n_eff < n,
            "build_len": len(self.order),
            "r": len(rem),
            "ant_remotes": list(rem_of),
            "remotes": rem,
            "seed_pred_cov_pct": round(100.0 * (min(cnts) / self.n_pts)
                                       if self.n_pts and cnts else 0.0, 2),
            "seed_pred_cov_by_band": {bid: round(100.0 * (int(mk.sum())
                                                            / self.n_pts), 2)
                                      for bid, mk in zip(self.eng.band_ids, masks)},
            "strict_cov_pct": round(100.0 * int((cover).sum()) / self.n_pts, 2),
            "seed_ant_xy_px": [[float(self.P[e["idx"]][0]),
                                float(self.P[e["idx"]][1])]
                               for e in self.order[:n_eff]],
            "ant_indices": [e["idx"] for e in self.order[:n_eff]],
            "cover_idx": sorted(int(i) for i in np.flatnonzero(cover)),
            "dl_dbm": self.dl,
            "grid_n": self.n_pts,
            "stop_rule": self.stop_rule,
        }
        return rec

    def design_record(self):
        """The full build's design record (brief 15 AZ: remotes close rules,
        the floor stop rule, the coverage, the trace)."""
        state = self.state()
        rem = []
        for j, r in enumerate(self.rems):
            if r.get("dropped"):
                rem.append({"r": j + 1, "origin": r.get("origin"),
                            "dropped": True, "close_rule": r.get("close_rule"),
                            "ant_count": 0,
                            "total_gain": r.get("total_gain")})
                continue
            cov_r = self._remote_cover(j)
            rem.append({
                "r": j + 1, "origin": r.get("origin"),
                "start_index": r["start"],
                "start_xy_px": list(r["start_xy_px"]),
                "ant_count": len(r["ants"]),
                "ant_indices": [int(a) for a in r["ants"]],
                "ant_xy_px": [[float(self.P[a][0]), float(self.P[a][1])]
                              for a in r["ants"]],
                "close_rule": r.get("close_rule"),
                "total_gain": r.get("total_gain"),
                "opened_score": round(r["opened_score"], 4),
                "start_kept": bool(r.get("start_kept")),
                "moves": int(r.get("moves", 0)),
                "cover_idx": sorted(int(i) for i in np.flatnonzero(cov_r)),
            })
        covd = {bid: round(100.0 * (int(mk.sum()) / self.n_pts), 2)
                for bid, mk in zip(self.eng.band_ids, state._masks)}
        return {
            "build_dl_dbm": self.dl,
            "n_antennas": len(self.order),
            "n_remotes": sum(1 for r in self.rems
                             if not r.get("dropped") and r["ants"]),
            "stop_rule": self.stop_rule,
            "stop_note": self.stop_note,
            "cov_target": self.cov_target,
            "coverage_pct": round(state._score_v, 2) if state._score_v is not None else None,
            "coverage_by_band": covd,
            "strict_cov_pct": round(100.0 * int(state._cover.sum())
                                    / self.n_pts, 2) if state._cover is not None else None,
            "remotes": rem,
            "order": self.order,
            "positions_px": [[float(self.P[e["idx"]][0]),
                              float(self.P[e["idx"]][1])] for e in self.order],
            "ant_remotes": [e["remote"] for e in self.order],
            "advance_pts": self.advance,
            "min_channel_dbm": self.minc,
            "max_ants_per_port": self.maxapp,
            "readings": {"port_cap": "zone-per-port (one port feeds one zone: "
                                     "the close rule fires when the next "
                                     "antenna would exceed "
                                     "--max-ants-per-port on the zone's port)"},
            "time_s": self.time_s,
        }

    def publish(self):
        """Fill GREEDY_OUT for every N the build covers, plus the design-N
        record beyond the build."""
        self.design = self.design_record()
        for N in range(1, max(1, len(self.order)) + 1):
            rec = self.record_for(N)
            GREEDY_OUT[N] = rec
            self._pub_keys.append(N)
            _GREEDY_DL[(N, None if self.dl is None
                        else round(float(self.dl), 2))] = rec


def seed_greedy(self):
    """N antennas in the contiguous greedy build (brief 15 Part AV, Matt
    2026-12-01). One canonical build per engine fingerprint: the first call
    in a pmf run (always at the port DL: the coverage run opens at the port)
    builds the design to the floor stop; every later call, at any DL, places
    the first N antennas of that list. Deterministic; no randomness."""
    g = self.grid
    N = max(1, int(NE[0]))
    if g.n == 0:
        self.seed_n = 0
        return
    if getattr(self, "eirp_for_n", None) is None:
        raise AutoplaceError(
            "seed_greedy cannot reach the run DL or the engine model: its "
            "field needs the per-antenna planning EIRP at the run DL for n "
            "antennas on the remote, which the engine gives only through a "
            "chain solve per antenna count, and the run DL itself. "
            "autoplace_floor must attach eirp_for_n, nested_dl_dbm and "
            "nested_fp to the planner before seed_greedy runs.")
    gk = (g.step, g.n, min(g.xs), max(g.xs), min(g.ys), max(g.ys))
    fp = getattr(self, "nested_fp", None) or ("gk:%s" % (repr(gk),))
    dl = getattr(self, "nested_dl_dbm", None)
    b = _GREEDY_BUILDS.get(fp)
    if b is None or b.eng.g is not g:
        try:
            b = _GreedyBuild(fp, dl, self)
            b.build()
        except BaseException:
            _GREEDY_BUILDS.pop(fp, None)
            raise
        b.publish()
        _GREEDY_BUILDS[fp] = b
        _GREEDY_BUILDS.move_to_end(fp)
        while len(_GREEDY_BUILDS) > _GREEDY_BUILDS_KEPT:
            _GREEDY_BUILDS.popitem(last=False)
    n_eff = min(N, b.build_len) if b.build_len else 0
    for x, y in b.design["positions_px"][:n_eff]:
        self.add(float(x), float(y))
    self.seed_n = n_eff


def greedy_canon():
    """The canonical greedy build of this process (the last one built), or
    None before any build exists."""
    for b in reversed(list(_GREEDY_BUILDS.values())):
        return b
    return None


def greedy_R(N):
    """The remote count of layout N (brief 15 AV.9): the number of remotes
    among the first N antennas of the canonical build; 1 before any build
    exists (the bootstrap row of a pmf run, whose first call builds the
    design)."""
    b = greedy_canon()
    if b is None or not b.build_len:
        return 1
    n = max(1, int(N))
    n_eff = min(n, b.build_len)
    rem = {e["remote"] for e in b.order[:n_eff]}
    return len(rem) if rem else 1


def greedy_info(N):
    """The greedy record for N (brief 15 AV.9/Part AZ); pmf.py reads it right
    after the port-DL engine run. Rows beyond the build read the design's own
    record, flagged with beyond_build."""
    n = max(1, int(N))
    rec = GREEDY_OUT.get(n)
    if rec is not None:
        return rec
    b = greedy_canon()
    if b is not None and b.build_len:
        return b.record_for(n)
    return None


def greedy_design_record():
    """The canonical build's design record (one per run: the run JSON's
    greedy_build), or None before any build exists."""
    b = greedy_canon()
    return b.design if b is not None and getattr(b, "design", None) else None


def reset_greedy_info():
    """Drop the recorded greedy builds (tests call it so runs stay
    independent)."""
    GREEDY_OUT.clear()
    _GREEDY_DL.clear()
    GREEDY_OPTS.clear()


def clear_greedy_caches():
    """Drop the recorded builds and the per-fingerprint build cache (tests
    use this to force a rebuild; the shared shape memo is left, like the hex
    seed's helper)."""
    reset_greedy_info()
    _GREEDY_BUILDS.clear()


def greedy_cache_info():
    """The brief 15 cache settings for the run JSON: the shapes are the brief
    13 module memo, the field arithmetic rebuilds per step, and one canonical
    build lives per engine fingerprint."""
    return {"shape_memo": ("brief 13 _contrib_k1 shapes: module LRU keyed "
                           "(engine model, band, position); a shape does not "
                           "depend on N or the remote, so it is computed at "
                           "most once per grid point for the whole run"),
            "shape_memo_kept": _SHAPES_KEPT,
            "shapes_cached": len(_SHAPES),
            "build_memo": "one canonical build per engine fingerprint "
                          "(design built once per run; rows read prefixes)",
            "builds_cached": len(_GREEDY_BUILDS),
            "env_ROMTOOL_GREEDY_BUILDS": os.environ.get("ROMTOOL_GREEDY_BUILDS")}


# ================================================================== brief 16
# Matt 2026-12-01: seed_overlap -- overlap-target placement, port by port
# (brief 16 Part BA). Every antenna's map on each band is the cached k = 1
# shape at its grid point (the brief 13 `_NestedReach._contrib_k1`, which
# calls `autoplace._contrib`) shifted by the EIRP of the WEAKEST antenna on
# the port for the port's current antenna count (the brief 16 Part BB.2
# engine hook `eirp_weakest_for_n`); a grid point is in an antenna's passing
# area when that antenna alone meets every requirement on the worst band (the
# same test the brief 13 reach uses). A pair's overlap is the shared passing
# area divided by the smaller of the two passing areas (BA.3). A port's next
# antenna goes on the free grid point whose largest overlap with any placed
# antenna is closest to --overlap-target without going over it and that
# overlaps at least one antenna on its own port (BA.5); the first port's
# antenna sits on a floor mark or on the grid point whose single map at one
# antenna per port covers the most (BA.4); every other port opens on the free
# grid point nearest the covered area that meets the same overlap rule
# against all placed antennas (BA.8). When a port goes n -> n + 1, every
# antenna on it loses EIRP, so its antennas are rebuilt in their order at the
# new EIRP with its first kept fixed (BA.6). A port closes at the first of
# the union peak, the port cap, the channel minimum (checked at the
# weakest-EIRP hook, per operator, as pmf checks it) and the floor's
# --min-sqft-per-ant area rule (BA.7), and the floor stops at --cov on the
# seed's union or when no free grid point meets the overlap rule (BA.9).
# Ports group into remotes of --ports each (BA.8). pmf reads the state after
# each placement (BA.10), passes the port assignment to the engine as the
# request key antenna_zones (brief 16 Part BB), and stops its rows at the
# build length; the seed caps the planner at its own count so fill() never
# adds antennas.
#
# Judgment calls this brief records (for the review):
# - The floor stop's "seed's union" (BA.2, "(min band)") is read as the min
#   band's share of the union of the per-band maps: the measure pmf's own
#   min-band coverage column is on, and the strict lower bound the engine can
#   fall back to. The union of the per-antenna worst-band passing areas (the
#   literal BA.2 wording) is recorded beside it in every state record.
# - The close rules are checked in the order port cap, channel minimum, the
#   area rule, then the peak, because the peak needs the n + 1 rebuild
#   experiment while the first three forbid the addition outright.
# - An open port with no legal step-5 candidate at all (nothing free is at or
#   under the target overlap with the placed antennas) closes with rule
#   "no_candidate" (the brief's four close rules do not name this case); a
#   port whose START antenna is closed at birth stops the floor with rule
#   "port_at_birth:<rule>", except port 1, which keeps its start antenna with
#   a kept_empty_guard note like brief 15's empty-remote guard.
# - The union peak comparison "no larger than" is exact on the integer grid
#   counts: a rebuild that leaves the port's union count unchanged closes the
#   port at the peak, which is the brief's "fill a port until its coverage
#   stops growing".
# - --overlap-target's default (0.1333) lives in pmf's CLI default and in the
#   run JSON (with the ref) because config/default.json is out of scope for
#   this brief.

OVERLAP_TARGET_DEFAULT = 0.1333   # brief 16 BA.3 (Matt 2026-12-01, starting value, to be fitted)

OVERLAP_OPTS = {}   # set once per run by pmf.py (brief 16 BA): {"marks": [...],
                    # "min_channel_dbm", "max_ants_per_port", "min_sqft_per_ant",
                    # "overlap_target", "cov", "ports", "overlap_target_ref"}
OVERLAP_OUT = {}    # N -> the last overlap record published for that N (pmf reads it)
_OVERLAP_DL = {}    # (N, run DL) -> that record, mirrors _GREEDY_DL
_OVERLAP_BUILDS = OrderedDict()   # engine fingerprint -> the canonical build
_OVERLAP_BUILDS_KEPT = max(4, int(os.environ.get("ROMTOOL_OVERLAP_BUILDS", "8")))


class _OverlapReach(_NestedReach):
    """The brief 13 reach engine with the EIRP source swapped to the brief 16
    Part BB.2 weakest-antenna hook: every map is shifted by the EIRP of the
    WEAKEST antenna on the port for the port's antenna count (brief 16 BA.1),
    not the p25 `eirp_for_n` returns. `_NestedReach` itself is unchanged; the
    shapes, scopes and outline handling are inherited."""

    def __init__(self, pl, fp=None):
        super().__init__(pl, fp)
        self.eirp_weakest_for_n = getattr(pl, "eirp_weakest_for_n", None)
        # brief 19 Part FB.1 (Matt 2026-12-02): the seed's-own-positions EIRP
        # hook, read only by --port-eirp positions (_OverlapBuild._try_grow_
        # positions); None leaves --port-eirp stub exactly as it was.
        self.eirp_weakest_for_positions = getattr(pl, "eirp_weakest_for_positions", None)

    def eirps_for(self, n):
        """Per-band EIRP (dBm) of the weakest antenna for n antennas on the
        port, from the engine's brief 16 Part BB.2 hook."""
        e = self._eirps.get(n)
        if e is None:
            if self.eirp_weakest_for_n is None:
                raise AutoplaceError(
                    "seed_overlap cannot reach the run DL or the engine model: its "
                    "maps need the EIRP of the WEAKEST antenna (dBm) per band for n "
                    "antennas on the port, which the engine gives only through a "
                    "chain solve per antenna count, and the run DL itself. "
                    "autoplace_floor must attach eirp_weakest_for_n, nested_dl_dbm "
                    "and nested_fp to the planner before seed_overlap runs.")
            e = self._eirps[n] = {bid: float(v) for bid, v in
                                  (self.eirp_weakest_for_n(n, self.dl) or {}).items()}
        return e


def _overlap_sqft(outline, ppm, xs, ys):
    """Floor area in sq ft from the outline polygon (shoelace), the canvas
    bbox when there is no outline (the same basis pmf's _outline_sqft uses)."""
    if outline and len(outline) >= 3:
        o = [(float(q[0]), float(q[1])) for q in outline]
        a2 = abs(sum(o[i][0] * o[i - 1][1] - o[i - 1][0] * o[i][1]
                     for i in range(len(o))))
        return a2 / 2.0 / (float(ppm) ** 2) * 10.7639
    return float(max(xs) - min(xs)) * float(max(ys) - min(ys)) / (
        float(ppm) ** 2) * 10.7639


class _OverlapBuild(object):
    """One deterministic overlap build (brief 16 Part BA).

    Holds the brief 13 reach engine (EIRP source swapped to the weakest
    hook), the per-port structure with close rules and peak sizes, the
    per-placement state records pmf's rows read, and the Manhattan quantity
    estimates of Part BC. Quantities only: no price anywhere."""

    def __init__(self, fp, dl, pl):
        self.fp, self.dl = fp, dl
        self.eng = _OverlapReach(pl, fp)
        eng = self.eng
        self.g = eng.g
        self.n_pts = eng.n_pts
        self.P = eng.P
        self.ppm = eng.ppm
        self.opts = dict(OVERLAP_OPTS or {})
        self.target = float(self.opts.get("overlap_target", OVERLAP_TARGET_DEFAULT))
        self.target_ref = (self.opts.get("overlap_target_ref")
                           or "Matt 2026-12-01, starting value, to be fitted")
        self.minc = self.opts.get("min_channel_dbm")
        self.maxapp = self.opts.get("max_ants_per_port")
        self.minsq = self.opts.get("min_sqft_per_ant")
        self.cov_target = float(self.opts.get("cov") or 100.0)
        self.ports_per_remote = max(1, int(self.opts.get("ports") or 1))
        self.marks = self.opts.get("marks") or []
        # brief 19 Part FB.2 (Matt 2026-12-02): --port-eirp {stub,positions},
        # default stub so every existing byte reference stays the same.
        self.port_eirp_mode = self.opts.get("port_eirp") or "stub"
        self.port_eirp_tol_db = float(self.opts.get("port_eirp_tol_db")
                                      if self.opts.get("port_eirp_tol_db") is not None
                                      else 0.1)
        self.port_eirp_rounds = {}   # port num -> list of per-round records (FB.2)
        self.sqft = _overlap_sqft(eng.outline, self.ppm, eng.g.xs, eng.g.ys)
        self.pl0 = pl           # the planner handle of the build (checks and
                                # off-engine checkers re-build mask matrices)
        self.ports = []          # per port, open order
        self.step = 0
        self.states = []         # one record per accepted placement
        self._band_mat = {}      # band id -> (n_pts, n_pts) float32 k = 1 shapes
        self._masks = {}         # (band id, n) -> bool level-mask matrix
        self._pass = {}          # (idx, n) -> (worst band id, mask row view, count)
        self._cnt1 = None        # worst-band meeting count per grid point at size 1
        self.stop_rule = None
        self.stop_note = None
        self.time_s = None
        self.build_len = 0
        self.design = None

    # ------------------------------------------------------------ engine mats
    def _assemble(self, bid=None):
        """Per band: every grid point's k = 1 shape as one float32 matrix
        (the brief 13 memo supplies the shapes; no path loss copied). With
        `bid` only that band is assembled (the checkers assemble lazily)."""
        eng = self.eng
        for b_id in ([bid] if bid is not None else list(eng.band_ids)):
            if b_id in self._band_mat:
                continue
            b = eng.bands[b_id]
            rows = np.empty((self.n_pts, self.n_pts), dtype=np.float32)
            for i in range(self.n_pts):
                rows[i] = eng._contrib_k1(
                    b, float(self.P[i][0]), float(self.P[i][1]))
            self._band_mat[b_id] = rows

    def _checker(self):
        """A twin build on the same planner handle, for off-engine checks:
        the canonical build clears its mask matrices when it finishes, and a
        checker re-assembles them on demand (nothing is ever committed)."""
        return _OverlapBuild(self.fp, self.dl, self.pl0)

    def _eirps_for_key(self, n):
        """brief 19 Part FB.2: per-band EIRP for a port-size key `n`, which is
        either the stub-mode int port size (delegates to eng.eirps_for(n),
        unchanged) or a positions-mode EIRP key built by _eirp_key (a
        pre-solved per-band EIRP dict, bypassing the stub chain)."""
        if isinstance(n, tuple) and n and n[0] == "eirp":
            return dict(n[1])
        return self.eng.eirps_for(n)

    @staticmethod
    def _eirp_key(eirp_dbm):
        """A hashable mask/pass-cache key for a solved per-band EIRP dict
        (brief 19 Part FB.2)."""
        return ("eirp", tuple(sorted((bid, round(float(v), 6))
                                     for bid, v in eirp_dbm.items())))

    def _mask_mat(self, bid, n):
        """Bool (n_pts, n_pts): row i is the band's meeting mask for an
        antenna at grid point i when the port feeds n antennas: the k = 1
        shape at the band's shape threshold thr_lin / k(eirp_weakest(n)),
        folded with the requirement scopes exactly like _mask_of. `n` is the
        stub-mode port size (int, unchanged) or a positions-mode EIRP key
        (brief 19 Part FB.2); either way it is just a cache key here."""
        key = (bid, n)
        m = self._masks.get(key)
        if m is None:
            eng = self.eng
            self._assemble(bid)
            b = eng.bands[bid]
            k = float(b.k_lin(self._eirps_for_key(n)[bid]))
            scope_all = np.zeros(self.n_pts, dtype=bool)
            m = None
            for rq in eng.reqs_by_band[bid]:
                shape_thr = float(rq.thr_lin) / k
                row = self._band_mat[bid] >= shape_thr
                if rq.idx is not None:
                    s = eng._scope_mask(rq)
                    row = (~s)[None, :] | row
                    scope_all = scope_all | s
                else:
                    scope_all[:] = True
                m = row if m is None else (m & row)
            if m is None:
                m = np.zeros((self.n_pts, self.n_pts), dtype=bool)
            m &= scope_all[None, :]
            self._masks[key] = m
        return m

    def _pass_of(self, idx, n):
        """Per-antenna passing area at grid index idx for port size n: the
        worst band's mask row (the smallest meeting count, ties to the first
        band of the run's band order, the same test _NestedReach.reach uses),
        with the count. `n` is the stub-mode int port size or a positions-mode
        EIRP key (brief 19 Part FB.2, see _mask_mat)."""
        key = (int(idx), n)
        got = self._pass.get(key)
        if got is None:
            cnts = [int(self._mask_mat(bid, n)[idx].sum())
                    for bid in self.eng.band_ids]
            bi = int(np.argmin(np.asarray(cnts, dtype=np.int64)))
            bid = self.eng.band_ids[bi]
            got = self._pass[key] = (bid, self._mask_mat(bid, n)[idx], cnts[bi])
        return got

    def _cnt_at_1(self):
        """Worst-band meeting count per grid point at one antenna per port
        (BA.4's single-map coverage, computed once per build)."""
        if self._cnt1 is None:
            cnts = [self._pass_of(i, 1)[2] for i in range(self.n_pts)]
            self._cnt1 = np.asarray(cnts, dtype=np.int64)
        return self._cnt1

    # ------------------------------------------------------------- pair math
    def _pass_stack(self, sized_indices):
        """sized_indices: iterable of (idx, n). Returns the passing mask rows
        (m, n_pts) bool and the counts (m,)."""
        ent = list(sized_indices)
        if not ent:
            return (np.zeros((0, self.n_pts), dtype=bool),
                    np.zeros((0,), dtype=np.int64))
        rows = np.empty((len(ent), self.n_pts), dtype=bool)
        cnts = np.empty((len(ent),), dtype=np.int64)
        for k, (idx, n) in enumerate(ent):
            _bid, mask, c = self._pass_of(int(np.int64(idx)), n)
            rows[k] = mask
            cnts[k] = c
        return rows, cnts

    def _pair_overlaps(self, cand_rows, cand_cnts, placed_rows, placed_cnts):
        """Pair-overlap matrix (n_cand, n_placed): the shared passing area
        divided by the smaller of the two passing areas (brief 16 BA.3)."""
        out = np.zeros((cand_rows.shape[0], placed_rows.shape[0]), dtype=float)
        if cand_rows.shape[0] == 0 or placed_rows.shape[0] == 0:
            return out
        pc = cand_rows.astype(np.float32) @ placed_rows.T.astype(np.float32)
        mn = np.minimum(cand_cnts[:, None].astype(float),
                        placed_cnts[None, :].astype(float))
        np.divide(pc, mn, out=out, where=mn > 0)
        return out

    # --------------------------------------------------------------- unions
    def _union_stats(self, sized_indices):
        """Unions of a layout [(idx, n), ...]: per band the share of grid
        points some antenna's band map covers, the min-band share (the
        BA.2/breve "(min band)" seed union pmf rows read), and the share the
        union of the per-antenna worst-band passing areas covers."""
        ub = {bid: np.zeros(self.n_pts, dtype=bool)
              for bid in self.eng.band_ids}
        upass = np.zeros(self.n_pts, dtype=bool)
        for idx, n in sized_indices:
            for bid in self.eng.band_ids:
                ub[bid] |= self._mask_mat(bid, n)[int(idx)]
            upass |= self._pass_of(int(idx), n)[1]
        if not self.n_pts:
            return {"unions_by_band": {}, "union_minband_share": 0.0,
                    "union_passing_share": 0.0}
        by_band = {bid: round(100.0 * int(ub[bid].sum()) / self.n_pts, 2)
                   for bid in self.eng.band_ids}
        ubmin = min(int(ub[bid].sum()) for bid in self.eng.band_ids)
        return {"unions_by_band": by_band,
                "union_minband_share": round(100.0 * ubmin / self.n_pts, 2),
                "union_passing_share": round(100.0 * int(upass.sum()) / self.n_pts, 2)}

    def _port_union_count(self, sized_indices):
        """The port's own union of passing areas (grid-point count), the
        BA.7 peak measure."""
        if not sized_indices:
            return 0
        u = np.zeros(self.n_pts, dtype=bool)
        for idx, n in sized_indices:
            u |= self._pass_of(int(idx), n)[1]
        return int(u.sum())

    def _max_pair_share(self, sized_indices):
        """Largest pair overlap in a layout (share of the smaller passing
        area), over every placed pair at their own port sizes; the diagonal
        (an antenna against itself) is excluded."""
        if len(sized_indices) < 2:
            return 0.0
        rows, cnts = self._pass_stack(sized_indices)
        ov = self._pair_overlaps(rows.astype(np.float32), cnts, rows, cnts)
        np.fill_diagonal(ov, 0.0)
        return float(ov.max()) if ov.size else 0.0

    # ------------------------------------------------------- candidate picks
    def _step5_pick(self, occ, placed_rows, placed_cnts, own_cols, centroid, n):
        """brief 16 BA.5 among the free grid points of `occ`: no pair overlap
        with any placed antenna over --overlap-target, positive overlap with
        at least one antenna of the candidate's own port (`own_cols`), and
        the pick is the point whose largest overlap is closest to the target,
        ties to the point nearest `centroid` and then to the lowest grid
        index."""
        free = np.flatnonzero(~occ)
        if free.size == 0:
            return None
        n_f = free.size
        cnt_mat = np.empty((len(self.eng.band_ids), n_f), dtype=np.int64)
        for bi, bid in enumerate(self.eng.band_ids):
            cnt_mat[bi] = self._mask_mat(bid, n)[free].sum(axis=1)
        band_pick = np.argmin(cnt_mat, axis=0)    # ties -> first band (run order)
        cand_rows = np.empty((n_f, self.n_pts), dtype=bool)
        for bi, bid in enumerate(self.eng.band_ids):
            sel = band_pick == bi
            if sel.any():
                cand_rows[sel] = self._mask_mat(bid, n)[free[sel]]
        cand_cnts = cnt_mat[band_pick, np.arange(n_f)]
        ov = self._pair_overlaps(cand_rows, cand_cnts, placed_rows, placed_cnts)
        pair_max = ov.max(axis=1) if ov.shape[1] else np.zeros(n_f)
        legal = pair_max <= self.target + 1e-9
        if own_cols is not None:
            own = np.asarray(own_cols, dtype=int)
            legal = legal & (ov[:, own] > 0).any(axis=1)
        if not legal.any():
            return None
        score = np.abs(pair_max - self.target)
        d2c = ((self.P[free] - np.asarray(centroid, dtype=float)) ** 2).sum(axis=1)
        order = np.lexsort((free, d2c, score))
        for o in order.flat:
            if legal[int(o)]:
                return int(free[int(o)]), float(pair_max[int(o)])
        return None

    def _nearest_to_covered(self, legal_mask, covered):
        """The legal free grid point nearest to the covered area (BA.8), ties
        to the lowest grid index."""
        idx = np.flatnonzero(legal_mask)
        if idx.size == 0:
            return None
        cov_idx = np.flatnonzero(covered)
        if cov_idx.size == 0:
            return int(idx.min())
        d2 = np.full(self.n_pts, np.inf)
        for a in range(0, cov_idx.size, 256):
            pc = self.P[cov_idx[a:a + 256]]
            v = ((self.P[:, 0][:, None] - pc[None, :, 0]) ** 2
                 + (self.P[:, 1][:, None] - pc[None, :, 1]) ** 2).min(axis=1)
            np.minimum(d2, v, out=d2)
        o = np.lexsort((idx, d2[idx]))[0]
        return int(idx[int(o)])

    # --------------------------------------------------------------- layouts
    def _other_ports(self, j):
        """Sized indices of every placed antenna NOT on port j."""
        out = []
        for _j, p in enumerate(self.ports):
            if _j == j:
                continue
            n = len(p["ants"])
            out.extend((int(idx), n) for idx in p["ants"])
        return out

    def _floor_sized(self):
        """Sized indices of the whole layout, in (port order, slot) order."""
        out = []
        for p in self.ports:
            n = len(p["ants"])
            out.extend((int(idx), n) for idx in p["ants"])
        return out

    def _port_size_of(self, idx, skip_port=None):
        """The current port size of the antenna at grid index idx."""
        for j, p in enumerate(self.ports):
            if j == skip_port:
                continue
            if idx in p["ants"]:
                return len(p["ants"])
        return 1

    # ------------------------------------------------------------ build loop
    def build(self):
        """The deterministic overlap build to the floor stop (brief 16
        BA.4-BA.9). Returns the design record."""
        if self.n_pts == 0:
            self.stop_rule = "empty_grid"
            self.build_len = 0
            self.design = self.design_record()
            return self.design
        t0 = time.perf_counter()
        self._assemble()
        self.stop_rule = None
        self.stop_note = None
        j = None
        while True:
            tot = self._total_ants()
            if (tot
                    and self._union_stats(self._floor_sized())["union_minband_share"]
                    >= self.cov_target - 1e-9):
                if j is not None and self.ports[j].get("close_rule") is None:
                    self.ports[j]["close_rule"] = "cov_reached"
                self.stop_rule = "cov"
                break
            if j is None:
                jj = len(self.ports)
                res = self._open_port(jj)
                if res is None:
                    j = jj
                    continue
                if res["rule"] == "none":
                    self.stop_rule = "no_free_point"
                    break
                self.stop_rule = "port_at_birth:%s" % res["rule"]
                if res.get("kept"):
                    j = jj
                    self.stop_note = "port_1_kept_empty_guard"
                    break
                self.ports.pop(jj)      # nothing was placed; keep port numbers contiguous
                break
            res = (self._try_grow(j) if self.port_eirp_mode != "positions"
                   else self._try_grow_positions(j))
            if res is None:
                continue
            self.ports[j]["close_rule"] = res
            jj = len(self.ports)
            res2 = self._open_port(jj)
            if res2 is None:
                j = jj
                continue
            if res2["rule"] == "none":
                self.stop_rule = "no_free_point"
                break
            self.stop_rule = "port_at_birth:%s" % res2["rule"]
            if res2.get("kept"):
                j = jj
                self.stop_note = "port_1_kept_empty_guard"
                break
            self.ports.pop(jj)
            break
        self.time_s = round(time.perf_counter() - t0, 3)
        self.build_len = self.step
        self.design = self.design_record()
        # the mask and shape matrices were only needed while the build ran;
        # the state records hold their numbers (keeps the process footprint
        # small while rows re-read the build)
        self._band_mat.clear()
        self._masks.clear()
        self._pass.clear()
        self._cnt1 = None
        return self.design

    def _total_ants(self):
        return sum(len(p["ants"]) for p in self.ports)

    def _open_port(self, j):
        """Port j's start antenna (brief 16 BA.4 for j = 0, BA.8 for j > 0).
        Returns None when the start antenna was placed, {"rule": "none"} when
        no free grid point meets step 5 (BA.9), or {"rule": <close rule>,
        "kept": bool} when the port closes at birth."""
        other = self._other_ports(j)
        placed_rows, placed_cnts = self._pass_stack(other)
        occ = np.zeros(self.n_pts, dtype=bool)
        if other:
            occ[[int(i) for i, _n in other]] = True
        if j == 0:
            origin = None
            idx = None
            for mk in self.marks:
                key = mk[0] if isinstance(mk, (list, tuple)) else mk
                xy = mk[1:3] if isinstance(mk, (list, tuple)) and len(mk) >= 3 else None
                if not key or xy is None:
                    continue
                d2 = ((self.P[:, 0] - float(xy[0])) ** 2
                      + (self.P[:, 1] - float(xy[1])) ** 2)
                idx = int(np.lexsort((np.arange(self.n_pts), d2))[0])
                origin = "mark:%s" % key
                break
            if origin is None:
                idx = int(self._cnt_at_1().argmax())   # ties -> lowest index
                origin = "max_single_map"
        else:
            legal = ~occ
            if placed_rows.shape[0]:
                cand_idx = np.flatnonzero(legal)
                if cand_idx.size:
                    cnt_mat = np.empty((len(self.eng.band_ids), cand_idx.size),
                                       dtype=np.int64)
                    for bi, bid in enumerate(self.eng.band_ids):
                        cnt_mat[bi] = self._mask_mat(bid, 1)[cand_idx].sum(axis=1)
                    bp = np.argmin(cnt_mat, axis=0)
                    crow = np.empty((cand_idx.size, self.n_pts), dtype=bool)
                    for bi, bid in enumerate(self.eng.band_ids):
                        sel = bp == bi
                        if sel.any():
                            crow[sel] = self._mask_mat(bid, 1)[cand_idx[sel]]
                    ccnt = cnt_mat[bp, np.arange(cand_idx.size)]
                    ov = self._pair_overlaps(crow, ccnt, placed_rows, placed_cnts)
                    pmax = ov.max(axis=1) if ov.shape[1] else np.zeros(cand_idx.size)
                    legal[cand_idx[pmax > self.target + 1e-9]] = False
            cov = self._cover_mask_port_only(j)
            pick = self._nearest_to_covered(legal, cov)
            if pick is None:
                return {"rule": "none"}     # BA.9: no free point meets step 5
            idx = pick
            origin = "nearest_covered"
        r = {"num": j + 1, "start": int(idx), "origin": origin,
             "ants": [], "close_rule": None, "n_peak": 0,
             "union_by_size": {}, "moves": 0, "moved_last": 0,
             "start_kept": False, "open_step": self.step + 1}
        # birth close rules (BA.7, before the first antenna is placed), in
        # the same order _try_grow checks them
        if self.maxapp is not None and 1 > int(self.maxapp):
            r["close_rule"] = "port_cap"
        elif self.minc is not None:
            e = self.eng.eirps_for(1)
            if min(float(e[bid]) for bid in self.eng.band_ids) < float(self.minc) - 1e-9:
                r["close_rule"] = "channel"
        if r["close_rule"] is None and self.minsq:
            if self.sqft / (self._total_ants() + 1) < float(self.minsq) - 1e-9:
                r["close_rule"] = "ant_sqft"
        self.ports.append(r)
        if r["close_rule"] is not None:
            if j == 0:
                # the seed never hands the engine an empty layout: port 1
                # keeps its start antenna (like brief 15's kept_empty_guard)
                r["ants"] = [int(idx)]
                r["start_kept"] = True
                r["union_by_size"][1] = self._port_union_count([(int(idx), 1)])
                r["n_peak"] = 1
                self._state_record(j, {"event": "port_open", "origin": origin,
                                       "note": "kept_empty_guard"})
                return {"rule": r["close_rule"], "kept": True}
            return {"rule": r["close_rule"], "kept": False}
        r["ants"] = [int(idx)]
        r["union_by_size"][1] = self._port_union_count([(int(idx), 1)])
        r["n_peak"] = 1
        self._state_record(j, {"event": "port_open", "origin": origin})
        return None

    def _cover_mask_port_only(self, j):
        """The covered mask of the placed antennas (used for BA.8's nearest
        covered area; port j holds nothing yet)."""
        return self._cover_mask_other_than(j)

    def _cover_mask_other_than(self, j):
        cov = np.zeros(self.n_pts, dtype=bool)
        for _j, p in enumerate(self.ports):
            if _j == j:
                continue
            n = len(p["ants"])
            for idx in p["ants"]:
                cov |= self._pass_of(idx, n)[1]
        return cov

    def _try_grow(self, j):
        """brief 16 BA.5-BA.7: the next antenna on open port j. When it is
        placed (and the port re-built at the new EIRP with a growing union)
        this records the state and returns None; otherwise it returns the
        close rule that fired and nothing is committed."""
        r = self.ports[j]
        n = len(r["ants"])
        n_plus = n + 1
        if self.maxapp is not None and n_plus > int(self.maxapp):
            return "port_cap"
        if self.minc is not None:
            e = self.eng.eirps_for(n_plus)
            if min(float(e[bid]) for bid in self.eng.band_ids) < float(self.minc) - 1e-9:
                return "channel"
        if self.minsq and self.sqft / (self._total_ants() + 1) < float(self.minsq) - 1e-9:
            return "ant_sqft"
        old_ants = [int(i) for i in r["ants"]]
        u_old = self._port_union_count([(idx, n) for idx in old_ants])
        # shadow rebuild at the new EIRP (BA.6): antenna 1 keeps its spot, the
        # rest of the port is re-picked by the step-5 rule; nothing commits
        # before the union check
        other = self._other_ports(j)
        occ = np.zeros(self.n_pts, dtype=bool)
        if other:
            occ[[int(i) for i, _n in other]] = True
        fixed = old_ants[0]
        new_ants = [fixed]
        placed = other + [(fixed, n_plus)]
        placed_rows, placed_cnts = self._pass_stack(placed)
        own_cols = [len(other)]
        union_mask = np.zeros(self.n_pts, dtype=bool)
        _bid, row, _c = self._pass_of(fixed, n_plus)
        union_mask |= row
        moved = 0
        for _k in range(2, n_plus + 1):
            px = self.P[new_ants, 0]
            py = self.P[new_ants, 1]
            centroid = (float(px.mean()), float(py.mean()))
            got = self._step5_pick(occ, placed_rows, placed_cnts, own_cols,
                                   centroid, n_plus)
            if got is None:
                return "no_candidate"
            pick, _pmax = got
            occ[pick] = True
            new_ants.append(int(pick))
            placed = placed + [(int(pick), n_plus)]
            _pbid, prow, pcnt = self._pass_of(int(pick), n_plus)
            placed_rows = np.vstack([placed_rows, prow])
            placed_cnts = np.append(placed_cnts, pcnt)
            own_cols.append(len(other) + len(new_ants) - 1)
            union_mask |= prow
        u_new = int(union_mask.sum())
        if u_new <= u_old:
            return "peak"       # the n + 1 rebuild gives a union no larger than n
        # commit: slots 2..n+1 take the rebuilt positions
        for k in range(1, min(len(old_ants), len(new_ants))):
            if old_ants[k] != new_ants[k]:
                moved += 1
        r["ants"] = new_ants
        r["moved_last"] = moved
        r["moves"] = int(r.get("moves", 0)) + moved
        r["union_by_size"][n_plus] = u_new
        best = max(r["union_by_size"].items(), key=lambda kv: (kv[1], -kv[0]))
        r["n_peak"] = int(best[0])
        self._state_record(j, {"event": "rebuild_add", "moved": moved})
        return None

    def _try_grow_positions(self, j):
        """brief 19 Part FB.2: like _try_grow, but the port's EIRP comes from
        solving the real chain for the port's own tight-spaced positions
        (eirp_weakest_for_positions), not the engine's spread-out stub
        lattice at port size n. Round 1 rebuilds the candidate layout at the
        CURRENT (last-solved, or the stub estimate before any round has run)
        EIRP, same as _try_grow; then the real chain is solved for those
        positions and the port is re-placed at the solved weakest EIRP
        (BA.6: antenna 1 fixed, the rest re-picked), repeated until the
        weakest EIRP moves by less than --port-eirp-tol-db or 5 rounds. The
        channel rule, the 1000 SF rule, the port cap and the peak rule (BA.7)
        stay as they are, checked against the final round's solved EIRP (the
        1000 SF rule and the port cap do not depend on EIRP at all)."""
        r = self.ports[j]
        n = len(r["ants"])
        n_plus = n + 1
        if self.maxapp is not None and n_plus > int(self.maxapp):
            return "port_cap"
        if self.minsq and self.sqft / (self._total_ants() + 1) < float(self.minsq) - 1e-9:
            return "ant_sqft"
        if self.eng.eirp_weakest_for_positions is None:
            raise AutoplaceError(
                "seed_overlap --port-eirp positions cannot reach the engine's "
                "real-chain solve: autoplace_floor must attach "
                "eirp_weakest_for_positions to the planner before seed_overlap "
                "runs (brief 19 Part FB.1).")
        old_ants = [int(i) for i in r["ants"]]
        u_old = self._port_union_count([(idx, n) for idx in old_ants])
        other = self._other_ports(j)
        fixed = old_ants[0]
        rounds = []
        key = n_plus           # round 1 candidate layout: the stub-size key, as before
        new_ants = None
        prev_weakest = None
        for rnd in range(1, 6):
            occ = np.zeros(self.n_pts, dtype=bool)
            if other:
                occ[[int(i) for i, _n in other]] = True
            new_ants = [fixed]
            placed = other + [(fixed, key)]
            placed_rows, placed_cnts = self._pass_stack(placed)
            own_cols = [len(other)]
            for _k in range(2, n_plus + 1):
                px = self.P[new_ants, 0]
                py = self.P[new_ants, 1]
                centroid = (float(px.mean()), float(py.mean()))
                got = self._step5_pick(occ, placed_rows, placed_cnts, own_cols,
                                       centroid, key)
                if got is None:
                    return "no_candidate"
                pick, _pmax = got
                occ[pick] = True
                new_ants.append(int(pick))
                placed = placed + [(int(pick), key)]
                _pbid, prow, pcnt = self._pass_of(int(pick), key)
                placed_rows = np.vstack([placed_rows, prow])
                placed_cnts = np.append(placed_cnts, pcnt)
                own_cols.append(len(other) + len(new_ants) - 1)
            xy = [(float(self.P[i][0]), float(self.P[i][1])) for i in new_ants]
            eirp = self.eng.eirp_weakest_for_positions(xy, self.dl)
            weakest = min(float(v) for v in eirp.values())
            coax_ft = [round((abs(float(self.P[i][0]) - float(self.P[fixed][0]))
                              + abs(float(self.P[i][1]) - float(self.P[fixed][1])))
                             * self.ppm / self._M_PER_FT(), 1) for i in new_ants]
            rounds.append({"round": rnd, "eirp_dbm": {k2: round(v2, 3) for k2, v2 in eirp.items()},
                           "weakest_dbm": round(weakest, 3),
                           "ant_indices": list(new_ants),
                           "coax_ft_from_port_start": coax_ft,
                           # the farthest antenna from the port start is the
                           # weakest one on a real tight-spaced port (its
                           # coax run is the longest); recorded for the report
                           "coax_ft_to_weakest": max(coax_ft)})
            key = self._eirp_key(eirp)
            if prev_weakest is not None and abs(weakest - prev_weakest) < self.port_eirp_tol_db:
                break
            prev_weakest = weakest
        self.port_eirp_rounds[j + 1] = rounds
        if self.minc is not None and prev_weakest is not None \
                and min(float(v) for v in rounds[-1]["eirp_dbm"].values()) \
                < float(self.minc) - 1e-9:
            return "channel"
        union_mask = np.zeros(self.n_pts, dtype=bool)
        for i in new_ants:
            union_mask |= self._pass_of(i, key)[1]
        u_new = int(union_mask.sum())
        if u_new <= u_old:
            return "peak"
        moved = 0
        for k in range(1, min(len(old_ants), len(new_ants))):
            if old_ants[k] != new_ants[k]:
                moved += 1
        r["ants"] = new_ants
        r["moved_last"] = moved
        r["moves"] = int(r.get("moves", 0)) + moved
        r["union_by_size"][n_plus] = u_new
        best = max(r["union_by_size"].items(), key=lambda kv: (kv[1], -kv[0]))
        r["n_peak"] = int(best[0])
        r["port_eirp_rounds"] = rounds
        self._state_record(j, {"event": "rebuild_add", "moved": moved})
        return None

    @staticmethod
    def _M_PER_FT():
        from romtool.bom import M_PER_FT
        return M_PER_FT

    # --------------------------------------------------------------- records
    def _state_record(self, j, info):
        """The seed's state after this placement (brief 16 BA.10): positions
        and port numbers after any re-place, the union shares, the largest
        pair overlap, the per-port summary and the Part BC quantities."""
        self.step += 1
        sized = self._floor_sized()
        layout_idx = [i for i, _n in sized]
        ant_ports = []
        pos = []
        for p in self.ports:
            for idx in p["ants"]:
                ant_ports.append(p["num"])
                pos.append([float(self.P[idx][0]), float(self.P[idx][1])])
        u = self._union_stats(sized)
        r = len(set(ant_ports)) if ant_ports else 0
        rem = (r + self.ports_per_remote - 1) // self.ports_per_remote
        moved = int(info.get("moved") or 0) if info.get("event") == "rebuild_add" else 0
        rec = {"step": self.step, "port": j + 1, "event": info.get("event"),
               "origin": info.get("origin"), "note": info.get("note"),
               "moved": moved,
               "build_step": self.step,
               "layout_idx": layout_idx, "ant_ports": ant_ports,
               "seed_ant_xy_px": pos,
               "r": r, "remotes": rem,
               "seed_union_cov_pct": u["union_minband_share"],
               "seed_union_passing_pct": u["union_passing_share"],
               "unions_by_band": u["unions_by_band"],
               "overlap_max_pair_pct": round(100.0 * self._max_pair_share(sized), 4),
               "ports_state": [self._port_brief(p) for p in self.ports],
               "bc": self._bc_quantities(sized, ant_ports)}
        self.states.append(rec)
        OVERLAP_OUT[self.step] = rec
        _OVERLAP_DL[(self.step, None if self.dl is None else round(float(self.dl), 2))] = rec
        return rec

    def _port_brief(self, p):
        return {"num": p["num"], "origin": p.get("origin"),
                "ant_count": len(p["ants"]),
                "ant_indices": [int(a) for a in p["ants"]],
                "ant_xy_px": [[float(self.P[a][0]), float(self.P[a][1])]
                              for a in p["ants"]],
                "start_index": int(p["start"]),
                "start_xy_px": [float(self.P[p["start"]][0]),
                                float(self.P[p["start"]][1])],
                "close_rule": p.get("close_rule"),
                "n_peak": int(p.get("n_peak") or 0),
                "moves": int(p.get("moves") or 0),
                "start_kept": bool(p.get("start_kept")),
                "union_by_size": {str(k): v for k, v in (p.get("union_by_size") or {}).items()},
                # brief 19 Part FB.2: per-round solved-positions EIRP trace
                # (only present with --port-eirp positions)
                "port_eirp_rounds": self.port_eirp_rounds.get(p["num"])}

    def _bc_quantities(self, sized, ant_ports):
        """Part BC per port and per remote, quantities only (no prices): the
        antenna counts, coax feet from the port start / remote start to each
        antenna (Manhattan times the floor's ppm, converted with
        romtool.bom.M_PER_FT), and fiber feet from remote 1's start to each
        other remote's start. The engine's splitter and tapper counts come
        from the engine's own chain via romtool.bom.generate_bom in pmf."""
        from romtool.bom import M_PER_FT   # the metres-per-foot constant, no prices
        ppm = float(self.ppm)
        by_port = {}
        for (idx, _n), pnum in zip(sized, ant_ports):
            by_port.setdefault(int(pnum), []).append(int(idx))
        per_port = []
        rem_start = {}
        per_ant_remote = {}
        for pnum in sorted(by_port):
            ants = by_port[pnum]
            start_idx = ants[0]
            sx, sy = float(self.P[start_idx][0]), float(self.P[start_idx][1])
            ft = [round((abs(float(self.P[i][0]) - sx)
                         + abs(float(self.P[i][1]) - sy)) * ppm / M_PER_FT, 1)
                  for i in ants]
            rnum = (pnum - 1) // self.ports_per_remote + 1
            per_port.append({"port": pnum, "remote": rnum,
                             "antennas": len(ants), "start_index": start_idx,
                             "start_xy_px": [sx, sy],
                             "coax_ft_from_port_start": ft,
                             "coax_ft_total": round(sum(ft), 1)})
            rem_start.setdefault(rnum, (start_idx, sx, sy))
            per_ant_remote.setdefault(rnum, [])
            for i, f in zip(ants, ft):
                per_ant_remote[rnum].append({"port": pnum, "index": i,
                                             "coax_ft_from_port": f})
        per_remote = []
        fiber = []
        rnums = sorted(rem_start)
        base = rem_start[rnums[0]] if rnums else None
        for rnum in rnums:
            sidx, sx, sy = rem_start[rnum]
            rports = [pp["port"] for pp in per_port if pp["remote"] == rnum]
            rants = sum(pp["antennas"] for pp in per_port if pp["remote"] == rnum)
            ft_r = []
            for entry in per_ant_remote[rnum]:
                i = entry["index"]
                ft_r.append(round((abs(float(self.P[i][0]) - sx)
                                   + abs(float(self.P[i][1]) - sy)) * ppm / M_PER_FT, 1))
            if base is not None and rnum != rnums[0]:
                fiber.append(round((abs(sx - base[1]) + abs(sy - base[2]))
                                   * ppm / M_PER_FT, 1))
            per_remote.append({"remote": rnum, "ports": rports,
                               "antennas": rants,
                               "start_index": int(sidx),
                               "start_xy_px": [sx, sy],
                               "coax_ft_from_remote_start_per_ant": ft_r,
                               "coax_ft_total": round(sum(ft_r), 1)})
        return {"per_port": per_port, "per_remote": per_remote,
                "fiber_ft_from_remote_1_to_each_other_remote_start": fiber,
                "basis": "Manhattan distance times the floor's ppm, feet via "
                         "romtool.bom.M_PER_FT; quantities only, no prices"}

    def design_record(self):
        """The full build's design record (brief 16 BF: the ports, close
        rules, peak sizes, the floor stop rule, the quantities and knobs)."""
        sized = self._floor_sized()
        u = self._union_stats(sized)
        ants = len(sized)
        rem_units = (len(self.ports) + self.ports_per_remote - 1) // self.ports_per_remote
        return {
            "build_dl_dbm": self.dl,
            "n_antennas": ants,
            "n_ports": len(self.ports),
            "n_remotes": rem_units,
            "ports_per_remote": self.ports_per_remote,
            "stop_rule": self.stop_rule,
            "stop_note": self.stop_note,
            "cov_target": self.cov_target,
            "overlap_target": self.target,
            "overlap_target_ref": self.target_ref,
            "min_channel_dbm": self.minc,
            "max_ants_per_port": self.maxapp,
            "min_sqft_per_ant": self.minsq,
            # brief 19 Part FB.2: which EIRP source each port grow step used
            "port_eirp": self.port_eirp_mode,
            "port_eirp_tol_db": self.port_eirp_tol_db,
            "coverage_pct": u["union_minband_share"],
            "coverage_by_band_union": u["unions_by_band"],
            "union_passing_pct": u["union_passing_share"],
            "overlap_max_pair_pct": round(100.0 * self._max_pair_share(sized), 4),
            "sqft_floor": round(self.sqft, 1),
            "sqft_per_ant": round(self.sqft / ants, 1) if ants else None,
            "remotes": [self._port_brief(p) for p in self.ports],
            "peak_rule": "each port keeps adding while its union of passing "
                         "areas grows; close rules port_cap, channel, ant_sqft, "
                         "then the peak (the n+1 rebuild gives a union no "
                         "larger than n); no_candidate means no free grid "
                         "point meets the step-5 overlap rule",
            "states_n": len(self.states),
            "time_s": self.time_s,
            "bc": self._bc_quantities(sized, self._ant_ports_flat()),
        }

    def _ant_ports_flat(self):
        out = []
        for p in self.ports:
            out.extend([p["num"]] * len(p["ants"]))
        return out

    def publish(self):
        """Fill OVERLAP_OUT for every N the build covers (the state records)."""
        for N in range(1, max(1, len(self.states)) + 1):
            rec = self.states[N - 1]
            OVERLAP_OUT[N] = rec
            _OVERLAP_DL[(N, None if self.dl is None
                         else round(float(self.dl), 2))] = rec


def seed_overlap(self):
    """N antennas in the overlap-target build, port by port (brief 16 Part
    BA, Matt 2026-12-01). One canonical build per engine fingerprint: the
    first call in a pmf run (always at the port DL) builds the design to the
    floor stop; every later call lays out the state after the Nth placement
    (positions and port numbers after any re-place). The planner cap drops
    to the seed's own count, so fill() never adds antennas past the seed
    layout (BA.10). Deterministic; no randomness."""
    g = self.grid
    N = max(1, int(NE[0]))
    if g.n == 0:
        self.seed_n = 0
        return
    if getattr(self, "eirp_weakest_for_n", None) is None:
        raise AutoplaceError(
            "seed_overlap cannot reach the run DL or the engine model: its "
            "maps need the EIRP of the WEAKEST antenna (dBm) per band for n "
            "antennas on the port, which the engine gives only through a "
            "chain solve per antenna count, and the run DL itself. "
            "autoplace_floor must attach eirp_weakest_for_n, nested_dl_dbm and "
            "nested_fp to the planner before seed_overlap runs.")
    gk = (g.step, g.n, min(g.xs), max(g.xs), min(g.ys), max(g.ys))
    fp = getattr(self, "nested_fp", None) or ("gk:%s" % (repr(gk),))
    dl = getattr(self, "nested_dl_dbm", None)
    b = _OVERLAP_BUILDS.get(fp)
    # One canonical build per engine fingerprint, built at its first call
    # (in a pmf run always the port DL, with the estimate solving ONE remote
    # per port). It is deliberately NOT rebuilt on every engine call the way
    # brief 15's greedy build is: the state records and the port assignment
    # pmf hands to the engine must not depend on the call's DL or remotes
    # count, and the fp pins the model, walls and grid content the build was
    # made from.
    if b is None:
        try:
            b = _OverlapBuild(fp, dl, self)
            b.build()
        except BaseException:
            _OVERLAP_BUILDS.pop(fp, None)
            raise
        b.publish()
        _OVERLAP_BUILDS[fp] = b
        _OVERLAP_BUILDS.move_to_end(fp)
        while len(_OVERLAP_BUILDS) > _OVERLAP_BUILDS_KEPT:
            _OVERLAP_BUILDS.popitem(last=False)
    build_len = b.build_len
    n_eff = min(N, build_len) if build_len else 0
    if n_eff:
        rec = b.states[n_eff - 1]
        for xy in rec["seed_ant_xy_px"]:
            self.add(float(xy[0]), float(xy[1]))
    self.seed_n = n_eff
    # BA.10: the planner cap drops to the seed's own count, so fill() can
    # never place anything past the seed layout.
    if n_eff:
        self.cap = n_eff


def overlap_canon():
    """The canonical overlap build of this process (the last one built), or
    None before any build exists."""
    for b in reversed(list(_OVERLAP_BUILDS.values())):
        return b
    return None


def overlap_build_len():
    """The canonical build's placement count, or None before a build exists."""
    b = overlap_canon()
    return b.build_len if b is not None and b.build_len else None


def overlap_R(N):
    """The port count of the state after N placements (brief 16 BA.10: a
    zone-per-port layout, so R is the number of ports among that state's
    antennas); 1 before any build exists (the bootstrap row)."""
    b = overlap_canon()
    if b is None or not b.build_len:
        return 1
    n = max(1, int(N))
    n_eff = min(n, b.build_len)
    return b.states[n_eff - 1]["r"] or 1


def overlap_info(N):
    """The overlap record for N (brief 16 BA.10/Part BF); pmf.py reads it
    right after the port-DL engine run. Returns None before any build."""
    b = overlap_canon()
    if b is not None and b.build_len:
        n = max(1, int(N))
        if n <= b.build_len:
            return b.states[n - 1]
    return None


def overlap_zones(N):
    """brief 16 Part BB: the state-N antenna positions with the seed's one
    port number per antenna, for pmf's engine request antenna_zones. None
    before the build exists (pmf's first engine call builds it)."""
    b = overlap_canon()
    if b is None or not b.build_len:
        return None
    n = max(1, int(N))
    n_eff = min(n, b.build_len)
    rec = b.states[n_eff - 1]
    return [[float(xy[0]), float(xy[1]), int(pnum)]
            for xy, pnum in zip(rec["seed_ant_xy_px"], rec["ant_ports"])]


def overlap_design_record():
    """The canonical build's design record (the run JSON's overlap_build), or
    None before any build exists."""
    b = overlap_canon()
    return b.design if b is not None and getattr(b, "design", None) else None


def reset_overlap_info():
    """Drop the recorded overlap builds (tests call it so runs stay
    independent)."""
    OVERLAP_OUT.clear()
    _OVERLAP_DL.clear()
    OVERLAP_OPTS.clear()


def clear_overlap_caches():
    """Drop the recorded builds and the per-fingerprint build cache (tests
    use this to force a rebuild; the shared shape memo is left, like the hex
    and greedy seeds' helpers)."""
    reset_overlap_info()
    _OVERLAP_BUILDS.clear()


def overlap_cache_info():
    """The brief 16 cache settings for the run JSON: the shapes are the brief
    13 module memo, the mask matrices are per (band, port size), and one
    canonical build lives per engine fingerprint."""
    return {"shape_memo": ("brief 13 _contrib_k1 shapes: module LRU keyed "
                           "(engine model, band, position); a shape does not "
                           "depend on N, the DL or the port, so it is computed "
                           "at most once per grid point for the whole run"),
            "shape_memo_kept": _SHAPES_KEPT,
            "shapes_cached": len(_SHAPES),
            "mask_memo": "per (band, port size) bool meeting-mask matrix",
            "build_memo": "one canonical build per engine fingerprint "
                          "(design built once per run; rows read states)",
            "builds_cached": len(_OVERLAP_BUILDS),
            "env_ROMTOOL_OVERLAP_BUILDS": os.environ.get("ROMTOOL_OVERLAP_BUILDS")}
