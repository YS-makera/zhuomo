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


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    display_name: str
    base_url: str
    env_var: str
    default_model: str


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
        self.base_url = (base_url.strip() if self._has_custom_base_url else self.spec.base_url).rstrip("/")
        self.model = model or os.environ.get("ZHUOMO_MODEL") or self.spec.default_model
        if api_key is not None:
            self.api_key = api_key
        elif self._has_custom_base_url and provider_id is None:
            self.api_key = os.environ.get("ZHUOMO_API_KEY", "")
        else:
            self.api_key = os.environ.get(self.spec.env_var, "")
        self.timeout_seconds = timeout_seconds

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key.strip()) or self._has_custom_base_url

    def chat_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.1) -> dict[str, Any]:
        if not self.is_configured:
            raise ProviderError(f"未配置 {self.spec.env_var}，无法调用 {self.spec.display_name}")

        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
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
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            raise ProviderError(f"{self.spec.display_name} HTTP {exc.code}: {err_body}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProviderError(f"{self.spec.display_name} 请求失败: {exc}") from exc

        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            return extract_json_object(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError, ValueError) as exc:
            raise ProviderError(f"{self.spec.display_name} 返回内容解析失败: {exc}") from exc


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
    provider_id: str,
    summary_payload: dict[str, Any],
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Run semantic annotation verification against one provider and save evidence JSON."""
    client = OpenAICompatClient(provider_id=provider_id)
    t0 = time.monotonic()
    record: dict[str, Any] = {
        "provider": provider_id,
        "display_name": client.spec.display_name,
        "model": client.model,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "configured": client.is_configured,
        "ok": False,
        "transport_ok": False,
        "scope": "语义接口与字段校验，未评判电路结论正确性",
        "summary_sha256": hashlib.sha256(json.dumps(summary_payload, sort_keys=True).encode()).hexdigest(),
    }
    if not client.is_configured:
        record["error"] = f"Missing {client.spec.env_var}"
        return record

    sys_prompt = (
        "You are a senior PCB engineer. Return ONLY a JSON object with keys: "
        '"critical_nets" (list of strings), "decoupling_pairs" (object cap->ic), '
        '"power_rail_min_width_mm" (object net->number), "notes" (list of strings).'
    )
    try:
        res = client.chat_json(sys_prompt, json.dumps(summary_payload, ensure_ascii=False))
        from zhuomo.ai.semantic import validate_semantic_payload

        record["transport_ok"] = True
        components = {c["designator"]: set(c["nets"]) for c in summary_payload["components"]}
        ctx = validate_semantic_payload(res, set(summary_payload["nets"]), set(components))
        invalid_pairs = [cap for cap, ic in ctx.decoupling_pairs.items()
                         if not ((components.get(cap, set()) & components.get(ic, set()))
                                 - {"GND", "DGND", "AGND", "PGND", "VSS"})]
        record["ok"] = not (ctx.invalidated_fields or ctx.dropped_count or invalid_pairs)
        if not record["ok"]:
            record["error"] = "语义校验未通过"
            record["validation"] = dict(notes=ctx.notes, invalid_pairs=invalid_pairs)
        record["duration_ms"] = int((time.monotonic() - t0) * 1000)
        record["response"] = res
    except ProviderError as exc:
        record["duration_ms"] = int((time.monotonic() - t0) * 1000)
        record["error"] = str(exc)

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_file = output_dir / f"{provider_id}_{ts}.json"
        out_file.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        record["saved_to"] = str(out_file)
    return record
