"""Manufacturing (DFM) inspection rules (4 rules)."""

from __future__ import annotations

import math
from typing import Any

from shapely import affinity
from shapely.geometry import LineString, MultiLineString, Point, box

from zhuomo.models import (
    BoardSnapshot,
    Finding,
    OutlineSegment,
    PadInfo,
    Point2D,
    SemanticContext,
    SilkscreenInfo,
    ViaInfo,
    same_known_net,
)
from zhuomo.rules.base import BaseRule

_EPS_MM = 1e-6


def pad_to_geometry(pad: PadInfo):
    """Build shapely geometry for a pad in mm."""
    shape = pad.shape.upper()
    if shape in ("ROUND", "CIRCLE") and abs(pad.width_mm - pad.height_mm) < 1e-4:
        return Point(pad.x_mm, pad.y_mm).buffer(pad.width_mm / 2.0, quad_segs=64)
    half_w = max(pad.width_mm, 0.01) / 2.0
    half_h = max(pad.height_mm, 0.01) / 2.0
    return box(pad.x_mm - half_w, pad.y_mm - half_h, pad.x_mm + half_w, pad.y_mm + half_h)


def pad_clearance_mm(p1: PadInfo, p2: PadInfo) -> float:
    """Exact edge-to-edge clearance between two pads in mm."""
    s1, s2 = p1.shape.upper(), p2.shape.upper()
    c1 = s1 in ("ROUND", "CIRCLE") and abs(p1.width_mm - p1.height_mm) < 1e-4
    c2 = s2 in ("ROUND", "CIRCLE") and abs(p2.width_mm - p2.height_mm) < 1e-4
    if c1 and c2:
        return math.hypot(p1.x_mm - p2.x_mm, p1.y_mm - p2.y_mm) - (p1.width_mm + p2.width_mm) / 2.0
    if c1:
        return Point(p1.x_mm, p1.y_mm).distance(pad_to_geometry(p2)) - p1.width_mm / 2.0
    if c2:
        return Point(p2.x_mm, p2.y_mm).distance(pad_to_geometry(p1)) - p2.width_mm / 2.0
    return pad_to_geometry(p1).distance(pad_to_geometry(p2))


def silk_box(silk: SilkscreenInfo):
    """Unrotated text envelope, shared by checks and both SVG views."""
    half_w = max(silk.width_mm, 0.2) / 2.0
    half_h = max(silk.height_mm, 0.2) / 2.0
    horizontal, _, vertical = silk.origin.partition("_")
    cx = silk.x_mm + half_w * {"LEFT": 1, "RIGHT": -1}.get(horizontal, 0)
    cy = silk.y_mm + half_h * {"BOTTOM": 1, "TOP": -1}.get(vertical, 0)
    return cx - half_w, cy - half_h, cx + half_w, cy + half_h


def silkscreen_to_geometry(silk: SilkscreenInfo):
    geom = box(*silk_box(silk))
    if silk.angle:
        geom = affinity.rotate(geom, silk.angle, origin=(silk.x_mm, silk.y_mm))
    return geom


def build_outline_geometry(outlines: list[OutlineSegment]):
    """Combine all layer-11 outline segments into a shapely MultiLineString/LineString."""
    lines: list[LineString] = []
    for seg in outlines:
        if len(seg.points_mm) >= 2:
            lines.append(LineString(seg.points_mm))
    if not lines:
        return None
    if len(lines) == 1:
        return lines[0]
    return MultiLineString(lines)


def via_edge_clearance_mm(via: ViaInfo, outline_geom) -> float:
    """Exact clearance from via outer annular ring to board outline in mm."""
    dist_center = Point(via.x_mm, via.y_mm).distance(outline_geom)
    return dist_center - (via.diameter_mm / 2.0)


def _same_side_pads(silk_layer_id: int, pads: list[PadInfo]) -> list[PadInfo]:
    copper_target = 1 if silk_layer_id == 3 else 2
    return [p for p in pads if p.layer_id in (copper_target, 12)]


class SilkscreenOverlapRule(BaseRule):
    rule_id = "MFG_SILKSCREEN_OVERLAP"
    depends_on_outline = True
    category = "manufacturing"

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        min_clearance = float(rule_cfg.get("min_clearance_mm", 0.10))
        findings: list[Finding] = []

        for silk in snapshot.silkscreens:
            sgeom = silkscreen_to_geometry(silk)
            colliding_ids: list[str] = []
            clearances = []
            kinds = []

            for pad in _same_side_pads(silk.layer_id, snapshot.pads):
                pgeom = pad_to_geometry(pad)
                dist = sgeom.distance(pgeom)
                if dist < min_clearance - _EPS_MM:
                    clearances.append(dist)
                    kinds.append("焊盘")
                    colliding_ids.append(pad.id)

            for via in snapshot.vias:
                dist = sgeom.distance(Point(via.x_mm, via.y_mm)) - (via.diameter_mm / 2.0)
                if dist < min_clearance - _EPS_MM:
                    kinds.append("过孔")
                    colliding_ids.append(via.id)
                    clearances.append(max(0, dist))

            if colliding_ids:
                gap = min(clearances)
                obstacles = "、".join(dict.fromkeys(kinds))
                detail = "包络重叠或接触" if gap <= _EPS_MM else f"净距 {gap:.3f} mm"
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="warning",
                        message=f"丝印 '{silk.text}' ({silk.x_mm:.2f}, {silk.y_mm:.2f})mm 与{obstacles}{detail}（要求 ≥ {min_clearance:g} mm）",
                        coordinates_mm=[Point2D(silk.x_mm, silk.y_mm)],
                        element_ids=[silk.id, *colliding_ids],
                        fixable=True,
                        suggestion="将丝印平移至周边无焊盘/过孔的安全空位",
                        metadata={"silkscreen_id": silk.id, "designator": silk.designator, "colliding_ids": colliding_ids,
                                  "clearance_mm": gap, "required_mm": min_clearance},
                    )
                )
        return findings


class ViaToEdgeRule(BaseRule):
    rule_id = "MFG_VIA_TO_EDGE"
    depends_on_outline = True
    category = "manufacturing"

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        min_distance = float(rule_cfg.get("min_distance_mm", 0.30))
        outline_geom = build_outline_geometry(snapshot.outlines)
        if outline_geom is None:
            return []

        findings: list[Finding] = []
        for via in snapshot.vias:
            clearance = via_edge_clearance_mm(via, outline_geom)
            if clearance < min_distance - _EPS_MM:
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="error",
                        message=f"过孔 {via.id} ({via.x_mm:.2f}, {via.y_mm:.2f})mm 距板边仅 {clearance:.3f}mm（要求 >= {min_distance:.2f}mm）",
                        coordinates_mm=[Point2D(via.x_mm, via.y_mm)],
                        element_ids=[via.id],
                        fixable=True,
                        suggestion=f"沿板框法线向板内平移至距板边 >= {min_distance:.2f}mm",
                        metadata={"via_id": via.id, "clearance_mm": round(clearance, 4), "min_distance_mm": min_distance},
                    )
                )
        return findings


class PadSpacingRule(BaseRule):
    rule_id = "MFG_PAD_SPACING"
    category = "manufacturing"

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        min_spacing = float(rule_cfg.get("min_spacing_mm", 0.30))
        findings: list[Finding] = []
        pads = snapshot.pads
        n = len(pads)
        for i in range(n):
            p1 = pads[i]
            for j in range(i + 1, n):
                p2 = pads[j]
                if p1.layer_id != p2.layer_id and 12 not in (p1.layer_id, p2.layer_id):
                    continue
                if p1.component_id and p1.component_id == p2.component_id:
                    continue
                if same_known_net(p1.net_name, p2.net_name):
                    continue
                dist = pad_clearance_mm(p1, p2)
                if dist < min_spacing - _EPS_MM:
                    mid_x = (p1.x_mm + p2.x_mm) / 2.0
                    mid_y = (p1.y_mm + p2.y_mm) / 2.0
                    findings.append(
                        Finding(
                            rule_id=self.rule_id,
                            category=self.category,
                            severity="error",
                            message=(
                                f"焊盘 {p1.designator or p1.id}.{p1.pad_number} 与 "
                                f"{p2.designator or p2.id}.{p2.pad_number} 间距为 {dist:.3f}mm（要求 >= {min_spacing:.2f}mm）"
                            ),
                            coordinates_mm=[Point2D(mid_x, mid_y)],
                            element_ids=[p1.id, p2.id],
                            fixable=False,
                            suggestion="检查封装焊盘尺寸或调整相邻器件摆放间距",
                            metadata={"spacing_mm": round(dist, 4), "min_spacing_mm": min_spacing},
                        )
                    )
        return findings


class BoardOutlineOpenRule(BaseRule):
    rule_id = "MFG_BOARD_OUTLINE_OPEN"
    depends_on_outline = True
    category = "manufacturing"

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        tol = float(rule_cfg.get("closure_tolerance_mm", 0.01))
        if not snapshot.outlines:
            return []

        endpoints: list[tuple[float, float]] = []
        for seg in snapshot.outlines:
            pts = seg.points_mm
            if len(pts) < 2:
                continue
            if math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= tol and len(pts) >= 3:
                continue
            endpoints.append(pts[0])
            endpoints.append(pts[-1])

        if not endpoints:
            return []

        clusters: list[tuple[tuple[float, float], int]] = []
        for pt in endpoints:
            matched = False
            for idx, (cpt, count) in enumerate(clusters):
                if math.hypot(pt[0] - cpt[0], pt[1] - cpt[1]) <= tol:
                    clusters[idx] = (cpt, count + 1)
                    matched = True
                    break
            if not matched:
                clusters.append((pt, 1))

        open_pts = [cpt for cpt, cnt in clusters if cnt % 2 == 1]
        if not open_pts:
            return []

        gap_mm = 0.0
        if len(open_pts) >= 2:
            gap_mm = math.hypot(open_pts[0][0] - open_pts[1][0], open_pts[0][1] - open_pts[1][1])

        prefix = "板框解析不完整，开口可能由缺段造成。可读部分" if snapshot.outline_incomplete else "板框未闭合，"
        return [
            Finding(
                rule_id=self.rule_id,
                category=self.category,
                severity="error",
                message=f"{prefix}存在 {len(open_pts)} 个未连接端点（缺口约 {gap_mm:.3f}mm）",
                coordinates_mm=[Point2D(x, y) for x, y in open_pts],
                element_ids=[seg.id for seg in snapshot.outlines],
                fixable=True,
                suggestion="自动补全板框缺口线段使其闭合",
                metadata={"open_endpoints_mm": [[round(x, 4), round(y, 4)] for x, y in open_pts], "gap_mm": round(gap_mm, 4)},
            )
        ]
