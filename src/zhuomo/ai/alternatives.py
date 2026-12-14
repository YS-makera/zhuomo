"""AI-assisted alternative part ranking for out-of-stock, EOL, or missing LCSC parts."""

from __future__ import annotations

import json
from typing import Any

from zhuomo.ai.providers import OpenAICompatClient, ProviderError
from zhuomo.models import ComponentInfo


def build_alternatives_prompt(comp: ComponentInfo, candidates: list[dict[str, Any]], context_nets: list[str]) -> str:
    return json.dumps(
        {
            "target_component": {
                "designator": comp.designator,
                "value": comp.value,
                "footprint": comp.footprint,
                "manufacturer_part": comp.manufacturer_part,
                "current_lcsc": comp.lcsc_part,
                "connected_nets": context_nets,
            },
            "candidates": candidates,
        },
        ensure_ascii=False,
    )


def parse_alternatives_response(payload: dict[str, Any]) -> list[dict[str, Any]]:
    recs = payload.get("recommendations") or []
    result: list[dict[str, Any]] = []
    if isinstance(recs, list):
        for item in recs[:3]:
            if isinstance(item, dict) and item.get("lcsc_part"):
                result.append(
                    {
                        "lcsc_part": str(item["lcsc_part"]),
                        "manufacturer_part": str(item.get("manufacturer_part") or ""),
                        "reason": str(item.get("reason") or ""),
                        "tradeoff": str(item.get("tradeoff") or ""),
                    }
                )
    return result


def recommend_alternatives_with_ai(
    comp: ComponentInfo,
    candidates: list[dict[str, Any]],
    context_nets: list[str],
    client: OpenAICompatClient | None = None,
) -> list[dict[str, Any]]:
    """Rank top candidate LCSC parts with circuit-context trade-offs."""
    if not candidates:
        return []
    if client is None or not client.is_configured:
        ordered = sorted(
            candidates,
            key=lambda c: (not bool(c.get("basic_library")), -(int(c.get("stock") or 0))),
        )
        return [
            {
                "lcsc_part": str(c.get("lcsc_part") or ""),
                "manufacturer_part": str(c.get("manufacturer_part") or ""),
                "reason": "按基础库优先及现货库存排序（未启用 AI 模型）",
                "tradeoff": "",
            }
            for c in ordered[:2]
        ]

    sys_prompt = (
        "你是电子元器件选型工程师。结合目标器件在电路中的网络角色、精度/耐压要求及贴片基础库优先级，"
        '从 candidates 中选出最稳妥的 1~2 颗替代料，返回严格 JSON：{"recommendations": [{"lcsc_part": "...", "manufacturer_part": "...", "reason": "...", "tradeoff": "..."}]}'
    )
    try:
        raw = client.chat_json(sys_prompt, build_alternatives_prompt(comp, candidates, context_nets))
        parsed = parse_alternatives_response(raw)
        return parsed if parsed else recommend_alternatives_with_ai(comp, candidates, context_nets, client=None)
    except (ProviderError, ValueError):
        return recommend_alternatives_with_ai(comp, candidates, context_nets, client=None)
