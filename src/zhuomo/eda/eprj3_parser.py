"""Parser and serializer for EasyEDA Pro `.eprj3` folder projects and `.epcb2`/`.esch2` log files."""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from zhuomo.eda.source import EXPORT_HELP, fingerprint, inspect_pages, read_export
from zhuomo.eda.polarity import positive_pad
from zhuomo.models import (
    BoardSnapshot,
    ComponentInfo,
    CopperPourInfo,
    LogDocument,
    LogRecord,
    OutlineSegment,
    PadInfo,
    ParsedBoardFile,
    SilkscreenInfo,
    TrackInfo,
    ViaInfo,
    mil_to_mm,
)

# Typical silkscreen character sizing fallback when font metrics are omitted
_DEFAULT_FONT_HEIGHT_MIL = 40.0
_CHAR_WIDTH_RATIO = 0.65


def _rotate_xy(dx: float, dy: float, angle_deg: float) -> tuple[float, float]:
    if not angle_deg:
        return dx, dy
    rad = math.radians(angle_deg)
    c = math.cos(rad)
    s = math.sin(rad)
    return dx * c - dy * s, dx * s + dy * c


_ARC_STEP_DEG = 5.0
# POURED.pourFill 的坐标单位与 POUR 边框不同：实测 555 板与三块公开板均为 10 mil（0.254mm）。
POUR_FILL_UNIT_MM = 0.254


def _sample_arc(start: tuple[float, float], end: tuple[float, float], angle_deg: float) -> list[tuple[float, float]]:
    """Return sampled points of an arc from *start* to *end*.

    EasyEDA's polygon source arrays use the same y-up plane as PCB primitives; positive
    arcAngle sweeps counter-clockwise. The returned list excludes *start*, ends with *end*.
    """
    sx, sy = start
    ex, ey = end
    chord = math.hypot(ex - sx, ey - sy)
    if abs(angle_deg) < 1e-9 or chord < 1e-9:
        return [(ex, ey)]
    theta = math.radians(angle_deg)
    sin_half = math.sin(abs(theta) / 2.0)
    if sin_half < 1e-9:
        return [(ex, ey)]
    radius = chord / (2.0 * sin_half)
    mx, my = (sx + ex) / 2.0, (sy + ey) / 2.0
    ux, uy = (ex - sx) / chord, (ey - sy) / chord
    nx, ny = -uy, ux  # chord 左法线（y 轴向上）
    h = radius * math.cos(theta / 2.0) * (1.0 if theta > 0 else -1.0)
    cx, cy = mx + nx * h, my + ny * h
    a0 = math.atan2(sy - cy, sx - cx)
    steps = max(2, int(math.ceil(abs(angle_deg) / _ARC_STEP_DEG)))
    pts = []
    for i in range(1, steps + 1):
        a = a0 + theta * i / steps
        pts.append((cx + radius * math.cos(a), cy + radius * math.sin(a)))
    pts[-1] = (ex, ey)
    return pts


def _sample_cubic(p0, p1, p2, p3, steps: int = 16) -> list[tuple[float, float]]:
    pts = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1.0 - t
        x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def _rotate_point(x: float, y: float, cx: float, cy: float, angle_deg: float) -> tuple[float, float]:
    rx, ry = _rotate_xy(x - cx, y - cy, angle_deg)
    return cx + rx, cy + ry


def _rect_points(x: float, y: float, w: float, h: float, rot: float, round_r: float) -> list[tuple[float, float]]:
    """Rect from EasyEDA `R` command: (x, y) = top-left (larger y), extends to y-h."""
    top_y, bottom_y = y, y - h
    r = max(0.0, min(float(round_r), abs(w) / 2.0, abs(h) / 2.0))
    pts: list[tuple[float, float]] = []
    if r <= 1e-9:
        pts = [(x, top_y), (x + w, top_y), (x + w, bottom_y), (x, bottom_y), (x, top_y)]
    else:
        pts.append((x + r, top_y))
        pts.append((x + w - r, top_y))
        pts.extend(_sample_arc((x + w - r, top_y), (x + w, top_y - r), -90.0))
        pts.append((x + w, bottom_y + r))
        pts.extend(_sample_arc((x + w, bottom_y + r), (x + w - r, bottom_y), -90.0))
        pts.append((x + r, bottom_y))
        pts.extend(_sample_arc((x + r, bottom_y), (x, bottom_y + r), -90.0))
        pts.append((x, top_y - r))
        pts.extend(_sample_arc((x, top_y - r), (x + r, top_y), -90.0))
    if rot:
        cx, cy = x + w / 2.0, (top_y + bottom_y) / 2.0
        pts = [_rotate_point(px, py, cx, cy, rot) for px, py in pts]
    return pts


def _circle_points(cx: float, cy: float, r: float) -> list[tuple[float, float]]:
    steps = 36
    pts = [(cx + r * math.cos(2 * math.pi * i / steps), cy + r * math.sin(2 * math.pi * i / steps))
           for i in range(steps)]
    pts.append(pts[0])
    return pts


def _parse_one_path(
    tokens: list[Any], arc_scale: float = 1.0, *, strict: bool = False,
) -> list[list[tuple[float, float]]]:
    """解析单条路径。工程读取时拒绝残缺路径，诊断调用可查看有效前缀。"""
    pts: list[tuple[float, float]] = []
    if not tokens:
        return []

    def numbers(start: int, count: int) -> list[float]:
        values = tokens[start:start + count]
        if len(values) != count or any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
            raise ValueError("缺少有效坐标或角度")
        return [float(v) for v in values]

    try:
        first = str(tokens[0]).upper()
        if first == "R":
            x, y, w, h = numbers(1, 4)
            rot = numbers(5, 1)[0] if len(tokens) > 5 else 0.0
            radius = numbers(6, 1)[0] if len(tokens) > 6 else 0.0
            return [_rect_points(x, y, w, h, rot, radius)]
        if first == "CIRCLE":
            return [_circle_points(*numbers(1, 3))]

        pts.append(tuple(numbers(0, 2)))
        i = 2
        while i < len(tokens):
            cmd = tokens[i]
            if isinstance(cmd, str):
                cmd = cmd.upper()
                i += 1
            else:
                cmd = "L"
            if cmd == "L":
                pts.append(tuple(numbers(i, 2)))
                i += 2
            elif cmd in ("ARC", "CARC"):
                angle, x, y = numbers(i, 3)
                if cmd == "ARC":
                    pts.extend(_sample_arc(pts[-1], (x, y), angle * arc_scale))
                else:
                    # 仅有终点时保持原来的 CARC 弦线近似。
                    pts.append((x, y))
                i += 3
            elif cmd == "C":
                while True:
                    x1, y1, x2, y2, x3, y3 = numbers(i, 6)
                    pts.extend(_sample_cubic(pts[-1], (x1, y1), (x2, y2), (x3, y3)))
                    i += 6
                    if i >= len(tokens) or isinstance(tokens[i], str):
                        break
            else:
                raise ValueError(f"未知路径指令 {cmd}")
    except (ValueError, OverflowError):
        if strict:
            raise
    return [pts] if pts else []


def _parse_poly_paths(path_data: Any, unit_mm: float = 0.0254, arc_scale: float = 1.0,
                      *, strict: bool = False) -> list[list[tuple[float, float]]]:
    """保留子路径边界。LAYER_FILL 圆弧单位为 0.1 度，其余路径为度。"""
    if not isinstance(path_data, list) or not path_data:
        if strict:
            raise ValueError("路径为空或格式无效")
        return []
    if all(isinstance(item, list) for item in path_data):
        out: list[list[tuple[float, float]]] = []
        for sub in path_data:
            out.extend(_parse_poly_paths(sub, unit_mm, arc_scale, strict=strict))
        return out
    raw = _parse_one_path(path_data, arc_scale, strict=strict)
    return [[(x * unit_mm, y * unit_mm) for x, y in sub] for sub in raw if sub]


def _parse_poly_path(path_data: Any) -> list[tuple[float, float]]:
    """Backward-compatible helper: mm vertices of the first subpath."""
    paths = _parse_poly_paths(path_data)
    return paths[0] if paths else []


def _points_close(p1: tuple[float, float], p2: tuple[float, float], tol: float = 0.01) -> bool:
    return math.hypot(p1[0] - p2[0], p1[1] - p2[1]) <= tol


def parse_log_file(path: Path) -> ParsedBoardFile:
    """Parse an `.epcb2` or `.esch2` line-delimited log file into documents & records."""
    return _parse_log(path, path.read_text(encoding="utf-8-sig"))


def _parse_log(path: Path, text: str) -> ParsedBoardFile:
    documents: list[LogDocument] = []
    current_doc: LogDocument | None = None

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if "||" not in stripped:
            continue
        outer_str, inner_str = stripped.split("||", 1)
        if inner_str.endswith("|"):
            inner_str = inner_str[:-1]
        outer = json.loads(outer_str)
        rec_type = str(outer.get("type", ""))
        rec_id = str(outer.get("id", ""))
        ticket = int(outer.get("ticket", 0))

        deleted = False
        if inner_str == '""' or inner_str == "":
            body: Any = ""
            deleted = True
        else:
            body = json.loads(inner_str)

        if rec_type == "DOCHEAD":
            doc_type = str(body.get("docType", "")) if isinstance(body, dict) else ""
            doc_uuid = str(body.get("uuid", rec_id)) if isinstance(body, dict) else rec_id
            current_doc = LogDocument(doc_type=doc_type, uuid=doc_uuid)
            documents.append(current_doc)

        if current_doc is None:
            current_doc = LogDocument(doc_type="UNKNOWN", uuid="ROOT")
            documents.append(current_doc)

        current_doc.records.append(
            LogRecord(
                type=rec_type,
                id=rec_id,
                ticket=ticket,
                body=body,
                raw_line=stripped,
                doc_index=len(documents) - 1,
                deleted=deleted,
            )
        )

    return ParsedBoardFile(path=path, documents=documents)


def format_log_line(rec_type: str, rec_id: str, ticket: int, body: Any) -> str:
    """Serialize a single log record using EasyEDA Pro `outer||inner|` format."""
    outer = json.dumps({"type": rec_type, "ticket": ticket, "id": rec_id}, separators=(",", ":"), ensure_ascii=False)
    if body == "" or body is None:
        inner = '""'
    else:
        inner = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    return f"{outer}||{inner}|"


def serialize_log_file(parsed: ParsedBoardFile) -> str:
    """Serialize ParsedBoardFile strictly with LF line endings."""
    lines: list[str] = []
    for doc in parsed.documents:
        for rec in doc.records:
            if rec.raw_line:
                # EDA may omit the final separator at EOF. It becomes mandatory on append.
                lines.append(rec.raw_line if rec.raw_line.endswith("|") else rec.raw_line + "|")
            else:
                lines.append(format_log_line(rec.type, rec.id, rec.ticket, "" if rec.deleted else rec.body))
    return ("\n".join(lines) + "\n") if lines else ""


def write_log_file(parsed: ParsedBoardFile, target: Path | None = None) -> Path:
    """Write ParsedBoardFile to disk using LF (`\\n`) line endings."""
    out_path = target or parsed.path
    content = serialize_log_file(parsed)
    with out_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    return out_path


def _project_pages(root: Path) -> list[Path]:
    return sorted(f for f in root.rglob("*.esch2")
                  if ".zhuomo_backups" not in f.parts and
                  (f.parent == root or f.relative_to(root).parts[0].lower() == "sch"))


def resolve_project_files(project_path: str | Path) -> tuple[Path, Path | None, list[Path]]:
    """Resolve `.eprj3` directory, primary `.epcb2`, and `.esch2` files."""
    p = Path(project_path).resolve()
    if p.is_file():
        if p.suffix.lower() == ".eprj3":
            project_dir = p.parent
        elif p.suffix.lower() == ".epcb2":
            root = p.parent
            if root.name.lower() == "pcb" and any(root.parent.glob("*.eprj3")):
                root = root.parent
            return root, p, _project_pages(root)
        elif p.suffix.lower() == ".epro2":
            raise ValueError("导出包只读，不能直接修复。" + EXPORT_HELP)
        else:
            raise FileNotFoundError(f"不支持的文件类型: {p}（需要 .eprj3 目录或文件）")
    elif p.is_dir():
        project_dir = p
    else:
        raise FileNotFoundError(f"工程路径不存在: {p}")

    # Stay within the requested design, even when its folder contains old exports.
    pcb_files = sorted(f for f in project_dir.glob("*.epcb2") if f.is_file())
    for folder in project_dir.iterdir():
        if folder.name.lower() == "pcb" and folder.is_dir():
            pcb_files.extend(sorted(f for f in folder.glob("*.epcb2") if f.is_file()))
    if not pcb_files and any(project_dir.rglob("*.epcb2")):
        # A wrapper directory may contain a single project. Never redirect a named file.
        if p.is_dir() and not any(p.glob("*.eprj3")) and not any(p.glob("*.epro2")):
            children = [f for f in p.glob("*/*.eprj3") if ".zhuomo_backups" not in f.parts]
            if len(children) == 1:
                return resolve_project_files(children[0])
        raise ValueError("未在工程根目录或 pcb 目录找到目标板。请明确指定子工程的 .epcb2 文件。")
    sch_files = _project_pages(project_dir)
    pcb_file = pcb_files[0] if pcb_files else None
    if len(pcb_files) > 1:
        # A header-only template is not a second design. Never guess by file size.
        candidates = []
        for path in pcb_files:
            docs = parse_log_file(path).documents
            if len(docs) != 1 or docs[0].doc_type != "PCB" or len(docs[0].records) != 1:
                candidates.append(path)
        if len(candidates) != 1:
            raise ValueError("发现多块 PCB，请明确指定要检查的 .epcb2 文件，未自动选择。")
        pcb_file = candidates[0]
    return project_dir, pcb_file, sch_files


def _parse_sch_attributes(
    schematics: list[ParsedBoardFile],
) -> tuple[dict[str, dict[str, str]], dict[str, set[str]], dict[tuple[str, str], set[str]]]:
    """Collect schematic component attributes keyed by Designator."""
    by_designator: dict[str, dict[str, str]] = {}
    symbol_links = defaultdict(set)
    sch_values = defaultdict(set)
    for parsed in schematics:
        for doc in parsed.documents:
            if doc.doc_type != "SCH_PAGE":
                continue
            active = doc.active_records()
            attrs_by_parent: dict[str, dict[str, str]] = {}
            values = defaultdict(set)
            for (rtype, _rid), rec in active.items():
                if rtype == "ATTR" and isinstance(rec.body, dict):
                    pid = str(rec.body.get("parentId", ""))
                    key = str(rec.body.get("key", ""))
                    val = rec.body.get("value")
                    if pid and key and val is not None:
                        attrs_by_parent.setdefault(pid, {})[key] = str(val)
                        if key == "Value":
                            values[pid].add(str(val).strip())
            for _pid, attr_map in attrs_by_parent.items():
                if ("COMPONENT", _pid) in active and attr_map.get("Device") and attr_map.get("Symbol"):
                    symbol_links[attr_map["Device"]].add(attr_map["Symbol"])
                des = attr_map.get("Designator", "").strip()
                if des:
                    by_designator[des] = attr_map
                    if ("COMPONENT", _pid) in active:
                        sch_values[des, attr_map.get("Device", "")].update(values[_pid])
    return by_designator, symbol_links, sch_values


def _symbol_pins(doc: LogDocument):
    """Pin and attribute ids can be local to a PART. Never join two distinct parts."""
    parts = defaultdict(list)
    deleted = {}
    for rec in doc.records:
        if rec.type not in ("PIN", "ATTR"):
            continue
        if rec.deleted:
            # Tombstones lack a part id. Do not resurrect an older pin in another part.
            key = (rec.type, rec.id)
            deleted[key] = max(deleted.get(key, -1), rec.ticket)
        elif isinstance(rec.body, dict):
            parts[rec.body.get("partId") or ""].append(rec)

    pin_parts = defaultdict(set)
    attrs = []
    for part, records in parts.items():
        for key, rec in LogDocument("SYMBOL", doc.uuid, records).active_records().items():
            if rec.ticket <= deleted.get(key, -1):
                continue
            if rec.type == "PIN":
                pin_parts[rec.id].add(part)
            elif rec.body.get("key") in ("Pin Number", "Pin Name"):
                attrs.append((part, rec.body))

    labels = defaultdict(lambda: defaultdict(set))
    for part, body in attrs:
        parent = str(body.get("parentId", ""))
        candidates = pin_parts.get(parent, set())
        if part not in candidates:
            if len(candidates) != 1 or (part and "" not in candidates):
                continue
            part = next(iter(candidates))
        value = str(body.get("value") or "").strip()
        if value:
            labels[part, parent][body["key"]].add(value)
    for (part, parent), pin in labels.items():
        if len(pin["Pin Number"]) == 1:
            yield part, parent, next(iter(pin["Pin Number"])), pin["Pin Name"]


def _schematic_nc(schematics, pin_ids):
    """Join explicit component-pin ATTRs only within their page and symbol part."""
    rows = defaultdict(list)
    for parsed in schematics:
        for doc in parsed.documents:
            if doc.doc_type != "SCH_PAGE":
                continue
            active = doc.active_records()
            attrs = defaultdict(dict)
            markers = defaultdict(list)
            for (kind, rid), rec in active.items():
                if kind != "ATTR" or not isinstance(rec.body, dict):
                    continue
                parent = str(rec.body.get("parentId", ""))
                key = str(rec.body.get("key", ""))
                value = str(rec.body.get("value") or "").strip()
                if key == "NO_CONNECT":
                    markers[parent].append((rid, value))
                elif key in ("Designator", "Symbol", "Device"):
                    # Conflicting links cannot be resolved by record order.
                    previous = attrs[parent].get(key, value)
                    attrs[parent][key] = value if previous == value else ""
            for (kind, cid), rec in active.items():
                if kind != "COMPONENT" or not isinstance(rec.body, dict):
                    continue
                attr = attrs[cid]
                des = attr.get("Designator")
                symbol = attr.get("Symbol")
                part = rec.body.get("partId") or ""
                evidence = {}
                for pin_id, numbers in pin_ids.get((symbol, part), {}).items():
                    matches = markers.get(f"{cid}-{pin_id}", [])
                    if len(numbers) == len(matches) == 1 and matches[0][1].lower() == "yes":
                        evidence[next(iter(numbers))] = dict(
                            page_id=doc.uuid, component_id=cid, symbol_id=symbol,
                            pin_id=pin_id, attr_id=matches[0][0])
                rows[des].append((attr.get("Device"), {} if rec.body.get("pinSwap") else evidence))
    return {des: items[0] for des, items in rows.items() if des and len(items) == 1}


def _device_pin_names(
    files: list[ParsedBoardFile], schematic_links: dict[str, set[str]],
) -> tuple[dict[str, dict[str, str]], dict]:
    """Use only matching device/symbol UUIDs. Ambiguous physical pin labels remain unknown."""
    symbols = defaultdict(lambda: defaultdict(set))
    pin_ids = defaultdict(lambda: defaultdict(set))
    devices = defaultdict(set)
    for parsed in files:
        for doc in parsed.documents:
            if not doc.uuid:
                continue
            if doc.doc_type == "DEVICE":
                for (kind, _), rec in doc.active_records().items():
                    if kind == "META" and isinstance(rec.body, dict):
                        attrs = rec.body.get("attributes")
                        if isinstance(attrs, dict) and isinstance(attrs.get("Symbol"), str):
                            devices[doc.uuid].add(attrs["Symbol"])
            elif doc.doc_type == "SYMBOL":
                for part, pin_id, number, names in _symbol_pins(doc):
                    symbols[doc.uuid][number].update(names)
                    pin_ids[doc.uuid, part][pin_id].add(number)
    for device, ids in schematic_links.items():
        devices[device].update(ids)
    result = {}
    for device, ids in devices.items():
        if len(ids) == 1:
            names = symbols[next(iter(ids))]
            result[device] = {num: next(iter(values)) for num, values in names.items() if len(values) == 1}
    return result, pin_ids


def _device_defaults(files: list[ParsedBoardFile]) -> dict[str, dict[str, set[str]]]:
    """Collect distinct library defaults by exact UUID, including conflicting copies."""
    defaults = defaultdict(lambda: defaultdict(set))
    for parsed in files:
        for doc in parsed.documents:
            if doc.doc_type != "DEVICE" or not doc.uuid:
                continue
            for (kind, _), rec in doc.active_records().items():
                if kind != "META" or not isinstance(rec.body, dict):
                    continue
                attrs = rec.body.get("attributes")
                if not isinstance(attrs, dict):
                    continue
                for key in ("Footprint", "Supplier Part", "LCSC", "Value"):
                    value = attrs.get(key)
                    if key == "Value" and type(value) in (int, float) and math.isfinite(value):
                        value = str(value)
                    if isinstance(value, str) and value.strip():
                        defaults[doc.uuid][key].add(value.strip())
    return defaults


def _resolve_value(ref, pcb_values, sch_values, defaults, notes):
    """Resolve electrical values by tier. Never evaluate editor expressions."""
    for source, values in (("pcb", pcb_values), ("schematic", sch_values),
                           ("device", defaults.get("Value", ()))):
        if not values:
            continue
        if len(values) != 1:
            notes.append(f"{ref} 的 {source} Value 存在多个不同值，未采纳，请核对器件属性")
            return "", "conflict"
        value = next(iter(values))
        if not value:
            return "", "cleared"
        if value.startswith("=") or "{" in value or "}" in value:
            notes.append(f"{ref} 的 {source} Value 是未解析表达式，请核对器件属性")
            return "", "expression"
        return value, source
    return "", ""


def _resolve_part(
    ref: str, attrs: dict[str, dict[str, Any]], schematic: dict[str, str],
    defaults: dict[str, set[str]], notes: list[str],
) -> tuple[str, str, list[str]]:
    """Only explicit instance assignments may drive purchasing checks or write-back."""
    library = sorted({s.upper() for key in ("Supplier Part", "LCSC")
                      for s in defaults.get(key, ()) if re.fullmatch(r"C[0-9]+", s, re.I)})
    assigned = []
    for source, fields in (("pcb", attrs), ("schematic", schematic)):
        for key in ("Supplier Part", "LCSC"):
            value = fields.get(key)
            if source == "pcb" and value is not None:
                value = value.get("value")
            # null is an unassigned attribute in EDA exports. An empty string is intentional.
            if value is not None:
                assigned.append((source, str(value).strip()))
    if assigned:
        source, value = assigned[0]
        same_source = {v.upper() for origin, v in assigned if origin == source}
        if len(same_source) > 1:
            notes.append(f"{ref} {source} 同级料号冲突，请核对 Supplier Part 和 LCSC")
            return "", "conflict", sorted(set(library) | (same_source - {""}))
        if not value:
            notes.append(f"{ref} 料号已显式清空，未继承或自动补填，请确认 BOM")
            return "", "cleared", library
        others = sorted({s for s in library + [v for _, v in assigned[1:]]
                         if s and s.upper() != value.upper()})
        if others:
            notes.append(f"{ref} 料号冲突，保留 {source} 的 {value}，其他来源 {', '.join(others)}，请核对 BOM")
            return value, source, others
        return value, source, []
    if len(library) > 1:
        notes.append(f"{ref} 器件库料号冲突：{', '.join(library)}，请核对 BOM")
        return "", "conflict", library
    if library:
        return "", "device_candidate", library
    return "", "missing", []


def _inherited_footprint(
    ids: set[str], footprints: dict[str, dict[str, Any]], component: dict[str, Any],
    mappings: list[tuple[str, str, str]],
) -> str:
    """Require an unambiguous library package and matching physical pad identities."""
    if len(ids) != 1 or component.get("pinSwap") or component.get("layerId", 1) != 1:
        return ""
    fid = next(iter(ids))
    pads = footprints.get(fid, {}).get("pads", [])
    if not pads or not mappings:
        return ""
    local = {str(p["id"]): str(p.get("num") or p.get("number") or p.get("padNumber") or "")
             for p in pads}
    counts = Counter(local.values())
    seen = {}
    for number, pad_id, net in mappings:
        if not number or (pad_id and local.get(pad_id) != number):
            return ""
        if counts[number] != 1:
            return ""
        if number in seen and seen[number] != net:
            return ""
        seen[number] = net
    return fid


def _outline_layer(active: dict[tuple[str, str], LogRecord]) -> tuple[set[int], str]:
    """Read LAYER metadata. Legacy files without a layer table use ELayerCode.Outline."""
    layers = [r.body for (kind, _), r in active.items() if kind == "LAYER" and isinstance(r.body, dict)]
    if not layers:
        return {11}, ""
    outlines = [b for b in layers if b.get("layerType") == "OUTLINE"]
    ids = {b["layerId"] for b in outlines if type(b.get("layerId")) is int and b["layerId"] > 0}
    if len(outlines) != 1 or len(ids) != 1:
        return ids or {11}, "板框图层声明不完整或不唯一，需人工确认"
    if any(b.get("layerId") in ids and b.get("layerType") != "OUTLINE" for b in layers):
        return ids, "板框图层编号与其他图层冲突"
    if outlines[0].get("locked") or outlines[0].get("use") is False:
        return ids, "板框图层已锁定或停用"
    return ids, ""


def load_project_snapshot(project_path: str | Path) -> BoardSnapshot:
    """Load a full millimeter-normalized BoardSnapshot from an `.eprj3` project."""
    selected = Path(project_path).resolve()
    archive = selected.is_file() and selected.suffix.lower() == ".epro2"
    if archive:
        project_dir = pcb_file = selected
        sch_files = []
    else:
        project_dir, pcb_file, sch_files = resolve_project_files(selected)
    if pcb_file is None:
        return BoardSnapshot(project_path=project_dir, sch_files=sch_files)
    digest = fingerprint(project_dir, pcb_file, sch_files)
    if archive:
        parsed = _parse_log(selected, read_export(selected))
        pages = [d for d in parsed.documents if d.doc_type == "SCH_PAGE"]
        schematics = [ParsedBoardFile(path=selected, documents=pages)] if pages else []
    else:
        parsed = parse_log_file(pcb_file)
        schematics = [parse_log_file(path) for path in sch_files]
    if sum(d.doc_type == "PCB" for d in parsed.documents) != 1:
        raise ValueError("需要单块 PCB 文档。读不到任何图元或发现多块 PCB，请核对工程并单独导出目标板。")
    if digest != fingerprint(project_dir, pcb_file, sch_files):
        raise ValueError("读取期间工程已变化，请保存后重试。")
    sch_attrs, schematic_links, sch_values = _parse_sch_attributes(schematics)

    snapshot = BoardSnapshot(
        project_path=project_dir,
        pcb_file=pcb_file,
        sch_files=sch_files,
    )
    issues, group_refs_only = inspect_pages(schematics)
    snapshot.source = dict(input=str(selected),
                           format=selected.suffix.lower().lstrip(".") if selected.is_file() else "project",
                           pcb=pcb_file.name, sha256=digest, issues=issues,
                           pages=sum(d.doc_type == "SCH_PAGE" for f in schematics for d in f.documents),
                           read_only=archive, group_refs_only=group_refs_only)
    snapshot.parse_notes.extend(issues)

    device_pins, pin_ids = _device_pin_names([parsed, *schematics], schematic_links)
    schematic_nc = _schematic_nc(schematics, pin_ids)
    device_defaults = _device_defaults([parsed, *schematics])
    component_pins = {}
    footprints: dict[str, dict[str, Any]] = {}
    for doc in parsed.documents:
        if doc.doc_type == "FOOTPRINT":
            active = doc.active_records()
            fp_fills = []
            fp_pads: list[dict[str, Any]] = []
            fp_meta: dict[str, Any] = {}
            for (rtype, _rid), rec in active.items():
                if rtype == "META" and isinstance(rec.body, dict):
                    fp_meta = rec.body
                elif rtype == "FILL" and isinstance(rec.body, dict):
                    fp_fills.append(rec.body)
                elif rtype == "PAD" and isinstance(rec.body, dict):
                    fp_pads.append({"id": rec.id, **rec.body})
            footprints[doc.uuid] = {"meta": fp_meta, "pads": fp_pads,
                                     "positive_pad": positive_pad(fp_pads, fp_fills)}

    pcb_doc = parsed.get_primary_doc("PCB")
    if pcb_doc is None:
        return snapshot

    active = pcb_doc.active_records()

    outline_ids, snapshot.outline_write_block = _outline_layer(active)
    reference_ok = not snapshot.outline_write_block
    if len(outline_ids) == 1:
        snapshot.outline_layer_id = next(iter(outline_ids))
    for (kind, _), rec in active.items():
        body = rec.body
        if not isinstance(body, dict) or kind not in ("LINE", "POLY", "ARC", "POUR"):
            continue
        if body.get("layerId") not in outline_ids:
            if kind == "POLY" and body.get("polyType") == "BOARD_OUTLINE":
                reference_ok = False
                snapshot.outline_write_block = "板框图元与图层声明不一致"
            continue
        if kind == "LINE" and not all(type(body.get(k)) in (int, float) for k in ("startX", "startY", "endX", "endY")):
            reference_ok = False
        if body.get("locked"):
            reference_ok = False
            snapshot.outline_write_block = "板框图元已锁定"
        if kind in ("ARC", "POUR") or (kind == "POLY" and any(
            not isinstance(v, (int, float)) and v != "L" for v in (body.get("path") or [])
        )):
            # A parsed rounded rectangle can constrain text without modifying the outline.
            path = body.get("path")
            if kind != "POLY" or not isinstance(path, list) or path[:1] != ["R"]:
                reference_ok = False
            snapshot.outline_write_block = "复杂板框路径需要编辑器复核"
    snapshot.source["outline_reference_ok"] = reference_ok

    def read_paths(path, label, *, min_points=2, unit_mm=0.0254, arc_scale=1.0):
        try:
            parts = _parse_poly_paths(path, unit_mm, arc_scale, strict=True)
            if any(len(part) < min_points for part in parts):
                raise ValueError("路径顶点不足")
            return parts
        except (ValueError, OverflowError) as exc:
            snapshot.parse_notes.append(f"{label} 路径待核（{exc}），已跳过不完整几何")
            return []

    suspect_pours: set[str] = set()
    # 真实填充铜皮（POURED）：id 形如 ["POURED","e693"]，指向对应 POUR 记录；坐标单位 10 mil。
    # 只取实心填充（fill=true）；fill=false 的描边不算铜皮。每个填充对象的 path 内可能
    # 有外环 + 多个反向内环（挖空），组内按偶奇规则处理，保留环分组。
    poured_fills: dict[str, list[list[list[tuple[float, float]]]]] = {}
    for (rtype, rid), rec in active.items():
        if rtype != "POURED" or not isinstance(rec.body, dict):
            continue
        pour_id = rid
        if rid.startswith("["):
            try:
                arr = json.loads(rid)
                if isinstance(arr, list) and len(arr) >= 2:
                    pour_id = str(arr[1])
            except json.JSONDecodeError:
                pass
        shapes: list[list[list[tuple[float, float]]]] = []
        fills = rec.body.get("pourFill") or []
        if isinstance(fills, list):
            for fill in fills:
                if not isinstance(fill, dict) or not fill.get("fill"):
                    continue
                rings = read_paths(fill.get("path"), f"POURED {pour_id}", min_points=3, unit_mm=POUR_FILL_UNIT_MM)
                if not rings:
                    suspect_pours.add(pour_id)
                    break
                shapes.append(rings)
        if shapes:
            poured_fills[pour_id] = shapes

    copper_layers: set[int] = set()
    copper_phys: list[tuple[float, int]] = []  # (zIndex, layerId)
    nets: set[str] = set()
    pad_nets: dict[tuple[str, str], str] = {}
    pad_mappings = defaultdict(list)
    direct_pads = set()
    pad_nets_by_local: dict[tuple[str, str], str] = {}
    comp_attrs: dict[str, dict[str, dict[str, Any]]] = {}
    pcb_values = defaultdict(set)

    for (rtype, rid), rec in active.items():
        body = rec.body
        if not isinstance(body, dict):
            continue
        if rtype == "LAYER_PHYS":
            # 真实 .epcb2 的层号在记录 id 里：["LAYER_PHYS", 3]；合成数据才写在 body.layerId
            lid = body.get("layerId")
            if lid is None and rid.startswith("["):
                try:
                    arr = json.loads(rid)
                    if isinstance(arr, list) and len(arr) >= 2:
                        lid = arr[1]
                except json.JSONDecodeError:
                    lid = None
            try:
                lid_int = int(lid) if lid is not None else 1
            except (TypeError, ValueError):
                lid_int = 1
            # 铜层 = Top(1) / Bottom(2) / Inner1..Inner32(15..46)
            if lid_int in (1, 2) or 15 <= lid_int <= 46:
                copper_layers.add(lid_int)
                z = body.get("zIndex")
                if type(z) in (int, float) and math.isfinite(z):
                    copper_phys.append((z, lid_int))
        elif rtype == "NET":
            net_name = str(body.get("name", ""))
            if not net_name and rid.startswith("["):
                try:
                    arr = json.loads(rid)
                    if isinstance(arr, list) and len(arr) >= 2:
                        net_name = str(arr[1])
                except json.JSONDecodeError:
                    pass
            if net_name:
                nets.add(net_name)
        elif rtype == "PAD":
            direct_pads.add(str(body.get("componentId") or ""))
        elif rtype == "PAD_NET":
            net_name = str(body.get("padNet") or "")
            if net_name:
                nets.add(net_name)
            if rid.startswith("["):
                try:
                    arr = json.loads(rid)
                    if isinstance(arr, list) and len(arr) >= 3:
                        cid = str(arr[1])
                        pad_num = str(arr[2])
                        pad_nets[(cid, pad_num)] = net_name
                        pad_mappings[cid].append((pad_num, str(arr[3]) if len(arr) >= 4 else "", net_name))
                        if len(arr) >= 4:
                            pad_nets_by_local[(cid, str(arr[3]))] = net_name
                except json.JSONDecodeError:
                    pass
        elif rtype == "ATTR":
            pid = str(body.get("parentId", ""))
            key = str(body.get("key", ""))
            if pid and key:
                comp_attrs.setdefault(pid, {})[key] = {"id": rec.id, **body}
                if key == "Value" and body.get("value") is not None:
                    pcb_values[pid].add(str(body["value"]).strip())

    if copper_layers:
        snapshot.layer_count = len(copper_layers)
    if copper_layers == {1, 2}:
        snapshot.copper_stack = [1, 2]
    elif copper_layers:
        ordered = [layer for _, layer in sorted(copper_phys)]
        unique_order = len({z for z, _ in copper_phys}) == len(ordered)
        if (unique_order and len(ordered) == len(copper_layers) and set(ordered) == copper_layers
                and {ordered[0], ordered[-1]} == {1, 2}):
            snapshot.copper_stack = ordered
        else:
            snapshot.parse_notes.append("铜层顺序不完整或重复，无法确定相邻参考层，请核对叠层")

    comp_map: dict[str, ComponentInfo] = {}
    for (rtype, rid), rec in active.items():
        if rtype != "COMPONENT" or not isinstance(rec.body, dict):
            continue
        b = rec.body
        attrs = comp_attrs.get(rid, {})
        device = str((attrs.get("Device") or {}).get("value") or "")
        component_pins[rid] = {} if b.get("pinSwap") else device_pins.get(device, {})
        designator = str((attrs.get("Designator") or {}).get("value") or "")
        footprint_val = str((attrs.get("Footprint") or {}).get("value") or "")
        sch_map = sch_attrs.get(designator, {})
        nc_device, markers = schematic_nc.get(designator, (None, {}))
        if markers and device and device == nc_device and not b.get("pinSwap") and device in device_pins:
            snapshot.no_connect[rid] = markers
        if device and sch_map.get("Device") and device != sch_map["Device"]:
            snapshot.parse_notes.append(f"{designator} 的 PCB 与原理图 Device 不一致，未继承原理图字段")
            sch_map = {}
        defaults = device_defaults.get(device, {})
        if rid not in direct_pads and pad_mappings.get(rid):
            if (attrs.get("Footprint") or {}).get("value") is None:
                footprint_val = _inherited_footprint(
                    defaults.get("Footprint", set()), footprints, b, pad_mappings[rid])
            if not footprints.get(footprint_val, {}).get("pads"):
                snapshot.parse_notes.append(f"{designator or rid} 封装或引脚映射不明确，相关连通性待核")
                snapshot.unresolved_pad_nets.update(net for _, _, net in pad_mappings[rid] if net)

        fp_name = sch_map.get("Footprint") or str((attrs.get("FootprintName") or {}).get("value") or "")
        if not fp_name and isinstance(b.get("attrs"), dict):
            dev_raw = b["attrs"].get("DeviceName")
            if isinstance(dev_raw, str) and dev_raw.startswith("{"):
                try:
                    fp_name = str(json.loads(dev_raw).get("footprint") or "")
                except json.JSONDecodeError:
                    pass
            fp_name = fp_name or str(b["attrs"].get("FootprintName") or "")
        if not fp_name:
            fp_name = (footprints.get(footprint_val, {}).get("meta") or {}).get("title") or footprint_val

        lcsc_part, lcsc_source, lcsc_candidates = _resolve_part(
            designator or rid, attrs, sch_map, defaults, snapshot.parse_notes)
        mfg_part = str(
            (attrs.get("Manufacturer Part") or {}).get("value")
            or sch_map.get("Manufacturer Part")
            or ""
        ).strip()
        # Do not mix values from unrelated parts with a repeated reference.
        value_device = device or sch_map.get("Device", "")
        candidates = sch_values.get((designator, value_device), set())
        if sch_map and not sch_map.get("Device"):
            candidates = candidates | sch_values.get((designator, ""), set())
        val_str, val_source = _resolve_value(
            designator or rid, pcb_values[rid], candidates,
            device_defaults.get(value_device, {}), snapshot.parse_notes)

        cx_mil = float(b.get("x", 0.0))
        cy_mil = float(b.get("y", 0.0))
        angle = float(b.get("angle", 0.0))
        layer_id = int(b.get("layerId", 1))

        expected_size = None
        actual_size = None
        if isinstance(b.get("expectedSizeMm"), (list, tuple)) and len(b["expectedSizeMm"]) == 2:
            expected_size = (float(b["expectedSizeMm"][0]), float(b["expectedSizeMm"][1]))
        if isinstance(b.get("actualSizeMm"), (list, tuple)) and len(b["actualSizeMm"]) == 2:
            actual_size = (float(b["actualSizeMm"][0]), float(b["actualSizeMm"][1]))

        attr_ids = {k: str(v["id"]) for k, v in attrs.items() if "id" in v}

        comp_info = ComponentInfo(
            id=rid,
            designator=designator or rid,
            footprint=fp_name,
            x_mm=mil_to_mm(cx_mil),
            y_mm=mil_to_mm(cy_mil),
            angle=angle,
            layer_id=layer_id,
            value=val_str,
            value_source=val_source,
            lcsc_part=lcsc_part,
            lcsc_source=lcsc_source,
            lcsc_candidates=lcsc_candidates,
            manufacturer_part=mfg_part,
            expected_size_mm=expected_size,
            actual_size_mm=actual_size,
            doc_path=str(pcb_file),
            attr_ids=attr_ids,
            positive_pad=footprints.get(footprint_val, {}).get("positive_pad", ""),
        )
        comp_map[rid] = comp_info
        snapshot.components.append(comp_info)

        des_attr = attrs.get("Designator")
        if des_attr and des_attr.get("valueVisible", True) and des_attr.get("x") is not None and des_attr.get("y") is not None:
            sx_mil = float(des_attr["x"])
            sy_mil = float(des_attr["y"])
            font_mil = float(des_attr.get("fontSize") or _DEFAULT_FONT_HEIGHT_MIL)
            text_str = str(des_attr.get("value") or designator or "")
            w_mil = max(font_mil, len(text_str) * font_mil * _CHAR_WIDTH_RATIO)
            snapshot.silkscreens.append(
                SilkscreenInfo(
                    id=str(des_attr["id"]),
                    component_id=rid,
                    designator=comp_info.designator,
                    text=text_str,
                    x_mm=mil_to_mm(sx_mil),
                    y_mm=mil_to_mm(sy_mil),
                    width_mm=mil_to_mm(w_mil),
                    height_mm=mil_to_mm(font_mil),
                    layer_id=int(des_attr.get("layerId") or (3 if layer_id == 1 else 4)),
                    angle=float(des_attr.get("angle") or 0.0),
                    origin=str(des_attr.get("origin") or "CENTER_MIDDLE"),
                )
            )

        fp_entry = footprints.get(footprint_val)
        if fp_entry:
            for fpad in fp_entry["pads"]:
                dp = fpad.get("defaultPad") if isinstance(fpad.get("defaultPad"), dict) else {}
                # 真实格式：centerX/centerY + defaultPad{width,height,padType} + num
                px_local = float(fpad.get("centerX", fpad.get("x", 0.0)))
                py_local = float(fpad.get("centerY", fpad.get("y", 0.0)))
                rx, ry = _rotate_xy(px_local, py_local, angle)
                pw_mil = float(dp.get("width", fpad.get("width", 20.0)))
                ph_mil = float(dp.get("height", fpad.get("height", 20.0)))
                if abs(angle % 180.0 - 90.0) < 1e-3:
                    pw_mil, ph_mil = ph_mil, pw_mil
                pnum = str(
                    fpad.get("num") or fpad.get("number") or fpad.get("padNumber") or fpad.get("id") or ""
                )
                plocal_id = str(fpad.get("id") or "")
                net = (
                    pad_nets.get((rid, pnum))
                    or pad_nets_by_local.get((rid, plocal_id))
                    or ""
                )
                pad_id = f"{rid}:{plocal_id or pnum}"
                if (not {"x", "y", "layerId"} <= b.keys()
                        or not ("centerX" in fpad or "x" in fpad)
                        or not ("centerY" in fpad or "y" in fpad)):
                    snapshot.incomplete_path_ids.add(pad_id)
                snapshot.pads.append(
                    PadInfo(
                        id=pad_id,
                        component_id=rid,
                        designator=comp_info.designator,
                        pad_number=pnum,
                        pin_name=component_pins[rid].get(pnum, ""),
                        x_mm=mil_to_mm(cx_mil + rx),
                        y_mm=mil_to_mm(cy_mil + ry),
                        width_mm=mil_to_mm(pw_mil),
                        height_mm=mil_to_mm(ph_mil),
                        layer_id=int(fpad.get("layerId") or layer_id),
                        net_name=net,
                        shape=str(fpad.get("shape") or dp.get("padType") or "RECT"),
                    )
                )

    candidates = [f"{c.designator}={c.lcsc_candidates[0]}" for c in snapshot.components
                  if c.lcsc_source == "device_candidate"]
    for i in range(0, len(candidates), 10):
        snapshot.parse_notes.append("器件库候选料号（未确认 BOM、未查库存、未补填）：" + "、".join(candidates[i:i + 10]))

    for (rtype, rid), rec in active.items():
        b = rec.body
        if not isinstance(b, dict):
            continue
        if rtype == "PAD":
            cid = str(b.get("componentId") or "")
            comp = comp_map.get(cid)
            dp = b.get("defaultPad") if isinstance(b.get("defaultPad"), dict) else {}
            pnum = str(b.get("num") or b.get("number") or b.get("padNumber") or rid)
            net = str(b.get("netName") or pad_nets.get((cid, pnum), ""))
            if net:
                nets.add(net)
            if ("layerId" not in b or not ("centerX" in b or "x" in b)
                    or not ("centerY" in b or "y" in b)):
                snapshot.incomplete_path_ids.add(rid)
            snapshot.pads.append(
                PadInfo(
                    id=rid,
                    component_id=cid,
                    designator=comp.designator if comp else str(b.get("designator") or ""),
                    pad_number=pnum,
                    pin_name=component_pins.get(cid, {}).get(pnum, ""),
                    x_mm=mil_to_mm(float(b.get("centerX", b.get("x", 0.0)))),
                    y_mm=mil_to_mm(float(b.get("centerY", b.get("y", 0.0)))),
                    width_mm=mil_to_mm(float(dp.get("width", b.get("width", 20.0)))),
                    height_mm=mil_to_mm(float(dp.get("height", b.get("height", 20.0)))),
                    layer_id=int(b.get("layerId", 1)),
                    net_name=net,
                    shape=str(b.get("shape") or dp.get("padType") or "RECT"),
                )
            )
        elif rtype == "VIA":
            net = str(b.get("netName") or "")
            if net:
                nets.add(net)
            diam = float(
                b.get("viaDiameter") or b.get("diameter") or b.get("outerDiameter") or b.get("width") or 24.0
            )
            drill = float(b.get("holeDiameter") or b.get("drill") or 12.0)
            snapshot.vias.append(
                ViaInfo(
                    id=rid,
                    x_mm=mil_to_mm(float(b.get("centerX", b.get("x", 0.0)))),
                    y_mm=mil_to_mm(float(b.get("centerY", b.get("y", 0.0)))),
                    diameter_mm=mil_to_mm(diam),
                    drill_mm=mil_to_mm(drill),
                    net_name=net,
                )
            )
        elif rtype == "LINE":
            if not {"startX", "startY", "endX", "endY", "layerId", "width"} <= b.keys():
                snapshot.incomplete_path_ids.add(rid)
            net = str(b.get("netName") or "")
            if net:
                nets.add(net)
            layer_id = int(b.get("layerId", 1))
            if layer_id in outline_ids:
                pts = [
                    (mil_to_mm(float(b.get("startX", 0.0))), mil_to_mm(float(b.get("startY", 0.0)))),
                    (mil_to_mm(float(b.get("endX", 0.0))), mil_to_mm(float(b.get("endY", 0.0)))),
                ]
                snapshot.outlines.append(
                    OutlineSegment(
                        id=rid,
                        points_mm=pts,
                        width_mm=mil_to_mm(float(b.get("width", 10.0))),
                        closed=False,
                    )
                )
            else:
                snapshot.tracks.append(
                    TrackInfo(
                        id=rid,
                        start_x_mm=mil_to_mm(float(b.get("startX", 0.0))),
                        start_y_mm=mil_to_mm(float(b.get("startY", 0.0))),
                        end_x_mm=mil_to_mm(float(b.get("endX", 0.0))),
                        end_y_mm=mil_to_mm(float(b.get("endY", 0.0))),
                        width_mm=mil_to_mm(float(b.get("width", 10.0))),
                        layer_id=layer_id,
                        net_name=net,
                    )
                )
        elif rtype in ("POLY", "POUR"):
            layer_id = int(b.get("layerId", 1))
            path = b.get("path")
            if layer_id in outline_ids:
                # 板框的每段可单独检查。填充的内外环仍须作为整体解析，防止丢失孔洞。
                nested = isinstance(path, list) and path and all(isinstance(x, list) for x in path)
                subpaths = []
                for part in (path if nested else [path]):
                    segments = read_paths(part, f"{rtype} {rid}")
                    if not segments:
                        snapshot.outline_incomplete = True
                        snapshot.outline_write_block = "板框路径不完整，请在编辑器复核"
                    subpaths.extend(segments)
                for sub in subpaths:
                    closed = len(sub) >= 3 and _points_close(sub[0], sub[-1])
                    snapshot.outlines.append(
                        OutlineSegment(
                            id=rid,
                            points_mm=sub,
                            width_mm=mil_to_mm(float(b.get("width", 10.0))),
                            closed=closed,
                        )
                    )
            elif rtype == "POUR" or str(b.get("polyType", "")).upper() == "POUR" or b.get("netName"):
                subpaths = read_paths(path, f"{rtype} {rid}")
                # 边界损坏时仍保留铺铜身份和填充，避免自动内移把未解析区域视为空白。
                pts = subpaths[0] if subpaths else []
                net = str(b.get("netName") or "")
                if net:
                    nets.add(net)
                snapshot.pours.append(
                    CopperPourInfo(
                        id=rid,
                        net_name=net,
                        layer_id=layer_id,
                        points_mm=pts,
                        fill_shapes_mm=poured_fills.get(rid, []),
                        geometry_suspect=not subpaths or rid in suspect_pours,
                    )
                )
        elif rtype == "ARC":
            # 独立圆弧走线：起点 + 终点 + 圆弧角（DOT 型；逆时针为正，坐标 mil）。CENT 型按端点圆弧近似。
            net = str(b.get("netName") or "")
            if net:
                nets.add(net)
            layer_id = int(b.get("layerId", 1))
            s = (mil_to_mm(float(b.get("startX", 0.0))), mil_to_mm(float(b.get("startY", 0.0))))
            e = (mil_to_mm(float(b.get("endX", 0.0))), mil_to_mm(float(b.get("endY", 0.0))))
            angle = float(b.get("angle", 0.0))
            arc_pts = [s, *_sample_arc(s, e, angle)]
            width = mil_to_mm(float(b.get("width", 10.0)))
            if layer_id in outline_ids:
                closed = len(arc_pts) >= 3 and _points_close(arc_pts[0], arc_pts[-1])
                snapshot.outlines.append(
                    OutlineSegment(id=rid, points_mm=arc_pts, width_mm=width, closed=closed)
                )
            else:
                snapshot.tracks.append(
                    TrackInfo(
                        id=rid,
                        start_x_mm=s[0],
                        start_y_mm=s[1],
                        end_x_mm=e[0],
                        end_y_mm=e[1],
                        width_mm=width,
                        layer_id=layer_id,
                        net_name=net,
                        points_mm=arc_pts,
                    )
                )
        elif rtype in ("TEXT", "STRING"):
            layer_id = int(b.get("layerId", 3))
            if layer_id in (3, 4):
                txt = str(b.get("text") or b.get("value") or "")
                font_mil = float(b.get("fontSize") or _DEFAULT_FONT_HEIGHT_MIL)
                w_mil = max(font_mil, len(txt) * font_mil * _CHAR_WIDTH_RATIO)
                snapshot.silkscreens.append(
                    SilkscreenInfo(
                        id=rid,
                        component_id=str(b.get("parentId") or ""),
                        designator=txt,
                        text=txt,
                        origin=str(b.get("origin") or "CENTER_MIDDLE"),
                        x_mm=mil_to_mm(float(b.get("x", 0.0))),
                        y_mm=mil_to_mm(float(b.get("y", 0.0))),
                        width_mm=mil_to_mm(w_mil),
                        height_mm=mil_to_mm(font_mil),
                        layer_id=layer_id,
                        angle=float(b.get("angle", 0.0)),
                    )
                )
        elif rtype == "LAYER_FILL":
            # 内电层（Plane）填充：id 为 ["LAYER_FILL", 层号]，fill 数组带 netName 与 mil 单位 path。
            # 该记录类型 ARC 角度以 0.1° 为单位（1800 = 180°），与 POLY/POUR 的度不同。
            layer_id = 0
            if rid.startswith("["):
                try:
                    arr = json.loads(rid)
                    if isinstance(arr, list) and len(arr) >= 2:
                        layer_id = int(arr[1])
                except (json.JSONDecodeError, TypeError, ValueError):
                    layer_id = 0
            by_net: dict[str, list[list[list[tuple[float, float]]]]] = {}
            suspect_nets: set[str] = set()
            for fill in b.get("fill") or []:
                if not isinstance(fill, dict):
                    continue
                net = str(fill.get("netName") or "")
                rings = read_paths(fill.get("path"), f"{rid} {net}", min_points=3, arc_scale=0.1)
                if rings:
                    by_net.setdefault(net, []).append(rings)
                else:
                    suspect_nets.add(net)
                    by_net.setdefault(net, [])
            for net, shapes in by_net.items():
                if net:
                    nets.add(net)
                if layer_id:
                    snapshot.pours.append(
                        CopperPourInfo(
                            id=rid,
                            net_name=net,
                            layer_id=layer_id,
                            points_mm=shapes[0][0] if shapes else [],
                            fill_shapes_mm=shapes,
                            geometry_suspect=net in suspect_nets,
                        )
                    )

    # 填充几何的板框范围检查：超出板框（含 1mm 余量）或面积离谱时标记待核，
    # 避免单位/角度读错后被规则当成有效参考地。
    if snapshot.outlines and snapshot.pours:
        xs = [p[0] for seg in snapshot.outlines for p in seg.points_mm]
        ys = [p[1] for seg in snapshot.outlines for p in seg.points_mm]
        if xs and ys:
            xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
            board_area = max(0.0, (xmax - xmin) * (ymax - ymin))
            for pour in snapshot.pours:
                if not pour.fill_shapes_mm:
                    continue
                fxs = [p[0] for shape in pour.fill_shapes_mm for ring in shape for p in ring]
                fys = [p[1] for shape in pour.fill_shapes_mm for ring in shape for p in ring]
                inside = (min(fxs) >= xmin - 1.0 and max(fxs) <= xmax + 1.0
                          and min(fys) >= ymin - 1.0 and max(fys) <= ymax + 1.0)
                area = 0.0
                for shape in pour.fill_shapes_mm:
                    for idx, ring in enumerate(shape):
                        ring_area = abs(_ring_area(ring))
                        area += ring_area if idx == 0 else -ring_area
                too_big = board_area > 0 and area > board_area * 1.5
                if not inside or too_big:
                    pour.geometry_suspect = True
                    snapshot.parse_notes.append(
                        f"{pour.id}（{pour.net_name}，层 {pour.layer_id}）填充几何超出板框范围或面积异常，"
                        f"疑似单位/角度读取问题，参考地判定按待核处理"
                    )

    snapshot.nets = sorted(nets)
    return snapshot


def _ring_area(ring: list[tuple[float, float]]) -> float:
    """有向鞋带面积（仅用于范围检查的快速估算）。"""
    s = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        s += x1 * y2 - x2 * y1
    return s / 2.0
