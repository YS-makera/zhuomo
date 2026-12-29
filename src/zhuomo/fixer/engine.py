"""Safe local auto-fix engine supporting 5 deterministic fixable rules."""

from __future__ import annotations

import json
import math
import os
import hashlib
from collections import Counter, defaultdict
from dataclasses import replace
from tempfile import NamedTemporaryFile
from pathlib import Path
from typing import Any, Callable, Iterator

from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points

from zhuomo.eda.eprj3_parser import (
    format_log_line,
    load_project_snapshot,
    parse_log_file,
    resolve_project_files,
)
from zhuomo.eda.source import fingerprint
from zhuomo.fixer import guided, silk_search
from zhuomo.fixer.backup import (
    BACKUP_DIR_NAME,
    create_timestamped_backup,
    verify_untouched_records,
)
from zhuomo.models import (
    BoardSnapshot,
    CopperPourInfo,
    FixOperation,
    FixReport,
    LogRecord,
    SemanticContext,
    has_net_name,
    mil_to_mm,
    mm_to_mil,
    same_known_net,
    track_points,
)
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.electrical import fill_geometry
from zhuomo.rules.manufacturing import (
    build_outline_geometry,
    pad_to_geometry,
    via_edge_clearance_mm,
)
from zhuomo.rules.supply_chain import LcscLookupClient

DrcRunner = Callable[[Path], dict[str, Any]]

_MIN_TRACK_CLEARANCE_MM = 0.15
_PourRegion = tuple[CopperPourInfo, BaseGeometry | None]


def _via_contacts(snapshot: BoardSnapshot, moved: set[str], followed: set[str]):
    """移动过孔检查全部走线，静止过孔也要检查随动线带来的新增接触。"""
    same_net, other_net = set(), set()
    tracks = [(t, LineString(track_points(t))) for t in snapshot.tracks]
    changed_tracks = [(t, line) for t, line in tracks if t.id in followed]
    for via in snapshot.vias:
        candidates = tracks if via.id in moved else changed_tracks
        if not candidates:
            continue
        point = Point(via.x_mm, via.y_mm)
        for trk, line in candidates:
            if point.distance(line) <= (via.diameter_mm + trk.width_mm) / 2 + 1e-9:
                contacts = same_net if same_known_net(trk.net_name, via.net_name) else other_net
                contacts.add((via.id, trk.id, trk.layer_id))
    return same_net, other_net


def _follower_contacts(snapshot: BoardSnapshot, followed: set[str]):
    """按走线、铜层及对端图元记录接触。通孔焊盘（12 层）贯穿铜层。"""
    same_net, other_net = set(), set()
    for track in snapshot.tracks:
        if track.id not in followed or track.points_mm:
            continue
        line = LineString(track_points(track))
        radius = track.width_mm / 2 + 1e-9
        for other in snapshot.tracks:
            if other is track or other.layer_id != track.layer_id:
                continue
            if line.distance(LineString(track_points(other))) <= radius + other.width_mm / 2:
                contacts = same_net if same_known_net(track.net_name, other.net_name) else other_net
                kind = "圆弧" if other.points_mm else "走线"
                contacts.add((track.id, track.layer_id, kind, other.id))
        for pad in snapshot.pads:
            if pad.layer_id not in (track.layer_id, 12):
                continue
            if line.distance(pad_to_geometry(pad)) <= radius:
                contacts = same_net if same_known_net(track.net_name, pad.net_name) else other_net
                contacts.add((track.id, track.layer_id, "焊盘", pad.id))
    return same_net, other_net


def _pour_regions(snapshot: BoardSnapshot) -> Iterator[_PourRegion]:
    """按填充组保留挖空和独立铜区。没有实心填充时，边界只能用于提示待核。"""
    for pour in snapshot.pours:
        shapes = pour.fill_shapes_mm or [[pour.points_mm]]
        for shape in shapes:
            region = None
            if not pour.geometry_suspect:
                try:
                    region = fill_geometry(shape)
                except GEOSException:
                    # 几何运算失败时不能把该铜区当成空白。
                    pass
            yield pour, region


def _pour_contact_risk(
    before: BoardSnapshot, after: BoardSnapshot, moved: set[str], followed: set[str], regions: list[_PourRegion],
) -> str:
    """通孔跨层，随动线只检查所在铜层。内移不修改铺铜，原位置和新位置对照同一填充。"""
    if not regions:
        return ""
    old_vias = {v.id: v for v in before.vias if v.id in moved}
    old_tracks = {t.id: t for t in before.tracks if t.id in followed}
    objects = []
    for via in after.vias:
        if via.id in moved:
            old = old_vias[via.id]
            objects.append((f"过孔 {via.id}", via.net_name, None, via.diameter_mm / 2,
                            Point(old.x_mm, old.y_mm), Point(via.x_mm, via.y_mm)))
    for track in after.tracks:
        if track.id in followed:
            old = old_tracks[track.id]
            objects.append((f"随动线 {track.id}", track.net_name, track.layer_id, track.width_mm / 2,
                            LineString(track_points(old)), LineString(track_points(track))))
    for pour, region in regions:
        for label, net, layer, radius, start, end in objects:
            if layer is not None and pour.layer_id != layer:
                continue
            target = f"第 {pour.layer_id} 层铺铜 {pour.id}"
            if region is None or region.area <= 1e-9:
                return f"{target} 几何待核，无法确认{label}移动后的连接"
            same = same_known_net(net, pour.net_name)
            touches = end.distance(region) <= radius + 1e-9
            if not same and touches:
                if not pour.fill_shapes_mm:
                    return f"{label}可能接触异网或未知网络的{target}，仅有边界，需核对实际填充"
                return f"{label}移动后接触异网或未知网络的{target}"
            if same and pour.fill_shapes_mm and not touches and start.distance(region) <= radius + 1e-9:
                return f"{label}与同网{target}失去接触"
    return ""


def _via_pad_distance_mm(via_pt: Point, pad) -> float:
    """过孔圆心到焊盘铜皮边界的距离；圆焊盘用解析圆避免多边形近似误差。"""
    if pad.shape.upper() in ("ROUND", "CIRCLE") and abs(pad.width_mm - pad.height_mm) < 1e-4:
        return math.hypot(via_pt.x - pad.x_mm, via_pt.y - pad.y_mm) - pad.width_mm / 2.0
    return via_pt.distance(pad_to_geometry(pad))


def _via_copper_contacts(snapshot: BoardSnapshot, moved: set[str]):
    """被移过孔贯穿各铜层，记录其与其它过孔、焊盘的同网、未知网络和异网接触。"""
    same_net, other_net, unknown_net = set(), set(), set()
    moved_vias = [v for v in snapshot.vias if v.id in moved]
    if not moved_vias:
        return same_net, other_net, unknown_net
    for via in moved_vias:
        point = Point(via.x_mm, via.y_mm)
        via_rad = via.diameter_mm / 2 + 1e-9
        for other in snapshot.vias:
            if other.id == via.id:
                continue
            if math.hypot(via.x_mm - other.x_mm, via.y_mm - other.y_mm) <= via_rad + other.diameter_mm / 2:
                entry = (via.id, "过孔", other.id)
                if same_known_net(via.net_name, other.net_name):
                    same_net.add(entry)
                else:
                    other_net.add(entry)
                    if not has_net_name(other.net_name):
                        unknown_net.add(entry)
        for pad in snapshot.pads:
            if _via_pad_distance_mm(point, pad) <= via_rad:
                entry = (via.id, "焊盘", pad.id)
                if same_known_net(via.net_name, pad.net_name):
                    same_net.add(entry)
                else:
                    other_net.add(entry)
                    if not has_net_name(pad.net_name):
                        unknown_net.add(entry)
    return same_net, other_net, unknown_net


def _move_contact_risk(
    before: BoardSnapshot, after: BoardSnapshot, moved: set[str], followed: set[str],
    regions: list[_PourRegion] | None = None,
) -> str:
    """预览与写后使用同一接触判据。仅比较网络名无法识别随动线旋转或过孔脱开导致的断路。"""
    prior, foreign = _via_contacts(before, moved, followed)
    current, new_foreign = _via_contacts(after, moved, followed)
    if new_foreign - foreign:
        via_id, track_id, layer = min(new_foreign - foreign)
        return f"第 {layer} 层走线 {track_id} 新增与异网或未知网络过孔 {via_id} 的接触"
    lost = prior - current
    if lost:
        via_id, track_id, layer = min(lost)
        return f"过孔 {via_id} 与第 {layer} 层走线 {track_id} 失去接触"
    prior_copper, foreign_copper, prior_unknown = _via_copper_contacts(before, moved)
    current_copper, new_foreign_copper, current_unknown = _via_copper_contacts(after, moved)
    if prior_copper - current_copper:
        via_id, kind, obj = min(prior_copper - current_copper)
        return f"过孔 {via_id} 与同网{kind} {obj} 失去接触"
    if prior_unknown - current_unknown:
        via_id, kind, obj = min(prior_unknown - current_unknown)
        return f"过孔 {via_id} 原接触未知网络{kind} {obj}，无法确认移动后的连接"
    if new_foreign_copper - foreign_copper:
        via_id, kind, obj = min(new_foreign_copper - foreign_copper)
        return f"过孔 {via_id} 新增与异网或未知网络{kind} {obj} 的接触"
    if followed:
        prior, foreign = _follower_contacts(before, followed)
        current, new_foreign = _follower_contacts(after, followed)
        if prior - current:
            track_id, layer, kind, obj = min(prior - current)
            return f"第 {layer} 层随动线 {track_id} 与同网{kind} {obj} 失去接触"
        if new_foreign - foreign:
            track_id, layer, kind, obj = min(new_foreign - foreign)
            return f"第 {layer} 层随动线 {track_id} 新增与异网或未知网络{kind} {obj} 的接触"
    if regions is None:
        regions = list(_pour_regions(after))
    return _pour_contact_risk(before, after, moved, followed, regions)


def _outline_polygon(snapshot: BoardSnapshot) -> Polygon | None:
    for seg in snapshot.outlines:
        if len(seg.points_mm) >= 3:
            pts = list(seg.points_mm)
            if math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 0.05:
                poly = Polygon(pts)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if not poly.is_empty:
                    return poly
    return None


def _with_silk(board, silk, pos):
    moved = replace(silk, x_mm=pos[0], y_mm=pos[1])
    return replace(board, silkscreens=[moved if s.id == silk.id else s for s in board.silkscreens])


def illustrate_silk(board, findings, cfg):
    """Read-only visual aid. Never build write operations from incomplete projects."""
    outline = guided.closed_outline(board)
    if outline is None:
        return {}
    rule = cfg.get("rules", {}).get("MFG_SILKSCREEN_OVERLAP", {})
    by_id = {s.id: s for s in board.silkscreens}
    moves = {}
    for f in findings:
        if f.rule_id != "MFG_SILKSCREEN_OVERLAP" or not f.fixable:
            continue
        silk = by_id[f.metadata["silkscreen_id"]]
        move = silk_search.search(silk, board, rule, outline, allow_grid=True)
        if move:
            pos = move.pos
            moves[silk.id] = pos
            board = _with_silk(board, silk, pos)
    return moves


def _replace_bytes(target: Path, data: bytes) -> None:
    """Publish a complete file on the same volume, never a partial log."""
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        stage = Path(tmp.name)
    try:
        with open(stage, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        stage.replace(target)
    finally:
        stage.unlink(missing_ok=True)


def _checked_drc(runner: DrcRunner, project: Path) -> dict[str, Any]:
    result = runner(project)
    if not isinstance(result, dict):
        raise ValueError("DRC 未返回有效结果")
    count = result.get("violationCount")
    passed = result.get("passed")
    items = result.get("violations", [])
    if (type(count) is not int or count < 0 or type(passed) is not bool
            or result.get("error")
            # passed 与 violationCount 必须自洽，宁可拒绝也不要基于矛盾结果回滚/放行
            or passed != (count == 0)
            or not isinstance(items, list) or len(items) != count
            or any(not isinstance(item, dict) or not item for item in items)):
        raise ValueError(f"DRC 结果无效: {result.get('error') or result}")
    for item in items:
        for field in ("minDistance", "clearance"):
            value = item.get(field)
            if value is not None and (type(value) not in (float, int) or not math.isfinite(value)):
                raise ValueError(f"DRC {field} 必须是有限数值，收到 {value!r}")
    return result


# A move can change position, text and result order without changing the objects.
# Some runners additionally identify the associated nets.
_VIOLATION_IDENTITY_FIELDS = (
    "ruleName", "errorType", "layerIds", "obj1", "obj1Type", "obj2", "obj2Type",
    "net", "netName", "net1", "net2", "netName1", "netName2",
)


def _violation_identity(item: dict[str, Any]) -> str:
    detail = {key: item[key] for key in _VIOLATION_IDENTITY_FIELDS if item.get(key) is not None}
    if isinstance(detail.get("layerIds"), list):
        detail["layerIds"] = sorted(detail["layerIds"], key=str)
    return json.dumps(detail, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _violations(result: dict[str, Any]) -> Counter[str]:
    return Counter(_violation_identity(item) for item in result.get("violations", []))


def _severity_groups(result: dict[str, Any]):
    """Compare only like measurements. Larger scores mean worse clearance."""
    groups = defaultdict(list)
    for item in result.get("violations", []):
        actual, required = item.get("minDistance"), item.get("clearance")
        key = (_violation_identity(item), actual is not None, required is not None)
        if actual is None and required is None:
            score = 0  # Counts only, no spacing data for this rule.
        elif actual is None:
            score = required
        elif required is None:
            score = -actual
        else:
            score = required - actual
        groups[key].append((score, item))
    return groups


def _metric_label(item: dict[str, Any], field: str) -> str:
    value = item.get(field)
    # 报错面向用户：DRC 明细里的 minDistance/clearance 是厂商原始单位（4.1.128 上 1 单位 = 10 mil），
    # 直接打印裸数字容易被误读成毫米，这里显式标注单位来源。
    return "未提供" if value is None else f"{value:.10g}（EDA 原始单位）"


def _check_drc_change(before: dict[str, Any], after: dict[str, Any]) -> None:
    """Reject new violations or a worse spacing deficit, even with fewer total findings."""
    counts = f"({before['violationCount']} → {after['violationCount']})"
    added = _violations(after) - _violations(before)
    if added:
        raise ValueError(f"DRC 恶化 {counts}，新增或变更 {sum(added.values())} 条违规，首项 {next(iter(added))}")
    # Internal checks have counts only.
    if after["violationCount"] > before["violationCount"] or (before["passed"] and not after["passed"]):
        raise ValueError(f"DRC 恶化 {counts}")

    previous = _severity_groups(before)
    for key, current in _severity_groups(after).items():
        prior = previous.get(key, [])
        if len(current) > len(prior):
            raise ValueError(f"DRC 间距字段变化，无法核对 {counts}，请复核 {key[0]}")
        # Pair worst to worst so input order and duplicate violations cannot hide a regression.
        prior.sort(key=lambda pair: pair[0], reverse=True)
        current.sort(key=lambda pair: pair[0], reverse=True)
        for (old_score, old), (new_score, new) in zip(prior, current):
            if new_score > old_score + 1e-9:
                raise ValueError(
                    f"DRC 间距恶化 {counts}，{key[0]}，"
                    f"minDistance {_metric_label(old, 'minDistance')} → {_metric_label(new, 'minDistance')}，"
                    f"clearance {_metric_label(old, 'clearance')} → {_metric_label(new, 'clearance')}"
                )


class FixEngine:
    """Applies safe, reversible, local fixes for 5 fixable rules."""

    def __init__(
        self,
        config: dict[str, Any],
        supply_client: LcscLookupClient | None = None,
        drc_runner: DrcRunner | None = None,
    ) -> None:
        self.config = config
        self.supply_client = supply_client or LcscLookupClient()
        self.drc_runner = drc_runner

    def run(
        self,
        project_path: str | Path,
        apply: bool = False,
        only_rules: set[str] | None = None,
        semantic: SemanticContext | None = None,
        confirmed_lcsc: dict[str, str] | None = None,
        fix_log_path: str | Path | None = None,
        expected_source: str | None = None,
        selection: dict | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> FixReport:
        def notify(message):
            if progress is not None:
                try:
                    progress(message)
                except Exception:
                    # A disconnected progress sink must not break an in-flight transaction.
                    pass

        # 先取字节基线，再解析快照：整段检查（含联网查料）期间的任何外部改动都能被发现
        project_dir, pcb_path, _ = resolve_project_files(project_path)
        baseline_bytes = pcb_path.read_bytes() if pcb_path is not None else b""

        snapshot = load_project_snapshot(project_path)
        if expected_source is not None and snapshot.source["sha256"] != expected_source:
            return FixReport(project_path=str(snapshot.project_path), applied=False, apply_requested=apply,
                             rollback_reason="工程已变化，请重新预览")
        source = snapshot.source["sha256"]
        selected = guided.selected_items(selection, source) if selection is not None else None
        restricted = guided.isolated_outline(snapshot)
        if snapshot.source.get("issues") and (
            restricted is None or only_rules != {guided.SILK}
            or (apply and (selected is None or self.drc_runner is None))
        ):
            return FixReport(project_path=str(snapshot.project_path), applied=False, apply_requested=apply,
                             rollback_reason="工程完整性待核，已停止。" + "；".join(snapshot.source["issues"]))
        engine = RuleEngine(self.config, supply_client=self.supply_client)
        check_report = engine.run(snapshot, semantic=semantic, only_rules=only_rules)

        if snapshot.pcb_file is None:
            return FixReport(project_path=str(snapshot.project_path), applied=False, apply_requested=apply)

        original = baseline_bytes
        if snapshot.pcb_file.read_bytes() != original:
            return FixReport(
                project_path=str(snapshot.project_path),
                applied=False, apply_requested=apply,
                rollback_reason="工程在检查期间被其他程序修改，请重新预览（DRC 或联网查料耗时较长时要留意）",
            )
        parsed = parse_log_file(snapshot.pcb_file)
        pcb_doc = parsed.get_primary_doc("PCB")
        if pcb_doc is None:
            return FixReport(project_path=str(snapshot.project_path), applied=False, apply_requested=apply)

        if parsed.documents[-1] is not pcb_doc:
            return FixReport(project_path=str(snapshot.project_path), applied=False, apply_requested=apply,
                             rollback_reason="目标 PCB 文档不在文件末尾，无法安全追加记录，已中止")
        active = pcb_doc.active_records()
        next_ticket = parsed.max_ticket() + 1

        operations: list[FixOperation] = []
        allowed_records: set[tuple[int, str, str]] = set()
        new_records: list[LogRecord] = []
        doc_index = parsed.documents.index(pcb_doc)

        def _append_record(rec_type: str, rec_id: str, body: Any) -> None:
            nonlocal next_ticket
            raw = format_log_line(rec_type, rec_id, next_ticket, body)
            new_records.append(
                LogRecord(
                    type=rec_type,
                    id=rec_id,
                    ticket=next_ticket,
                    body=body,
                    raw_line=raw,
                    doc_index=doc_index,
                    deleted=(body == "" or body is None),
                )
            )
            allowed_records.add((doc_index, rec_type, rec_id))
            next_ticket += 1

        rules_cfg = self.config.get("rules", {})
        outline_geom = build_outline_geometry(snapshot.outlines)
        outline_poly = _outline_polygon(snapshot)
        planned_board = snapshot
        pour_regions = None
        planned_lines: set[str] = set()

        silk_outline = restricted if restricted is not None else guided.closed_outline(snapshot)
        items = []
        config_hash = guided.digest(self.config)

        def _add_op(op):
            operations.append(op)
            if op.status == "planned":
                items.append(guided.planned_item(plan_key, source, config_hash, op, new_records[record_start:]))

        for finding in check_report.findings:
            if not finding.fixable:
                continue
            plan_key = guided.finding_key(finding)
            record_start = len(new_records)
            if selected is not None and plan_key not in selected:
                continue
            if restricted is not None and finding.rule_id != guided.SILK:
                continue

            if finding.rule_id == "MFG_SILKSCREEN_OVERLAP":
                sid = str(finding.metadata.get("silkscreen_id") or "")
                silk = next((s for s in snapshot.silkscreens if s.id == sid), None)
                if silk is None:
                    continue
                rcfg = rules_cfg.get("MFG_SILKSCREEN_OVERLAP", {})
                move = silk_search.search(silk, planned_board, rcfg,
                                          silk_outline if silk_outline is not None else outline_poly,
                                          allow_grid=silk_outline is not None)
                if move is None:
                    _add_op(
                        FixOperation(
                            rule_id=finding.rule_id,
                            element_id=sid,
                            action="move_silkscreen",
                            before={"x_mm": round(silk.x_mm, 3), "y_mm": round(silk.y_mm, 3)},
                            after={},
                            reason="周边未找到满足安全间距的丝印空位，已跳过并交由人工调整",
                            status="skipped",
                        )
                    )
                    continue
                pos = move.pos
                nx_mm, ny_mm = pos
                rec_key = next(((t, sid) for t in ("ATTR", "STRING", "TEXT") if (t, sid) in active), None)
                orig_rec = active.get(rec_key)
                if (orig_rec is None or not isinstance(orig_rec.body, dict) or orig_rec.body.get("locked")
                        or (restricted is not None and not guided.movable_text(active, silk))):
                    _add_op(FixOperation(finding.rule_id, sid, "move_silkscreen",
                        {"x_mm": silk.x_mm, "y_mm": silk.y_mm}, {}, "丝印记录缺失或锁定，请在编辑器核对", "skipped"))
                    continue
                planned_board = _with_silk(planned_board, silk, pos)
                updated_body = dict(orig_rec.body)
                updated_body["x"] = round(mm_to_mil(nx_mm), 4)
                updated_body["y"] = round(mm_to_mil(ny_mm), 4)
                _append_record(rec_key[0], sid, updated_body)
                _add_op(
                    FixOperation(
                        rule_id=finding.rule_id,
                        element_id=sid,
                        action="move_silkscreen",
                        before={"x_mm": round(silk.x_mm, 3), "y_mm": round(silk.y_mm, 3),
                                "clearance_mm": finding.metadata["clearance_mm"]},
                        after={"x_mm": round(nx_mm, 4), "y_mm": round(ny_mm, 4),
                               "clearance_mm": round(move.clearance_mm, 6)},
                        reason=f"{move.method}，保留丝印朝向，要求净距 ≥ {finding.metadata['required_mm']:g} mm",
                        status="planned",
                    )
                )

            elif finding.rule_id == "MFG_VIA_TO_EDGE":
                vid = str(finding.metadata.get("via_id") or "")
                via = next((v for v in snapshot.vias if v.id == vid), None)
                if via is None or outline_geom is None:
                    continue
                rcfg = rules_cfg.get("MFG_VIA_TO_EDGE", {})
                min_dist = float(rcfg.get("min_distance_mm", 0.30))
                margin = float(rcfg.get("inset_margin_mm", 0.05))
                if pour_regions is None:
                    # 预演期间不改铺铜，仅构造一次复杂填充。写后复检另从磁盘重建。
                    pour_regions = list(_pour_regions(snapshot))
                plan = self._plan_via_inward_move(via, planned_board, outline_geom, outline_poly,
                                                  min_dist, margin, pour_regions)
                if plan["skipped"]:
                    _add_op(
                        FixOperation(
                            rule_id=finding.rule_id,
                            element_id=vid,
                            action="move_via_inward",
                            before={"x_mm": round(via.x_mm, 3), "y_mm": round(via.y_mm, 3)},
                            after={},
                            reason=str(plan["reason"]),
                            status="skipped",
                        )
                    )
                    continue

                refs = [("VIA", vid)] + [("LINE", tid) for tid, _ in plan["attached_tracks"]]
                if any(key not in active or active[key].body.get("locked") for key in refs):
                    _add_op(FixOperation(finding.rule_id, vid, "move_via_inward", {}, {},
                                                   "过孔或关联走线已锁定或不存在", "skipped"))
                    continue
                followed = {tid for tid, _ in plan["attached_tracks"]}
                if planned_lines & followed:
                    _add_op(FixOperation(finding.rule_id, vid, "move_via_inward", {}, {},
                                                   "同一走线已随另一过孔移动，请复检后重试", "skipped"))
                    continue
                planned_lines.update(followed)
                planned_board = plan["candidate"]
                nx_mm, ny_mm = plan["new_xy_mm"]
                nx_mil, ny_mil = round(mm_to_mil(nx_mm), 4), round(mm_to_mil(ny_mm), 4)
                orig_via = active.get(("VIA", vid))
                if orig_via and isinstance(orig_via.body, dict):
                    ub = dict(orig_via.body)
                    if "centerX" in ub or "centerY" in ub:
                        ub.update(centerX=nx_mil, centerY=ny_mil)
                    if "x" in ub or "y" in ub or "centerX" not in ub:
                        ub.update(x=nx_mil, y=ny_mil)
                    _append_record("VIA", vid, ub)
                for trk_id, end_which in plan["attached_tracks"]:
                    orig_trk = active.get(("LINE", trk_id))
                    if orig_trk and isinstance(orig_trk.body, dict):
                        tb = dict(orig_trk.body)
                        if end_which == "start":
                            tb["startX"] = nx_mil
                            tb["startY"] = ny_mil
                        else:
                            tb["endX"] = nx_mil
                            tb["endY"] = ny_mil
                        _append_record("LINE", trk_id, tb)

                _add_op(
                    FixOperation(
                        rule_id=finding.rule_id,
                        element_id=vid,
                        action="move_via_inward",
                        before={"x_mm": round(via.x_mm, 3), "y_mm": round(via.y_mm, 3)},
                        after={
                            "x_mm": round(nx_mm, 4),
                            "y_mm": round(ny_mm, 4),
                            "followed_tracks": [t[0] for t in plan["attached_tracks"]],
                        },
                        reason=f"过孔距板边过近，已沿法线内移至距板边 >= {min_dist:.2f}mm",
                        status="planned",
                    )
                )

            elif finding.rule_id == "MFG_BOARD_OUTLINE_OPEN":
                open_pts = finding.metadata.get("open_endpoints_mm") or []
                gap_mm = float(finding.metadata.get("gap_mm") or 0.0)
                max_gap = float(rules_cfg.get("MFG_BOARD_OUTLINE_OPEN", {}).get("max_gap_mm", 1.0))
                layer = snapshot.outline_layer_id
                if snapshot.outline_write_block or layer is None or len(open_pts) != 2 or gap_mm > max_gap:
                    _add_op(
                        FixOperation(
                            rule_id=finding.rule_id,
                            element_id="outline",
                            action="close_board_outline",
                            before={"open_endpoints_mm": open_pts, "gap_mm": gap_mm},
                            after={},
                            reason=snapshot.outline_write_block or "无法确定板框层或缺口超出自动闭合范围，请手动修补",
                            status="skipped",
                        )
                    )
                    continue
                p1, p2 = open_pts[0], open_pts[1]
                # Reproduce the same proposed record on a second, selected preview.
                new_poly_id = guided.digest([source, plan_key])[:16]
                if any(rid == new_poly_id for _, rid in active):
                    continue
                _append_record(
                    "POLY",
                    new_poly_id,
                    {
                        "partitionId": "",
                        "groupId": 0,
                        "netName": "",
                        "layerId": layer,
                        # The editor drops standalone copper LINE records on the outline layer.
                        "path": [round(mm_to_mil(p1[0]), 4), round(mm_to_mil(p1[1]), 4), "L",
                                 round(mm_to_mil(p2[0]), 4), round(mm_to_mil(p2[1]), 4)],
                        "polyType": "NORMAL",
                        "width": round(mm_to_mil(snapshot.outlines[0].width_mm), 4),
                        "specialColor": None,
                        "locked": False,
                        "zIndex": -1,
                    },
                )
                _add_op(
                    FixOperation(
                        rule_id=finding.rule_id,
                        element_id=new_poly_id,
                        action="close_board_outline",
                        before={"open_endpoints_mm": open_pts, "gap_mm": gap_mm},
                        after={"closed_segment": [p1, p2], "layer_id": layer},
                        reason=f"补全板框层（layerId={layer}）闭合线段",
                        status="planned",
                    )
                )

            elif finding.rule_id == "SUP_MISSING_LCSC":
                cid = str(finding.metadata.get("component_id") or "")
                des = str(finding.metadata.get("designator") or "")
                cands = list(finding.metadata.get("candidates") or [])
                chosen = (confirmed_lcsc or {}).get(des) or (cands[0] if cands else "")
                if not chosen:
                    _add_op(
                        FixOperation(
                            rule_id=finding.rule_id,
                            element_id=cid,
                            action="fill_lcsc_part",
                            before={"designator": des, "lcsc": ""},
                            after={},
                            reason="未检索到唯一匹配的立创编号，请人工确认后补填",
                            status="skipped",
                        )
                    )
                    continue
                comp = next((c for c in snapshot.components if c.id == cid), None)
                attr_id = (comp.attr_ids.get("Supplier Part") if comp else None) or f"{cid}sp"
                orig_attr = active.get(("ATTR", attr_id))
                if orig_attr and isinstance(orig_attr.body, dict):
                    ab = dict(orig_attr.body)
                    ab["value"] = chosen
                else:
                    ab = {
                        "parentId": cid,
                        "layerId": 3,
                        "key": "Supplier Part",
                        "value": chosen,
                        "keyVisible": False,
                        "valueVisible": False,
                    }
                _append_record("ATTR", attr_id, ab)
                _add_op(
                    FixOperation(
                        rule_id=finding.rule_id,
                        element_id=attr_id,
                        action="fill_lcsc_part",
                        before={"designator": des, "lcsc": ""},
                        after={"designator": des, "lcsc": chosen},
                        reason="从器件库匹配并补填立创编号（Supplier Part）",
                        status="planned",
                    )
                )

            elif finding.rule_id == "ELEC_DANGLING_NET":
                tid = str(finding.metadata.get("track_id") or "")
                trk = next((t for t in snapshot.tracks if t.id == tid), None)
                if trk is None or not has_net_name(trk.net_name) or ("LINE", tid) not in active:
                    continue
                if active["LINE", tid].body.get("locked"):
                    _add_op(FixOperation(finding.rule_id, tid, "delete_dangling_track", {}, {},
                                                   "走线已锁定", "skipped"))
                    continue
                _append_record("LINE", tid, "")
                _add_op(
                    FixOperation(
                        rule_id=finding.rule_id,
                        element_id=tid,
                        action="delete_dangling_track",
                        before={
                            "start_mm": [round(trk.start_x_mm, 3), round(trk.start_y_mm, 3)],
                            "end_mm": [round(trk.end_x_mm, 3), round(trk.end_y_mm, 3)],
                            "net": trk.net_name,
                        },
                        after={"deleted": True},
                        reason="删除无连接悬空走线",
                        status="planned",
                    )
                )

        if selected is not None and (
            len(items) != len(selected) or {i["key"]: i for i in items} != selected
        ):
            return FixReport(project_path=str(snapshot.project_path), applied=False, apply_requested=apply,
                             rollback_reason="所选操作与重新计算的计划不符，请重新预览")
        if not apply or not new_records:
            return FixReport(
                project_path=str(snapshot.project_path),
                applied=False, apply_requested=apply,
                operations=operations,
                selection=dict(schema=guided.SCHEMA, source_sha256=source, items=items),
            )

        pcb = snapshot.pcb_file
        project = snapshot.project_path
        log_target = Path(fix_log_path).absolute() if fix_log_path else project / "fix_log.json"
        backups = project / BACKUP_DIR_NAME
        if (log_target.suffix.lower() != ".json" or not log_target.parent.is_dir()
                or log_target.is_symlink() or (log_target.exists() and not log_target.is_file())
                or log_target.resolve().is_relative_to(backups)
                or backups.resolve() != backups or pcb.resolve() != pcb):
            return FixReport(project_path=str(project), applied=False, apply_requested=True,
                             rollback_reason="PCB、备份目录或修复日志位置异常，请使用独立的 JSON 日志")
        notify("备份工程")
        backup_dir = create_timestamped_backup(project)
        backup_pcb = backup_dir / pcb.relative_to(project)
        drc_before = {}
        drc_after = {}
        untouched_ok = None
        rollback_reason = None
        rolled_back = written = False
        try:
            if self.drc_runner:
                notify("写入前原生 DRC · 准备画布并检查原板")
                drc_before = _checked_drc(self.drc_runner, project)
            else:
                count = sum(f.severity == "error" for f in check_report.findings)
                drc_before = dict(passed=count == 0, violationCount=count, source="internal_baseline")

            # 只追加，不重写：整份文件重新序列化会把 CRLF 换成 LF、丢掉不含 || 的行，
            # 让「未涉及区域零差异」变成一句空话。这里保留原始字节，仅在其后追加新记录。
            eol = b"\r\n" if b"\r\n" in original else b"\n"
            appendix = b""
            if original and not original.endswith((b"\n", b"\r")):
                # 末行若缺记录分隔符，必须先补 `|` 再换行，否则会与下一条记录粘在一起
                appendix += (b"" if original.endswith(b"|") else b"|") + eol
            appendix += b"".join(
                format_log_line(rec.type, rec.id, rec.ticket, rec.body).encode("utf-8") + eol
                for rec in new_records
            )
            candidate = original + appendix
            if backup_pcb.read_bytes() != original or pcb.read_bytes() != original:
                raise ValueError("工程已被其他程序修改，请重新预览")
            if (resolve_project_files(project_path) != (project, pcb, snapshot.sch_files)
                    or fingerprint(project, pcb, snapshot.sch_files) != snapshot.source["sha256"]):
                raise ValueError("工程已变化，请重新预览")
            _replace_bytes(pcb, candidate)
            written = True
            notify("已写入，正在重读并核对非目标记录")
            untouched_ok, diffs = verify_untouched_records(backup_pcb, pcb, allowed_records)
            if not untouched_ok:
                raise ValueError(f"未涉及区域一致性校验失败: {'; '.join(diffs[:5])}")

            after_snap = load_project_snapshot(project_path)
            if (after_snap.sch_files != snapshot.sch_files
                    or fingerprint(backup_dir, backup_pcb,
                                   [backup_dir / p.relative_to(project) for p in snapshot.sch_files]) != source
                    or fingerprint(project, pcb, snapshot.sch_files, original_pcb=original) != source):
                raise ValueError("备份、原理图或工程清单在写入期间发生变化")
            if after_snap.pcb_file != pcb:
                raise ValueError("复检所选 PCB 已变化")
            # Native DRC may omit nets. A move must preserve both the via and its tracks.
            if any(op.action == "move_via_inward" and op.status == "planned" for op in operations):
                nets = {("VIA", v.id): v.net_name for v in after_snap.vias}
                nets.update({("LINE", t.id): t.net_name for t in after_snap.tracks if not t.points_mm})
                for rec in new_records:
                    key = rec.type, rec.id
                    if rec.type in ("VIA", "LINE") and not rec.deleted:
                        expected = active[key].body.get("netName") or ""
                        if nets.get(key) != expected:
                            raise ValueError(f"{rec.type} {rec.id} 网络变化：{expected} → {nets.get(key, '图元缺失')}")
                moved = {r.id for r in new_records if r.type == "VIA"}
                followed = {r.id for r in new_records if r.type == "LINE" and not r.deleted}
                risk = _move_contact_risk(snapshot, after_snap, moved, followed)
                if risk:
                    raise ValueError(risk)
            after = engine.run(after_snap, semantic=semantic, only_rules=only_rules)
            for op in operations:
                if op.status != "planned":
                    continue
                if op.action in ("move_via_inward", "move_silkscreen"):
                    elements = after_snap.vias if op.action == "move_via_inward" else after_snap.silkscreens
                    item = next((el for el in elements if el.id == op.element_id), None)
                    if item is None or any(abs(getattr(item, k) - op.after[k]) > .0001 for k in ("x_mm", "y_mm")):
                        raise ValueError(f"{op.element_id} 重读坐标与预览不符")
                if op.action == "close_board_outline" and (
                    after_snap.outline_layer_id != op.after["layer_id"]
                    or not any(seg.id == op.element_id for seg in after_snap.outlines)
                ):
                    raise ValueError("重读板框层或新增闭合线段与预览不符")
                if op.action == "delete_dangling_track" and any(t.id == op.element_id for t in after_snap.tracks):
                    raise ValueError(f"{op.element_id} 走线删除未生效")
                if op.action == "fill_lcsc_part" and not any(
                    c.designator == op.after["designator"] and c.lcsc_part == op.after["lcsc"]
                    for c in after_snap.components
                ):
                    raise ValueError("重读料号与预览不符")
                if any(f.rule_id == op.rule_id and (op.element_id in f.element_ids
                       or op.action == "close_board_outline") for f in after.findings):
                    raise ValueError(f"{op.element_id} 目标告警仍存在")
            if self.drc_runner:
                notify("写入后原生 DRC · 独立重新打开并复检")
                drc_after = _checked_drc(self.drc_runner, project)
            else:
                count = sum(f.severity == "error" for f in after.findings)
                drc_after = dict(passed=count == 0, violationCount=count, source="internal_recheck")
            _check_drc_change(drc_before, drc_after)
            if (resolve_project_files(project_path) != (project, pcb, snapshot.sch_files)
                    or fingerprint(project, pcb, snapshot.sch_files) != after_snap.source["sha256"]):
                raise ValueError("复检期间工程被其他程序修改")
            if pcb.read_bytes() != candidate:
                raise ValueError("复检期间 PCB 被其他程序修改")
        except Exception as exc:
            state = "写入前中止"
            if written:
                notify("复检异常，正在核对回滚条件")
                if pcb.is_file() and pcb.read_bytes() == candidate:
                    try:
                        _replace_bytes(pcb, original)
                        rolled_back = True
                        state = "已回滚 PCB"
                    except Exception as restore_exc:  # 回滚本身失败：必须留下可追踪的日志，不能再抛
                        state = f"回滚写入失败（{restore_exc}），工程仍是被修改状态，请用备份手工还原"
                else:
                    state = "检测到并发修改，未覆盖当前文件，请人工对照备份"
            rollback_reason = f"{state}，检查失败: {exc}"
        for op in operations:
            if op.status == "planned":
                if rollback_reason:
                    op.status = "rolled_back" if rolled_back else ("conflict" if written else "skipped")
                else:
                    op.status = "applied"

        report = FixReport(
            project_path=str(snapshot.project_path),
            applied=rollback_reason is None,
            apply_requested=apply,
            backup_path=str(backup_dir),
            operations=operations,
            untouched_verified=untouched_ok,
            drc_before=drc_before,
            drc_after=drc_after,
            rolled_back=rolled_back,
            rollback_reason=rollback_reason,
        )

        if report.applied:
            report.undo = dict(before=source, after=after_snap.source["sha256"],
                               pcb=pcb.relative_to(project).as_posix(),
                               original=hashlib.sha256(original).hexdigest(),
                               modified=hashlib.sha256(candidate).hexdigest())
        # Keep a per-run receipt even when the next attempt replaces the default log.
        receipt = backup_dir / "fix_log.json"
        report.fix_log_path = str(log_target)
        payload = json.dumps(report.to_dict(), indent=2, ensure_ascii=False).encode("utf-8")
        try:
            _replace_bytes(receipt, payload)
        except OSError:
            _replace_bytes(log_target, payload)
        else:
            try:
                _replace_bytes(log_target, payload)
            except OSError:
                report.fix_log_path = str(receipt)
        return report

    @staticmethod
    def _plan_via_inward_move(
        via,
        snapshot: BoardSnapshot,
        outline_geom,
        outline_poly: Polygon | None,
        min_dist: float,
        margin: float,
        pour_regions: list[_PourRegion] | None = None,
    ) -> dict[str, Any]:
        if not has_net_name(via.net_name):
            return {"skipped": True, "reason": f"过孔 {via.id} 网络名未知，无法确认连接，已跳过内移"}
        cur_clearance = via_edge_clearance_mm(via, outline_geom)
        needed = (min_dist + margin) - cur_clearance
        if needed <= 0:
            needed = margin

        via_pt = Point(via.x_mm, via.y_mm)
        edge_pt, _ = nearest_points(outline_geom, via_pt)

        if outline_poly is not None:
            cx, cy = outline_poly.centroid.x, outline_poly.centroid.y
        else:
            cx, cy = via.x_mm, via.y_mm

        dx = via.x_mm - edge_pt.x
        dy = via.y_mm - edge_pt.y
        if math.hypot(dx, dy) < 1e-6:
            dx, dy = cx - via.x_mm, cy - via.y_mm
        else:
            if (cx - edge_pt.x) * dx + (cy - edge_pt.y) * dy < 0:
                dx, dy = -dx, -dy

        length = math.hypot(dx, dy)
        if length < 1e-6:
            return {"skipped": True, "reason": "无法确定板内法线方向，已跳过并交由人工处理"}

        nx = via.x_mm + (dx / length) * needed
        ny = via.y_mm + (dy / length) * needed
        new_pt = Point(nx, ny)
        if outline_poly is not None and not outline_poly.contains(new_pt):
            return {"skipped": True, "reason": "内移后过孔超出板框范围，需要人工调整"}

        attached: list[tuple[str, str]] = []
        via_rad = via.diameter_mm / 2.0
        for trk in snapshot.tracks:
            line = LineString(track_points(trk))
            same_net = same_known_net(via.net_name, trk.net_name)
            contact_distance = via_rad + trk.width_mm / 2
            old_distance = via_pt.distance(line)
            if not same_net:
                if old_distance <= via_rad + max(0.05, trk.width_mm / 2):
                    return {"skipped": True, "reason": f"过孔 {via.id} 接近异网走线 {trk.id}，涉及重布线已自动跳过"}
                if new_pt.distance(line) - contact_distance < _MIN_TRACK_CLEARANCE_MM:
                    return {"skipped": True, "reason": f"过孔 {via.id} 内移将与网络 {trk.net_name or trk.id} 走线冲突，需人工重布线"}
                continue

            # 圆弧按采样折线保守留量。只有唯一、对准过孔中心的直线端点能安全随动。
            if old_distance > contact_distance + (0.05 if trk.points_mm else 1e-9):
                continue
            start_dist = math.hypot(trk.start_x_mm - via.x_mm, trk.start_y_mm - via.y_mm)
            end_dist = math.hypot(trk.end_x_mm - via.x_mm, trk.end_y_mm - via.y_mm)
            at_start, at_end = start_dist <= 0.001, end_dist <= 0.001
            if trk.points_mm or at_start == at_end:
                if trk.points_mm:
                    reason = "接触圆弧"
                elif at_start and at_end:
                    reason = "两端均位于过孔中心"
                elif min(start_dist, end_dist) <= contact_distance + 1e-9:
                    reason = "端点偏离过孔中心超过 0.001 mm"
                else:
                    reason = "走线中段接触过孔"
                return {"skipped": True, "reason": f"过孔 {via.id} 与走线 {trk.id}：{reason}，内移可能断连"}
            attached.append((trk.id, "start" if at_start else "end"))

        for pad in snapshot.pads:
            if new_pt.distance(pad_to_geometry(pad)) - via_rad < _MIN_TRACK_CLEARANCE_MM:
                return {
                    "skipped": True,
                    "reason": f"过孔 {via.id} ({via.x_mm:.2f}, {via.y_mm:.2f})mm 内移后将与焊盘 {pad.designator}.{pad.pad_number} 冲突，涉及重布线已自动跳过",
                }
        for other in snapshot.vias:
            if other.id == via.id:
                continue
            if math.hypot(nx - other.x_mm, ny - other.y_mm) - (via_rad + other.diameter_mm / 2.0) < _MIN_TRACK_CLEARANCE_MM:
                return {
                    "skipped": True,
                    "reason": f"过孔 {via.id} 内移后将与过孔 {other.id} 间距不足，涉及重布线已自动跳过",
                }
        # 先按写盘精度模拟本次内移，保留先前已接受的移动，避免多过孔方案相互覆盖。
        nx, ny = (mil_to_mm(round(mm_to_mil(v), 4)) for v in (nx, ny))
        ends = dict(attached)
        tracks = []
        for track in snapshot.tracks:
            end = ends.get(track.id)
            if end == "start":
                track = replace(track, start_x_mm=nx, start_y_mm=ny)
            elif end == "end":
                track = replace(track, end_x_mm=nx, end_y_mm=ny)
            tracks.append(track)
        vias = [replace(v, x_mm=nx, y_mm=ny) if v.id == via.id else v for v in snapshot.vias]
        candidate = replace(snapshot, tracks=tracks, vias=vias)
        risk = _move_contact_risk(snapshot, candidate, {via.id}, set(ends), pour_regions)
        if risk:
            return {"skipped": True, "reason": f"{risk}，需人工重布线"}
        return {"skipped": False, "new_xy_mm": (nx, ny), "attached_tracks": attached, "candidate": candidate}
