"""Identify the selected input. Archives are read in memory, never extracted."""
from __future__ import annotations

import hashlib
import json
import math
import zipfile
from pathlib import Path

from zhuomo.models import ParsedBoardFile

EXPORT_HELP = ("请在嘉立创 EDA 专业版打开指定原工程，另存为 .eprj3 工程目录，"
               "或导出包含单个明文 .epru 的 .epro2 ZIP。请勿改用同名历史副本。")
MAX_DOCUMENT = 64 * 1024 * 1024


def read_export(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            members = [m for m in archive.infolist() if m.filename.lower().endswith(".epru")]
            if len(members) != 1:
                raise ValueError("需要唯一的 .epru 文档。")
            member = members[0]
            if member.file_size > MAX_DOCUMENT:
                raise ValueError("单个 .epru 超过 64 MiB 只读上限。")
            if member.flag_bits & 1:
                raise ValueError("无法读取受保护的导出包。")
            text = archive.read(member).decode("utf-8-sig")
    except (zipfile.BadZipFile, UnicodeError, RuntimeError, ValueError) as exc:
        raise ValueError(f"无法识别可读的 .epro2 导出包。{EXPORT_HELP}") from exc
    if not text.strip() or any("||" not in line for line in text.splitlines() if line.strip()):
        raise ValueError(f".epru 记录不完整。{EXPORT_HELP}")
    return text


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(root: Path, pcb: Path, pages: list[Path], *, original_pcb: bytes | None = None) -> str:
    if root == pcb:
        return _digest(pcb)
    files = [pcb, *pages, *root.glob("*.eprj3")]
    def file_hash(path):
        if path == pcb and original_pcb is not None:
            return hashlib.sha256(original_pcb).hexdigest()
        return _digest(path)

    manifest = [(p.relative_to(root).as_posix(), file_hash(p))
                for p in sorted(files) if p.is_file()]
    return hashlib.sha256(json.dumps(manifest, ensure_ascii=False).encode()).hexdigest()


def inspect_pages(files: list[ParsedBoardFile]) -> tuple[list[str], bool]:
    """Only dangling group references with usable line geometry can be isolated."""
    issues = []
    isolated = True
    for file in files:
        pages = [doc for doc in file.documents if doc.doc_type == "SCH_PAGE"]
        if not pages:
            isolated = False
            issues.append(f"{file.path.name} 缺少原理图页记录")
        for doc in pages:
            active = doc.active_records()
            missing = 0
            for (kind, _), record in active.items():
                if kind != "LINE" or not isinstance(record.body, dict):
                    continue
                group = str(record.body.get("lineGroup") or "")
                if group and ("WIRE", group) not in active and ("BUS", group) not in active:
                    missing += 1
                    coords = [record.body.get(k) for k in ("startX", "startY", "endX", "endY")]
                    if not all(type(v) in (float, int) and math.isfinite(v) for v in coords) or coords[:2] == coords[2:]:
                        isolated = False
            if missing:
                issues.append(f"{file.path.name} · {doc.uuid} 有 {missing} 条线段找不到导线组，"
                              "原理图连接待核，不能据此判断开路")
    return issues, bool(issues) and isolated
