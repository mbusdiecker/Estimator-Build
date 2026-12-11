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

The engine wiring the reach needs lives in autoplace.py: autoplace_floor
attaches eirp_for_n (the per-antenna planning EIRP at the run DL for n
antennas: the engine only produces per-antenna EIRP through a chain solve)
and nested_dl_dbm (the run DL) and nested_fp (a fingerprint of the engine
model for the sequence cache) to every planner. Without eirp_for_n,
seed_nested stops with an AutoplaceError that says what it would need.
"""
import math
import os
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
