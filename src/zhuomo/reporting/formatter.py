"""Format CheckReport and FixReport as JSON or terminal Markdown tables."""

from __future__ import annotations

import json

from zhuomo.models import CheckReport, FixReport

_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
_FIELD_TO_RULE = {
    "power_rail_min_width_mm": "`ELEC_POWER_TRACE_WIDTH`",
    "critical_nets": "`ELEC_CRITICAL_REF_GND`",
    "decoupling_pairs": "`ELEC_DECOUPLING_DISTANCE`",
}
_ALL_SEMANTIC_RULES = ("`ELEC_POWER_TRACE_WIDTH`", "`ELEC_CRITICAL_REF_GND`", "`ELEC_DECOUPLING_DISTANCE`")


def _width_groups(report: CheckReport) -> list[dict]:
    """Keep raw findings intact. Rank by relative width deficit, not segment count."""
    groups = {}
    for finding in report.findings:
        if finding.rule_id != "ELEC_POWER_TRACE_WIDTH":
            continue
        m = finding.metadata
        if not all(k in m for k in ("net", "required_mm", "width_mm", "eval_source")):
            continue
        key = (m["net"], m["required_mm"], m["eval_source"])
        if key not in groups:
            groups[key] = dict(net=m["net"], required_mm=m["required_mm"],
                               eval_source=m["eval_source"], min_width_mm=m["width_mm"],
                               element_ids=[])
        group = groups[key]
        group["min_width_mm"] = min(group["min_width_mm"], m["width_mm"])
        group["element_ids"].extend(finding.element_ids)
    return sorted(groups.values(), key=lambda g: (g["min_width_mm"] / g["required_mm"], g["net"]))


def format_check_report(report: CheckReport, as_json: bool = False) -> str:
    groups = _width_groups(report)
    if as_json:
        return json.dumps({**report.to_dict(), "width_groups": groups}, indent=2, ensure_ascii=False)

    sem = report.semantic_context
    lines: list[str] = [
        "# 琢磨 Zhuomo 检查报告",
        f"- 工程: `{report.project_path}`",
        (
            f"- 模式: `{report.mode}` | 语义来源: `{sem.source}` | 规则数: {report.stats.get('rules_executed', 0)}"
            f" | 命中: {report.stats.get('total_findings', 0)} (可自动修复: {report.stats.get('fixable_findings', 0)})"
        ),
    ]
    if report.semantic_degraded:
        reason = report.semantic_degraded_reason or "未启用模型语义标注，电气规则退化为静态规则"
        if sem.source == "static":
            affected_rules = list(_ALL_SEMANTIC_RULES)
        elif sem.invalidated_fields:
            affected_rules = [
                _FIELD_TO_RULE[f] for f in sem.invalidated_fields if f in _FIELD_TO_RULE
            ]
        else:
            affected_rules = []
        lines.append(
            f"- 语义降级提示: {reason}" + (f"（受影响规则: {' / '.join(affected_rules)}）" if affected_rules else "")
        )
    else:
        summary_line = (
            f"- 已采纳语义标注: 关键网络 {len(sem.critical_nets)} 条, "
            f"去耦配对 {len(sem.decoupling_pairs)} 组, "
            f"电源轨线宽 {len(sem.power_rail_min_width_mm)} 条"
        )
        if sem.dropped_count > 0:
            summary_line += f"（已过滤无效/越界项 {sem.dropped_count} 条）"
        lines.append(summary_line)
    lines.append("")

    if groups:
        lines.append("## 电源线宽分组（按相对缺口排序，需结合负载和铜厚复核）")
        for g in groups:
            lines.append(f"- {g['net']} · {len(g['element_ids'])} 段 · 最窄 {g['min_width_mm']:g} mm"
                         f" · 阈值 {g['required_mm']:g} mm · {g['eval_source']}")
        lines.append("")
    if report.width_review and report.width_review["reviewed"]:
        from zhuomo.width_review import ACTIONS

        lines.append("## 电源线宽复核（只读）")
        for net in report.width_review["networks"]:
            lines.append(f"- {net['net']} · {ACTIONS[net['action']]} · "
                         f"{net['original_mm']:g} → {net['effective_mm']:g} mm · "
                         f"线宽告警 {net['original_count']} → {net['count']} 条")
        lines.append("")
    if report.review_items:
        lines.append("## 需人工复核（不计入告警）")
        lines.extend(f"- {item}" for item in report.review_items)
        lines.append("")
    if sem.pair_evidence:
        lines.append("## 去耦配对依据")
        lines.extend(f"- {line}" for line in sem.evidence_lines())
        lines.append("")
    if not report.findings:
        lines.append("当前规则命中 0 条，仍有待复核项。" if report.review_items else "未发现问题（0 findings）。")
    else:
        ordered = sorted(report.findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 9))
        lines.append("| 级别 | 规则 ID | 可修 | 坐标 (mm) | 说明 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for f in ordered:
            coords = ", ".join(f"({p.x_mm:.2f}, {p.y_mm:.2f})" for p in f.coordinates_mm[:2]) or "-"
            fix_tag = "是" if f.fixable else "否"
            msg = f.message.replace("|", "\\|")
            lines.append(f"| {f.severity.upper()} | `{f.rule_id}` | {fix_tag} | {coords} | {msg} |")

    if sem.notes:
        lines.append("")
        lines.append("说明:")
        for note in sem.notes:
            lines.append(f"- {note}")

    return "\n".join(lines)


def format_fix_report(report: FixReport, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)

    if report.rolled_back:
        mode_label = "已回滚"
    elif report.rollback_reason:
        mode_label = "已中止，请核对原因与备份"
    elif report.applied:
        mode_label = "已写入落盘"
    elif not report.apply_requested:
        mode_label = "仅预览（Dry-run，未修改文件）"
    elif report.operations and all(op.status == "skipped" for op in report.operations):
        mode_label = "已请求写入，全部跳过（未修改文件）"
    else:
        mode_label = "已请求写入，无可执行的修复操作（未修改文件）"
    lines: list[str] = [
        "# 琢磨 Zhuomo 修复报告",
        f"- 工程: `{report.project_path}`",
        f"- 状态: **{mode_label}**",
    ]
    if report.backup_path:
        lines.append(f"- 备份目录: `{report.backup_path}`")
    if report.untouched_verified is not None:
        lines.append(f"- 未涉及区域零差异校验: `{'通过' if report.untouched_verified else '失败'}`")
    if report.rollback_reason:
        lines.append(f"- 中止或回滚原因: {report.rollback_reason}")
    if report.fix_log_path:
        lines.append(f"- 日志文件: `{report.fix_log_path}`")
    lines.append("")

    if not report.operations:
        lines.append("无可执行的修复操作。")
        return "\n".join(lines)

    lines.append("| 状态 | 规则 ID | 动作 | 对象 | 详情 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for op in report.operations:
        before_s = json.dumps(op.before, ensure_ascii=False)
        after_s = json.dumps(op.after, ensure_ascii=False)
        detail = f"{op.reason} ({before_s} -> {after_s})".replace("|", "\\|")
        lines.append(f"| `{op.status}` | `{op.rule_id}` | `{op.action}` | `{op.element_id}` | {detail} |")

    return "\n".join(lines)
