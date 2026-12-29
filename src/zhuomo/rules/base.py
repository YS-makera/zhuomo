"""Base rule contract and RuleEngine orchestrator."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter
from typing import Any

from zhuomo.models import BoardSnapshot, CheckReport, Finding, SemanticContext


class BaseRule(ABC):
    """Abstract base class for all pre-production check rules."""

    rule_id: str = ""
    category: str = ""
    depends_on_outline: bool = False  # 自动修复需要完整板框时设为 True

    @abstractmethod
    def check(
        self,
        snapshot: BoardSnapshot,
        rule_cfg: dict[str, Any],
        semantic: SemanticContext,
    ) -> list[Finding]:
        """Run this rule against a normalized BoardSnapshot."""


def build_default_rules(supply_client: Any = None) -> list[BaseRule]:
    """Instantiate all rules in deterministic execution order."""
    from zhuomo.rules.electrical import (
        PassiveSameNetRule,
        CapPolarityRule,
        CriticalRefGndRule,
        DanglingNetRule,
        DecouplingDistanceRule,
        PowerTraceWidthRule,
    )
    from zhuomo.rules.manufacturing import (
        BoardOutlineOpenRule,
        PadSpacingRule,
        SilkscreenOverlapRule,
        ViaToEdgeRule,
    )
    from zhuomo.rules.supply_chain import (
        EolPartRule,
        FootprintMismatchRule,
        LcscLookupClient,
        MissingLcscRule,
        OutOfStockRule,
    )

    client = supply_client or LcscLookupClient()
    return [
        SilkscreenOverlapRule(),
        ViaToEdgeRule(),
        PadSpacingRule(),
        BoardOutlineOpenRule(),
        MissingLcscRule(client),
        OutOfStockRule(client),
        EolPartRule(client),
        FootprintMismatchRule(client),
        PassiveSameNetRule(),
        CapPolarityRule(),
        PowerTraceWidthRule(),
        DanglingNetRule(),
        CriticalRefGndRule(),
        DecouplingDistanceRule(),
    ]


class RuleEngine:
    """Runs configured inspection rules and aggregates CheckReport."""

    def __init__(self, config: dict[str, Any], rules: list[BaseRule] | None = None, supply_client: Any = None) -> None:
        self.config = config
        if rules is None:
            from zhuomo.rules.supply_chain import LcscLookupClient

            client = supply_client or LcscLookupClient()
            self.supply_client = client
            self.rules = build_default_rules(supply_client=client)
        else:
            self.supply_client = supply_client
            self.rules = rules

    def run(
        self,
        snapshot: BoardSnapshot,
        semantic: SemanticContext | None = None,
        only_rules: set[str] | None = None,
    ) -> CheckReport:
        sem = semantic or SemanticContext(source="static")
        rules_cfg = self.config.get("rules", {})
        all_findings: list[Finding] = []
        rules_executed: list[str] = []

        enabled_rule_ids = {
            rule.rule_id
            for rule in self.rules
            if (only_rules is None or rule.rule_id in only_rules)
            and bool(rules_cfg.get(rule.rule_id, {}).get("enabled", True))
        }
        supply_lookup_rules = {"SUP_OUT_OF_STOCK", "SUP_EOL_PART", "SUP_FOOTPRINT_MISMATCH"}
        if (
            enabled_rule_ids & supply_lookup_rules
            and self.supply_client is not None
            and getattr(self.supply_client, "enable_network", False)
            and hasattr(self.supply_client, "prefetch_parts")
        ):
            self.supply_client.prefetch_parts(
                c.lcsc_part for c in snapshot.components if c.lcsc_part.strip()
            )

        for rule in self.rules:
            if only_rules is not None and rule.rule_id not in only_rules:
                continue
            rcfg = dict(rules_cfg.get(rule.rule_id, {}))
            if not rcfg.get("enabled", True):
                continue
            rules_executed.append(rule.rule_id)
            findings = rule.check(snapshot, rcfg, sem)
            severity = str(rcfg.get("severity", "warning"))
            auto_fixable = bool(rcfg.get("auto_fixable", False))
            for f in findings:
                f.severity = severity
                f.category = rule.category
                f.fixable = f.fixable and auto_fixable
                if snapshot.outline_incomplete and rule.depends_on_outline:
                    # 已解析的边可用于只读告警，无法保证移动后的图元仍在完整板框内。
                    f.fixable = False
                    f.metadata["pending"] = True
                    f.suggestion = "部分板框路径缺失，请先在编辑器核对完整板框后再修复"
            all_findings.extend(findings)

        sev_counts = Counter(f.severity for f in all_findings)
        cat_counts = Counter(f.category for f in all_findings)
        stats = {
            "rules_executed": len(rules_executed),
            "total_findings": len(all_findings),
            "fixable_findings": sum(1 for f in all_findings if f.fixable),
            "by_severity": dict(sev_counts),
            "by_category": dict(cat_counts),
        }

        if sem.source == "static":
            semantic_degraded = True
            semantic_degraded_reason = (
                sem.notes[-1]
                if sem.notes
                else "未配置模型密钥或显式使用 --static-only，语义电气规则退化为静态正则/启发式"
            )
        elif sem.invalidated_fields:
            semantic_degraded = True
            semantic_degraded_reason = (
                f"语义字段缺失、类型错误或内容全部无效，已局部回退为静态规则: {', '.join(sem.invalidated_fields)}"
            )
        elif sem.dropped_count:
            semantic_degraded = True
            semantic_degraded_reason = f"已过滤 {sem.dropped_count} 项无效输入，保留其余有效标注"
        else:
            semantic_degraded = False
            semantic_degraded_reason = ""

        from zhuomo.ai.semantic import case_reviews
        reviews = [*list(getattr(snapshot, "parse_notes", None) or []), *sem.review_items]
        reviews.extend(item for item in case_reviews(snapshot.nets) if item not in reviews)
        return CheckReport(
            project_path=str(snapshot.project_path),
            source=snapshot.source,
            mode=sem.source,
            findings=all_findings,
            semantic_context=sem,
            stats=stats,
            semantic_degraded=semantic_degraded,
            semantic_degraded_reason=semantic_degraded_reason,
            review_items=reviews,
        )
