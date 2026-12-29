"""Undo one verified append without restoring unrelated project files."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from zhuomo.eda.eprj3_parser import resolve_project_files
from zhuomo.eda.source import fingerprint
from zhuomo.fixer.backup import BACKUP_DIR_NAME
from zhuomo.fixer.engine import _replace_bytes


def undo(project, *, apply=False, expected=None, fix_log=None):
    root, pcb, pages = resolve_project_files(project)
    if not pcb or pcb.resolve() != pcb:
        raise ValueError("无法确定待撤销的 PCB")
    log = Path(fix_log) if fix_log else root / "fix_log.json"
    report = json.loads(log.read_text(encoding="utf-8-sig"))
    if (not isinstance(report, dict) or report.get("applied") is not True
            or report.get("untouched_verified") is not True or report.get("rolled_back")
            or report.get("project_path") != str(root) or not report.get("backup_path")
            or not isinstance(report.get("backup_path"), str) or not isinstance(report.get("undo"), dict)):
        raise ValueError("缺少本工程可验证的成功修复记录")
    proof = report["undo"]
    relative = pcb.relative_to(root)
    current = fingerprint(root, pcb, pages)
    if current != proof.get("after") or relative.as_posix() != proof.get("pcb"):
        raise ValueError("工程已变化或已撤销，停止覆盖")
    if (apply or expected is not None) and expected != current:
        raise ValueError("先预览撤销并使用返回的 --expect-source 确认版本")
    backup = Path(report["backup_path"])
    saved = backup / relative
    if (backup.parent != root / BACKUP_DIR_NAME or saved.resolve() != saved
            or not saved.is_file() or saved.samefile(pcb)):
        raise ValueError("备份位置异常")
    old, new = saved.read_bytes(), pcb.read_bytes()
    if (hashlib.sha256(old).hexdigest() != proof.get("original")
            or hashlib.sha256(new).hexdigest() != proof.get("modified")
            or not old or not new.startswith(old) or len(old) >= len(new)
            or fingerprint(backup, saved, [backup / p.relative_to(root) for p in pages]) != proof.get("before")):
        raise ValueError("备份或当前 PCB 与修复记录不符，停止撤销")
    if apply:
        if (resolve_project_files(project) != (root, pcb, pages)
                or fingerprint(root, pcb, pages) != current or pcb.read_bytes() != new):
            raise ValueError("工程在撤销前被修改，已停止")
        _replace_bytes(pcb, old)
        if pcb.read_bytes() != old or fingerprint(root, pcb, pages) != proof["before"]:
            raise ValueError("已尝试撤销，但复读工程不符，请核对备份")
    return dict(applied=apply, pcb=relative.as_posix(), source_sha256=current,
                restored_sha256=proof["before"], removed_bytes=len(new) - len(old))
