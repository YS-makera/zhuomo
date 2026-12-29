"""Offline, per-net decisions. Only the local rule engine determines eligible copper."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from zhuomo.models import BoardSnapshot, SemanticContext
from zhuomo.rules.electrical import WIDTH_TOLERANCE_MM, PowerTraceWidthRule, _track_midpoint, power_tracks

SCHEMA = "zhuomo.width-review.v1"
ACTIONS = {"pending": "待复核", "accept": "采纳 AI 建议", "static": "使用静态配置值", "custom": "自定义阈值"}


def _digest(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _project_digest(board: BoardSnapshot) -> str:
    if board.source.get("format") == "epro2":
        return board.source["sha256"]
    root = board.project_path
    descriptors = (p for p in root.rglob("*.eprj3") if ".zhuomo_backups" not in p.parts)
    files = [*board.sch_files, *descriptors]
    if board.pcb_file:
        files.append(board.pcb_file)
    return _digest([(p.relative_to(root).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest())
                    for p in sorted(files) if p.is_file()])


def _unique_object(items):
    obj = {}
    for key, value in items:
        if key in obj:
            raise ValueError("复核文件含重复字段")
        obj[key] = value
    return obj


def _read_decisions(path: str, binding: dict, networks: dict) -> dict:
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)
    if (not isinstance(raw, dict) or set(raw) != {"schema", "binding", "decisions"}
            or raw["schema"] != SCHEMA):
        raise ValueError("复核文件版本或字段不支持")
    if raw["binding"] != binding:
        raise ValueError("工程、配置、规则范围或原语义输入已变化，请重新生成报告并复核")
    if not isinstance(raw["decisions"], list):
        raise ValueError("复核决定必须是数组")
    result = {}
    for item in raw["decisions"]:
        if not isinstance(item, dict):
            raise ValueError("复核决定必须是对象")
        name = item.get("net")
        if not isinstance(name, str) or name not in networks or name in result:
            raise ValueError("复核网络不存在、不可复核或重复")
        action = item.get("action")
        if not isinstance(action, str) or action not in ACTIONS:
            raise ValueError("不支持的复核决定")
        fields = {"net", "action", "width_mm"} if action == "custom" else {"net", "action"}
        if set(item) != fields:
            raise ValueError("复核决定字段有误，仅自定义阈值允许提供 width_mm")
        if action == "custom":
            width = item["width_mm"]
            if type(width) not in (int, float) or not 0.1 <= width <= 10:
                raise ValueError("自定义线宽须为 0.1 至 10 mm 的有限数值")
        if action == "accept" and networks[name]["suggested_mm"] is None:
            raise ValueError("无法采纳缺失的模型建议")
        result[name] = item
    if result.keys() != networks.keys():
        raise ValueError("复核文件缺少网络，未决定的网络请标记为待复核")
    return result


def prepare_width_review(board: BoardSnapshot, config: dict, semantic: SemanticContext,
                         only_rules: set[str] | None, *, raw_semantic: dict | None,
                         static_only: bool, review_path: str | None, client=None) -> dict | None:
    """Build a preview from the same tracks and tolerance as PowerTraceWidthRule."""
    rule = PowerTraceWidthRule.rule_id
    cfg = config.get("rules", {}).get(rule, {})
    networks = {}
    if cfg.get("enabled", True) and (only_rules is None or rule in only_rules):
        for track, net, width, source in power_tracks(board, cfg, semantic):
            if net not in networks:
                networks[net] = dict(net=net, original_mm=width, original_source=source,
                                     static_mm=float(cfg.get("default_min_width_mm", 0.50)),
                                     suggested_mm=width if source in ("ai", "host-agent") else None,
                                     segments=[])
            x, y = _track_midpoint(track)
            networks[net]["segments"].append([round(x, 4), round(y, 4), track.width_mm, track.id])
    if not networks:
        if review_path:
            raise ValueError("没有可复核的电源走线，请核对工程与规则范围")
        return None

    binding = None
    if static_only or raw_semantic is not None:
        binding = dict(project_sha256=_project_digest(board), source=semantic.source,
                       config_sha256=_digest([config, sorted(only_rules) if only_rules else None]),
                       semantic_sha256=_digest(raw_semantic))
    decisions = {}
    if review_path:
        if binding is None:
            raise ValueError("复检需提供原始 --semantic 或 --static-only")
        decisions = _read_decisions(review_path, binding, networks)
    for name, group in networks.items():
        decision = decisions.get(name, {"action": "pending"})
        action = decision["action"]
        original = group["original_mm"]
        effective = {"accept": group["suggested_mm"], "static": group["static_mm"],
                     "custom": decision.get("width_mm"), "pending": original}[action]
        widths = [segment[2] for segment in group["segments"]]
        group.update(action=action, effective_mm=effective,
                     effective_source=group["original_source"] if action == "pending" else "review",
                     original_count=sum(w < original - WIDTH_TOLERANCE_MM for w in widths),
                     count=sum(w < effective - WIDTH_TOLERANCE_MM for w in widths))
    return dict(schema=SCHEMA, binding=binding, reviewed=bool(review_path), source=semantic.source,
                provider=client.display_name if client else None, model=client.model if client else None,
                returned_model=client.returned_model if client else None,
                tolerance_mm=WIDTH_TOLERANCE_MM, networks=list(networks.values()))
