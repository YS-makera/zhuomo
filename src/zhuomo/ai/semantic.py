"""Circuit semantic summary builder, AI/host-agent annotator, and static regex fallback."""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from zhuomo.ai.providers import OpenAICompatClient, ProviderError
from zhuomo.models import BoardSnapshot, SemanticContext

_GND_NET_RE = re.compile(
    r"^(?:[APDSC]?GND(?:\d+|_[A-Z0-9]+)?|VSS(?:_[A-Z0-9]+)?)$",
    re.IGNORECASE,
)
_POWER_NET_RE = re.compile(
    r"^(?:[ADPV]?V(?:CC|DD)|V(?:BUS|BAT|IN|OUT|SYS|REF)|[+-]?(?:\d+V\d*|\d+(?:\.\d+)?V))"
    r"(?:_(?:\d+V\d*|3V3|5V|12V|24V|1V8|1V2|CORE|IO|SYS|ANALOG|DIGITAL))?$",
    re.IGNORECASE,
)


def _is_power_or_gnd_net(net: str) -> bool:
    """Return True if *net* is obviously a power rail or ground net (not a critical signal)."""
    cleaned = net.strip()
    if not cleaned:
        return False
    return bool(_GND_NET_RE.match(cleaned) or _POWER_NET_RE.match(cleaned))


def _is_gnd_net(net: str) -> bool:
    return bool(_GND_NET_RE.match(net.strip()))


def _component_priority(designator: str) -> int:
    """Prioritize ICs (U*) then capacitors (C*) before remaining components when truncating."""
    upper = designator.strip().upper()
    if upper.startswith("U"):
        return 0
    if upper.startswith("C"):
        return 1
    return 2


def _build_nets_by_comp(snapshot: BoardSnapshot) -> dict[str, set[str]]:
    comp_id_to_des = {c.id: c.designator for c in snapshot.components if c.id and c.designator}
    nets_by_comp: dict[str, set[str]] = defaultdict(set)
    for pad in snapshot.pads:
        if not pad.net_name:
            continue
        key = pad.designator or comp_id_to_des.get(pad.component_id, "") or pad.component_id
        if key:
            nets_by_comp[key].add(pad.net_name)
    return nets_by_comp


def build_circuit_summary(snapshot: BoardSnapshot, max_components: int = 200) -> dict[str, Any]:
    """Build a compact circuit summary (prioritized components + net connections) for semantic inference."""
    nets_by_comp = _build_nets_by_comp(snapshot)
    ordered_components = sorted(
        snapshot.components,
        key=lambda c: _component_priority(c.designator),
    )
    comps = [
        {
            "designator": c.designator,
            "value": c.value,
            "footprint": c.footprint,
            "mfg_part": c.manufacturer_part,
            "lcsc": c.lcsc_part,
            "nets": sorted(nets_by_comp.get(c.designator, set())),
        }
        for c in ordered_components
    ]
    limit = max(1, int(max_components))
    return {
        "layer_count": snapshot.layer_count,
        "nets": snapshot.nets,
        "total_components": len(comps),
        "truncated": len(comps) > limit,
        "components": comps[:limit],
    }


def build_static_semantic_context(
    snapshot: BoardSnapshot,
    config: dict[str, Any],
    reason: str | None = None,
) -> SemanticContext:
    """Fallback static regex/heuristic SemanticContext when `--static-only` or AI is unavailable."""
    rules_cfg = config.get("rules", {})
    crit_pats = [re.compile(p, re.IGNORECASE) for p in rules_cfg.get("ELEC_CRITICAL_REF_GND", {}).get("critical_net_patterns", [])]
    pwr_cfg = rules_cfg.get("ELEC_POWER_TRACE_WIDTH", {})
    pwr_pats = [re.compile(p, re.IGNORECASE) for p in pwr_cfg.get("power_net_patterns", [])]
    default_w = float(pwr_cfg.get("default_min_width_mm", 0.50))

    critical_nets = [n for n in snapshot.nets if any(p.search(n) for p in crit_pats)]
    power_rails = {n: default_w for n in snapshot.nets if any(p.search(n) for p in pwr_pats)}

    note = reason or "未配置模型密钥或显式使用 --static-only，已降级为静态 YAML 正则与默认阈值"
    return SemanticContext(
        critical_nets=critical_nets,
        decoupling_pairs={},
        power_rail_min_width_mm=power_rails,
        notes=[note],
        source="static",
    )


def validate_semantic_payload(
    payload: dict[str, Any],
    known_nets: set[str],
    known_designators: set[str],
    *,
    snapshot: BoardSnapshot | None = None,
    source: str = "ai",
) -> SemanticContext:
    """Validate and sanitize AI / host-agent JSON output into a SemanticContext with topological guardrails."""
    known_nets_ci = {n.upper(): n for n in known_nets}
    known_des_ci = {d.upper(): d for d in known_designators}
    nets_by_comp = _build_nets_by_comp(snapshot) if snapshot is not None else {}
    has_pad_topology = snapshot is not None and len(snapshot.pads) > 0

    crit_dropped = 0
    pairs_dropped = 0
    pwr_dropped = 0
    invalidated_fields: list[str] = []

    raw_crit = payload.get("critical_nets")
    if not isinstance(raw_crit, list):
        invalidated_fields.append("critical_nets")
        crit_dropped += 1
        raw_crit = []

    critical_nets: list[str] = []
    seen_crit: set[str] = set()
    for item in raw_crit:
        if not isinstance(item, str) or not item.strip():
            crit_dropped += 1
            continue
        net_s = item.strip()
        if known_nets:
            canonical = known_nets_ci.get(net_s.upper())
            if canonical is None:
                crit_dropped += 1
                continue
        else:
            canonical = net_s
        if _is_power_or_gnd_net(canonical):
            crit_dropped += 1
            continue
        if canonical.upper() not in seen_crit:
            seen_crit.add(canonical.upper())
            critical_nets.append(canonical)
    if len(raw_crit) > 0 and not critical_nets:
        invalidated_fields.append("critical_nets")

    raw_pairs = payload.get("decoupling_pairs")
    if not isinstance(raw_pairs, dict):
        invalidated_fields.append("decoupling_pairs")
        pairs_dropped += 1
        raw_pairs = {}

    pairs: dict[str, str] = {}
    for cap, ic in raw_pairs.items():
        cap_s, ic_s = str(cap).strip(), str(ic).strip()
        if not cap_s or not ic_s:
            pairs_dropped += 1
            continue
        if known_designators:
            cap_canon = known_des_ci.get(cap_s.upper())
            ic_canon = known_des_ci.get(ic_s.upper())
            if cap_canon is None or ic_canon is None:
                pairs_dropped += 1
                continue
        else:
            cap_canon, ic_canon = cap_s, ic_s

        if cap_canon.upper() == ic_canon.upper() or not cap_canon.upper().startswith("C"):
            pairs_dropped += 1
            continue

        if has_pad_topology:
            cap_non_gnd = {n.upper() for n in nets_by_comp.get(cap_canon, set()) if not _is_gnd_net(n)}
            ic_non_gnd = {n.upper() for n in nets_by_comp.get(ic_canon, set()) if not _is_gnd_net(n)}
            if not (cap_non_gnd & ic_non_gnd):
                pairs_dropped += 1
                continue

        pairs[cap_canon] = ic_canon
    if len(raw_pairs) > 0 and not pairs:
        invalidated_fields.append("decoupling_pairs")

    raw_pwr = payload.get("power_rail_min_width_mm")
    if not isinstance(raw_pwr, dict):
        invalidated_fields.append("power_rail_min_width_mm")
        pwr_dropped += 1
        raw_pwr = {}

    rails: dict[str, float] = {}
    for net, w in raw_pwr.items():
        net_s = str(net).strip()
        if not net_s:
            pwr_dropped += 1
            continue
        if known_nets:
            canonical = known_nets_ci.get(net_s.upper())
            if canonical is None:
                pwr_dropped += 1
                continue
        else:
            canonical = net_s
        if isinstance(w, bool):
            pwr_dropped += 1
            continue
        try:
            val = float(w)
        except (TypeError, ValueError):
            pwr_dropped += 1
            continue
        if 0.1 <= val <= 10.0:
            rails[canonical] = val
        else:
            pwr_dropped += 1
    if len(raw_pwr) > 0 and not rails:
        invalidated_fields.append("power_rail_min_width_mm")

    raw_notes = payload.get("notes") or []
    notes = [str(x) for x in raw_notes if isinstance(x, str)] if isinstance(raw_notes, list) else []

    dropped_count = crit_dropped + pairs_dropped + pwr_dropped
    if dropped_count > 0:
        parts: list[str] = []
        if crit_dropped:
            parts.append(f"critical_nets={crit_dropped}")
        if pairs_dropped:
            parts.append(f"decoupling_pairs={pairs_dropped}")
        if pwr_dropped:
            parts.append(f"power_rail_min_width_mm={pwr_dropped}")
        notes.append(f"已过滤 {dropped_count} 项非法、电源混入或拓扑不匹配语义字段（{', '.join(parts)}）")
    if invalidated_fields:
        notes.append(f"以下语义字段缺失、类型错误或内容全部无效，已退回静态规则: {', '.join(invalidated_fields)}")

    return SemanticContext(
        critical_nets=critical_nets,
        decoupling_pairs=pairs,
        power_rail_min_width_mm=rails,
        notes=notes,
        source=source,
        dropped_count=dropped_count,
        invalidated_fields=invalidated_fields,
    )


def load_semantic_payload(source_arg: str, snapshot: BoardSnapshot) -> SemanticContext:
    """Load and validate an external semantic JSON payload from a file path or `-` (stdin)."""
    if source_arg == "-":
        raw_text = sys.stdin.read().removeprefix("\ufeff")
        origin = "标准输入 (-)"
    else:
        path = Path(source_arg)
        if not path.is_file():
            raise ValueError(f"语义文件不存在或不可读: {path}")
        raw_text = path.read_text(encoding="utf-8-sig")
        origin = str(path)

    if not raw_text.strip():
        raise ValueError(f"语义输入为空: {origin}")

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"语义输入不是合法 JSON ({origin}): {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError(f"语义 JSON 根节点必须是对象（dict），实际为 {type(payload).__name__} ({origin})")

    return validate_semantic_payload(
        payload,
        known_nets=set(snapshot.nets),
        known_designators={c.designator for c in snapshot.components},
        snapshot=snapshot,
        source="host-agent",
    )


def annotate_circuit_with_ai(
    snapshot: BoardSnapshot,
    config: dict[str, Any],
    client: OpenAICompatClient | None = None,
) -> SemanticContext:
    """Use AI model to classify critical nets, decoupling pairs, and power rail min widths."""
    if client is None or not client.is_configured:
        return build_static_semantic_context(
            snapshot,
            config,
            reason="未配置模型 API 密钥或自定义端点，已降级为静态 YAML 正则与默认阈值",
        )

    summary = build_circuit_summary(snapshot)
    system_prompt = (
        "你是资深硬件 PCB 审查工程师。请阅读电路器件与网络摘要，输出严格 JSON 对象（不要输出多余解释）：\n"
        '1. "critical_nets": 字符串数组，仅列出高速/时钟/差分/射频等需要完整参考地平面的关键网络。\n'
        '2. "decoupling_pairs": 对象 {电容位号: 芯片位号}，仅包含真正用于电源去耦的电容，排除晶振负载电容和信号耦合电容。\n'
        '3. "power_rail_min_width_mm": 对象 {电源网络名: 建议最小线宽(mm)}，结合下游负载芯片合理估算（如小电流控制 0.25mm，主控/驱动 0.5~1.0mm）。\n'
        '4. "notes": 简短说明数组。'
    )
    try:
        payload = client.chat_json(system_prompt, json.dumps(summary, ensure_ascii=False))
        return validate_semantic_payload(
            payload,
            known_nets=set(snapshot.nets),
            known_designators={c.designator for c in snapshot.components},
            snapshot=snapshot,
            source="ai",
        )
    except (ProviderError, ValueError) as exc:
        fallback = build_static_semantic_context(
            snapshot,
            config,
            reason=f"AI 语义标注失败，已自动回退至静态规则: {exc}",
        )
        return fallback
