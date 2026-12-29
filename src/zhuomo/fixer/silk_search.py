"""Bounded text translation in PCB coordinates, with a dense local fallback."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

import shapely
from shapely.geometry import Point

from zhuomo.models import mil_to_mm, mm_to_mil
from zhuomo.rules.manufacturing import _same_side_pads, pad_to_geometry, silkscreen_to_geometry


@dataclass(frozen=True)
class Placement:
    pos: tuple[float, float]
    method: str
    clearance_mm: float


def _rays(step, limit):
    directions = ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, 1), (1, -1), (-1, -1))
    for k in range(1, 1 + min(256, int(limit / step + 1e-9))):
        for dx, dy in directions:
            scale = k * step / math.hypot(dx, dy)
            yield dx * scale, dy * scale


def _grid(step, limit, angle):
    # At most 40 steps per radius. Rotate the search axes, never the lettering.
    spacing = max(limit / 40, step / 5)
    n = min(40, int(limit / spacing + 1e-9))
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    indices = ((i*i+j*j, i, j) for i in range(-n, n+1) for j in range(-n, n+1)
               if 0 < i*i+j*j <= n*n)
    for _, i, j in sorted(indices):
        yield spacing * (i*c - j*s), spacing * (i*s + j*c)


def _stored(value):
    # The writer rounds to four decimal places in mil, not mm.
    return mil_to_mm(round(mm_to_mil(value), 4))


def search(silk, board, cfg, outline, *, allow_grid):
    gap = float(cfg.get("min_clearance_mm", .10))
    step = float(cfg.get("shift_step_mm", .25))
    limit = float(cfg.get("max_shift_mm", 2.))
    if (not all(math.isfinite(v) and v > 0 for v in (gap, step, limit))
            or silk.layer_id not in (3, 4) or not math.isfinite(limit / step)):
        return None

    shape = silkscreen_to_geometry(silk)
    # A translation by at most limit cannot bring more distant objects into reach.
    obstacles = [(pad_to_geometry(p), 0.) for p in _same_side_pads(silk.layer_id, board.pads)]
    obstacles.extend((Point(v.x_mm, v.y_mm), v.diameter_mm / 2) for v in board.vias)
    if not obstacles:
        return None
    copper = obstacles.copy()
    obstacles.extend((silkscreen_to_geometry(other), 0.) for other in board.silkscreens
                     if other.layer_id == silk.layer_id and other.id != silk.id)
    margin = .02
    nearby = [(obj, radius) for obj, radius in obstacles
              if shape.distance(obj) <= limit + gap + radius + margin]
    corners = [(x - silk.x_mm, y - silk.y_mm) for x, y in list(shape.exterior.coords)[:-1]]

    def positions(offsets):
        for dx, dy in offsets:
            x, y = _stored(silk.x_mm + dx), _stored(silk.y_mm + dy)
            if 0 < math.hypot(x - silk.x_mm, y - silk.y_mm) <= limit:
                yield x, y

    def candidates(points):
        # Evaluate entire envelopes in GEOS, including rotated and off-centre labels.
        polygons = shapely.polygons([[(x+u, y+v) for u, v in corners] for x, y in points])
        valid = shapely.contains(outline, polygons) if outline is not None else shapely.is_valid(polygons)
        roomy = valid.copy()
        for obj, radius in nearby:
            distances = shapely.distance(obj, polygons) - radius
            valid &= distances > gap
            if not valid.any():
                return None, None
            roomy &= distances >= gap + margin
        return (points[roomy.argmax()] if roomy.any() else None,
                points[valid.argmax()] if valid.any() else None)

    def placement(pos, method):
        target = silkscreen_to_geometry(replace(silk, x_mm=pos[0], y_mm=pos[1]))
        clearance = min(target.distance(obj) - radius for obj, radius in copper)
        return Placement(pos, method, clearance)

    rays = list(positions(_rays(step, limit)))
    if rays:
        _, pos = candidates(rays)
        if pos:
            return placement(pos, "八向搜索")
    if not allow_grid or outline is None:
        return None
    grid = list(positions(_grid(step, limit, silk.angle)))
    if grid:
        # Prefer some tolerance for the estimated text box. Both choices obey gap.
        roomy, valid = candidates(grid)
        if valid:
            return placement(roomy or valid, "二维细搜")
    return None
