"""Offline checks for the fixed 555 semantic task. Expectations never enter the prompt."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

SUMMARY_555 = "192e8ef795ee77cf40a7906cd1efc98324069134a88a996508cb8a5d21b6030c"


def summary_digest(summary: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(summary, sort_keys=True).encode()).hexdigest()


def source_digest() -> str:
    """Identify the tested Python sources even when running outside a git checkout."""
    from zhuomo.first_run import packaged_resource
    bundled = packaged_resource("source.sha256")
    if bundled:
        return bundled.read_text(encoding="ascii").strip()
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py"), key=lambda p: p.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_text(encoding="utf8").encode() + b"\0")
    return digest.hexdigest()


def score_555(response: dict[str, Any]) -> dict[str, Any]:
    """Score explicit claims in the raw response, before any inference or fallback."""
    pairs = response.get("decoupling_pairs")
    rails = response.get("power_rail_min_width_mm")
    expected = {"C1": ("U2", "VBUS", "4"), "C5": ("U1", "VBAT", "8"),
                "C2": ("U2", "VBAT", "5")}
    correct = set()
    unexpected = []
    for pair in pairs if isinstance(pairs, list) else []:
        if not isinstance(pair, dict):
            unexpected.append("无效配对")
            continue
        cap = str(pair.get("capacitor", "")).strip().upper()
        actual = tuple(str(pair.get(k, "")).strip().upper() for k in ("target", "power_net", "target_pin"))
        if (expected.get(cap) == actual and cap not in correct
                and isinstance(pair.get("reason"), str) and pair["reason"].strip()):
            correct.add(cap)
        else:
            unexpected.append(cap or "缺位号")
    checks = {
        "C1 → U2.4 VBUS": "C1" in correct,
        "C5 → U1.8 VBAT": "C5" in correct,
        "无错误或重复配对": bool(correct) and not unexpected,
        "无高速关键网": response.get("critical_nets") == [],
        "VBUS 和 VBAT 均有数值线宽": (
            isinstance(rails, dict) and set(rails) == {"VBUS", "VBAT"}
            and all(type(n) in (int, float) and 0.1 <= n <= 10 for n in rails.values())
        ),
    }
    return {"id": "555-v1", "checks": checks, "passed": all(checks.values()),
            "unexpected_pairs": unexpected, "manual_review": "复核配对理由、C2 电池端用途及线宽工程依据"}
