"""Bind local user selections to reproducible operations, never accept raw edits."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from shapely.errors import GEOSException
from shapely.geometry import LineString, Polygon
from shapely.ops import linemerge

SILK = "MFG_SILKSCREEN_OVERLAP"
SCHEMA = "zhuomo.fix-selection.v1"


def isolated_outline(board):
    src = board.source
    if (not src.get("issues") or not src.get("group_refs_only") or src.get("read_only")
            or board.outline_incomplete or not src.get("outline_reference_ok") or not board.outlines):
        return None
    return closed_outline(board)


def closed_outline(board):
    """A single exact ring, with no inferred joins, repairs, cutouts or branches."""
    if (board.outline_incomplete or not board.outlines
            or not board.source.get("outline_reference_ok", True)):
        return None
    try:
        ring = linemerge([LineString(seg.points_mm) for seg in board.outlines])
        if isinstance(ring, LineString) and ring.is_ring:
            poly = Polygon(ring)
            if poly.is_valid and poly.area > 0:
                return poly
    except (GEOSException, ValueError):
        pass
    return None


def movable_text(active, silk):
    matches = [active[t, silk.id] for t in ("STRING", "TEXT", "ATTR") if (t, silk.id) in active]
    if len(matches) != 1:
        return False
    rec = matches[0]
    body = rec.body
    if not isinstance(body, dict) or body.get("locked") or body.get("layerId") != silk.layer_id:
        return False
    if rec.type == "ATTR" and (body.get("key") != "Designator" or body.get("parentId") != silk.component_id):
        return False
    parent = body.get("parentId")
    if parent:
        component = active.get(("COMPONENT", parent))
        if not component or not isinstance(component.body, dict) or component.body.get("locked"):
            return False
    return silk.layer_id in (3, 4)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def finding_key(finding):
    return digest([finding.rule_id, finding.element_ids, [p.to_dict() for p in finding.coordinates_mm]])


def planned_item(key, source, config_hash, op, records):
    edits = [(rec.type, rec.id, rec.body) for rec in records]
    return dict(key=key, element_id=op.element_id,
                proof=digest([source, key, config_hash, op.to_dict(), edits]))


def selected_items(selection, source):
    if (not isinstance(selection, dict) or selection.get("schema") != SCHEMA
            or set(selection) != {"schema", "source_sha256", "items"}):
        raise ValueError("选择文件格式无效，请从预览页重新导出")
    if selection["source_sha256"] != source:
        raise ValueError("工程已变化，请重新预览并选择")
    items = selection["items"]
    if not isinstance(items, list) or not items:
        raise ValueError("请至少选择一项修复")
    by_key = {}
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"key", "proof", "element_id"}
                or not isinstance(item["element_id"], str)
                or not all(isinstance(item[k], str) and re.fullmatch("[0-9a-f]{64}", item[k])
                           for k in ("key", "proof")) or item["key"] in by_key):
            raise ValueError("选择项无效或重复，请重新导出")
        by_key[item["key"]] = item
    return by_key


def read_selection(path: Path, source: str):
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("选择文件过大")
    selection = json.loads(path.read_text(encoding="utf-8-sig"))
    selected_items(selection, source)
    return selection
