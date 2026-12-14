#!/usr/bin/env python3
"""往 docs/项目日志.md 追加一条跨 AI 项目条目。

为什么要这个脚本：日志格式一旦漂移，下一个 AI 就得靠猜。让机器生成时间戳、
提交 hash 和固定字段，格式不会走样。

用法：
    py -3.12 tools/log_entry.py "fix(cli): 强制 UTF-8 输出" \
        --type 修复 \
        --actor "DSH / deepseek-flash" \
        --trigger "13 个测试有 1 个 ERROR，providers --json 读不出来" \
        --file "src/zhuomo/cli.py — 新增 _ensure_utf8_stdio()，main() 入口调用" \
        --reason "Windows 管道下 stdout 退化为 cp936，父进程按 utf-8 解码崩溃" \
        --verify "py -3.12 run_tests.py → Ran 13 tests, OK" \
        --impact "所有 CLI 输出路径" \
        --left "无"

只预览不落盘：加 --dry-run。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "docs" / "项目日志.md"
ANCHOR = "<!-- 新条目从这里往下"
INDEX_HEAD = "| 时间 | 条目 | 类型 |"


def _is_anchor(line: str) -> bool:
    """真正的锚点行以注释符开头；正文里引用锚点的说明行（以 > 或 ` 开头）不算。"""
    return line.lstrip().startswith(ANCHOR)

EMPTY_LOG = """# 项目日志

> 规则见根目录 `AGENTS.md` 第 4、5 节。最新条目在最上面，只追加、不删改。

## 索引

| 时间 | 条目 | 类型 |
| --- | --- | --- |
| — | — | — |

<!-- 新条目从这里往下（新条目插在本行之后的最上方） -->
"""


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        encoding = (getattr(stream, "encoding", "") or "").replace("-", "").lower()
        if encoding != "utf8":
            try:
                reconfigure(encoding="utf-8")
            except (LookupError, OSError):
                pass


def _git_short_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        sha = (out.stdout or "").strip()
        return sha or "（无提交）"
    except OSError:
        return "（非 git 仓库）"


def _format_files(raw_files: list[str]) -> list[str]:
    if not raw_files:
        return ["  - （未填写改动文件）"]
    lines = []
    for item in raw_files:
        if " — " in item:
            path, note = item.split(" — ", 1)
            lines.append(f"  - `{path.strip()}` — {note.strip()}")
        else:
            lines.append(f"  - `{item.strip()}`")
    return lines


def build_entry(args: argparse.Namespace) -> str:
    stamp = args.time or datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"### {stamp} ｜ {args.title}",
        "",
        f"- 执行者：{args.actor}",
        f"- 需求/触发：{args.trigger}",
        f"- 类型：{args.kind}",
        "- 改动文件：",
        *_format_files(args.file),
        f"- 原因：{args.reason or '未填写（需人工补充）'}",
        f"- 验证：{args.verify or '未验证（未提供）'}",
        f"- 影响面：{args.impact or '未填写（需人工补充）'}",
        f"- 遗留：{args.left or '无'}",
        f"- 回滚：{args.rollback or f'`git revert <本条目所在提交>`（当前 HEAD {_git_short_sha()}）'}",
        "",
    ]
    return "\n".join(lines)


def insert_entry(text: str, entry: str, stamp: str, title: str, kind: str) -> str:
    lines = text.splitlines(keepends=True)

    anchor_idx = next((i for i, ln in enumerate(lines) if _is_anchor(ln)), None)
    if anchor_idx is None:
        lines.extend(["", ANCHOR + "（新条目插在本行之后的最上方） -->", ""])
        anchor_idx = len(lines) - 2
        lines.insert(anchor_idx, "")
        anchor_idx = next(i for i, ln in enumerate(lines) if _is_anchor(ln))

    block = "\n\n" + entry
    lines.insert(anchor_idx + 1, block)

    head_idx = next((i for i, ln in enumerate(lines) if ln.strip().startswith("| 时间 |")), None)
    if head_idx is not None:
        sep_idx = next(
            (i for i in range(head_idx + 1, min(head_idx + 4, len(lines))) if lines[i].strip().startswith("| ---")),
            None,
        )
        if sep_idx is not None:
            lines.insert(sep_idx + 1, f"| {stamp} | {title} | {kind} |\n")

    return "".join(lines)


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="追加一条跨 AI 项目日志条目")
    parser.add_argument("title", help="一句话标题（动词 + 对象），如 'fix(cli): 强制 UTF-8 输出'")
    parser.add_argument("--type", dest="kind", default="修改", help="新增/修改/修复/重构/删除/配置/文档")
    parser.add_argument("--actor", default="未标注", help="哪个 AI / 模型 / 会话，必填")
    parser.add_argument("--trigger", required=True, help="用户原话摘要或任务名，禁止空话")
    parser.add_argument("--file", action="append", default=[], help="改动文件，可重复；格式 '路径 — 说明'")
    parser.add_argument("--reason", default="", help="为什么这样改")
    parser.add_argument("--verify", default="", help="真做过的核对 + 结果")
    parser.add_argument("--impact", default="", help="影响面")
    parser.add_argument("--left", default="", help="留给后续的事，没有写「无」")
    parser.add_argument("--rollback", default="", help="回退方式")
    parser.add_argument("--time", default="", help="覆盖时间戳，格式 YYYY-MM-DD HH:mm")
    parser.add_argument("--log", default="", help="覆盖日志文件路径（自测用）")
    parser.add_argument("--dry-run", action="store_true", help="只打印条目不落盘")
    args = parser.parse_args(argv)

    entry = build_entry(args)
    if args.dry_run:
        print(entry)
        return 0

    log_path = Path(args.log) if args.log else LOG_PATH
    if log_path.exists():
        text = log_path.read_text(encoding="utf-8")
    else:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        text = EMPTY_LOG

    stamp = args.time or datetime.now().strftime("%Y-%m-%d %H:%M")
    log_path.write_text(insert_entry(text, entry, stamp, args.title, args.kind), encoding="utf-8")
    print(f"已写入 {log_path}：{args.title}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
