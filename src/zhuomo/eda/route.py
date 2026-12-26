"""Read-only shortest path over explicitly joined, same-layer LINE endpoints."""
from __future__ import annotations

import heapq
import math
from collections import defaultdict

from zhuomo.models import BoardSnapshot, same_known_net

# Library pad transforms and editor route coordinates have different rounding.
# This tolerance applies only at the two pads, never between track endpoints.
_PAD_TOL_MM = 0.001
_SCOPE = ("仅同层 LINE 端点相连的最短中心线路径，焊盘中心匹配容差 0.001 mm。"
          "不含铜皮、过孔跨层、圆弧、段内相交或实际回流分析。未找到路径不能证明断路。")


def _shortest(graph, start, end):
    queue = [(0.0, start)]
    distance = {start: 0.0}
    previous = {}
    while queue:
        length, node = heapq.heappop(queue)
        if length > distance[node]:
            continue
        if node == end:
            segments = []
            while node != start:
                parent, track, step = previous[node]
                segments.append(dict(id=track.id, layer_id=track.layer_id,
                                     from_mm=list(parent), to_mm=list(node),
                                     width_mm=track.width_mm, length_mm=round(step, 8)))
                node = parent
            return length, segments[::-1]
        for other, track, step in graph[node]:
            candidate = length + step
            if candidate < distance.get(other, math.inf):
                distance[other] = candidate
                previous[other] = node, track, step
                heapq.heappush(queue, (candidate, other))
    return None


def measure_path(board: BoardSnapshot, start: str, end: str, layer: int = 1) -> dict:
    result = dict(ok=False, start=start, end=end, layer_id=layer, scope=_SCOPE,
                  length_mm=None, segments=[])

    def unavailable(reason):
        return {**result, "reason": reason}

    if layer not in (board.copper_stack or [1, 2]):
        return unavailable("无法确认指定铜层")
    selected = []
    for label in (start, end):
        matches = [p for p in board.pads if f"{p.designator}.{p.pad_number}" == label]
        if len(matches) != 1:
            return unavailable(f"{label} 焊盘不存在或不唯一")
        pad = matches[0]
        if pad.id in board.incomplete_path_ids:
            return unavailable(f"{label} 焊盘坐标或层信息缺失")
        if pad.layer_id not in (layer, 12):
            return unavailable(f"{label} 不在指定铜层")
        if any(c.id == pad.component_id and c.layer_id == 2 for c in board.components):
            return unavailable(f"{label} 底层器件的镜像坐标待核")
        selected.append(pad)
    left, right = selected
    if not same_known_net(left.net_name, right.net_name):
        return unavailable("焊盘网络为空或不同")
    net = left.net_name
    result.update(net=net, pad_ids=[left.id, right.id])
    graph = defaultdict(list)
    for t in board.tracks:
        if t.layer_id != layer or t.net_name != net or t.points_mm or t.id in board.incomplete_path_ids:
            continue
        a, b = (t.start_x_mm, t.start_y_mm), (t.end_x_mm, t.end_y_mm)
        length = math.dist(a, b)
        if not math.isfinite(length) or length <= 0 or not math.isfinite(t.width_mm) or t.width_mm <= 0:
            continue
        graph[a].append((b, t, length))
        graph[b].append((a, t, length))

    centers = [(p.x_mm, p.y_mm) for p in selected]
    nodes = []
    for label, center in zip((start, end), centers):
        nearby = [point for point in graph if math.dist(point, center) <= _PAD_TOL_MM]
        if len(nearby) != 1:
            return unavailable(f"{label} 中心附近的同网直线端点数为 {len(nearby)}，无法唯一匹配")
        nodes.append(nearby[0])
    if nodes[0] == nodes[1]:
        return unavailable("起点与终点重合")
    result.update(direct_mm=round(math.dist(*centers), 5))
    path = _shortest(graph, *nodes)
    if path is None:
        return unavailable("未找到连续的同层直线段路径")
    length, segments = path
    return {**result, "ok": True, "length_mm": round(length, 5), "segments": segments}
