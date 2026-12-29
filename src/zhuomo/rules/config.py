"""YAML rule configuration loader and deep-merge helper."""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import yaml

# Fallback copy in case package is installed without share/zhuomo/config on disk
_BUILTIN_FALLBACK_YAML = """
version: 1
safety:
  default_read_only: true
  backup_before_write: true
  verify_untouched_zero_diff: true
  rollback_on_drc_regression: true
  skip_on_reroute_required: true
ai:
  enabled_by_default: true
  default_provider: "deepseek"
  timeout_seconds: 60
rules:
  MFG_SILKSCREEN_OVERLAP: { enabled: true, category: "manufacturing", severity: "warning", auto_fixable: true, min_clearance_mm: 0.10, shift_step_mm: 0.25, max_shift_mm: 2.0 }
  MFG_VIA_TO_EDGE: { enabled: true, category: "manufacturing", severity: "error", auto_fixable: true, min_distance_mm: 0.30, inset_margin_mm: 0.05 }
  MFG_PAD_SPACING: { enabled: true, category: "manufacturing", severity: "error", auto_fixable: false, min_spacing_mm: 0.30 }
  MFG_BOARD_OUTLINE_OPEN: { enabled: true, category: "manufacturing", severity: "error", auto_fixable: true, max_gap_mm: 1.0, closure_tolerance_mm: 0.01 }
  SUP_MISSING_LCSC: { enabled: true, category: "supply_chain", severity: "warning", auto_fixable: true }
  SUP_OUT_OF_STOCK: { enabled: true, category: "supply_chain", severity: "error", auto_fixable: false, min_stock: 1 }
  SUP_EOL_PART: { enabled: true, category: "supply_chain", severity: "error", auto_fixable: false }
  SUP_FOOTPRINT_MISMATCH: { enabled: true, category: "supply_chain", severity: "error", auto_fixable: false, size_tolerance_mm: 0.25 }
  ELEC_PASSIVE_SAME_NET: { enabled: true, category: "electrical", severity: "warning", auto_fixable: false }
  ELEC_CAP_POLARITY: { enabled: true, category: "electrical", severity: "warning", auto_fixable: false }
  ELEC_POWER_TRACE_WIDTH: { enabled: true, category: "electrical", severity: "warning", auto_fixable: false, default_min_width_mm: 0.50, power_net_patterns: ["^VCC", "^VDD", "^3V3", "^5V", "^12V", "^VBUS", "^VBAT", "^VIN"] }
  ELEC_DANGLING_NET: { enabled: true, category: "electrical", severity: "warning", auto_fixable: true }
  ELEC_CRITICAL_REF_GND: { enabled: true, category: "electrical", severity: "warning", auto_fixable: false, critical_net_patterns: ["CLK", "USB", "D\\\\+", "D-", "DP", "DM", "ETH", "RF", "HDMI", "MIPI", "CAN", "SPI_CLK"], min_ref_coverage: 0.95 }
  ELEC_DECOUPLING_DISTANCE: { enabled: true, category: "electrical", severity: "info", auto_fixable: false, max_distance_mm: 3.0, cap_value_patterns: ["100n", "0\\\\.1u", "10n", "1u"] }
"""


def find_default_config_path() -> Path | None:
    """Locate `config/rules.default.yaml` from repo root, cwd, or sys.prefix."""
    from zhuomo.first_run import packaged_resource
    bundled = packaged_resource("config/rules.default.yaml")
    if bundled:
        return bundled
    candidates = [
        Path(__file__).resolve().parents[3] / "config" / "rules.default.yaml",
        Path.cwd() / "config" / "rules.default.yaml",
        Path(sys.prefix) / "share" / "zhuomo" / "config" / "rules.default.yaml",
    ]
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand
    return None


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override dict into a copy of base dict."""
    result = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


def load_rules_config(override_path: str | Path | None = None, override_dict: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load default YAML config and apply optional override file/dict."""
    default_path = find_default_config_path()
    if default_path is not None:
        base = yaml.safe_load(default_path.read_text(encoding="utf-8")) or {}
    else:
        base = yaml.safe_load(_BUILTIN_FALLBACK_YAML) or {}

    merged = base
    if override_path is not None:
        p = Path(override_path)
        if not p.exists():
            raise FileNotFoundError(f"配置文件不存在: {p}")
        user_cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if not isinstance(user_cfg, dict):
            raise ValueError(f"配置文件根节点必须为映射对象: {p}")
        merged = deep_merge(merged, user_cfg)

    if override_dict:
        merged = deep_merge(merged, override_dict)

    return merged
