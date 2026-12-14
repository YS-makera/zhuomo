"""Format CheckReport and FixReport as JSON or terminal Markdown tables."""

from __future__ import annotations

import json

from zhuomo.models import CheckReport, FixReport

_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


def format_check_report(report: CheckReport, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)

    lines: list[str] = [
        f"# 琢磨 Zhuomo 检查报告",
        f"- 工程: `{report.project_path}`",
        f"- 模式: `{report.mode}` | 规则数: {report.stats.get('rules_executed', 0)} | 命中: {report.stats.get('total_findings', 0)} (可自动修复: {report.stats.get('fixable_findings', 0)})",
        "",
    ]

    if not report.findings:
        lines.append("未发现问题（0 findings）。")
        return "\n".join(lines)

    ordered = sorted(report.findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 9))
    lines.append("| 级别 | 规则 ID | 可修 | 坐标 (mm) | 说明 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for f in ordered:
        coords = ", ".join(f"({p.x_mm:.2f}, {p.y_mm:.2f})" for p in f.coordinates_mm[:2]) or "-"
        fix_tag = "是" if f.fixable else "否"
        msg = f.message.replace("|", "\\|")
        lines.append(f"| {f.severity.upper()} | `{f.rule_id}` | {fix_tag} | {coords} | {msg} |")

    if report.semantic_context.notes:
        lines.append("")
        lines.append("说明:")
        for note in report.semantic_context.notes:
            lines.append(f"- {note}")

    return "\n".join(lines)


def format_fix_report(report: FixReport, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)

    mode_label = "已写入落盘" if report.applied else ("已回滚" if report.rolled_back else "仅预览（Dry-run，未修改文件）")
    lines: list[str] = [
        "# 琢磨 Zhuomo 修复报告",
        f"- 工程: `{report.project_path}`",
        f"- 状态: **{mode_label}**",
    ]
    if report.backup_path:
        lines.append(f"- 备份目录: `{report.backup_path}`")
    if report.untouched_verified is not None:
        lines.append(f"- 未涉及区域零差异校验: `{'通过' if report.untouched_verified else '失败'}`")
    if report.rolled_back and report.rollback_reason:
        lines.append(f"- 回滚原因: {report.rollback_reason}")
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
