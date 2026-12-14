"""Supply chain inspection rules (4 rules) and LCSC lookup client."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from zhuomo.models import BoardSnapshot, ComponentInfo, Finding, Point2D, SemanticContext
from zhuomo.rules.base import BaseRule

_STANDARD_PACKAGE_SIZES_MM: dict[str, tuple[float, float]] = {
    "0201": (0.6, 0.3),
    "0402": (1.0, 0.5),
    "0603": (1.6, 0.8),
    "0805": (2.0, 1.25),
    "1206": (3.2, 1.6),
    "1210": (3.2, 2.5),
    "2512": (6.35, 3.2),
    "SOT-23": (2.9, 1.3),
    "SOT23": (2.9, 1.3),
    "SOP-8": (4.9, 3.9),
    "SOIC-8": (4.9, 3.9),
}


@dataclass
class PartCatalogInfo:
    lcsc_part: str
    stock: int | None = None
    eol: bool = False
    package: str = ""
    size_mm: tuple[float, float] | None = None
    manufacturer_part: str = ""
    basic_library: bool = False
    price_cny: float | None = None
    source: str = "stub"


class LcscLookupClient:
    """Lookup client for LCSC / EasyEDA part stock, lifecycle, and package metadata."""

    SEARCH_URL = "https://wmsc.lcsc.com/ftps/wm/product/search/global"

    def __init__(
        self,
        catalog_stub: dict[str, PartCatalogInfo | dict[str, Any]] | None = None,
        search_stub: dict[str, list[PartCatalogInfo | dict[str, Any]]] | None = None,
        enable_network: bool = False,
        timeout_seconds: int = 8,
    ) -> None:
        self._catalog: dict[str, PartCatalogInfo] = {}
        self._search_stub: dict[str, list[PartCatalogInfo]] = {}
        self.enable_network = enable_network
        self.timeout_seconds = timeout_seconds

        if catalog_stub:
            for k, v in catalog_stub.items():
                self._catalog[k.upper()] = self._coerce(k.upper(), v)
        if search_stub:
            for k, items in search_stub.items():
                self._search_stub[k.lower()] = [self._coerce("", it) for it in items]

    @staticmethod
    def _coerce(lcsc: str, raw: PartCatalogInfo | dict[str, Any]) -> PartCatalogInfo:
        if isinstance(raw, PartCatalogInfo):
            return raw
        sz = raw.get("size_mm")
        size_tuple = (float(sz[0]), float(sz[1])) if isinstance(sz, (list, tuple)) and len(sz) == 2 else None
        return PartCatalogInfo(
            lcsc_part=str(raw.get("lcsc_part") or lcsc).upper(),
            stock=raw.get("stock"),
            eol=bool(raw.get("eol", False)),
            package=str(raw.get("package") or ""),
            size_mm=size_tuple,
            manufacturer_part=str(raw.get("manufacturer_part") or ""),
            basic_library=bool(raw.get("basic_library", False)),
            price_cny=raw.get("price_cny"),
            source=str(raw.get("source") or "stub"),
        )

    def get_part_status(self, lcsc_part: str) -> PartCatalogInfo | None:
        key = lcsc_part.strip().upper()
        if not key:
            return None
        if key in self._catalog:
            return self._catalog[key]
        if not self.enable_network:
            return None
        return self._fetch_from_lcsc(key)

    def find_candidates(self, query: str, footprint: str = "", limit: int = 5) -> list[PartCatalogInfo]:
        q_key = query.strip().lower()
        if q_key in self._search_stub:
            return self._search_stub[q_key][:limit]
        matches: list[PartCatalogInfo] = []
        for item in self._catalog.values():
            if item.eol or (item.stock is not None and item.stock <= 0):
                continue
            if footprint and item.package and footprint.lower() not in item.package.lower() and item.package.lower() not in footprint.lower():
                continue
            if q_key in item.manufacturer_part.lower() or q_key in item.package.lower() or not q_key:
                matches.append(item)
        if matches:
            return matches[:limit]
        if self.enable_network and query.strip():
            found = self._fetch_from_lcsc(query.strip())
            return [found] if found else []
        return []

    def _fetch_from_lcsc(self, keyword: str) -> PartCatalogInfo | None:
        payload = json.dumps({"keyword": keyword, "currentPage": 1, "pageSize": 5}).encode("utf-8")
        req = urllib.request.Request(
            self.SEARCH_URL,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Zhuomo/0.1"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
            return None

        records = (
            ((data.get("result") or {}).get("productSearchResultVO") or {}).get("productList")
            or []
        )
        for rec in records:
            code = str(rec.get("productCode") or "").upper()
            if keyword.upper().startswith("C") and code != keyword.upper():
                continue
            stock = rec.get("stockNumber")
            is_eol = str(rec.get("productArrange") or "").lower() in ("eol", "discontinued") or bool(rec.get("isStop"))
            info = PartCatalogInfo(
                lcsc_part=code or keyword.upper(),
                stock=int(stock) if stock is not None else None,
                eol=is_eol,
                package=str(rec.get("encapStandard") or ""),
                manufacturer_part=str(rec.get("productModel") or ""),
                basic_library=bool(rec.get("isBasic") or False),
                source="lcsc_api",
            )
            if code:
                self._catalog[code] = info
            return info
        return None


def _is_mechanical_or_virtual(comp: ComponentInfo) -> bool:
    des = comp.designator.upper()
    return des.startswith(("TP", "H", "MH", "FID", "LOGO"))


def _infer_package_key(text: str) -> str | None:
    upper = text.upper()
    for pkg in _STANDARD_PACKAGE_SIZES_MM:
        if re.search(rf"(?<![A-Z0-9]){re.escape(pkg)}(?![A-Z0-9])", upper):
            return pkg
    return None


class MissingLcscRule(BaseRule):
    rule_id = "SUP_MISSING_LCSC"
    category = "supply_chain"

    def __init__(self, client: LcscLookupClient) -> None:
        self.client = client

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        findings: list[Finding] = []
        for comp in snapshot.components:
            if _is_mechanical_or_virtual(comp):
                continue
            if not comp.lcsc_part.strip():
                candidates = self.client.find_candidates(
                    comp.manufacturer_part or comp.value or comp.footprint,
                    footprint=comp.footprint,
                    limit=3,
                )
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="warning",
                        message=f"器件 {comp.designator} ({comp.footprint or '未知封装'}) 缺少立创编号（Supplier Part）",
                        coordinates_mm=[Point2D(comp.x_mm, comp.y_mm)],
                        element_ids=[comp.id],
                        fixable=True,
                        suggestion="从器件库检索同封装匹配料号并补填 Supplier Part",
                        metadata={
                            "component_id": comp.id,
                            "designator": comp.designator,
                            "candidates": [c.lcsc_part for c in candidates],
                        },
                    )
                )
        return findings


class OutOfStockRule(BaseRule):
    rule_id = "SUP_OUT_OF_STOCK"
    category = "supply_chain"

    def __init__(self, client: LcscLookupClient) -> None:
        self.client = client

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        min_stock = int(rule_cfg.get("min_stock", 1))
        findings: list[Finding] = []
        for comp in snapshot.components:
            if not comp.lcsc_part.strip():
                continue
            status = self.client.get_part_status(comp.lcsc_part)
            if status is None or status.stock is None:
                continue
            if status.stock < min_stock:
                candidates = self.client.find_candidates(
                    comp.manufacturer_part or comp.value or status.package or comp.footprint,
                    footprint=comp.footprint or status.package,
                    limit=5,
                )
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="error",
                        message=f"器件 {comp.designator} 料号 {comp.lcsc_part} 当前库存为 {status.stock}（无现货）",
                        coordinates_mm=[Point2D(comp.x_mm, comp.y_mm)],
                        element_ids=[comp.id],
                        fixable=False,
                        suggestion="建议结合电路参数从同封装现货候选中选用替代料",
                        metadata={
                            "component_id": comp.id,
                            "designator": comp.designator,
                            "lcsc_part": comp.lcsc_part,
                            "stock": status.stock,
                            "candidates": [
                                {"lcsc_part": c.lcsc_part, "manufacturer_part": c.manufacturer_part, "stock": c.stock, "package": c.package}
                                for c in candidates
                            ],
                        },
                    )
                )
        return findings


class EolPartRule(BaseRule):
    rule_id = "SUP_EOL_PART"
    category = "supply_chain"

    def __init__(self, client: LcscLookupClient) -> None:
        self.client = client

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        findings: list[Finding] = []
        for comp in snapshot.components:
            if not comp.lcsc_part.strip():
                continue
            status = self.client.get_part_status(comp.lcsc_part)
            if status is None:
                continue
            if status.eol:
                candidates = self.client.find_candidates(
                    comp.manufacturer_part or comp.value or status.package or comp.footprint,
                    footprint=comp.footprint or status.package,
                    limit=5,
                )
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="error",
                        message=f"器件 {comp.designator} 料号 {comp.lcsc_part} 已被标记为停产（EOL）",
                        coordinates_mm=[Point2D(comp.x_mm, comp.y_mm)],
                        element_ids=[comp.id],
                        fixable=False,
                        suggestion="停产器件建议更换替代料，避免后续采购与贴片卡单",
                        metadata={
                            "component_id": comp.id,
                            "designator": comp.designator,
                            "lcsc_part": comp.lcsc_part,
                            "candidates": [
                                {"lcsc_part": c.lcsc_part, "manufacturer_part": c.manufacturer_part, "stock": c.stock, "package": c.package}
                                for c in candidates
                            ],
                        },
                    )
                )
        return findings


class FootprintMismatchRule(BaseRule):
    rule_id = "SUP_FOOTPRINT_MISMATCH"
    category = "supply_chain"

    def __init__(self, client: LcscLookupClient) -> None:
        self.client = client

    def check(self, snapshot: BoardSnapshot, rule_cfg: dict[str, Any], semantic: SemanticContext) -> list[Finding]:
        tol_mm = float(rule_cfg.get("size_tolerance_mm", 0.25))
        findings: list[Finding] = []

        for comp in snapshot.components:
            if _is_mechanical_or_virtual(comp):
                continue
            status = self.client.get_part_status(comp.lcsc_part) if comp.lcsc_part else None

            fp_pkg = _infer_package_key(comp.footprint)
            cat_pkg = _infer_package_key(status.package) if (status and status.package) else None
            if fp_pkg and cat_pkg and fp_pkg != cat_pkg:
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="error",
                        message=f"器件 {comp.designator} PCB 封装为 {comp.footprint}（{fp_pkg}），但料号 {comp.lcsc_part} 对应封装为 {status.package}（{cat_pkg}）",
                        coordinates_mm=[Point2D(comp.x_mm, comp.y_mm)],
                        element_ids=[comp.id],
                        fixable=False,
                        suggestion="核对原理图器件选型与 PCB 焊盘封装是否一致",
                        metadata={"footprint": comp.footprint, "catalog_package": status.package},
                    )
                )
                continue

            expected = comp.expected_size_mm or (status.size_mm if status else None)
            actual = comp.actual_size_mm
            if expected and actual:
                ew, eh = sorted(expected)
                aw, ah = sorted(actual)
                if abs(ew - aw) > tol_mm or abs(eh - ah) > tol_mm:
                    findings.append(
                        Finding(
                            rule_id=self.rule_id,
                            category=self.category,
                            severity="error",
                            message=(
                                f"器件 {comp.designator} ({comp.footprint}) 封装尺寸 {actual[0]:.2f}x{actual[1]:.2f}mm "
                                f"与器件实际尺寸 {expected[0]:.2f}x{expected[1]:.2f}mm 不匹配"
                            ),
                            coordinates_mm=[Point2D(comp.x_mm, comp.y_mm)],
                            element_ids=[comp.id],
                            fixable=False,
                            suggestion="重新核对器件手册推荐焊盘尺寸并替换正确封装",
                            metadata={"expected_size_mm": list(expected), "actual_size_mm": list(actual)},
                        )
                    )
        return findings
