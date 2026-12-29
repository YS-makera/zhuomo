"""Bridge to EasyEDA Pro desktop client CLI (`lceda-pro.exe`)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


class LcedaCliError(RuntimeError):
    """Raised when invoking lceda-pro CLI fails or returns ok=false."""


def _to_forward_slash(path: str | Path) -> str:
    return str(path).replace("\\", "/")


class LcedaCliBridge:
    """Wrapper around `lceda-pro` CLI commands and `invoke --ext-uuid eda`."""

    DEFAULT_WINDOWS_PATHS = (
        Path(r"D:\lceda-pro\lceda-pro.exe"),
        Path(r"C:\Program Files\lceda-pro\lceda-pro.exe"),
        Path(r"C:\Program Files (x86)\lceda-pro\lceda-pro.exe"),
    )

    def __init__(self, executable: str | Path | None = None, timeout_seconds: int = 60) -> None:
        self.timeout_seconds = timeout_seconds
        self.executable = self.discover_executable(executable)

    @classmethod
    def discover_executable(cls, explicit: str | Path | None = None) -> Path | None:
        candidates: list[Path] = []
        if explicit:
            candidates.append(Path(explicit))
        env_path = os.environ.get("LCEDA_PRO_PATH")
        if env_path:
            candidates.append(Path(env_path))
        which_path = shutil.which("lceda-pro") or shutil.which("lceda-pro.exe")
        if which_path:
            candidates.append(Path(which_path))
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            candidates.append(Path(local_app) / "lceda-pro" / "lceda-pro.exe")
        candidates.extend(cls.DEFAULT_WINDOWS_PATHS)

        for cand in candidates:
            if cand.exists() and cand.is_file():
                return cand
        return None

    def _run_json(self, args: list[str], timeout: int | None = None) -> dict[str, Any]:
        if self.executable is None:
            raise LcedaCliError(
                "未找到 lceda-pro.exe。请确认已安装嘉立创 EDA 专业版 V4.1.60+，或设置 LCEDA_PRO_PATH 环境变量。"
            )
        cmd = [str(self.executable), *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout or self.timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise LcedaCliError(f"执行命令超时 ({timeout or self.timeout_seconds}s): {' '.join(cmd)}") from exc
        except OSError as exc:
            raise LcedaCliError(f"无法启动 lceda-pro CLI: {exc}") from exc

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        if not stdout:
            raise LcedaCliError(
                f"lceda-pro 未返回 JSON 输出 (exit={proc.returncode}): {stderr or '<empty>'}"
            )
        payload_text = stdout
        if not payload_text.startswith("{"):
            idx = payload_text.find("{")
            if idx >= 0:
                payload_text = payload_text[idx:]
        try:
            data = json.loads(payload_text)
        except json.JSONDecodeError as exc:
            raise LcedaCliError(f"解析 lceda-pro JSON 失败: {exc}; raw={stdout[:300]}") from exc
        if not isinstance(data, dict):
            raise LcedaCliError(f"非预期的 lceda-pro 返回结构: {type(data).__name__}")
        return data

    def doctor(self, timeout_seconds: int = 15) -> dict[str, Any]:
        """Probe local EasyEDA Pro endpoint status via `lceda-pro doctor`.

        超时由调用方决定：交互命令可放宽，只读检查前的预检应压短，避免拖住主流程。
        """
        if self.executable is None:
            return {
                "executable": None,
                "available": False,
                "connected": False,
                "error": "lceda-pro.exe not found in PATH, LCEDA_PRO_PATH, or standard install paths",
            }
        try:
            res = self._run_json(["doctor"], timeout=timeout_seconds)
            value = res.get("value") or {}
            return {
                "executable": str(self.executable),
                "available": bool(res.get("ok")),
                "connected": bool(value.get("connected")),
                "endpoint": value.get("endpoint"),
                "bridgeVersion": value.get("bridgeVersion"),
                "versionMatch": value.get("versionMatch"),
                "raw": res,
            }
        except LcedaCliError as exc:
            return {
                "executable": str(self.executable),
                "available": False,
                "connected": False,
                "error": str(exc),
            }

    def open_project(self, project_path: str | Path, headless: bool = True) -> str:
        """Open a `.eprj3` project and return its sessionId."""
        target = _to_forward_slash(Path(project_path).resolve())
        args = ["open", "--path", target]
        if headless:
            args.extend(["--headless", "true"])
        res = self._run_json(args, timeout=45)
        if not res.get("ok"):
            raise LcedaCliError(f"打开工程失败: {res.get('error')}")
        session_id = (res.get("value") or {}).get("sessionId")
        if not session_id:
            raise LcedaCliError(f"open 未返回 sessionId: {res}")
        return str(session_id)

    def list_sessions(self) -> list[dict[str, Any]]:
        res = self._run_json(["session", "list"])
        if not res.get("ok"):
            raise LcedaCliError(f"列出会话失败: {res.get('error')}")
        val = res.get("value")
        return list(val) if isinstance(val, list) else []

    def close_session(self, session_id: str, destroy: bool = True) -> None:
        args = ["session", "close", "--session", session_id]
        if destroy:
            args.append("--destroy")
        res = self._run_json(args)
        if not res.get("ok"):
            raise LcedaCliError(f"关闭会话失败: {res.get('error')}")

    def invoke(
        self,
        session_id: str,
        js_code: str,
        args: dict[str, Any] | None = None,
        timeout_ms: int = 60000,
    ) -> Any:
        """Execute JS inside an EasyEDA Pro session with `--ext-uuid eda`."""
        cmd_args = [
            "invoke",
            "--session",
            session_id,
            "--ext-uuid",
            "eda",
            "--timeout",
            str(timeout_ms),
            "--code",
            js_code,
        ]
        if args is not None:
            cmd_args.extend(["--args", json.dumps(args, ensure_ascii=False)])
        res = self._run_json(cmd_args, timeout=max(10, timeout_ms // 1000 + 10))
        if not res.get("ok"):
            raise LcedaCliError(f"invoke 执行失败: {res.get('error')}")
        return res.get("value")

    def run_pcb_drc(self, session_id: str) -> dict[str, Any]:
        """Run native PCB DRC check inside the editor session."""
        # The legacy verbose API returns groups, not individual violations.
        js = "return await eda.pcb_Drc.checkDetailed();"
        return self.validate_pcb_drc(self.invoke(session_id, js, timeout_ms=90000))

    @staticmethod
    def validate_pcb_drc(val: Any) -> dict[str, Any]:
        if not isinstance(val, dict) or val.get("state") not in ("passed", "failed"):
            raise LcedaCliError("原生 DRC 未完成或不可用，需 EDA 4.1.93+")
        items = val.get("violations")
        count = val.get("totalCount")
        passed = val["state"] == "passed"
        if (val.get("failedItems") != 0 or not isinstance(items, list)
                or type(count) is not int or count != len(items) or passed != (count == 0)):
            raise LcedaCliError("DRC 明细不完整或检查结果不一致")
        return dict(passed=passed, violationCount=count, violations=items, source="pcb_Drc.checkDetailed")

    def save_pcb(self, session_id: str) -> bool:
        js = "await eda.pcb_Document.save(); return true;"
        return bool(self.invoke(session_id, js))

    def search_library_device(self, session_id: str, query: str) -> list[dict[str, Any]]:
        js = (
            "const q = (__CLI__.args && __CLI__.args.query) || '';"
            "const items = await eda.lib_Device.search(q);"
            "return (items || []).slice(0, 10).map((it) => ({"
            "  name: it.name, uuid: it.uuid, lcsc: it.supplierId, libraryUuid: it.libraryUuid"
            "}));"
        )
        val = self.invoke(session_id, js, args={"query": query})
        return list(val) if isinstance(val, list) else []
