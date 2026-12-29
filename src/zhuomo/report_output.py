"""Bounded, exclusive output for offline checks and the Windows demo."""
from __future__ import annotations

import os
import secrets
from contextlib import suppress
from pathlib import Path


def local_reports() -> Path:
    return Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Zhuomo/reports"


def fresh_folder(root: Path, prefix: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for _ in range(5):
        folder = root / (prefix + secrets.token_hex(6))
        try:
            # Windows should inherit the workspace ACL. mkdtemp can also retry a
            # denied mkdir effectively forever when os.access reports writable.
            folder.mkdir(mode=0o777 if os.name == "nt" else 0o700)
            return folder
        except FileExistsError:
            continue
    raise FileExistsError(f"{root} 下连续 5 次目录重名")


def write_bundle(requested: Path | None, project: Path, documents) -> Path:
    """Retry a default location once, never a user-specified location."""
    roots = [requested] if requested is not None else [Path.cwd() / "reports/zhuomo", local_reports()]
    errors = []
    visited = set()
    for root in roots:
        folder = None
        written = []
        complete = False
        try:
            root = root.resolve()
            if root in visited:
                continue
            visited.add(root)
            if root.is_relative_to(project):
                errors.append(f"{root} 位于被检查工程内")
                continue
            folder = fresh_folder(root, "check-")
            for name, content in documents(folder):
                path = folder / name
                with path.open("x", encoding="utf-8") as stream:
                    written.append(path)
                    stream.write(content)
            complete = True
            return folder
        except OSError as exc:
            errors.append(f"{root} ({exc})")
        finally:
            if folder is not None and not complete:
                for path in written:
                    with suppress(OSError):
                        path.unlink()
                with suppress(OSError):
                    folder.rmdir()
    raise OSError("报告未能写入 " + "，".join(errors)
                  + "。请用 --report-dir 指定工程外可写的父目录，无需提升权限。")
