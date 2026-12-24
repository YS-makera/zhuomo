"""OpenAI-compatible client and registry for the 6 registered AI model providers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from zhuomo import __version__
from zhuomo.ai import benchmark


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    display_name: str
    base_url: str
    env_var: str
    default_model: str
    temperature: float | None = 0.1


PROVIDER_REGISTRY: dict[str, ProviderSpec] = {
    "deepseek": ProviderSpec(
        id="deepseek",
        display_name="DeepSeek",
        base_url="https://api.deepseek.com/v1",
        env_var="DEEPSEEK_API_KEY",
        default_model="deepseek-chat",
    ),
    "google": ProviderSpec(
        id="google",
        display_name="Google Gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        env_var="GEMINI_API_KEY",
        default_model="gemini-2.5-flash",
    ),
    "qwen": ProviderSpec(
        id="qwen",
        display_name="阿里云通义千问",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        env_var="DASHSCOPE_API_KEY",
        default_model="qwen-plus",
    ),
    "zhipu": ProviderSpec(
        id="zhipu",
        display_name="智谱 AI",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        env_var="ZHIPU_API_KEY",
        default_model="glm-4-plus",
    ),
    "moonshot": ProviderSpec(
        id="moonshot",
        display_name="月之暗面",
        base_url="https://api.moonshot.cn/v1",
        env_var="MOONSHOT_API_KEY",
        default_model="moonshot-v1-8k",
        temperature=1.0,
    ),
    "minimax": ProviderSpec(
        id="minimax",
        display_name="MiniMax",
        base_url="https://api.minimax.chat/v1",
        env_var="MINIMAX_API_KEY",
        default_model="MiniMax-Text-01",
    ),
}


class ProviderError(RuntimeError):
    """Raised when an AI provider call fails or returns invalid output."""


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract JSON object from raw model output (stripping markdown fences if present)."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        cleaned = cleaned[start : end + 1]
    obj = json.loads(cleaned)
    if not isinstance(obj, dict):
        raise ValueError("Model JSON output must be a JSON object")
    return obj


class OpenAICompatClient:
    """Zero-dependency OpenAI-compatible `/chat/completions` client using urllib."""

    def __init__(
        self,
        provider_id: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout_seconds: int = 60,
    ) -> None:
        pid = (provider_id or os.environ.get("ZHUOMO_PROVIDER") or "deepseek").lower()
        if pid not in PROVIDER_REGISTRY:
            raise ProviderError(f"未知模型厂商 '{pid}'，可选值: {', '.join(PROVIDER_REGISTRY)}")
        self.spec = PROVIDER_REGISTRY[pid]
        self._has_custom_base_url = bool(base_url and base_url.strip())
        # 兼容参数可以沿用默认厂商，错误信息不能据此推断自定义端点的归属。
        self.display_name = (
            "自定义端点" if self._has_custom_base_url and provider_id is None else self.spec.display_name
        )
        self.base_url = (base_url.strip() if self._has_custom_base_url else self.spec.base_url).rstrip("/")
        self.model = model or os.environ.get("ZHUOMO_MODEL") or self.spec.default_model
        if api_key is not None:
            self.api_key = api_key
        elif self._has_custom_base_url and provider_id is None:
            self.api_key = os.environ.get("ZHUOMO_API_KEY", "")
        else:
            self.api_key = os.environ.get(self.spec.env_var, "")
        self.timeout_seconds = timeout_seconds
        self.transport_ok = False
        self.returned_model: str | None = None

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key.strip()) or self._has_custom_base_url

    def chat_json(
        self, system_prompt: str, user_prompt: str, temperature: float | None = None
    ) -> dict[str, Any]:
        self.transport_ok = False
        self.returned_model = None
        if not self.is_configured:
            raise ProviderError(f"未配置 {self.spec.env_var}，无法调用 {self.display_name}")
        if temperature is None:
            temperature = self.spec.temperature

        url = f"{self.base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if temperature is not None:
            payload["temperature"] = temperature
        headers = {"Content-Type": "application/json"}
        if self.api_key.strip():
            headers["Authorization"] = f"Bearer {self.api_key.strip()}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read()
                self.transport_ok = True
        except urllib.error.HTTPError as exc:
            # 服务端错误正文可能回显鉴权信息，不写入本地证据。
            raise ProviderError(f"{self.display_name} HTTP {exc.code}") from exc
        except OSError as exc:
            # urlopen 可能包装连接超时，读取响应时也可能直接抛出 TimeoutError。
            if isinstance(getattr(exc, "reason", exc), TimeoutError):
                raise ProviderError(f"{self.display_name} 请求超时（{self.timeout_seconds} 秒），"
                                    "可用 --timeout 增加等待时间") from exc
            raise ProviderError(f"{self.display_name} 请求失败: {exc}") from exc

        try:
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("model"), str):
                self.returned_model = data["model"]
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("缺少文本响应")
            return extract_json_object(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError, ValueError) as exc:
            raise ProviderError(f"{self.display_name} 返回内容解析失败: {exc}") from exc


def list_providers_status() -> list[dict[str, Any]]:
    """Return all 6 providers and whether their API key env var is currently set."""
    rows: list[dict[str, Any]] = []
    for spec in PROVIDER_REGISTRY.values():
        key_present = bool(os.environ.get(spec.env_var, "").strip())
        row = asdict(spec)
        row["configured"] = key_present
        rows.append(row)
    return rows


def verify_provider(
    provider_id: str | None,
    summary_payload: dict[str, Any],
    output_dir: Path | None = None,
    *,
    model: str | None = None,
    task: str | None = None,
    dry_run: bool = False,
    replay: dict[str, Any] | None = None,
    timeout_seconds: int = 60,
) -> dict[str, Any]:
    """Run one provider, or inspect the benchmark offline without producing live evidence."""
    from zhuomo.ai.semantic import SEMANTIC_PROMPT, validate_semantic_payload

    if task not in (None, "555"):
        raise ValueError("未知验证任务")
    if replay is not None and (dry_run or not task or provider_id is not None):
        raise ValueError("离线回放需指定任务且不能指定厂商或预检")
    if replay is None and provider_id is None:
        raise ValueError("缺少待验证厂商")
    client = (
        OpenAICompatClient(provider_id=provider_id, model=model, timeout_seconds=timeout_seconds)
        if provider_id
        else None
    )
    record: dict[str, Any] = {
        "mode": "replay" if replay is not None else "dry_run" if dry_run else "skipped",
        "benchmark": "555-v1" if task else None,
        "provider": provider_id,
        "display_name": client.display_name if client else "离线回放",
        "endpoint": client.base_url if client else None,
        "timeout_seconds": client.timeout_seconds if client else None,
        "model": client.model if client else None,
        "returned_model": None,
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "configured": bool(client and client.is_configured),
        "ok": False,
        "transport_ok": False,
        "validation_ok": False,
        "scope": "555-v1 预标注核对，仍需人工复核" if task else "语义接口与字段校验，未评判电路结论正确性",
        "version": __version__,
        "source_sha256": benchmark.source_digest(),
        "summary_sha256": benchmark.summary_digest(summary_payload),
        "prompt_sha256": hashlib.sha256(SEMANTIC_PROMPT.encode()).hexdigest(),
    }
    if task and record["summary_sha256"] != benchmark.SUMMARY_555:
        record["error"] = "工程摘要与 555-v1 不符，未调用厂商"
        return record
    if dry_run:
        return record
    if client and not client.is_configured:
        record["error"] = f"Missing {client.spec.env_var}"
        return record

    t0 = time.monotonic()
    try:
        if replay is not None:
            res = replay
        else:
            assert client is not None
            record["mode"] = "live"
            res = client.chat_json(SEMANTIC_PROMPT, json.dumps(summary_payload, ensure_ascii=False))
            record["transport_ok"] = True
        record["response"] = res
        if task:
            record["task"] = benchmark.score_555(res)
        refs = {c["designator"] for c in summary_payload["components"]}
        ctx = validate_semantic_payload(res, set(summary_payload["nets"]), refs, summary=summary_payload)
        record["validation_ok"] = not (ctx.invalidated_fields or ctx.dropped_count or summary_payload.get("truncated"))
        record["validation"] = dict(notes=ctx.notes, review_items=ctx.review_items,
                                    truncated=bool(summary_payload.get("truncated")))
        if not record["validation_ok"]:
            record["error"] = "语义校验未通过或摘要不完整"
        elif task and not record["task"]["passed"]:
            record["error"] = "555 任务核对未通过"
        elif client:
            record["ok"] = True
    except ProviderError as exc:
        record["transport_ok"] = bool(client and client.transport_ok)
        record["error"] = str(exc)
    record["duration_ms"] = int((time.monotonic() - t0) * 1000)
    if client:
        record["returned_model"] = client.returned_model

    if client and output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out_file = output_dir / f"{provider_id}_{ts}.json"
        with out_file.open("x", encoding="utf-8") as stream:
            json.dump(record, stream, indent=2, ensure_ascii=False)
        record["saved_to"] = str(out_file)
    return record
