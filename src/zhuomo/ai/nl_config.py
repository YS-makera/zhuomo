"""Natural-language to schema-validated partial YAML rule override."""

from __future__ import annotations

import json
import re
from typing import Any

from zhuomo.ai.providers import OpenAICompatClient, ProviderError

ALLOWED_RULE_FIELDS: dict[str, dict[str, type]] = {
    "MFG_SILKSCREEN_OVERLAP": {"enabled": bool, "min_clearance_mm": float, "severity": str},
    "MFG_VIA_TO_EDGE": {"enabled": bool, "min_distance_mm": float, "severity": str},
    "MFG_PAD_SPACING": {"enabled": bool, "min_spacing_mm": float, "severity": str},
    "MFG_BOARD_OUTLINE_OPEN": {"enabled": bool, "max_gap_mm": float, "severity": str},
    "SUP_MISSING_LCSC": {"enabled": bool, "severity": str},
    "SUP_OUT_OF_STOCK": {"enabled": bool, "min_stock": int, "severity": str},
    "SUP_EOL_PART": {"enabled": bool, "severity": str},
    "SUP_FOOTPRINT_MISMATCH": {"enabled": bool, "size_tolerance_mm": float, "severity": str},
    "ELEC_POWER_TRACE_WIDTH": {"enabled": bool, "default_min_width_mm": float, "severity": str},
    "ELEC_DANGLING_NET": {"enabled": bool, "severity": str},
    "ELEC_CRITICAL_REF_GND": {"enabled": bool, "min_ref_coverage": float, "severity": str},
    "ELEC_DECOUPLING_DISTANCE": {"enabled": bool, "max_distance_mm": float, "severity": str},
}

_VALID_SEVERITIES = {"error", "warning", "info"}


def validate_override_dict(candidate: dict[str, Any]) -> dict[str, Any]:
    """Whitelist-filter a partial rule config override dict against rules.default.yaml schema."""
    rules_in = candidate.get("rules")
    if not isinstance(rules_in, dict):
        raise ValueError("Override payload must contain a 'rules' mapping")

    cleaned_rules: dict[str, dict[str, Any]] = {}
    for rule_id, fields in rules_in.items():
        if rule_id not in ALLOWED_RULE_FIELDS or not isinstance(fields, dict):
            continue
        allowed = ALLOWED_RULE_FIELDS[rule_id]
        cleaned_fields: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed:
                continue
            target_t = allowed[k]
            if k == "severity":
                sv = str(v).lower()
                if sv in _VALID_SEVERITIES:
                    cleaned_fields[k] = sv
            elif target_t is bool and isinstance(v, bool):
                cleaned_fields[k] = v
            elif target_t is int and isinstance(v, (int, float)) and not isinstance(v, bool):
                cleaned_fields[k] = int(v)
            elif target_t is float and isinstance(v, (int, float)) and not isinstance(v, bool):
                cleaned_fields[k] = float(v)
        if cleaned_fields:
            cleaned_rules[rule_id] = cleaned_fields

    if not cleaned_rules:
        raise ValueError("未生成任何符合白名单约束的规则覆盖项")
    return {"rules": cleaned_rules}


def _heuristic_nl_fallback(instruction: str) -> dict[str, Any]:
    """Lightweight deterministic parser for common fabrication phrases when AI is absent."""
    rules: dict[str, dict[str, Any]] = {}
    via_m = re.search(r"(?:过孔|via)[^0-9]{0,12}(\d+(?:\.\d+)?)\s*mm", instruction, re.IGNORECASE)
    if via_m:
        rules["MFG_VIA_TO_EDGE"] = {"min_distance_mm": float(via_m.group(1))}
    pad_m = re.search(r"(?:焊盘间距|pad)[^0-9]{0,12}(\d+(?:\.\d+)?)\s*mm", instruction, re.IGNORECASE)
    if pad_m:
        rules["MFG_PAD_SPACING"] = {"min_spacing_mm": float(pad_m.group(1))}
    pwr_m = re.search(r"(?:电源线|线宽)[^0-9]{0,12}(\d+(?:\.\d+)?)\s*mm", instruction, re.IGNORECASE)
    if pwr_m:
        rules["ELEC_POWER_TRACE_WIDTH"] = {"default_min_width_mm": float(pwr_m.group(1))}
    if "2A" in instruction.upper() and "ELEC_POWER_TRACE_WIDTH" not in rules:
        rules["ELEC_POWER_TRACE_WIDTH"] = {"default_min_width_mm": 0.80}
    if not rules:
        raise ValueError("未配置模型密钥且自然语言指令未能命中本地规则解析模式")
    return {"rules": rules}


def generate_nl_override(instruction: str, client: OpenAICompatClient | None = None) -> dict[str, Any]:
    """Translate a natural-language rule request into a validated partial YAML override dict."""
    if client is None or not client.is_configured:
        return validate_override_dict(_heuristic_nl_fallback(instruction))

    sys_prompt = (
        "你是 PCB DFM 配置生成器。将用户的自然语言工艺要求转换为严格 JSON 局部覆盖配置。\n"
        f"只允许使用以下规则与字段: {json.dumps({k: list(v.keys()) for k, v in ALLOWED_RULE_FIELDS.items()})}\n"
        '返回格式: {"rules": {"RULE_ID": {"field": value}}}'
    )
    try:
        raw = client.chat_json(sys_prompt, instruction)
        return validate_override_dict(raw)
    except (ProviderError, ValueError):
        return validate_override_dict(_heuristic_nl_fallback(instruction))
