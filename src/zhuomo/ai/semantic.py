"""Circuit semantic summary builder, AI/host-agent annotator, and static regex fallback."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from zhuomo.ai.providers import OpenAICompatClient, ProviderError
from zhuomo.models import BoardSnapshot, SemanticContext

SEMANTIC_PROMPT = (
    "你是资深硬件 PCB 审查工程师。请阅读电路器件与网络摘要，输出严格 JSON 对象（不要输出多余解释）：\n"
    '1. "critical_nets": 字符串数组，仅列出高速/时钟/差分/射频等需要完整参考地平面的关键网络。\n'
    '2. "decoupling_pairs": 数组，每项包含 capacitor、target、power_net、target_pin（字符串脚号）、reason。按 pins 核对供电脚，排除定时、耦合、晶振负载和使能脚，无法判断时在 notes 说明。\n'
    '3. "power_rail_min_width_mm": 对象 {非地电源网络名: 建议最小线宽(mm)}，仅列正/负供电电源轨，不要包含 GND/VSS 等地网（地网铺铜或回流建议写入 notes），结合下游负载芯片合理估算（如小电流控制 0.25mm，主控/驱动 0.5~1.0mm）。\n'
    '4. "notes": 简短说明数组。'
)

_GND_NET_RE = re.compile(
    r"^(?:[APDSC]?GND(?:\d+|_[A-Z0-9]+)?|VSS(?:_[A-Z0-9]+)?)$",
    re.IGNORECASE,
)
_POWER_NET_RE = re.compile(
    r"^(?:[ADPV]?V(?:CC|DD)|V(?:BUS|BAT|IN|OUT|SYS|REF)|[+-]?(?:\d+V\d*|\d+(?:\.\d+)?V))"
    r"(?:_(?:\d+V\d*|3V3|5V|12V|24V|1V8|1V2|CORE|IO|SYS|ANALOG|DIGITAL))?$",
    re.IGNORECASE,
)


# A raw input can terminate at a connector and a MOSFET, with no IC supply pin.
# Match only full voltage-qualified net names, never control suffixes or pin labels.
_RAW_INPUT_RAIL_RE = re.compile(r"(?:VIN_RAW_[0-9]+V[0-9]*|[0-9]+V[0-9]*[ _]IN)", re.IGNORECASE)


def _is_power_or_gnd_net(net: str) -> bool:
    """Return True if *net* is obviously a power rail or ground net (not a critical signal)."""
    cleaned = net.strip()
    if not cleaned:
        return False
    return bool(_GND_NET_RE.match(cleaned) or _POWER_NET_RE.match(cleaned)
                or _RAW_INPUT_RAIL_RE.fullmatch(cleaned))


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


def build_circuit_summary(snapshot: BoardSnapshot, max_components: int | None = None,
                          offset: int = 0, *, all_pins: bool = False) -> dict[str, Any]:
    """Build a compact circuit summary (prioritized components + net connections) for semantic inference."""
    nets_by_comp = _build_nets_by_comp(snapshot)
    pins = defaultdict(list)
    for pad in snapshot.pads:
        if pad.net_name or all_pins:
            pin = dict(number=pad.pad_number, name=pad.pin_name, net=pad.net_name)
            if all_pins:
                pin.update(pad_id=pad.id, no_connect=snapshot.no_connect.get(
                    pad.component_id, {}).get(pad.pad_number))
            pins[pad.component_id].append(pin)
    ordered_components = sorted(
        snapshot.components,
        key=lambda c: _component_priority(c.designator),
    )
    comps = [
        {
            "designator": c.designator,
            "value": c.value,
            **({"value_source": c.value_source} if c.value_source and
               (all_pins or c.value_source not in ("pcb", "schematic")) else {}),
            "footprint": c.footprint,
            "mfg_part": c.manufacturer_part,
            "lcsc": c.lcsc_part,
            # Preserve the frozen provider input for ordinary confirmed assignments.
            **({"lcsc_source": c.lcsc_source, "lcsc_candidates": c.lcsc_candidates}
               if c.lcsc_candidates or c.lcsc_source == "cleared" else {}),
            "nets": sorted(nets_by_comp.get(c.designator, set())),
            "pins": pins[c.id],
        }
        for c in ordered_components
    ]
    if offset < 0 or (max_components is not None and max_components < 1):
        raise ValueError("offset 须非负且 max_components 须为正整数")
    stop = len(comps) if max_components is None else offset + max_components
    return {
        "layer_count": snapshot.layer_count,
        "nets": snapshot.nets,
        "total_components": len(comps),
        "offset": offset,
        "next_offset": stop if stop < len(comps) else None,
        "truncated": stop < len(comps),
        "components": comps[offset:stop],
        **({"topology_review": _topology_review(comps)}
           if all_pins and not offset and stop >= len(comps) else {}),
    }


def _topology_review(components):
    """List conditional review evidence, never promote a missing part to a defect."""
    endpoints = defaultdict(list)
    branches = defaultdict(list)
    buses = set()
    rows = []
    for comp in components:
        ref = comp["designator"]
        pins = comp["pins"]
        for pin in pins:
            net = pin["net"]
            name = pin["name"].strip().upper()
            endpoint = f"{ref}.{pin['number']}"
            if name in ("CC1", "CC2"):
                rows.append(dict(kind="cc", endpoint=endpoint, pin=pin,
                                 review="若为 Type-C 受电端，请核对 CC 终端和控制器配置"))
            if not net.strip():
                continue
            endpoints[net].append(endpoint)
            if name in ("SDA", "SCL") or re.search(r"(?:^|[_-])(?:SDA|SCL)\d*$", net, re.I):
                buses.add(net)
        if re.fullmatch(r"R[0-9]+", ref, re.I) and len(pins) == 2:
            a, b = (p["net"] for p in pins)
            if a.strip() and b.strip() and a != b:
                for net, other in ((a, b), (b, a)):
                    branches[net].append(dict(ref=ref, other_net=other))
    for net in sorted(buses):
        rows.append(dict(kind="i2c", net=net, endpoints=sorted(endpoints[net]),
                         resistor_branches=branches[net],
                         review="若为 I²C，请核对电阻另一端、电压域、内部配置和外部上拉"))
    return rows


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


_SUPPLY_PIN_EXTRA_RE = re.compile(
    r"^(?:BAT|BATT|PVIN|AVIN|DVIN|V(?:M|P|N|\+|-)|[+-]?\d+V\d*|-?\d+(?:\.\d+)?V|V\d+(?:\.\d+)?)$",
    re.IGNORECASE,
)


# Numbered supplies and domain suffixes. Avoid treating controls such as VDD_EN as rails.
# 真实电源网名常见带域前后缀：AVDDH / DVDDL / SVDDH / PLLVDDL / DVDDIO_2 / VDDL。
_SUPPLY_DOMAIN_RE = re.compile(
    r"(?:[A-Z]{0,3}V(?:CC|DD)|[A-Z]{0,2}VIN|VBUS|VBAT|VSYS|BAT)"
    r"(?:_?(?:\d+|[ADHL]|(?:IO|CORE|ANA|DIG)(?:_?\d+)?))?",
    re.IGNORECASE,
)


def _looks_like_supply_token(token: str) -> bool:
    """单段名字是否像供电引脚/电源网（VCC、VDD、VBUS、3V3、V33、VM、V+ …）。"""
    token = token.strip()
    if not token:
        return False
    return bool(_POWER_NET_RE.match(token) or _SUPPLY_PIN_EXTRA_RE.match(token)
                or _SUPPLY_DOMAIN_RE.fullmatch(token))


def _pin_name_is_informative(name: str) -> bool:
    """脚名是否提供了语义信息。纯数字脚名（"1"、"5"）等同「没有脚名」。"""
    cleaned = str(name or "").strip()
    return bool(cleaned) and any(ch.isalpha() for ch in cleaned)


def _supply_name(pin):
    """真实数据里电源脚名常是复合名（VCC/VDD），按分隔符拆开逐段判断。"""
    name = str(pin.get("name") or "").strip()
    if not name:
        return False
    for token in re.split(r"[/,;|\s]+", name):
        if _looks_like_supply_token(token):
            return True
    return False


def _normalize_pin_ref(value: object) -> str:
    """把脚号归一成可比字符串：4 / 4.0 / "04" → "4"，保留 A4 这类字母脚号。"""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else str(value)
    text = str(value or "").strip()
    if not text:
        return ""
    return str(int(text)) if text.isdigit() and len(text) > 1 and text.startswith("0") else text


def resolve_supply(cap_nets, target_pins, rail="", pin=""):
    """Return PCB-derived candidates, never treat an asserted net as proof of supply."""
    shared = [p for p in target_pins if p["net"] in cap_nets and not _is_gnd_net(p["net"])]
    if not shared:
        raise ValueError("没有可核对的共用非地网络")
    if rail:
        canonical = resolve_name(name_index(set(cap_nets) | {p["net"] for p in target_pins}), rail)
        shared = [p for p in shared if p["net"] == canonical]
        if not shared:
            raise ValueError(f"声明的 {rail} 不是共用非地网络")
    if pin != "":
        wanted = _normalize_pin_ref(pin).upper()
        shared = [
            p for p in shared
            if wanted in (_normalize_pin_ref(p.get("number")).upper(),
                          str(p.get("name") or "").strip().upper())
        ]
        if not shared:
            raise ValueError(f"引脚 {pin} 不在共用网络上")

    named = [p for p in shared if _supply_name(p)]
    candidates = named or [
        p for p in shared
        if not _pin_name_is_informative(p.get("name", "")) and _looks_like_supply_token(p["net"])
    ]
    if not candidates:
        signals = ", ".join(f'{p["net"]}/{p["name"] or "?"}' for p in shared)
        raise ValueError(f"{signals} 无法确认供电脚，可能是信号或定时网络")
    if len({p["net"] for p in candidates}) != 1:
        raise ValueError("多个供电网络符合条件，请明确 power_net")
    net = candidates[0]["net"]
    uncertainty = []
    if not named:
        uncertainty.append("缺少引脚名，仅按同网焊盘估算")
    if not any(_is_gnd_net(n) for n in cap_nets):
        uncertainty.append("未识别电容接地端")
    if any(str(p.get("name") or "").strip().upper() in ("BAT", "VBAT") for p in candidates):
        uncertainty.append("电池端可能承担滤波用途")
    if len(candidates) > 1:
        uncertainty.append("多个同网候选脚，取最近距离")
    return dict(power_net=net, pins=candidates, uncertainty=uncertainty)


def _pair_entries(raw):
    if isinstance(raw, dict):
        return [dict(capacitor=k, target=v) for k, v in raw.items()]
    return raw


def _check_pairs(raw, components, known_des_ci):
    pairs, evidence, reviews = {}, {}, []
    dropped = 0
    entries = _pair_entries(raw)
    targets_by_cap: dict[str, set[str]] = defaultdict(set)
    for row in entries:
        if isinstance(row, dict):
            targets_by_cap[str(row.get("capacitor", "")).strip().upper()].add(
                str(row.get("target", "")).strip().upper()
            )
    accepted = defaultdict(list)
    for item in entries:
        row = item if isinstance(item, dict) else {}
        cap_key = str(row.get("capacitor", "")).strip().upper()
        ic_key = str(row.get("target", "")).strip().upper()
        cap = known_des_ci.get(cap_key, cap_key)
        ic = known_des_ci.get(ic_key, ic_key)
        try:
            if not cap or not ic or cap not in components or ic not in components:
                raise ValueError("位号不存在或拓扑不可用")
            if len(targets_by_cap[cap_key]) > 1:
                raise ValueError("同一电容的目标芯片冲突，请明确唯一目标")
            if not re.match(r"^C\d", cap_key) or not re.match(r"^(U|IC)\d", ic_key):
                raise ValueError("需核对器件角色，当前仅自动采纳 C 编号电容与 U/IC 编号芯片")
            if any(not isinstance(row.get(k, ""), str) for k in ("power_net", "reason")):
                raise ValueError("power_net 和 reason 应为文本")
            pin = row.get("target_pin", "")
            if not isinstance(pin, (str, int, float)) or isinstance(pin, bool):
                raise ValueError("target_pin 应为引脚名或编号")
            # 原样传 pin：resolve_supply 内部做归一（4 / 4.0 / "04" 等价）
            info = resolve_supply(components[cap]["nets"], components[ic].get("pins", []),
                                  row.get("power_net", "").strip(), pin)
            info.update(target=ic, reason=row.get("reason", "").strip())
            accepted[cap].append(info)
        except ValueError as exc:
            dropped += 1
            reviews.append(f"{cap or '?'} → {ic or '?'} 未采纳：{exc}")
    # Compare resolved physical endpoints so "04", 4 and a unique pin name agree.
    for cap, rows in accepted.items():
        identities = {
            (r["power_net"], tuple(sorted((p["number"], p["name"]) for p in r["pins"])))
            for r in rows
        }
        info = rows[0]
        ic = info["target"]
        if len(identities) != 1:
            labels = [f"{rail}/" + ",".join(num for num, _ in pins) for rail, pins in sorted(identities)]
            reviews.append(f"{cap} → {ic} 未采纳：供电网络或脚号冲突（{'、'.join(labels)}）")
            dropped += len(rows)
            continue
        info["reason"] = "；".join(sorted({r["reason"] for r in rows if r["reason"]}))
        pairs[cap] = ic
        evidence[cap] = info
        if info["uncertainty"]:
            reviews.append(f"{cap} → {ic} 需复核：" + "，".join(info["uncertainty"]))
    return pairs, evidence, reviews, dropped


def name_index(names):
    """Exact names always win. Only unique spellings allow case-insensitive input."""
    groups = defaultdict(set)
    for name in names:
        groups[name.upper()].add(name)
    return {key: sorted(group) for key, group in groups.items()}


def case_reviews(names):
    return [f"网络名仅大小写不同：{' / '.join(group)}。按原名分别检查，请核对网表及铜连接"
            for _, group in sorted(name_index(names).items()) if len(group) > 1]


def resolve_name(index, name):
    options = index.get(name.upper(), ())
    if name in options:
        return name
    return options[0] if len(options) == 1 else None


def validate_semantic_payload(
    payload: dict[str, Any],
    known_nets: set[str],
    known_designators: set[str],
    *,
    snapshot: BoardSnapshot | None = None,
    summary: dict[str, Any] | None = None,
    source: str = "ai",
) -> SemanticContext:
    """Validate and sanitize AI / host-agent JSON output into a SemanticContext with topological guardrails."""
    known_nets_ci = name_index(known_nets)
    known_des_ci = {key: names[0] for key, names in name_index(known_designators).items() if len(names) == 1}
    if summary is None and snapshot is not None:
        summary = build_circuit_summary(snapshot)
    rows = (summary or {}).get("components", [])
    counts = Counter(c["designator"].upper() for c in rows)
    components = {c["designator"]: c for c in rows if counts[c["designator"].upper()] == 1}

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
            canonical = resolve_name(known_nets_ci, net_s)
            if canonical is None:
                crit_dropped += 1
                continue
        else:
            canonical = net_s
        if _is_power_or_gnd_net(canonical):
            crit_dropped += 1
            continue
        if canonical not in seen_crit:
            seen_crit.add(canonical)
            critical_nets.append(canonical)
    if len(raw_crit) > 0 and not critical_nets:
        invalidated_fields.append("critical_nets")

    raw_pairs = payload.get("decoupling_pairs")
    # A partial response with no pairs cannot reliably opt out of the static baseline.
    incomplete_empty = not raw_pairs and (
        not isinstance(payload.get("critical_nets"), list)
        or not isinstance(payload.get("power_rail_min_width_mm"), dict)
    )
    if not isinstance(raw_pairs, (dict, list)) or incomplete_empty:
        invalidated_fields.append("decoupling_pairs")
        raw_pairs = {}
        pairs_dropped = 1
    pairs, evidence, reviews, rejected = _check_pairs(raw_pairs, components, known_des_ci)
    reviews.extend(case_reviews(known_nets))
    pairs_dropped += rejected
    if raw_pairs and not pairs:
        invalidated_fields.append("decoupling_pairs")

    raw_pwr = payload.get("power_rail_min_width_mm")
    if not isinstance(raw_pwr, dict):
        invalidated_fields.append("power_rail_min_width_mm")
        pwr_dropped += 1
        raw_pwr = {}

    pin_rails = {p["net"] for c in rows for p in c.get("pins", []) if _supply_name(p)}
    rails: dict[str, float] = {}
    for net, w in raw_pwr.items():
        net_s = str(net).strip()
        if not net_s:
            pwr_dropped += 1
            continue
        if known_nets:
            canonical = resolve_name(known_nets_ci, net_s)
            if canonical is None:
                pwr_dropped += 1
                continue
        else:
            canonical = net_s
        # 模型/宿主明确给出的阈值不要因为「名字不在白名单」丢掉：只要不是地网、
        # 且看起来像电源（已知芯片供电脚名 或 网名形如 VCC/V33/3V3/VM/VOUT）就采纳。
        looks_like_power = (
            canonical in pin_rails
            or _RAW_INPUT_RAIL_RE.fullmatch(canonical) is not None
            or _looks_like_supply_token(canonical)
        )
        if _is_gnd_net(canonical) or not looks_like_power:
            reviews.append(f"{canonical} 线宽未采纳：未识别为电源网络或芯片供电端，请核对用途")
            pwr_dropped += 1
            continue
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
        pair_evidence=evidence,
        review_items=reviews,
        invalidated_fields=invalidated_fields,
    )


def load_semantic_payload(source_arg: str, snapshot: BoardSnapshot) -> SemanticContext:
    return load_semantic_input(source_arg, snapshot)[0]


def load_semantic_input(source_arg: str, snapshot: BoardSnapshot) -> tuple[SemanticContext, dict[str, Any]]:
    """Read once (including stdin) and keep the original object for review binding."""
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
    ), payload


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
    try:
        payload = client.chat_json(SEMANTIC_PROMPT, json.dumps(summary, ensure_ascii=False))
        return validate_semantic_payload(
            payload,
            known_nets=set(snapshot.nets),
            known_designators={c.designator for c in snapshot.components},
            summary=summary,
            source="ai",
        )
    except (ProviderError, ValueError) as exc:
        fallback = build_static_semantic_context(
            snapshot,
            config,
            reason=f"AI 语义标注失败，已自动回退至静态规则: {exc}",
        )
        return fallback
