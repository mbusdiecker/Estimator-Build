"""seed_modes.py: antenna seed placements for the pmf.py fixed-layout runs.

pmf.py holds the antenna count in NE (a one-element list, so the placement
functions read the current N at each engine call) and binds
romtool.autoplace._Planner.seed to one of the two functions here:

- seed_even: the behavior pmf.py has always had (N antennas in one row along
  the floor's mid-height line), kept exactly.
- seed_spread (brief 11 Part AI, Matt 2026-11-30): N antennas spread over the
  coverage grid points inside the floor outline, for non-rectangular floors
  where the mid-height line runs outside the usable area (AOC2 26-01063 is a
  Z of two 95 x 32 m wings: the mid-height line crosses the core and falls
  outside the wings). Deterministic farthest-point sampling picks N starting
  grid points, then 20 Lloyd (k-means) iterations sharpen the spread. No
  randomness anywhere: every tie resolves to the lowest grid index.
- seed_nested (brief 13, Matt 2026-12-01): a nested layout built from the edge
  of the building inward. Antenna 1 is the grid point farthest from the grid
  centroid (the same start as seed_spread); each next antenna is the free grid
  point farthest from its nearest existing antenna (the largest gap, ties to
  the lowest grid index), so the layout for N contains the antennas of N-1
  plus one. After each addition every older antenna may be nudged once toward
  the mean of its own Voronoi cell (the grid points whose nearest antenna it
  is) by at most NUDGE_FRAC[0] times the mean antenna spacing
  sqrt(grid area / N), then snapped back onto the nearest grid point no other
  antenna holds; the snapped move itself is held inside the same nudge cap, so
  one N to N+1 step never displaces an antenna by more than the cap (brief 13
  Part AO bound). NUDGE_FRAC[0] = 0 is a strictly nested layout: no antenna
  ever moves. The new antenna does not move on its own step. No randomness;
  the layout depends only on N, the grid and the nudge fraction, so it is
  cached on exactly those keys.
"""
import numpy as np

NE = [4]          # antenna count holder; pmf.py sets NE[0] = N before each engine run
NUDGE_FRAC = [0.25]  # --nudge-frac holder; pmf.py sets NUDGE_FRAC[0] once per run
_NESTED_CACHE = {}   # (N, nudge_frac, grid key) -> built antenna positions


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


def _grid_key(g):
    """Cache key for a grid: point count plus the exact coordinate arrays."""
    xs = np.asarray(g.xs, dtype=float)
    ys = np.asarray(g.ys, dtype=float)
    return (len(xs), hash(xs.tobytes()), hash(ys.tobytes()))


def _nested_layout(g, N, frac):
    """The seed_nested layout for N on grid g at nudge fraction frac (pure function).

    Antennas are tracked by grid-point index, so occupancy is exact. One nudge
    step: every older antenna moves toward the mean of its Voronoi cell (the
    grid points whose nearest antenna it is, ties to the oldest antenna) by at
    most frac * sqrt(area / n), then snaps to the nearest grid point no other
    antenna holds; if that snap would leave the antenna outside its own nudge
    cap, the nearest free grid point inside the cap is taken instead (the
    antenna's current point is always free for itself, so a valid point exists
    and the per-step displacement never exceeds the cap). The oldest antenna is
    nudged first. Every tie resolves to the lowest grid index.
    """
    P = np.column_stack([np.asarray(g.xs, dtype=float), np.asarray(g.ys, dtype=float)])
    m = P.shape[0]
    n = min(max(1, int(N)), m)
    if m == 0 or n == 0:
        return []
    area = float(m) * float(g.step) ** 2  # grid patch area, px^2 (points tile the outline)
    owner = np.full(m, -1, dtype=int)  # grid point j is held by antenna k
    d0 = _sqdist(P, P.mean(axis=0)[None, :])[:, 0]
    j0 = int(d0.argmax())  # farthest from the centroid, ties to the lowest index
    owner[j0] = 0
    C = P[j0:j0 + 1].copy()
    if n == 1:
        return [tuple(C[0])]
    for k in range(2, n + 1):
        # the largest gap: the free grid point farthest from its nearest antenna
        dmin = _sqdist(P, C).min(axis=1)
        dmin[owner >= 0] = -1.0
        j = int(dmin.argmax())
        owner[j] = k - 1
        C = np.vstack([C, P[j:j + 1]])
        # nudge pass: older antennas only (the new antenna never moves here)
        if frac > 0.0 and k > 1:
            cap = frac * (area / k) ** 0.5
            for i in range(k - 1):
                labels = _sqdist(P, C).argmin(axis=1)  # antenna 0..k-1, ties -> oldest
                cell = np.flatnonzero(labels == i)
                raw = C[i]
                if cell.size:
                    mean = P[cell].mean(axis=0)
                    v = mean - C[i]
                    d = float((v * v).sum() ** 0.5)
                    if d > 0.0:
                        raw = C[i] + v * (min(d, cap) / d)
                # snap: the nearest grid point no other antenna holds, with the
                # net move kept inside the same cap
                occ = owner >= 0
                occ[owner == i] = False  # this antenna's own point counts as free
                free = np.flatnonzero(~occ)
                dr = (P[free] - raw) * (P[free] - raw)
                f = free[int(dr.sum(axis=1).argmin())]  # nearest, ties to the lowest grid index
                do = (P[f] - C[i]) * (P[f] - C[i])
                if do.sum() > cap * cap * (1.0 + 1e-12):
                    near = np.flatnonzero(~occ & (((P - C[i]) * (P - C[i])).sum(axis=1)
                                                  <= cap * cap * (1.0 + 1e-12)))
                    dn = (P[near] - raw) * (P[near] - raw)
                    f = near[int(dn.sum(axis=1).argmin())]
                owner[owner == i] = -1
                owner[f] = i
                C[i] = P[f]
        # positions changed: rebuild the nearest-antenna distances for the next gap
    return [tuple(C[i]) for i in range(n)]


def seed_nested(self):
    """N antennas nested from the edge inward (brief 13, Matt 2026-12-01)."""
    g = self.grid
    N = max(1, int(NE[0]))
    if g.n == 0:
        self.seed_n = 0
        return
    frac = float(NUDGE_FRAC[0])
    key = (N, frac, _grid_key(g))
    layout = _NESTED_CACHE.get(key)
    if layout is None:
        layout = _nested_layout(g, N, frac)
        _NESTED_CACHE[key] = layout
    for x, y in layout:
        self.add(x, y)
    self.seed_n = len(layout)
