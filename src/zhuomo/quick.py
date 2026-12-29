"""A short, offline first pass for humans and host agents."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from zhuomo.ai.semantic import build_circuit_summary
from zhuomo.eda.source import fingerprint
from zhuomo.eda.eprj3_parser import resolve_project_files
from zhuomo.fixer import guided
from zhuomo.fixer.engine import FixEngine, illustrate_silk
from zhuomo.report_output import write_bundle
from zhuomo.reporting.fix_view import render_fix
from zhuomo.reporting.formatter import action_groups, format_check_report
from zhuomo.reporting.html_report import render_html


def progress(message: str) -> None:
    # In a windowed executable stderr is None. print(file=None) would break JSON.
    if sys.stderr is not None:
        print(f"琢磨 · {message}", file=sys.stderr, flush=True)


def check_binding(board, expected=None):
    if expected is not None and expected != board.source["sha256"]:
        raise SystemExit("工程已变化或选错版本，停止使用旧标注。请对指定原件重新首检。")


def preview(board, cfg, supply):
    source = board.source
    limited = guided.isolated_outline(board) is not None
    if (source["issues"] and not limited) or source["read_only"]:
        return {"blocked": "原理图完整性待核" if source["issues"] else "导出包只读，请另存为 .eprj3"}, None
    # Use the originally selected input, including its schematic context.
    result = FixEngine(cfg, supply_client=supply).run(
        source["input"], apply=False, expected_source=source["sha256"], only_rules={guided.SILK} if limited else None)
    if result.rollback_reason:
        return {"blocked": result.rollback_reason}, None
    counts = Counter(op.status for op in result.operations)
    return dict(applied=False, scope="silkscreen" if limited else "standard", selection=result.selection,
                silk_cards={op.element_id: i for i, op in enumerate(result.operations, 1)
                            if op.action == "move_silkscreen"},
                planned=counts["planned"], skipped=counts["skipped"]), render_fix(board, result, linked=True)


def publish(board, report, baseline, cfg, supply, args):
    summary = build_circuit_summary(board, all_pins=True)
    summary["source"] = board.source
    topics = summary.get("topology_review", [])
    report.topology = topics
    for item in topics:
        ref = item.get("endpoint") or item.get("net") or "拓扑"
        nc = "（明确 NC）" if (item.get("pin") or {}).get("no_connect") else ""
        report.review_items.append(f"{ref}{nc} · {item['review']}")
    preview_html = None
    illustrations = {}
    if args.preview:
        progress("生成只读修复预览")
        report.preview, preview_html = preview(board, cfg, supply)
        if report.preview.get("blocked"):
            illustrations = illustrate_silk(board, report.findings, cfg)
            report.preview["illustration_count"] = len(illustrations)
    if not board.source["read_only"] and resolve_project_files(board.source["input"]) != (
            board.project_path, board.pcb_file, board.sch_files):
        raise SystemExit("检查期间工程已变化，请重新首检。")
    check_binding(board, fingerprint(board.project_path, board.pcb_file, board.sch_files))

    def documents(folder):
        if preview_html is not None:
            report.preview["html"] = str(folder / "preview.html")
            yield "preview.html", preview_html
        yield "summary.json", json.dumps(summary, ensure_ascii=False, indent=2)
        yield "check.json", format_check_report(report, as_json=True)
        yield "report.html", render_html(board, report, baseline, True, static_only=args.static_only,
                                         illustrations=illustrations)

    progress("写入检查报告")
    folder = write_bundle(args.report_dir, board.project_path, documents)
    html, details, pins = (folder / name for name in ("report.html", "check.json", "summary.json"))
    brief = dict(mode=report.mode, semantic_source=report.semantic_context.source,
                 source=board.source, semantic_degraded=report.semantic_degraded,
                 semantic_degraded_reason=report.semantic_degraded_reason,
                 total=len(report.findings), groups=action_groups(report),
                 review_count=len(report.review_items), topology_review=topics,
                 preview=report.preview, html=str(html), summary=str(pins), details=str(details),
                 limits="未联网查料，未运行原生 DRC。仅作初筛，不代表可投板。")
    if args.json:
        print(json.dumps(brief, ensure_ascii=False, indent=2))
    else:
        print(f"琢磨 · {report.mode} · {brief['total']} 条记录 · {len(brief['groups'])} 组")
        for issue in board.source["issues"]:
            print("连接待核 ·", issue)
        for group in brief["groups"]:
            print(f"- {group['title']} · {group['count']} 条")
        if report.preview:
            p = report.preview
            print(p.get("blocked") or f"已计划 {p['planned']} 项，跳过 {p['skipped']} 项。预览 {p['html']}")
        print(brief["limits"])
        print("报告", html)
    return 0
