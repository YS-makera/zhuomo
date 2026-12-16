"""Offline unit tests for JLCPCB SMT + WMSC detail supply-chain lookup client."""

from __future__ import annotations

import urllib.error
import unittest
from typing import Any
from unittest.mock import patch

from zhuomo.rules.supply_chain import LcscLookupClient


def _jlc_response(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "code": 200,
        "data": {
            "componentPageInfo": {
                "total": len(items),
                "list": items,
            }
        },
    }


class SupplyLookupTests(unittest.TestCase):
    def test_jlcpcb_exact_lookup_instock_oos_and_eol(self) -> None:
        client = LcscLookupClient(enable_network=True)

        def fake_post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
            kw = payload["keyword"]
            if kw == "C25744":
                return _jlc_response([
                    {
                        "componentCode": "C25744",
                        "componentModelEn": "0402WGF1002TCE",
                        "componentSpecificationEn": "0402",
                        "stockCount": 32384633,
                        "componentLibraryType": "base",
                        "isBuyComponent": "1",
                        "noBuyReason": None,
                        "componentPrices": [{"startNumber": 1, "productPrice": 0.0009}],
                    }
                ])
            if kw == "C2931719":
                return _jlc_response([
                    {
                        "componentCode": "C2931719",
                        "componentModelEn": "S8050",
                        "componentSpecificationEn": "SOT-23",
                        "stockCount": 0,
                        "componentLibraryType": "expand",
                        "isBuyComponent": "1",
                        "noBuyReason": None,
                    }
                ])
            if kw == "C7707":
                return _jlc_response([
                    {
                        "componentCode": "C7707",
                        "componentModelEn": "TLC555QDRG4",
                        "componentSpecificationEn": "SOIC-8",
                        "stockCount": 0,
                        "componentLibraryType": "expand",
                        "isBuyComponent": "0",
                        "noBuyReason": "This product is no longer manufactured.",
                    }
                ])
            if kw == "C999999999":
                # Simulate fuzzy match returning a different componentCode.
                return _jlc_response([
                    {
                        "componentCode": "C1002",
                        "componentModelEn": "OTHER",
                        "componentSpecificationEn": "0603",
                        "stockCount": 100,
                        "componentLibraryType": "expand",
                        "isBuyComponent": "1",
                    }
                ])
            return _jlc_response([])

        with (
            patch.object(client, "_http_post_json", side_effect=fake_post),
            patch.object(client, "_http_get_json", return_value={"code": 200, "result": None}),
        ):
            r_ok = client.get_part_status("c25744")
            self.assertIsNotNone(r_ok)
            assert r_ok is not None
            self.assertEqual(r_ok.lcsc_part, "C25744")
            self.assertEqual(r_ok.stock, 32384633)
            self.assertFalse(r_ok.eol)
            self.assertTrue(r_ok.basic_library)
            self.assertEqual(r_ok.package, "0402")
            self.assertIsNone(r_ok.price_cny)
            self.assertEqual(r_ok.source, "jlcpcb_smt_api")

            r_oos = client.get_part_status("C2931719")
            self.assertIsNotNone(r_oos)
            assert r_oos is not None
            self.assertEqual(r_oos.stock, 0)
            self.assertFalse(r_oos.eol)
            self.assertFalse(r_oos.basic_library)

            r_eol = client.get_part_status("C7707")
            self.assertIsNotNone(r_eol)
            assert r_eol is not None
            self.assertEqual(r_eol.stock, 0)
            self.assertTrue(r_eol.eol)

            r_miss = client.get_part_status("C999999999")
            self.assertIsNone(r_miss)

    def test_wmsc_detail_fallback_when_jlc_misses(self) -> None:
        client = LcscLookupClient(enable_network=True)

        with (
            patch.object(client, "_http_post_json", return_value=_jlc_response([])),
            patch.object(
                client,
                "_http_get_json",
                return_value={
                    "code": 200,
                    "result": {
                        "productCode": "C2931719",
                        "productModel": "S8050",
                        "encapStandard": "SOT-23",
                        "stockNumber": 0,
                        "isForeignOnsale": False,
                        "isStop": False,
                        "productArrange": "Tape & Reel (TR)",
                    },
                },
            ),
        ):
            info = client.get_part_status("C2931719")
            self.assertIsNotNone(info)
            assert info is not None
            self.assertEqual(info.lcsc_part, "C2931719")
            self.assertEqual(info.stock, 0)
            self.assertFalse(info.eol)
            self.assertEqual(info.package, "SOT-23")
            self.assertEqual(info.manufacturer_part, "S8050")
            self.assertEqual(info.source, "lcsc_detail_api")

    def test_negative_and_search_caching_avoids_duplicate_requests(self) -> None:
        client = LcscLookupClient(enable_network=True)

        with (
            patch.object(client, "_http_post_json", return_value=_jlc_response([])) as mock_post,
            patch.object(client, "_http_get_json", return_value={"code": 200, "result": None}) as mock_get,
        ):
            self.assertIsNone(client.get_part_status("C4040404"))
            self.assertIsNone(client.get_part_status("C4040404"))
            self.assertIsNone(client.get_part_status("C4040404"))
            self.assertEqual(mock_post.call_count, 1)
            self.assertEqual(mock_get.call_count, 1)

        with patch.object(
            client,
            "_http_post_json",
            return_value=_jlc_response([
                {
                    "componentCode": "C2146",
                    "componentModelEn": "S8050",
                    "componentSpecificationEn": "SOT-23",
                    "stockCount": 859507,
                    "componentLibraryType": "base",
                    "isBuyComponent": "1",
                }
            ]),
        ) as mock_post2:
            res1 = client.find_candidates("S8050", footprint="SOT-23", limit=3)
            res2 = client.find_candidates("S8050", footprint="SOT-23", limit=3)
            self.assertEqual(len(res1), 1)
            self.assertEqual(res1[0].lcsc_part, "C2146")
            self.assertEqual(res2[0].lcsc_part, "C2146")
            self.assertEqual(mock_post2.call_count, 1)

    def test_find_candidates_footprint_filter_sorting_and_mpn_stem_fallback(self) -> None:
        client = LcscLookupClient(enable_network=True)
        seen_keywords: list[str] = []

        def fake_post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
            kw = payload["keyword"]
            seen_keywords.append(kw)
            if kw == "TLC555QDRG4":
                return _jlc_response([])
            if kw == "TLC555":
                return _jlc_response([
                    {
                        "componentCode": "C383061",
                        "componentModelEn": "TLC555M/TR",
                        "componentSpecificationEn": "SOP-8",
                        "stockCount": 1719,
                        "componentLibraryType": "expand",
                        "isBuyComponent": "1",
                    },
                    {
                        "componentCode": "C130208",
                        "componentModelEn": "TLC555QDRQ1",
                        "componentSpecificationEn": "SOIC-8",
                        "stockCount": 2019,
                        "componentLibraryType": "expand",
                        "isBuyComponent": "1",
                    },
                    {
                        "componentCode": "C6986",
                        "componentModelEn": "TLC555CDR",
                        "componentSpecificationEn": "SOIC-8",
                        "stockCount": 60346,
                        "componentLibraryType": "base",
                        "isBuyComponent": "1",
                    },
                ])
            return _jlc_response([])

        with patch.object(client, "_http_post_json", side_effect=fake_post):
            cands = client.find_candidates("TLC555QDRG4", footprint="SOIC-8", limit=5)

        self.assertEqual(seen_keywords, ["TLC555QDRG4", "TLC555"])
        self.assertEqual([c.lcsc_part for c in cands], ["C6986", "C130208"])

    def test_network_circuit_breaker_trips_fast_on_errors(self) -> None:
        client = LcscLookupClient(enable_network=True, max_consecutive_errors=3)

        with (
            patch.object(client, "_http_post_json", side_effect=urllib.error.URLError("offline")) as mock_post,
            patch.object(client, "_http_get_json", side_effect=urllib.error.URLError("offline")) as mock_get,
        ):
            # 1st lookup fails in JLC (err=1) and WMSC (err=2)
            self.assertIsNone(client.get_part_status("C11111"))
            # 2nd lookup fails in JLC (err=3 -> breaker trips, skips WMSC)
            self.assertIsNone(client.get_part_status("C22222"))
            calls_after_trip = mock_post.call_count + mock_get.call_count
            self.assertEqual(calls_after_trip, 3)

            # Subsequent lookups and candidate searches must short-circuit with 0 HTTP calls
            self.assertIsNone(client.get_part_status("C33333"))
            self.assertEqual(client.find_candidates("STM32F103C8T6"), [])
            self.assertEqual(mock_post.call_count + mock_get.call_count, calls_after_trip)
            # Errors must not poison negative cache
            self.assertNotIn("C11111", client._not_found)

    def test_prefetch_parts_deduplicates_and_populates_cache(self) -> None:
        client = LcscLookupClient(enable_network=True)
        called: list[str] = []

        def fake_post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
            kw = payload["keyword"]
            called.append(kw)
            return _jlc_response([
                {
                    "componentCode": kw,
                    "componentModelEn": f"MPN_{kw}",
                    "componentSpecificationEn": "0603",
                    "stockCount": 1000,
                    "componentLibraryType": "base",
                    "isBuyComponent": "1",
                }
            ])

        with patch.object(client, "_http_post_json", side_effect=fake_post):
            client.prefetch_parts(["C25744", "c25744", "C7707", ""])

        self.assertEqual(sorted(called), ["C25744", "C7707"])
        self.assertIn("C25744", client._catalog)
        self.assertIn("C7707", client._catalog)


if __name__ == "__main__":
    unittest.main()
