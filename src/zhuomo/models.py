"""Core data models and unit conversion helpers for Zhuomo."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

MIL_PER_MM = 1000.0 / 25.4
MM_PER_MIL = 25.4 / 1000.0
SCH_UNIT_TO_MM = 10.0 * MM_PER_MIL  # Schematic uses 10 mil units


def has_net_name(name: str | None) -> bool:
    """空串和纯空白都无法标识网络。"""
    return isinstance(name, str) and bool(name.strip())


def same_known_net(left: str | None, right: str | None) -> bool:
    """仅判断有效性时忽略空白，网络标识仍按原值精确匹配。"""
    return left == right and has_net_name(left)


def mil_to_mm(value: float) -> float:
    """Convert PCB mil value to millimeters."""
    return float(value) * MM_PER_MIL


def mm_to_mil(value: float) -> float:
    """Convert millimeters to PCB mil value."""
    return float(value) * MIL_PER_MM


@dataclass
class Point2D:
    x_mm: float
    y_mm: float

    def to_dict(self) -> dict[str, float]:
        return {"x_mm": round(self.x_mm, 4), "y_mm": round(self.y_mm, 4)}


@dataclass
class LogRecord:
    type: str
    id: str
    ticket: int
    body: Any
    raw_line: str
    doc_index: int
    deleted: bool = False


@dataclass
class LogDocument:
    doc_type: str
    uuid: str
    records: list[LogRecord] = field(default_factory=list)

    def active_records(self) -> dict[tuple[str, str], LogRecord]:
        """Resolve eventual consistency: highest ticket per (type, id), skip tombstones."""
        latest: dict[tuple[str, str], LogRecord] = {}
        for rec in self.records:
            key = (rec.type, rec.id)
            prev = latest.get(key)
            if prev is None or rec.ticket >= prev.ticket:
                latest[key] = rec
        return {k: v for k, v in latest.items() if not v.deleted}

    def max_ticket(self) -> int:
        return max((r.ticket for r in self.records), default=0)


@dataclass
class ParsedBoardFile:
    path: Path
    documents: list[LogDocument] = field(default_factory=list)

    def max_ticket(self) -> int:
        return max((doc.max_ticket() for doc in self.documents), default=0)

    def get_primary_doc(self, doc_type: str) -> LogDocument | None:
        for doc in self.documents:
            if doc.doc_type == doc_type:
                return doc
        return None


@dataclass
class ComponentInfo:
    id: str
    designator: str
    footprint: str
    x_mm: float
    y_mm: float
    angle: float = 0.0
    layer_id: int = 1
    value: str = ""
    lcsc_part: str = ""
    manufacturer_part: str = ""
    expected_size_mm: tuple[float, float] | None = None
    actual_size_mm: tuple[float, float] | None = None
    doc_path: str = ""
    attr_ids: dict[str, str] = field(default_factory=dict)
    lcsc_source: str = "missing"
    lcsc_candidates: list[str] = field(default_factory=list)
    positive_pad: str = ""
    value_source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PadInfo:
    id: str
    component_id: str
    designator: str
    pad_number: str
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    layer_id: int = 1
    net_name: str = ""
    shape: str = "RECT"
    pin_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SilkscreenInfo:
    id: str
    component_id: str
    designator: str
    text: str
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    layer_id: int = 3
    angle: float = 0.0
    origin: str = "CENTER_MIDDLE"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ViaInfo:
    id: str
    x_mm: float
    y_mm: float
    diameter_mm: float
    drill_mm: float
    net_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TrackInfo:
    id: str
    start_x_mm: float
    start_y_mm: float
    end_x_mm: float
    end_y_mm: float
    width_mm: float
    layer_id: int = 1
    net_name: str = ""
    # 圆弧走线（独立 ARC 对象）的采样折线；空列表表示直线走线
    points_mm: list[tuple[float, float]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def track_points(trk: "TrackInfo") -> list[tuple[float, float]]:
    """走线几何：圆弧用采样折线，直线用两端点。"""
    if trk.points_mm:
        return list(trk.points_mm)
    return [(trk.start_x_mm, trk.start_y_mm), (trk.end_x_mm, trk.end_y_mm)]


@dataclass
class OutlineSegment:
    id: str
    points_mm: list[tuple[float, float]]
    width_mm: float = 0.254
    closed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "points_mm": [[round(x, 4), round(y, 4)] for x, y in self.points_mm],
            "width_mm": self.width_mm,
            "closed": self.closed,
        }


@dataclass
class CopperPourInfo:
    id: str
    net_name: str
    layer_id: int
    points_mm: list[tuple[float, float]]
    # 实际填充的铜皮（来自 POURED.pourFill 的实心填充 / LAYER_FILL 内电层）。
    # 每个 shape = [外环, 内环...]（偶奇规则，内环为挖空）；空表示只有设计边界。
    fill_shapes_mm: list[list[list[tuple[float, float]]]] = field(default_factory=list)
    # 填充几何超出板框范围（单位/角度可疑），规则应按待核处理
    geometry_suspect: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BoardSnapshot:
    project_path: Path
    pcb_file: Path | None = None
    sch_files: list[Path] = field(default_factory=list)
    layer_count: int = 2
    copper_stack: list[int] = field(default_factory=list)
    components: list[ComponentInfo] = field(default_factory=list)
    pads: list[PadInfo] = field(default_factory=list)
    silkscreens: list[SilkscreenInfo] = field(default_factory=list)
    vias: list[ViaInfo] = field(default_factory=list)
    tracks: list[TrackInfo] = field(default_factory=list)
    outlines: list[OutlineSegment] = field(default_factory=list)
    pours: list[CopperPourInfo] = field(default_factory=list)
    nets: list[str] = field(default_factory=list)
    outline_layer_id: int | None = None
    outline_write_block: str = ""
    outline_incomplete: bool = False
    parse_notes: list[str] = field(default_factory=list)
    unresolved_pad_nets: set[str] = field(default_factory=set)
    # Geometry fallback values remain available to legacy checks, never to path measurement.
    incomplete_path_ids: set[str] = field(default_factory=set)
    # PCB component id -> physical pin number -> explicit schematic NC evidence.
    no_connect: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)
    source: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_path": str(self.project_path),
            "pcb_file": str(self.pcb_file) if self.pcb_file else None,
            "sch_files": [str(p) for p in self.sch_files],
            "layer_count": self.layer_count,
            "outline_layer_id": self.outline_layer_id,
            "outline_write_block": self.outline_write_block,
            "outline_incomplete": self.outline_incomplete,
            "counts": {
                "components": len(self.components),
                "pads": len(self.pads),
                "silkscreens": len(self.silkscreens),
                "vias": len(self.vias),
                "tracks": len(self.tracks),
                "outlines": len(self.outlines),
                "pours": len(self.pours),
                "nets": len(self.nets),
            },
        }


@dataclass
class SemanticContext:
    critical_nets: list[str] = field(default_factory=list)
    decoupling_pairs: dict[str, str] = field(default_factory=dict)  # cap_designator -> ic_designator
    power_rail_min_width_mm: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    source: str = "static"  # "ai" | "host-agent" | "static"
    dropped_count: int = 0
    invalidated_fields: list[str] = field(default_factory=list)
    pair_evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    review_items: list[str] = field(default_factory=list)

    # Only populated by the local review validator, never by model input.
    reviewed_widths_mm: dict[str, float] = field(default_factory=dict)

    def evidence_lines(self) -> list[str]:
        lines = []
        for cap, info in self.pair_evidence.items():
            pins = ", ".join(f"{p['number']} {p['name'] or '引脚名未知'}" for p in info["pins"])
            reason = f" · 标注理由：{info['reason']}" if info["reason"] else ""
            lines.append(f"{cap} → {info['target']} · {info['power_net']} · {pins}{reason}")
        return lines

    @property
    def is_model_driven(self) -> bool:
        return self.source in ("ai", "host-agent")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Finding:
    rule_id: str
    category: str
    severity: str
    message: str
    coordinates_mm: list[Point2D] = field(default_factory=list)
    element_ids: list[str] = field(default_factory=list)
    fixable: bool = False
    suggestion: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "category": self.category,
            "severity": self.severity,
            "message": self.message,
            "coordinates_mm": [p.to_dict() for p in self.coordinates_mm],
            "element_ids": list(self.element_ids),
            "fixable": self.fixable,
            "suggestion": self.suggestion,
            "metadata": self.metadata,
        }


@dataclass
class FixOperation:
    rule_id: str
    element_id: str
    action: str
    before: dict[str, Any]
    after: dict[str, Any]
    reason: str
    status: str = "planned"  # planned | applied | skipped | rolled_back | conflict

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CheckReport:
    project_path: str
    mode: str  # "ai", "host-agent", or "static"
    findings: list[Finding] = field(default_factory=list)
    semantic_context: SemanticContext = field(default_factory=SemanticContext)
    drc_summary: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    semantic_degraded: bool = False
    semantic_degraded_reason: str = ""
    review_items: list[str] = field(default_factory=list)

    width_review: dict[str, Any] | None = None
    source: dict[str, Any] = field(default_factory=dict)
    preview: dict[str, Any] | None = None
    topology: list[dict[str, Any]] = field(default_factory=list)

    def compared_findings(self, baseline: CheckReport | None):
        """Compare electrical instances without turning review items into findings."""
        def key(f):
            return (f.rule_id, tuple(sorted(f.element_ids)), tuple((p.x_mm, p.y_mm) for p in f.coordinates_mm),
                    f.metadata.get("power_net"), f.metadata.get("target_pin"))

        prior = Counter(key(f) for f in baseline.findings) if baseline else Counter()
        for f in self.findings:
            state = "当前"
            if baseline and f.category == "electrical":
                source = "仅复核" if f.metadata.get("eval_source") == "review" else "仅语义"
                state = "共同" if prior[key(f)] else source
                if prior[key(f)]:
                    prior[key(f)] -= 1
            yield f, state
        if baseline:
            for f in baseline.findings:
                # 非电气告警不在第一轮参与对照，避免同一条告警既报「当前」又报「仅静态」
                if f.category != "electrical":
                    continue
                if prior[key(f)]:
                    yield f, "仅静态"
                    prior[key(f)] -= 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_path": self.project_path,
            "mode": self.mode,
            "semantic_source": self.semantic_context.source,
            "semantic_degraded": self.semantic_degraded,
            "semantic_degraded_reason": self.semantic_degraded_reason,
            "review_items": self.review_items,
            "stats": self.stats,
            "semantic_context": self.semantic_context.to_dict(),
            "width_review": self.width_review,
            "source": self.source,
            "preview": self.preview,
            "topology_review": self.topology,
            "drc_summary": self.drc_summary,
            "findings": [f.to_dict() for f in self.findings],
        }


@dataclass
class FixReport:
    project_path: str
    applied: bool
    backup_path: str | None = None
    operations: list[FixOperation] = field(default_factory=list)
    untouched_verified: bool | None = None
    drc_before: dict[str, Any] = field(default_factory=dict)
    drc_after: dict[str, Any] = field(default_factory=dict)
    rolled_back: bool = False
    rollback_reason: str | None = None
    fix_log_path: str | None = None
    apply_requested: bool = False
    selection: dict[str, Any] = field(default_factory=dict)
    undo: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_path": self.project_path,
            "apply_requested": self.apply_requested,
            "selection": self.selection,
            "undo": self.undo,
            "applied": self.applied,
            "backup_path": self.backup_path,
            "untouched_verified": self.untouched_verified,
            "rolled_back": self.rolled_back,
            "rollback_reason": self.rollback_reason,
            "fix_log_path": self.fix_log_path,
            "drc_before": self.drc_before,
            "drc_after": self.drc_after,
            "operations": [op.to_dict() for op in self.operations],
        }
