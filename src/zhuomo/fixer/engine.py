"""Safe local auto-fix engine supporting 5 deterministic fixable rules."""

from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any, Callable

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import nearest_points

from zhuomo.eda.eprj3_parser import (
    format_log_line,
    load_project_snapshot,
    parse_log_file,
    write_log_file,
)
from zhuomo.fixer.backup import (
    create_timestamped_backup,
    restore_from_backup,
    verify_untouched_records,
)
from zhuomo.models import (
    BoardSnapshot,
    FixOperation,
    FixReport,
    LogRecord,
    SemanticContext,
    SilkscreenInfo,
    mm_to_mil,
)
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.manufacturing import (
    build_outline_geometry,
    pad_to_geometry,
    silkscreen_to_geometry,
    via_edge_clearance_mm,
)
from zhuomo.rules.supply_chain import LcscLookupClient

DrcRunner = Callable[[Path], dict[str, Any]]

_MIN_TRACK_CLEARANCE_MM = 0.15


def _new_hex16() -> str:
    return uuid.uuid4().hex[:16]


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
    ) -> FixReport:
        snapshot = load_project_snapshot(project_path)
        engine = RuleEngine(self.config, supply_client=self.supply_client)
        check_report = engine.run(snapshot, semantic=semantic, only_rules=only_rules)

        if snapshot.pcb_file is None:
            return FixReport(project_path=str(snapshot.project_path), applied=False)

        parsed = parse_log_file(snapshot.pcb_file)
        pcb_doc = parsed.get_primary_doc("PCB")
        if pcb_doc is None:
            return FixReport(project_path=str(snapshot.project_path), applied=False)

        active = pcb_doc.active_records()
        next_ticket = parsed.max_ticket() + 1

        operations: list[FixOperation] = []
        allowed_ids: set[str] = set()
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
            allowed_ids.add(rec_id)
            next_ticket += 1

        rules_cfg = self.config.get("rules", {})
        outline_geom = build_outline_geometry(snapshot.outlines)
        outline_poly = _outline_polygon(snapshot)

        for finding in check_report.findings:
            if not finding.fixable:
                continue

            if finding.rule_id == "MFG_SILKSCREEN_OVERLAP":
                sid = str(finding.metadata.get("silkscreen_id") or "")
                silk = next((s for s in snapshot.silkscreens if s.id == sid), None)
                if silk is None:
                    continue
                rcfg = rules_cfg.get("MFG_SILKSCREEN_OVERLAP", {})
                pos = self._find_safe_silkscreen_pos(silk, snapshot, rcfg, outline_poly)
                if pos is None:
                    operations.append(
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
                nx_mm, ny_mm = pos
                rec_key = ("ATTR", sid) if ("ATTR", sid) in active else ("TEXT", sid)
                orig_rec = active.get(rec_key)
                if orig_rec is None or not isinstance(orig_rec.body, dict):
                    continue
                updated_body = dict(orig_rec.body)
                updated_body["x"] = round(mm_to_mil(nx_mm), 4)
                updated_body["y"] = round(mm_to_mil(ny_mm), 4)
                _append_record(rec_key[0], sid, updated_body)
                operations.append(
                    FixOperation(
                        rule_id=finding.rule_id,
                        element_id=sid,
                        action="move_silkscreen",
                        before={"x_mm": round(silk.x_mm, 3), "y_mm": round(silk.y_mm, 3)},
                        after={"x_mm": round(nx_mm, 3), "y_mm": round(ny_mm, 3)},
                        reason="丝印与焊盘/过孔冲突，已平移至附近安全空位",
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
                plan = self._plan_via_inward_move(via, snapshot, outline_geom, outline_poly, min_dist, margin)
                if plan["skipped"]:
                    operations.append(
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

                nx_mm, ny_mm = plan["new_xy_mm"]
                nx_mil, ny_mil = round(mm_to_mil(nx_mm), 4), round(mm_to_mil(ny_mm), 4)
                orig_via = active.get(("VIA", vid))
                if orig_via and isinstance(orig_via.body, dict):
                    ub = dict(orig_via.body)
                    ub["x"] = nx_mil
                    ub["y"] = ny_mil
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

                operations.append(
                    FixOperation(
                        rule_id=finding.rule_id,
                        element_id=vid,
                        action="move_via_inward",
                        before={"x_mm": round(via.x_mm, 3), "y_mm": round(via.y_mm, 3)},
                        after={
                            "x_mm": round(nx_mm, 3),
                            "y_mm": round(ny_mm, 3),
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
                if len(open_pts) != 2 or gap_mm > max_gap:
                    operations.append(
                        FixOperation(
                            rule_id=finding.rule_id,
                            element_id="outline",
                            action="close_board_outline",
                            before={"open_endpoints_mm": open_pts, "gap_mm": gap_mm},
                            after={},
                            reason="板框缺口超过自动闭合阈值或存在多处断点，请回到编辑器手动修补",
                            status="skipped",
                        )
                    )
                    continue
                p1, p2 = open_pts[0], open_pts[1]
                new_line_id = _new_hex16()
                _append_record(
                    "LINE",
                    new_line_id,
                    {
                        "partitionId": "",
                        "groupId": 0,
                        "netName": "",
                        "layerId": 11,
                        "startX": round(mm_to_mil(p1[0]), 4),
                        "startY": round(mm_to_mil(p1[1]), 4),
                        "endX": round(mm_to_mil(p2[0]), 4),
                        "endY": round(mm_to_mil(p2[1]), 4),
                        "width": 10,
                        "locked": False,
                        "zIndex": -1,
                    },
                )
                operations.append(
                    FixOperation(
                        rule_id=finding.rule_id,
                        element_id=new_line_id,
                        action="close_board_outline",
                        before={"open_endpoints_mm": open_pts, "gap_mm": gap_mm},
                        after={"closed_segment": [p1, p2]},
                        reason="补全板框层（layerId=11）闭合线段",
                        status="planned",
                    )
                )

            elif finding.rule_id == "SUP_MISSING_LCSC":
                cid = str(finding.metadata.get("component_id") or "")
                des = str(finding.metadata.get("designator") or "")
                cands = list(finding.metadata.get("candidates") or [])
                chosen = (confirmed_lcsc or {}).get(des) or (cands[0] if cands else "")
                if not chosen:
                    operations.append(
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
                operations.append(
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
                if trk is None or ("LINE", tid) not in active:
                    continue
                _append_record("LINE", tid, "")
                operations.append(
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

        if not apply:
            return FixReport(
                project_path=str(snapshot.project_path),
                applied=False,
                operations=operations,
            )

        backup_dir = create_timestamped_backup(snapshot.project_path)
        backup_pcb = backup_dir / snapshot.pcb_file.relative_to(snapshot.project_path)

        if self.drc_runner:
            drc_before = self.drc_runner(snapshot.project_path)
        else:
            init_err_count = sum(1 for f in check_report.findings if f.severity == "error")
            drc_before = {"passed": init_err_count == 0, "violationCount": init_err_count, "source": "internal_baseline"}

        pcb_doc.records.extend(new_records)
        write_log_file(parsed, snapshot.pcb_file)

        untouched_ok, diffs = verify_untouched_records(backup_pcb, snapshot.pcb_file, allowed_ids)

        if self.drc_runner:
            drc_after = self.drc_runner(snapshot.project_path)
        else:
            after_snap = load_project_snapshot(snapshot.project_path)
            after_report = engine.run(after_snap, semantic=semantic, only_rules=only_rules)
            err_count = sum(1 for f in after_report.findings if f.severity == "error")
            drc_after = {"passed": err_count == 0, "violationCount": err_count, "source": "internal_recheck"}

        drc_regressed = int(drc_after.get("violationCount", 0)) > int(drc_before.get("violationCount", 0))
        rolled_back = False
        rollback_reason: str | None = None

        if not untouched_ok or drc_regressed:
            restore_from_backup(backup_dir, snapshot.project_path)
            rolled_back = True
            if not untouched_ok:
                rollback_reason = f"未涉及区域一致性校验失败: {'; '.join(diffs[:5])}"
            else:
                rollback_reason = (
                    f"复跑 DRC 报错数量增加 ({drc_before.get('violationCount')} -> {drc_after.get('violationCount')})，已自动回滚至原工程备份"
                )
            for op in operations:
                if op.status == "planned":
                    op.status = "rolled_back"
        else:
            for op in operations:
                if op.status == "planned":
                    op.status = "applied"

        report = FixReport(
            project_path=str(snapshot.project_path),
            applied=not rolled_back,
            backup_path=str(backup_dir),
            operations=operations,
            untouched_verified=untouched_ok,
            drc_before=drc_before,
            drc_after=drc_after,
            rolled_back=rolled_back,
            rollback_reason=rollback_reason,
        )

        log_target = Path(fix_log_path) if fix_log_path else (snapshot.project_path / "fix_log.json")
        log_target.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        report.fix_log_path = str(log_target)
        return report

    @staticmethod
    def _find_safe_silkscreen_pos(
        silk: SilkscreenInfo,
        snapshot: BoardSnapshot,
        rcfg: dict[str, Any],
        outline_poly: Polygon | None,
    ) -> tuple[float, float] | None:
        min_clr = float(rcfg.get("min_clearance_mm", 0.10))
        step = float(rcfg.get("shift_step_mm", 0.25))
        max_shift = float(rcfg.get("max_shift_mm", 2.0))
        copper_target = 1 if silk.layer_id == 3 else 2
        pads = [p for p in snapshot.pads if p.layer_id in (copper_target, 12)]
        pad_geoms = [pad_to_geometry(p) for p in pads]

        directions = [(0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, 1), (1, -1), (-1, -1)]
        radius = step
        while radius <= max_shift + 1e-6:
            for dx_u, dy_u in directions:
                norm = math.hypot(dx_u, dy_u)
                cx = silk.x_mm + (dx_u / norm) * radius
                cy = silk.y_mm + (dy_u / norm) * radius
                cand = SilkscreenInfo(
                    id=silk.id,
                    component_id=silk.component_id,
                    designator=silk.designator,
                    text=silk.text,
                    x_mm=cx,
                    y_mm=cy,
                    width_mm=silk.width_mm,
                    height_mm=silk.height_mm,
                    layer_id=silk.layer_id,
                    angle=silk.angle,
                )
                sgeom = silkscreen_to_geometry(cand)
                if outline_poly is not None and not outline_poly.contains(sgeom):
                    continue
                if any(sgeom.distance(pg) < min_clr for pg in pad_geoms):
                    continue
                if any(sgeom.distance(Point(v.x_mm, v.y_mm)) - v.diameter_mm / 2.0 < min_clr for v in snapshot.vias):
                    continue
                return (cx, cy)
            radius += step
        return None

    @staticmethod
    def _plan_via_inward_move(
        via,
        snapshot: BoardSnapshot,
        outline_geom,
        outline_poly: Polygon | None,
        min_dist: float,
        margin: float,
    ) -> dict[str, Any]:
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
        attached_ids: set[str] = set()
        tol = via.diameter_mm / 2.0 + 0.05
        for trk in snapshot.tracks:
            if math.hypot(trk.start_x_mm - via.x_mm, trk.start_y_mm - via.y_mm) <= tol:
                attached.append((trk.id, "start"))
                attached_ids.add(trk.id)
            elif math.hypot(trk.end_x_mm - via.x_mm, trk.end_y_mm - via.y_mm) <= tol:
                attached.append((trk.id, "end"))
                attached_ids.add(trk.id)

        via_rad = via.diameter_mm / 2.0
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
        for trk in snapshot.tracks:
            if trk.id in attached_ids or (via.net_name and trk.net_name == via.net_name):
                continue
            line = LineString([(trk.start_x_mm, trk.start_y_mm), (trk.end_x_mm, trk.end_y_mm)])
            if new_pt.distance(line) - (via_rad + trk.width_mm / 2.0) < _MIN_TRACK_CLEARANCE_MM:
                return {
                    "skipped": True,
                    "reason": f"过孔 {via.id} ({via.x_mm:.2f}, {via.y_mm:.2f})mm 内移将与网络 {trk.net_name or trk.id} 走线冲突，涉及重布线已自动跳过，请在编辑器中先让开该走线",
                }

        return {"skipped": False, "new_xy_mm": (nx, ny), "attached_tracks": attached}
