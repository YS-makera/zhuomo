"""Parser and serializer for EasyEDA Pro `.eprj3` folder projects and `.epcb2`/`.esch2` log files."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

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


def _parse_poly_path(path_data: Any) -> list[tuple[float, float]]:
    """Extract (x_mil, y_mil) vertices from an EasyEDA Pro POLY path array."""
    if not isinstance(path_data, list):
        return []
    # 真实 EDA 写覆铜边框时 path 是「源数组的数组」：[[15,15,"L",15,1385,...]]；
    # 合成数据是扁平数组。取第一段子多边形即可满足单块覆铜/板框的面积与点数判断。
    if path_data and all(isinstance(item, list) for item in path_data):
        flat: list[Any] = []
        for sub in path_data:
            flat.extend(sub)
        path_data = flat
    nums: list[float] = []
    for item in path_data:
        if isinstance(item, (int, float)):
            nums.append(float(item))
    points: list[tuple[float, float]] = []
    for i in range(0, len(nums) - 1, 2):
        points.append((mil_to_mm(nums[i]), mil_to_mm(nums[i + 1])))
    return points


def _points_close(p1: tuple[float, float], p2: tuple[float, float], tol: float = 0.01) -> bool:
    return math.hypot(p1[0] - p2[0], p1[1] - p2[1]) <= tol


def parse_log_file(path: Path) -> ParsedBoardFile:
    """Parse an `.epcb2` or `.esch2` line-delimited log file into documents & records."""
    text = path.read_text(encoding="utf-8")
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


def resolve_project_files(project_path: str | Path) -> tuple[Path, Path | None, list[Path]]:
    """Resolve `.eprj3` directory, primary `.epcb2`, and `.esch2` files."""
    p = Path(project_path).resolve()
    if p.is_file():
        if p.suffix.lower() == ".eprj3":
            project_dir = p.parent
        elif p.suffix.lower() == ".epcb2":
            return p.parent, p, sorted(p.parent.rglob("*.esch2"))
        else:
            raise FileNotFoundError(f"不支持的文件类型: {p}（需要 .eprj3 目录或文件）")
    elif p.is_dir():
        project_dir = p
    else:
        raise FileNotFoundError(f"工程路径不存在: {p}")

    pcb_files = sorted(
        f for f in project_dir.rglob("*.epcb2") if ".zhuomo_backups" not in f.parts
    )
    sch_files = sorted(
        f for f in project_dir.rglob("*.esch2") if ".zhuomo_backups" not in f.parts
    )
    pcb_file = pcb_files[0] if pcb_files else None
    if len(pcb_files) > 1:
        # 真实工程常同时带默认模板 PCB 与实际画的板（如 PCB1 空 / PCB2 有内容）。
        # 取记录最多（体积最大）的那块，避免默认选到空模板；要精确指定请把 .epcb2 路径直接传给 CLI。
        pcb_file = max(pcb_files, key=lambda f: f.stat().st_size)
    return project_dir, pcb_file, sch_files


def _parse_sch_attributes(
    schematics: list[ParsedBoardFile],
) -> tuple[dict[str, dict[str, str]], dict[str, set[str]]]:
    """Collect schematic component attributes keyed by Designator."""
    by_designator: dict[str, dict[str, str]] = {}
    symbol_links = defaultdict(set)
    for parsed in schematics:
        for doc in parsed.documents:
            if doc.doc_type != "SCH_PAGE":
                continue
            active = doc.active_records()
            attrs_by_parent: dict[str, dict[str, str]] = {}
            for (rtype, _rid), rec in active.items():
                if rtype == "ATTR" and isinstance(rec.body, dict):
                    pid = str(rec.body.get("parentId", ""))
                    key = str(rec.body.get("key", ""))
                    val = rec.body.get("value")
                    if pid and key and val is not None:
                        attrs_by_parent.setdefault(pid, {})[key] = str(val)
            for _pid, attr_map in attrs_by_parent.items():
                if ("COMPONENT", _pid) in active and attr_map.get("Device") and attr_map.get("Symbol"):
                    symbol_links[attr_map["Device"]].add(attr_map["Symbol"])
                des = attr_map.get("Designator", "").strip()
                if des:
                    by_designator[des] = attr_map
    return by_designator, symbol_links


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
    for pin in labels.values():
        if len(pin["Pin Number"]) == 1:
            for name in pin["Pin Name"]:
                yield next(iter(pin["Pin Number"])), name


def _device_pin_names(
    files: list[ParsedBoardFile], schematic_links: dict[str, set[str]],
) -> dict[str, dict[str, str]]:
    """Use only matching device/symbol UUIDs. Ambiguous physical pin labels remain unknown."""
    symbols = defaultdict(lambda: defaultdict(set))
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
                for number, name in _symbol_pins(doc):
                    symbols[doc.uuid][number].add(name)
    for device, ids in schematic_links.items():
        devices[device].update(ids)
    result = {}
    for device, ids in devices.items():
        if len(ids) == 1:
            names = symbols[next(iter(ids))]
            result[device] = {num: next(iter(values)) for num, values in names.items() if len(values) == 1}
    return result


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
    project_dir, pcb_file, sch_files = resolve_project_files(project_path)
    schematics = [parse_log_file(path) for path in sch_files]
    sch_attrs, schematic_links = _parse_sch_attributes(schematics)

    snapshot = BoardSnapshot(
        project_path=project_dir,
        pcb_file=pcb_file,
        sch_files=sch_files,
    )
    if pcb_file is None:
        return snapshot

    parsed = parse_log_file(pcb_file)

    device_pins = _device_pin_names([parsed, *schematics], schematic_links)
    component_pins = {}
    footprints: dict[str, dict[str, Any]] = {}
    for doc in parsed.documents:
        if doc.doc_type == "FOOTPRINT":
            active = doc.active_records()
            fp_pads: list[dict[str, Any]] = []
            fp_meta: dict[str, Any] = {}
            for (rtype, _rid), rec in active.items():
                if rtype == "META" and isinstance(rec.body, dict):
                    fp_meta = rec.body
                elif rtype == "PAD" and isinstance(rec.body, dict):
                    fp_pads.append({"id": rec.id, **rec.body})
            footprints[doc.uuid] = {"meta": fp_meta, "pads": fp_pads}

    pcb_doc = parsed.get_primary_doc("PCB")
    if pcb_doc is None:
        return snapshot

    active = pcb_doc.active_records()

    outline_ids, snapshot.outline_write_block = _outline_layer(active)
    if len(outline_ids) == 1:
        snapshot.outline_layer_id = next(iter(outline_ids))
    for (kind, _), rec in active.items():
        body = rec.body
        if not isinstance(body, dict) or kind not in ("LINE", "POLY", "ARC", "POUR"):
            continue
        if body.get("layerId") not in outline_ids:
            if kind == "POLY" and body.get("polyType") == "BOARD_OUTLINE":
                snapshot.outline_write_block = "板框图元与图层声明不一致"
            continue
        if body.get("locked"):
            snapshot.outline_write_block = "板框图元已锁定"
        if kind in ("ARC", "POUR") or (kind == "POLY" and any(
            not isinstance(v, (int, float)) and v != "L" for v in (body.get("path") or [])
        )):
            snapshot.outline_write_block = "复杂板框路径需要编辑器复核"

    copper_layers: set[int] = set()
    nets: set[str] = set()
    pad_nets: dict[tuple[str, str], str] = {}
    pad_nets_by_local: dict[tuple[str, str], str] = {}
    comp_attrs: dict[str, dict[str, dict[str, Any]]] = {}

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
                        if len(arr) >= 4:
                            pad_nets_by_local[(cid, str(arr[3]))] = net_name
                except json.JSONDecodeError:
                    pass
        elif rtype == "ATTR":
            pid = str(body.get("parentId", ""))
            key = str(body.get("key", ""))
            if pid and key:
                comp_attrs.setdefault(pid, {})[key] = {"id": rec.id, **body}

    if copper_layers:
        snapshot.layer_count = len(copper_layers)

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

        lcsc_part = str(
            (attrs.get("Supplier Part") or {}).get("value")
            or (attrs.get("LCSC") or {}).get("value")
            or sch_map.get("Supplier Part")
            or sch_map.get("LCSC")
            or ""
        ).strip()
        mfg_part = str(
            (attrs.get("Manufacturer Part") or {}).get("value")
            or sch_map.get("Manufacturer Part")
            or ""
        ).strip()
        val_str = str(
            (attrs.get("Value") or {}).get("value")
            or sch_map.get("Value")
            or ""
        ).strip()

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
            lcsc_part=lcsc_part,
            manufacturer_part=mfg_part,
            expected_size_mm=expected_size,
            actual_size_mm=actual_size,
            doc_path=str(pcb_file),
            attr_ids=attr_ids,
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
                snapshot.pads.append(
                    PadInfo(
                        id=f"{rid}:{plocal_id or pnum}",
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
            pts = _parse_poly_path(b.get("path"))
            if layer_id in outline_ids and pts:
                closed = len(pts) >= 3 and _points_close(pts[0], pts[-1])
                snapshot.outlines.append(
                    OutlineSegment(
                        id=rid,
                        points_mm=pts,
                        width_mm=mil_to_mm(float(b.get("width", 10.0))),
                        closed=closed,
                    )
                )
            elif pts and (rtype == "POUR" or str(b.get("polyType", "")).upper() == "POUR" or b.get("netName")):
                net = str(b.get("netName") or "")
                if net:
                    nets.add(net)
                snapshot.pours.append(
                    CopperPourInfo(
                        id=rid,
                        net_name=net,
                        layer_id=layer_id,
                        points_mm=pts,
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

    snapshot.nets = sorted(nets)
    return snapshot
