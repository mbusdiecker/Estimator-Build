"""Reflection gain per wall crossed (config propagation.reflection_gain_*).

The multi-wall model charges every wall a path crosses and ignores the energy
that reaches the receiver by reflecting off walls and the floor. The study in
scripts/pmf/refl/gain_table.py measured that extra energy as a gain that grows
with the number of walls on the direct path. With propagation.
reflection_gain_enabled true, predict.py and autoplace.py add this gain, by the
walls crossed to each antenna, to every same-floor path before the antennas are
combined. Paths to other floors get no gain.

Wall count per path:
- drawn-wall floors: the WallRays crossings (all materials, one each);
- clutter-map floors in physics loss mode: the density trace with a unit wall
  loss (every crossing counts 1) plus the core face crossings, which the same
  trace adds through ClutterField.face_loss (one count per face, because the
  unit field's core loss is the same unit).

predict.py and autoplace.py share this helper so the two agree.
"""

import math

from .clutter_map import ClutterField, ClutterMapError
from .geometry import ray_wall_crossings
from .raycache import slow_rays

# a counting convention, not an engineering value: with wall_db 1 the field's
# loss is the number of wall crossings
COUNT_WALL_DB = 1.0


class ReflectionGainError(Exception):
    pass


def enabled(config):
    return bool(((config or {}).get("propagation") or {}).get("reflection_gain_enabled"))


def table_points(config):
    """Sorted [(walls, gain_db)] points from config, or raises ReflectionGainError."""
    raw = ((config or {}).get("propagation") or {}).get("reflection_gain_db_by_walls")
    try:
        pts = sorted((float(w), float(g)) for w, g in (raw or []))
    except (TypeError, ValueError):
        raise ReflectionGainError("propagation.reflection_gain_db_by_walls must be a list "
                                  "of [walls, gain_db] points")
    if not pts:
        raise ReflectionGainError("propagation.reflection_gain_enabled is true but "
                                  "propagation.reflection_gain_db_by_walls is empty")
    return pts


def interp_gain_db(points, n):
    """Linear interpolation between table points; the first value below the table,
    the last value beyond it."""
    if n <= points[0][0]:
        return points[0][1]
    if n >= points[-1][0]:
        return points[-1][1]
    for (w0, g0), (w1, g1) in zip(points, points[1:]):
        if n <= w1:
            return g0 + (g1 - g0) * (n - w0) / (w1 - w0) if w1 > w0 else g1
    return points[-1][1]


class ReflectionGain(object):
    def __init__(self, points, unit_field=None):
        self.points = points
        self.unit_field = unit_field

    def gain_db(self, n):
        return interp_gain_db(self.points, n)

    def path_counts(self, walls, ax, ay, xs, ys, ppm):
        """Walls crossed from (ax, ay) to each (x, y): drawn-wall crossings (walls
        is a WallRays or None) plus the unit-field density trace and core faces."""
        n = len(xs)
        out = [0.0] * n
        if walls:
            if hasattr(walls, "counts") and not slow_rays():
                for carr in walls.counts(ax, ay, xs, ys).values():
                    for i in range(n):
                        out[i] += float(carr[i])
            else:
                idx = walls.index if hasattr(walls, "index") else walls
                for i in range(n):
                    out[i] += len(ray_wall_crossings(idx, (ax, ay), (xs[i], ys[i])))
        fld = self.unit_field
        if fld is not None:
            ent = fld.entry(ax, ay, cache=False)
            hyp = math.hypot
            for i in range(n):
                out[i] += fld.loss_at(ent, xs[i], ys[i], hyp(xs[i] - ax, ys[i] - ay) / ppm)
        return out

    def path_gain_db(self, walls, ax, ay, xs, ys, ppm):
        return [self.gain_db(c) for c in self.path_counts(walls, ax, ay, xs, ys, ppm)]


def build(config, loss, ppm):
    """The ReflectionGain for a run, or None when the switch is off. loss is the
    resolved loss model (lossmodel.resolve_loss_model); a physics clutter map
    adds the unit-wall field that counts its crossings."""
    if not enabled(config):
        return None
    pts = table_points(config)
    unit = None
    if loss and loss.get("physics_wall_db") is not None and loss.get("clutter_map"):
        try:
            unit = ClutterField(loss["clutter_map"], config, float(ppm), wall_db=COUNT_WALL_DB)
        except ClutterMapError as exc:
            raise ReflectionGainError(str(exc))
    return ReflectionGain(pts, unit)
