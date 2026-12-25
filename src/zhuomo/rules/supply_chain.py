"""Supply chain inspection rules (4 rules) and LCSC lookup client."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Iterable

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


def _parse_jlc_record(rec: dict[str, Any]) -> PartCatalogInfo | None:
    """Parse one item from JLCPCB SMT component search response."""
    code = str(rec.get("componentCode") or "").strip().upper()
    if not code:
        return None
    raw_stock = rec.get("stockCount")
    stock = int(raw_stock) if raw_stock is not None else None
    no_buy = str(rec.get("noBuyReason") or "").strip()
    is_buy_raw = rec.get("isBuyComponent")
    is_buy = str(is_buy_raw).strip() if is_buy_raw is not None else ""
    no_buy_lower = no_buy.lower()
    eol = any(
        kw in no_buy_lower
        for kw in ("no longer manufactured", "discontinued", "eol", "obsolete", "停产")
    ) or (is_buy == "0" and not no_buy and stock == 0)
    basic_library = str(rec.get("componentLibraryType") or "").strip().lower() == "base"
    package = str(rec.get("componentSpecificationEn") or "").strip()
    manufacturer_part = str(rec.get("componentModelEn") or "").strip()
    # overseas-pcb-order returns USD in componentPrices; keep price_cny unset to avoid currency mismatch.
    return PartCatalogInfo(
        lcsc_part=code,
        stock=stock,
        eol=eol,
        package=package,
        manufacturer_part=manufacturer_part,
        basic_library=basic_library,
        price_cny=None,
        source="jlcpcb_smt_api",
    )


def _extract_mpn_stem(query: str) -> str | None:
    """Extract a conservative MPN stem (e.g. TLC555QDRG4 -> TLC555) for fallback lookup."""
    q = query.strip()
    if not q or any(ch.isspace() or ch == "_" for ch in q):
        return None
    if not re.fullmatch(r"[A-Za-z0-9-]+", q):
        return None
    match = re.match(r"^([A-Za-z]{2,}\d{2,})", q)
    if not match:
        return None
    stem = match.group(1)
    if len(stem) >= 5 and len(q) - len(stem) >= 2:
        return stem
    return None


def _footprint_matches(footprint: str, package: str) -> bool:
    fp = footprint.strip().lower()
    pkg = package.strip().lower()
    if not fp or not pkg:
        return True
    return fp in pkg or pkg in fp


class LcscLookupClient:
    """Lookup client for LCSC / EasyEDA part stock, lifecycle, and package metadata."""

    JLCPCB_SEARCH_URL = "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList"
    LCSC_DETAIL_URL = "https://wmsc.lcsc.com/ftps/wm/product/detail"
    SEARCH_URL = JLCPCB_SEARCH_URL
    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )

    def __init__(
        self,
        catalog_stub: dict[str, PartCatalogInfo | dict[str, Any]] | None = None,
        search_stub: dict[str, list[PartCatalogInfo | dict[str, Any]]] | None = None,
        enable_network: bool = False,
        timeout_seconds: int = 6,
        max_consecutive_errors: int = 3,
    ) -> None:
        self._catalog: dict[str, PartCatalogInfo] = {}
        self._search_stub: dict[str, list[PartCatalogInfo]] = {}
        self._not_found: set[str] = set()
        self._search_cache: dict[tuple[str, str, int], list[PartCatalogInfo]] = {}
        self._lock = threading.Lock()
        self.enable_network = enable_network
        self.timeout_seconds = timeout_seconds
        self.max_consecutive_errors = max_consecutive_errors
        self._consecutive_errors = 0
        self._network_tripped = False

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

    def _record_network_success(self) -> None:
        with self._lock:
            self._consecutive_errors = 0

    def _record_network_error(self) -> None:
        with self._lock:
            self._consecutive_errors += 1
            if self._consecutive_errors >= self.max_consecutive_errors:
                self._network_tripped = True

    def _http_post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": self.USER_AGENT},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _http_get_json(self, url: str) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": self.USER_AGENT},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _search_jlcpcb(
        self,
        keyword: str,
        *,
        in_stock_only: bool = False,
        page_size: int = 10,
    ) -> tuple[list[PartCatalogInfo], bool]:
        with self._lock:
            if self._network_tripped:
                return [], False

        payload: dict[str, Any] = {
            "keyword": keyword,
            "currentPage": 1,
            "pageSize": page_size,
        }
        if in_stock_only:
            payload["stockFlag"] = True

        try:
            data = self._http_post_json(self.JLCPCB_SEARCH_URL, payload)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
            self._record_network_error()
            return [], False

        self._record_network_success()
        records = ((data.get("data") or {}).get("componentPageInfo") or {}).get("list") or []
        parsed: list[PartCatalogInfo] = []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            item = _parse_jlc_record(rec)
            if item is not None:
                parsed.append(item)
        return parsed, True

    def _fetch_detail_from_wmsc(self, code: str) -> tuple[PartCatalogInfo | None, bool]:
        with self._lock:
            if self._network_tripped:
                return None, False

        url = f"{self.LCSC_DETAIL_URL}?productCode={urllib.parse.quote(code)}"
        try:
            data = self._http_get_json(url)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
            self._record_network_error()
            return None, False

        self._record_network_success()
        if data.get("code") != 200:
            return None, True
        res = data.get("result")
        if not isinstance(res, dict):
            return None, True

        res_code = str(res.get("productCode") or "").strip().upper()
        if res_code != code:
            return None, True

        raw_stock = res.get("stockNumber")
        stock = int(raw_stock) if raw_stock is not None else None
        arrange = str(res.get("productArrange") or "").lower()
        # Do not infer EOL from isForeignOnsale=False; out-of-stock active parts also report it false.
        is_eol = any(tok in arrange for tok in ("eol", "discontinued")) or bool(res.get("isStop"))
        info = PartCatalogInfo(
            lcsc_part=res_code,
            stock=stock,
            eol=is_eol,
            package=str(res.get("encapStandard") or "").strip(),
            manufacturer_part=str(res.get("productModel") or "").strip(),
            basic_library=bool(res.get("isBasic") or False),
            price_cny=None,
            source="lcsc_detail_api",
        )
        return info, True

    def get_part_status(self, lcsc_part: str) -> PartCatalogInfo | None:
        key = lcsc_part.strip().upper()
        if not key:
            return None
        with self._lock:
            if key in self._catalog:
                return self._catalog[key]
            if key in self._not_found:
                return None
            if not self.enable_network or self._network_tripped:
                return None

        items, jlc_ok = self._search_jlcpcb(key, in_stock_only=False, page_size=5)
        for item in items:
            if item.lcsc_part == key:
                with self._lock:
                    self._catalog[key] = item
                return item

        with self._lock:
            if self._network_tripped:
                return None

        info, wmsc_ok = self._fetch_detail_from_wmsc(key)
        if info is not None:
            with self._lock:
                self._catalog[key] = info
            return info

        if jlc_ok and wmsc_ok:
            with self._lock:
                self._not_found.add(key)
        return None

    def prefetch_parts(self, lcsc_parts: Iterable[str], max_workers: int = 6) -> None:
        """Concurrently warm cache for a batch of LCSC part numbers."""
        if not self.enable_network:
            return
        pending: list[str] = []
        seen: set[str] = set()
        with self._lock:
            if self._network_tripped:
                return
            for raw in lcsc_parts:
                key = str(raw or "").strip().upper()
                if not key or key in seen or key in self._catalog or key in self._not_found:
                    continue
                seen.add(key)
                pending.append(key)

        if not pending:
            return
        if len(pending) == 1:
            self.get_part_status(pending[0])
            return
        with ThreadPoolExecutor(max_workers=min(max_workers, len(pending))) as pool:
            list(pool.map(self.get_part_status, pending))

    def find_candidates(self, query: str, footprint: str = "", limit: int = 5) -> list[PartCatalogInfo]:
        q_key = query.strip().lower()
        fp_key = footprint.strip().lower()
        if q_key in self._search_stub:
            return self._search_stub[q_key][:limit]

        cache_key = (q_key, fp_key, limit)
        with self._lock:
            if cache_key in self._search_cache:
                return list(self._search_cache[cache_key])
            catalog_items = list(self._catalog.values())

        matches: list[PartCatalogInfo] = []
        for item in catalog_items:
            if item.eol or (item.stock is not None and item.stock <= 0):
                continue
            if not _footprint_matches(footprint, item.package):
                continue
            if (
                not q_key
                or q_key == item.lcsc_part.lower()
                or q_key in item.manufacturer_part.lower()
                or q_key in item.package.lower()
            ):
                matches.append(item)
        if matches:
            matches.sort(key=lambda c: (not c.basic_library, -(c.stock or 0)))
            return matches[:limit]

        raw_q = query.strip()
        if not self.enable_network or not raw_q:
            return []
        with self._lock:
            if self._network_tripped:
                return []

        page_size = max(limit * 2, 10)
        raw_items, req_ok = self._search_jlcpcb(raw_q, in_stock_only=True, page_size=page_size)
        filtered = [
            it
            for it in raw_items
            if not it.eol
            and (it.stock is None or it.stock > 0)
            and _footprint_matches(footprint, it.package)
        ]

        if not filtered:
            stem = _extract_mpn_stem(raw_q)
            if stem:
                stem_items, stem_ok = self._search_jlcpcb(stem, in_stock_only=True, page_size=page_size)
                req_ok = req_ok and stem_ok
                filtered = [
                    it
                    for it in stem_items
                    if not it.eol
                    and (it.stock is None or it.stock > 0)
                    and _footprint_matches(footprint, it.package)
                ]

        filtered.sort(key=lambda c: (not c.basic_library, -(c.stock or 0)))
        result = filtered[:limit]
        if req_ok:
            with self._lock:
                for it in filtered:
                    self._catalog[it.lcsc_part] = it
                self._search_cache[cache_key] = list(result)
        return result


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
            if not comp.lcsc_part.strip() and comp.lcsc_source == "missing":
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
