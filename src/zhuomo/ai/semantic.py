"""Circuit semantic summary builder, AI annotator, and static regex fallback."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

from zhuomo.ai.providers import OpenAICompatClient, ProviderError
from zhuomo.models import BoardSnapshot, SemanticContext


def build_circuit_summary(snapshot: BoardSnapshot) -> dict[str, Any]:
    """Build a compact circuit summary (components + net connections) for AI semantic inference."""
    nets_by_comp: dict[str, set[str]] = defaultdict(set)
    for pad in snapshot.pads:
        if pad.net_name:
            key = pad.designator or pad.component_id
            nets_by_comp[key].add(pad.net_name)

    comps = [
        {
            "designator": c.designator,
            "value": c.value,
            "footprint": c.footprint,
            "mfg_part": c.manufacturer_part,
            "lcsc": c.lcsc_part,
            "nets": sorted(nets_by_comp.get(c.designator, set())),
        }
        for c in snapshot.components
    ]
    return {
        "layer_count": snapshot.layer_count,
        "nets": snapshot.nets,
        "components": comps[:200],
    }


def build_static_semantic_context(snapshot: BoardSnapshot, config: dict[str, Any]) -> SemanticContext:
    """Fallback static regex/heuristic SemanticContext when `--static-only` or AI is unavailable."""
    rules_cfg = config.get("rules", {})
    crit_pats = [re.compile(p, re.IGNORECASE) for p in rules_cfg.get("ELEC_CRITICAL_REF_GND", {}).get("critical_net_patterns", [])]
    pwr_cfg = rules_cfg.get("ELEC_POWER_TRACE_WIDTH", {})
    pwr_pats = [re.compile(p, re.IGNORECASE) for p in pwr_cfg.get("power_net_patterns", [])]
    default_w = float(pwr_cfg.get("default_min_width_mm", 0.50))

    critical_nets = [n for n in snapshot.nets if any(p.search(n) for p in crit_pats)]
    power_rails = {n: default_w for n in snapshot.nets if any(p.search(n) for p in pwr_pats)}

    return SemanticContext(
        critical_nets=critical_nets,
        decoupling_pairs={},
        power_rail_min_width_mm=power_rails,
        notes=["使用静态 YAML 正则与默认阈值（--static-only 或未配置模型密钥）"],
        source="static",
    )


def validate_semantic_payload(payload: dict[str, Any], known_nets: set[str], known_designators: set[str]) -> SemanticContext:
    """Validate and sanitize AI JSON output into a SemanticContext."""
    raw_crit = payload.get("critical_nets") or []
    critical_nets = [str(n) for n in raw_crit if isinstance(n, str) and (not known_nets or n in known_nets)]

    raw_pairs = payload.get("decoupling_pairs") or {}
    pairs: dict[str, str] = {}
    if isinstance(raw_pairs, dict):
        for cap, ic in raw_pairs.items():
            cap_s, ic_s = str(cap), str(ic)
            if (not known_designators) or (cap_s in known_designators and ic_s in known_designators):
                pairs[cap_s] = ic_s

    raw_pwr = payload.get("power_rail_min_width_mm") or {}
    rails: dict[str, float] = {}
    if isinstance(raw_pwr, dict):
        for net, w in raw_pwr.items():
            try:
                val = float(w)
                if 0.1 <= val <= 10.0:
                    rails[str(net)] = val
            except (TypeError, ValueError):
                continue

    raw_notes = payload.get("notes") or []
    notes = [str(x) for x in raw_notes if isinstance(x, str)]

    return SemanticContext(
        critical_nets=critical_nets,
        decoupling_pairs=pairs,
        power_rail_min_width_mm=rails,
        notes=notes,
        source="ai",
    )


def annotate_circuit_with_ai(
    snapshot: BoardSnapshot,
    config: dict[str, Any],
    client: OpenAICompatClient | None = None,
) -> SemanticContext:
    """Use AI model to classify critical nets, decoupling pairs, and power rail min widths."""
    if client is None or not client.is_configured:
        return build_static_semantic_context(snapshot, config)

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
        )
    except (ProviderError, ValueError) as exc:
        fallback = build_static_semantic_context(snapshot, config)
        fallback.notes.append(f"AI 语义标注失败，已自动回退至静态规则: {exc}")
        return fallback
