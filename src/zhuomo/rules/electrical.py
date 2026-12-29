"""Electrical inspection rules (4 rules) supporting both AI SemanticContext and static regex fallback."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any

from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

from zhuomo.ai.semantic import name_index, resolve_name, resolve_supply
from zhuomo.rules.manufacturing import pad_to_geometry
from shapely.ops import unary_union

from zhuomo.models import (
    BoardSnapshot,
    ComponentInfo,
    Finding,
    PadInfo,
    Point2D,
    SemanticContext,
    has_net_name,
    same_known_net,
    track_points,
)
from zhuomo.rules.base import BaseRule

_CONNECT_TOL_MM = 0.05


def fill_geometry(shape: list[list[tuple[float, float]]]) -> BaseGeometry | None:
    """把「外环 + 内环」的填充组按偶奇规则变成带孔几何；无效环先 buffer(0) 修正。"""
    rings = [ring for ring in shape if len(ring) >= 3]
    if not rings:
        return None
    geom = Polygon(rings[0])
    if not geom.is_valid:
        geom = geom.buffer(0)
    for ring in rings[1:]:
        hole = Polygon(ring)
        if not hole.is_valid:
            hole = hole.buffer(0)
        geom = geom.symmetric_difference(hole)
    return None if geom.is_empty else geom


def _adjacent_layers(stack: list[int], layer_id: int) -> list[int]:
    """按物理叠层（顶→底）取相邻铜层；层不在叠层中时返回空列表。"""
    if layer_id not in stack:
        return []
    idx = stack.index(layer_id)
    return [stack[j] for j in (idx - 1, idx + 1) if 0 <= j < len(stack)]


def _track_midpoint(trk) -> tuple[float, float]:
    pts = track_points(trk)
    if len(pts) >= 3:
        return pts[len(pts) // 2]
    return ((pts[0][0] + pts[-1][0]) / 2.0, (pts[0][1] + pts[-1][1]) / 2.0)


def _compile_patterns(patterns: list[str]) -> list[re.Pattern[str]]:
    return [re.compile(p, re.IGNORECASE) for p in patterns]


def _matches_any(text: str, compiled: list[re.Pattern[str]]) -> bool:
    return any(p.search(text) for p in compiled)


WIDTH_TOLERANCE_MM = 1e-4


def _net_names(snapshot):
    return name_index(set(snapshot.nets) | {t.net_name.strip() for t in snapshot.tracks}
                      | {p.net_name for p in snapshot.pads})


def power_tracks(snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext):
    """Yield all eligible tracks, including those above the current threshold."""
    default = float(rule_cfg.get("default_min_width_mm", 0.50))
    patterns = _compile_patterns(list(rule_cfg.get("power_net_patterns", [])))
    names = _net_names(snapshot)
    rails = {resolve_name(names, k): float(v) for k, v in semantic.power_rail_min_width_mm.items()}
    for trk in snapshot.tracks:
        net = trk.net_name.strip()
        if not net:
            continue
        if net in rails:
            yield trk, net, rails[net], semantic.source if semantic.is_model_driven else "static"
        elif _matches_any(net, patterns):
            yield trk, net, default, "static_fallback" if semantic.is_model_driven else "static"


class PowerTraceWidthRule(BaseRule):
    rule_id = "ELEC_POWER_TRACE_WIDTH"
    category = "electrical"

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        findings: list[Finding] = []
        for trk, net, req_w, source in power_tracks(snapshot, rule_cfg, semantic):
            if net in semantic.reviewed_widths_mm:
                req_w = semantic.reviewed_widths_mm[net]
                source = "review"
            if trk.width_mm < req_w - WIDTH_TOLERANCE_MM:
                mid_x, mid_y = _track_midpoint(trk)
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="warning",
                        message=f"电源网络 {net} 走线 {trk.id} 线宽仅 {trk.width_mm:.3f}mm（建议 >= {req_w:.3f}mm）",
                        coordinates_mm=[Point2D(mid_x, mid_y)],
                        element_ids=[trk.id],
                        fixable=False,
                        suggestion="根据下游芯片载流需求加宽电源走线或改为铺铜",
                        metadata={"net": net, "width_mm": round(trk.width_mm, 4), "required_mm": req_w, "eval_source": source},
                    )
                )
        return findings


class DanglingNetRule(BaseRule):
    rule_id = "ELEC_DANGLING_NET"
    category = "electrical"

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        findings: list[Finding] = []
        tracks = snapshot.tracks
        if not tracks:
            return findings

        # Index copper once. A pour boundary does not prove the area was filled:
        # it can veto deletion, but cannot establish connectivity.
        shapes = []
        objects = []

        def add(shape, layer, net, track_id=None, uncertain=False):
            shapes.append(shape)
            objects.append((layer, net, track_id, uncertain))

        for pad in snapshot.pads:
            add(pad_to_geometry(pad), pad.layer_id, pad.net_name)
        for via in snapshot.vias:
            add(Point(via.x_mm, via.y_mm).buffer(via.diameter_mm / 2), 12, via.net_name)
        for pour in snapshot.pours:
            if len(pour.points_mm) >= 3:
                add(Polygon(pour.points_mm).buffer(0), pour.layer_id, pour.net_name, uncertain=True)
        for trk in tracks:
            line = LineString(track_points(trk))
            add(line.buffer(max(.001, trk.width_mm / 2)), trk.layer_id, trk.net_name, trk.id)
        index = STRtree(shapes)

        for trk in tracks:
            start = Point(trk.start_x_mm, trk.start_y_mm)
            end = Point(trk.end_x_mm, trk.end_y_mm)
            tol = trk.width_mm / 2 + _CONNECT_TOL_MM
            corridor = LineString(track_points(trk)).buffer(tol)
            start_ok = end_ok = False
            named = has_net_name(trk.net_name)
            isolated = (not trk.points_mm and named and trk.layer_id in (1, 2)
                        and trk.net_name not in snapshot.unresolved_pad_nets)
            for i in index.query(corridor, predicate="intersects"):
                layer, net, other_id, uncertain = objects[i]
                if layer not in (trk.layer_id, 12) or other_id == trk.id:
                    continue
                isolated = False
                if uncertain or not same_known_net(net, trk.net_name):
                    continue
                start_ok |= shapes[i].distance(start) <= tol
                end_ok |= shapes[i].distance(end) <= tol
            if not start_ok or not end_ok:
                dangling_pts: list[Point2D] = []
                if not start_ok:
                    dangling_pts.append(Point2D(trk.start_x_mm, trk.start_y_mm))
                if not end_ok:
                    dangling_pts.append(Point2D(trk.end_x_mm, trk.end_y_mm))
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="warning",
                        message=f"存在悬空走线 {trk.id}（网络: {trk.net_name if named else '未命名'}），至少一端未连接焊盘、过孔或其它走线",
                        coordinates_mm=dangling_pts,
                        element_ids=[trk.id],
                        fixable=isolated,
                        suggestion="确认孤立残线后删除" if isolated else "存在潜在连接或信息不足，仅提示，请在编辑器核对",
                        metadata={"track_id": trk.id, "net": trk.net_name},
                    )
                )
        return findings


class CriticalRefGndRule(BaseRule):
    rule_id = "ELEC_CRITICAL_REF_GND"
    category = "electrical"

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        min_cov = float(rule_cfg.get("min_ref_coverage", 0.95))
        patterns = _compile_patterns(list(rule_cfg.get("critical_net_patterns", [])))

        use_model = semantic.is_model_driven and "critical_nets" not in semantic.invalidated_fields
        if use_model:
            names = _net_names(snapshot)
            critical_set = {resolve_name(names, n) for n in semantic.critical_nets}
            is_critical = lambda net: net in critical_set
        else:
            is_critical = lambda net: _matches_any(net, patterns)

        # 有实际填充时按填充几何算覆盖率（内环为挖空，按偶奇关系处理）；只有设计边界时
        # 退回边界并标注「近似」。同一层可能既有填充覆铜又有仅边界的覆铜，逐层记下来源。
        gnd_polys_by_layer: dict[int, list[BaseGeometry]] = defaultdict(list)
        basis_by_layer: dict[int, set[str]] = defaultdict(set)
        unparsed_gnd_layers: set[int] = set()
        suspect_layers: set[int] = set()
        for pour in snapshot.pours:
            if pour.net_name.upper() not in ("GND", "AGND", "DGND", "PGND"):
                continue
            layer = pour.layer_id
            if getattr(pour, "geometry_suspect", False):
                suspect_layers.add(layer)
                continue
            got: list[BaseGeometry] = []
            for shape in getattr(pour, "fill_shapes_mm", None) or []:
                geom = fill_geometry(shape)
                if geom is not None and geom.area > 1e-9:
                    got.append(geom)
            if got:
                basis_by_layer[layer].add("filled")
            elif len(pour.points_mm) >= 3:
                poly = Polygon(pour.points_mm)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if not poly.is_empty and poly.area > 1e-9:
                    got.append(poly)
                    basis_by_layer[layer].add("boundary")
            if got:
                gnd_polys_by_layer[layer].extend(got)
            else:
                unparsed_gnd_layers.add(layer)

        layer_unions = {layer: unary_union(polys) for layer, polys in gnd_polys_by_layer.items()}
        stack = snapshot.copper_stack
        # 双层旧工程可直接推定对面铜层。多层板不能用远层并集替代未知邻层。
        if not stack and snapshot.layer_count == 2:
            stack = [1, 2]
        observed_inner = {
            obj.layer_id for group in (snapshot.pours, snapshot.tracks) for obj in group
            if 15 <= obj.layer_id <= 46
        }
        valid_stack = (
            len(stack) >= 2 and len(stack) == len(set(stack)) == snapshot.layer_count
            and {stack[0], stack[-1]} == {1, 2} and observed_inner.issubset(stack)
        )

        findings: list[Finding] = []
        for trk in snapshot.tracks:
            net = trk.net_name.strip()
            if not net or not is_critical(net):
                continue
            line = LineString(track_points(trk))
            if line.length <= 1e-4:
                continue
            mid_x, mid_y = _track_midpoint(trk)
            if not valid_stack or trk.layer_id not in stack:
                findings.append(Finding(
                    rule_id=self.rule_id, category=self.category, severity="warning",
                    message=f"关键信号 {net} 走线 {trk.id} 的相邻参考层待核，铜层顺序信息不足",
                    coordinates_mm=[Point2D(mid_x, mid_y)], element_ids=[trk.id], fixable=False,
                    suggestion="请在编辑器中核对物理叠层和邻层 GND 覆盖",
                    metadata={"net": net, "pending": True, "neighbor_layers": [],
                              "source": semantic.source if use_model else "static"},
                ))
                continue
            neighbors = _adjacent_layers(stack, trk.layer_id)
            ref_layers = [layer for layer in neighbors if layer in layer_unions]
            pending_neighbors = [layer for layer in neighbors
                                 if layer in suspect_layers or layer in unparsed_gnd_layers]

            if not ref_layers:
                if snapshot.pours or snapshot.layer_count >= 4:
                    pending = bool(unparsed_gnd_layers or suspect_layers or pending_neighbors)
                    message = f"关键信号 {net} 走线 {trk.id} 邻层缺少 GND 参考地平面"
                    if pending_neighbors:
                        message = f"关键信号 {net} 走线 {trk.id} 邻层 GND 覆铜几何待核"
                    findings.append(
                        Finding(
                            rule_id=self.rule_id,
                            category=self.category,
                            severity="warning",
                            message=message,
                            coordinates_mm=[Point2D(mid_x, mid_y)],
                            element_ids=[trk.id],
                            fixable=False,
                            suggestion="为关键信号相邻层补充完整 GND 敷铜并避免跨分割",
                            metadata={
                                "net": net,
                                "coverage": 0.0,
                                "source": semantic.source if use_model else "static",
                                "pending": pending,
                                "neighbor_layers": neighbors,
                            },
                        )
                    )
                continue

            ref_union = unary_union([layer_unions[layer] for layer in ref_layers])
            cov = line.intersection(ref_union).length / line.length
            if cov < min_cov - 1e-4:
                ref_basis = (
                    "filled"
                    if all(basis_by_layer.get(layer) == {"filled"} for layer in ref_layers)
                    else "boundary"
                )
                basis_note = "" if ref_basis == "filled" else "（按覆铜边界估算，未解析到 POURED 实际填充）"
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="warning",
                        message=(
                            f"关键信号 {net} 走线 {trk.id} 参考地覆盖率仅 {cov * 100:.1f}%"
                            f"（要求 >= {min_cov * 100:.0f}%）{basis_note}"
                        ),
                        coordinates_mm=[Point2D(mid_x, mid_y)],
                        element_ids=[trk.id],
                        fixable=False,
                        suggestion="调整关键信号路径或补全相邻层 GND 敷铜，避免跨越电源分割槽",
                        metadata={
                            "net": net,
                            "coverage": round(cov, 4),
                            "source": semantic.source if use_model else "static",
                            "reference_layers": sorted(ref_layers),
                            "reference_basis": ref_basis,
                            "neighbor_layers": neighbors,
                            "pending": bool(unparsed_gnd_layers or suspect_layers),
                        },
                    )
                )
        return findings


class DecouplingDistanceRule(BaseRule):
    rule_id = "ELEC_DECOUPLING_DISTANCE"
    category = "electrical"

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        max_dist = float(rule_cfg.get("max_distance_mm", 3.0))
        cap_patterns = _compile_patterns(list(rule_cfg.get("cap_value_patterns", [])))
        power_patterns = _compile_patterns(["^VCC", "^VDD", "^3V3", "^5V", "^1V8", "^1V2", "^VBAT", "^AVDD", "^DVDD"])

        comp_by_des: dict[str, ComponentInfo] = {c.designator: c for c in snapshot.components}
        pads_by_comp: dict[str, list[PadInfo]] = defaultdict(list)
        for pad in snapshot.pads:
            pads_by_comp[pad.component_id].append(pad)

        pairs: list[tuple[ComponentInfo, ComponentInfo]] = []
        use_model = semantic.is_model_driven and "decoupling_pairs" not in semantic.invalidated_fields
        if use_model:
            for cap_des, ic_des in semantic.decoupling_pairs.items():
                cap = comp_by_des.get(cap_des)
                ic = comp_by_des.get(ic_des)
                if cap and ic:
                    pairs.append((cap, ic))
        else:
            ics = [c for c in snapshot.components if re.match(r"^(?:U|IC)\d", c.designator, re.I)]
            pins_by_ic = {
                ic.id: [dict(name=p.pin_name, number=p.pad_number, net=p.net_name) for p in pads_by_comp[ic.id]]
                for ic in ics
            }
            caps = [
                c
                for c in snapshot.components
                if c.designator.upper().startswith("C")
                and (_matches_any(c.value, cap_patterns) or not c.value)
            ]
            for cap in caps:
                cap_pwr_nets = {
                    p.net_name for p in pads_by_comp.get(cap.id, []) if p.net_name and _matches_any(p.net_name, power_patterns)
                }
                if not cap_pwr_nets:
                    continue
                best_ic: ComponentInfo | None = None
                best_d = float("inf")
                for ic in ics:
                    try:
                        resolve_supply(cap_pwr_nets, pins_by_ic[ic.id])
                    except ValueError:
                        continue
                    d = math.hypot(cap.x_mm - ic.x_mm, cap.y_mm - ic.y_mm)
                    if d < best_d:
                        best_d = d
                        best_ic = ic
                if best_ic is not None:
                    pairs.append((cap, best_ic))

        findings: list[Finding] = []
        for cap, ic in pairs:
            cap_pads = pads_by_comp.get(cap.id, [])
            ic_pads = pads_by_comp.get(ic.id, [])
            info = semantic.pair_evidence.get(cap.designator) if use_model else None
            if not info:
                try:
                    info = resolve_supply(
                        {p.net_name for p in cap_pads if p.net_name},
                        [dict(name=p.pin_name, number=p.pad_number, net=p.net_name) for p in ic_pads],
                    )
                except ValueError:
                    continue
            rail = info["power_net"]
            allowed = {(p["number"], p["name"]) for p in info["pins"]}
            distances = [
                (math.hypot(cp.x_mm - ip.x_mm, cp.y_mm - ip.y_mm), ip)
                for cp in cap_pads if cp.net_name == rail
                for ip in ic_pads if ip.net_name == rail and (ip.pad_number, ip.pin_name) in allowed
            ]
            if not distances:
                continue
            min_pair_dist, target = min(distances, key=lambda pair: pair[0])
            pin_label = f"{ic.designator}.{target.pad_number} {target.pin_name or '同网焊盘'}"
            suffix = "，需复核" if info["uncertainty"] else ""
            if min_pair_dist > max_dist + 1e-6:
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="info",
                        message=f"去耦候选 {cap.designator} → {pin_label}（{rail}）{min_pair_dist:.2f} mm（建议 ≤ {max_dist:.2f} mm{suffix}）",
                        coordinates_mm=[Point2D(cap.x_mm, cap.y_mm)],
                        element_ids=[cap.id, ic.id],
                        fixable=False,
                        suggestion=f"先核对 {cap.designator} 的用途与供电回路，再决定是否靠近 {pin_label}。",
                        metadata={"cap": cap.designator, "ic": ic.designator, "distance_mm": round(min_pair_dist, 4),
                                  "source": semantic.source if use_model else "static",
                                  "power_net": rail, "target_pin": target.pad_number,
                                  "pin_name": target.pin_name, "uncertainty": info["uncertainty"]},
                    )
                )
        return findings


class CapPolarityRule(BaseRule):
    """Report evidence of reversed polarity, never infer it from pad order alone."""
    rule_id = "ELEC_CAP_POLARITY"
    category = "electrical"
    _positive = re.compile(
        r"(?:VCC|VDD|VBUS|VIN|VBAT|VOUT|AVDD|DVDD|\+?\d+(?:\.\d+)?V\d*(?:[ _-]?IN)?)", re.I)

    def check(self, snapshot, rule_cfg, semantic):
        grouped = defaultdict(list)
        for p in snapshot.pads:
            grouped[p.component_id].append(p)
        findings = []
        for c in snapshot.components:
            pair = grouped[c.id]
            if len(pair) != 2 or not re.fullmatch(r"C\d+", c.designator, re.I):
                continue
            marked = [p for p in pair if p.pin_name.strip().upper() in {"+", "POS", "POSITIVE"}]
            signs = {p.pad_number for p in marked}
            if c.positive_pad:
                signs.add(c.positive_pad)
            if len(signs) != 1 or pair[0].pad_number == pair[1].pad_number:
                continue
            pos, neg = sorted(pair, key=lambda p: p.pad_number not in signs)
            if not pos.pad_number or pos.pad_number not in signs or not neg.pad_number:
                continue
            if pos.net_name.upper() not in {"GND", "AGND", "DGND", "PGND"}:
                continue
            if not self._positive.fullmatch(neg.net_name) or re.fullmatch(r"\+?0+(?:\.0+)?V0*(?:[ _-]?IN)?", neg.net_name, re.I):
                continue
            reason = "封装正负标记" if c.positive_pad else "正极引脚名"
            findings.append(Finding(
                self.rule_id, self.category, "warning",
                f"{c.designator} 疑似反接 · {reason}指向 {pos.pad_number} 脚，接 {pos.net_name}，"
                f"{neg.pad_number} 脚接 {neg.net_name}",
                coordinates_mm=[Point2D(pos.x_mm, pos.y_mm), Point2D(neg.x_mm, neg.y_mm)],
                element_ids=[pos.id, neg.id],
                suggestion="核实料号是否有极性，并核对正负端映射、实际电压与装配方向。确认前暂停投板和上电。",
                metadata=dict(designator=c.designator, evidence=reason, positive_pad=pos.pad_number,
                              positive_net=pos.net_name, other_net=neg.net_name, part=c.lcsc_part)))
        return findings


class PassiveSameNetRule(BaseRule):
    """Flag physical two-terminal R/C parts with both terminals on the same named net."""
    rule_id = "ELEC_PASSIVE_SAME_NET"
    category = "electrical"

    def check(self, snapshot, rule_cfg, semantic):
        by_component = defaultdict(list)
        for pad in snapshot.pads:
            if pad.component_id:
                by_component[pad.component_id].append(pad)
        results = []
        for c in snapshot.components:
            pads = by_component[c.id]
            if len(pads) != 2 or not re.fullmatch(r"[RC][0-9]+", c.designator, re.I):
                continue
            a, b = sorted(pads, key=lambda p: p.pad_number)
            if (not a.pad_number.strip() or not b.pad_number.strip() or a.pad_number == b.pad_number
                    or a.id == b.id or snapshot.no_connect.get(c.id)
                    or not same_known_net(a.net_name, b.net_name)):
                continue
            net = a.net_name
            if re.fullmatch(r"(?:N\.?C\.?|NO[ _-]?CONNECT|UNCONNECTED)(?:[_.-]?\d+)?", net.strip(), re.I):
                continue
            if any(p.id in snapshot.incomplete_path_ids for p in pads):
                continue
            kind = "电阻" if c.designator.upper().startswith("R") else "电容"
            origin = {"device": "器件库默认值", "pcb": "PCB 实例", "schematic": "原理图实例"}
            rating = f"{origin.get(c.value_source, '数值')} {c.value}" if c.value else "数值待核"
            results.append(Finding(
                self.rule_id, self.category, "warning",
                f"{c.designator} · {kind}两端同网（{rating}），{a.pad_number} 脚和 {b.pad_number} 脚均接 {net}",
                coordinates_mm=[Point2D(p.x_mm, p.y_mm) for p in (a, b)],
                element_ids=[a.id, b.id],
                suggestion="核对两端网络标签及设计意图。排除预留、跳线或特殊布局后再决定是否改接。",
                metadata=dict(designator=c.designator, net=net, value=c.value, value_source=c.value_source,
                              pad_numbers=[a.pad_number, b.pad_number])))
        return results
