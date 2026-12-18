"""Timestamped project backup, rollback restoration, and untouched-record verification."""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from zhuomo.eda.eprj3_parser import parse_log_file

BACKUP_DIR_NAME = ".zhuomo_backups"


def create_timestamped_backup(project_dir: Path, backup_root: Path | None = None) -> Path:
    """Copy `.eprj3` project directory (excluding existing backup folder) with timestamp."""
    src = Path(project_dir).resolve()
    root = Path(backup_root).resolve() if backup_root else (src / BACKUP_DIR_NAME)
    root.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    dest = root / f"{src.name}_{ts}"

    def _ignore(_cur: str, names: list[str]) -> list[str]:
        ignored = []
        for n in names:
            if n == BACKUP_DIR_NAME or n == "fix_log.json":
                ignored.append(n)
        return ignored

    shutil.copytree(src, dest, ignore=_ignore)
    return dest


def restore_from_backup(backup_dir: Path, project_dir: Path) -> None:
    """Restore project files from a timestamped backup directory."""
    src = Path(backup_dir).resolve()
    dst = Path(project_dir).resolve()
    if not src.exists():
        raise FileNotFoundError(f"备份目录不存在: {src}")

    for item in list(dst.iterdir()):
        if item.name == BACKUP_DIR_NAME:
            continue
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()

    for item in src.iterdir():
        target = dst / item.name
        if item.is_dir():
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)


def verify_untouched_records(
    before_file: Path,
    after_file: Path,
    allowed_records: set[tuple[int, str, str]],
) -> tuple[bool, list[str]]:
    """Only exempt a (document index, type, id) in its original document."""
    before_parsed = parse_log_file(before_file)
    after_parsed = parse_log_file(after_file)
    diffs: list[str] = []

    if len(before_parsed.documents) != len(after_parsed.documents):
        diffs.append(
            f"文档段数量变化: before={len(before_parsed.documents)}, after={len(after_parsed.documents)}"
        )
        return False, diffs

    for idx, (bdoc, adoc) in enumerate(zip(before_parsed.documents, after_parsed.documents)):
        if bdoc.doc_type != adoc.doc_type or bdoc.uuid != adoc.uuid:
            diffs.append(f"文档段 {idx} 头变化: {bdoc.doc_type}/{bdoc.uuid} -> {adoc.doc_type}/{adoc.uuid}")
            continue
        b_active = bdoc.active_records()
        a_active = adoc.active_records()

        all_keys = set(b_active.keys()) | set(a_active.keys())
        for rtype, rid in sorted(all_keys):
            if (idx, rtype, rid) in allowed_records:
                continue
            brec = b_active.get((rtype, rid))
            arec = a_active.get((rtype, rid))
            if brec is None:
                diffs.append(f"非目标图元被意外新增: ({rtype}, {rid})")
            elif arec is None:
                diffs.append(f"非目标图元被意外删除: ({rtype}, {rid})")
            elif brec.body != arec.body:
                diffs.append(f"非目标图元内容被修改: ({rtype}, {rid})")

    return len(diffs) == 0, diffs
