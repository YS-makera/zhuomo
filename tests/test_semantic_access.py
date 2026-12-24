"""Tests for Proposal 07: semantic provenance visibility, zero-config host-agent CLI, guardrails, and custom endpoints."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3, default_test_supply_client
from zhuomo.ai.providers import OpenAICompatClient, verify_provider
from zhuomo.ai.semantic import build_circuit_summary, validate_semantic_payload
from zhuomo.eda.eprj3_parser import load_project_snapshot
from zhuomo.models import BoardSnapshot, ComponentInfo, PadInfo, SemanticContext
from zhuomo.reporting.formatter import format_check_report
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.config import load_rules_config

_REPO_ROOT = Path(__file__).resolve().parents[1]


class SemanticAccessTests(unittest.TestCase):
    def _run_cli(
        self,
        *args: str,
        stdin_text: str | None = None,
        extra_env: dict[str, str] | None = None,
        clear_provider_keys: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        if clear_provider_keys:
            for key in (
                "DEEPSEEK_API_KEY",
                "GEMINI_API_KEY",
                "DASHSCOPE_API_KEY",
                "ZHIPU_API_KEY",
                "MOONSHOT_API_KEY",
                "MINIMAX_API_KEY",
                "ZHUOMO_API_KEY",
            ):
                env.pop(key, None)
        if extra_env:
            env.update(extra_env)
        src_path = str(_REPO_ROOT / "src")
        env["PYTHONPATH"] = src_path + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return subprocess.run(
            [sys.executable, "-m", "zhuomo", *args],
            cwd=str(_REPO_ROOT),
            env=env,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_p0_degraded_visibility_and_clean_board_zero_fp(self) -> None:
        """Unconfigured/static check exposes semantic_degraded=True without polluting findings."""
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(Path(tmp), GoldenSpec(name="clean_p0", layer_count=4, component_count=6))
            proc = self._run_cli("check", str(proj), "--offline-supply", "--no-doctor", "--json")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["semantic_source"], "static")
            self.assertTrue(report["semantic_degraded"])
            self.assertTrue(report["semantic_degraded_reason"])
            self.assertEqual(report["findings"], [])

            proc_md = self._run_cli("check", str(proj), "--static-only", "--offline-supply", "--no-doctor")
            self.assertEqual(proc_md.returncode, 0, msg=proc_md.stderr)
            self.assertIn("语义来源: `static`", proc_md.stdout)
            self.assertIn("语义降级提示:", proc_md.stdout)
            self.assertIn("未发现问题（0 findings）", proc_md.stdout)

    def test_p1_summary_cli_and_component_priority_truncation(self) -> None:
        """`zhuomo summary` exports valid JSON and prioritizes U* -> C* -> others when truncating >200 parts."""
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(Path(tmp), GoldenSpec(name="sum_proj"))
            proc = self._run_cli("summary", str(proj), "--json")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["layer_count"], 2)
            self.assertIn("VCC", data["nets"])
            self.assertFalse(data["truncated"])
            self.assertEqual(data["total_components"], len(data["components"]))

        # Construct >200 components where U* and C* sit at the very end
        comps = [ComponentInfo(id=f"r{i}", designator=f"R{i}", footprint="R0603", x_mm=0.0, y_mm=0.0) for i in range(1, 211)]
        comps += [
            ComponentInfo(id="u1", designator="U1", footprint="LQFP-48", x_mm=10.0, y_mm=10.0),
            ComponentInfo(id="u2", designator="U2", footprint="SOIC-8", x_mm=20.0, y_mm=10.0),
            ComponentInfo(id="c1", designator="C1", footprint="C0603", x_mm=11.0, y_mm=10.0),
            ComponentInfo(id="c2", designator="C2", footprint="C0402", x_mm=21.0, y_mm=10.0),
        ]
        snap = BoardSnapshot(
            project_path=Path("."),
            components=comps,
            pads=[
                PadInfo(id="p1", component_id="u1", designator="", pad_number="1", x_mm=10.0, y_mm=10.0, width_mm=0.5, height_mm=0.5, net_name="SPI_SCK"),
            ],
            nets=["VCC", "GND", "SPI_SCK"],
        )
        summary = build_circuit_summary(snap, max_components=200)
        self.assertEqual(summary["total_components"], 214)
        self.assertTrue(summary["truncated"])
        self.assertEqual(len(summary["components"]), 200)
        des_list = [c["designator"] for c in summary["components"]]
        self.assertEqual(des_list[:4], ["U1", "U2", "C1", "C2"])
        self.assertEqual(summary["components"][0]["nets"], ["SPI_SCK"])

    def test_p1_semantic_file_and_stdin_consumed_by_electrical_rules(self) -> None:
        """`--semantic <file>` and `--semantic -` inject host-agent decisions into all 3 semantic electrical rules."""
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(
                    name="sem_elec",
                    defects=[
                        {"type": "power_trace_width", "width_mm": 0.20},
                        {"type": "critical_ref_gnd"},
                        {"type": "decoupling_distance"},
                    ],
                ),
            )
            payload = {
                "critical_nets": ["USB_DP"],
                "decoupling_pairs": {"C1": "U1"},
                "power_rail_min_width_mm": {"VCC": 0.50},
                "notes": ["host-agent 测试标注"],
            }
            sem_file = Path(tmp) / "semantic.json"
            sem_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            for sem_arg, stdin_txt in ((str(sem_file), None), ("-", json.dumps(payload, ensure_ascii=False))):
                proc = self._run_cli(
                    "check",
                    str(proj),
                    "--semantic",
                    sem_arg,
                    "--offline-supply",
                    "--no-doctor",
                    "--json",
                    stdin_text=stdin_txt,
                )
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)
                report = json.loads(proc.stdout)
                self.assertEqual(report["mode"], "host-agent")
                self.assertEqual(report["semantic_source"], "host-agent")
                self.assertFalse(report["semantic_degraded"])
                by_rule = {f["rule_id"]: f for f in report["findings"]}
                self.assertEqual(
                    set(by_rule.keys()),
                    {"ELEC_POWER_TRACE_WIDTH", "ELEC_CRITICAL_REF_GND", "ELEC_DECOUPLING_DISTANCE"},
                )
                self.assertEqual(by_rule["ELEC_POWER_TRACE_WIDTH"]["metadata"]["eval_source"], "host-agent")
                self.assertEqual(by_rule["ELEC_CRITICAL_REF_GND"]["metadata"]["source"], "host-agent")
                self.assertEqual(by_rule["ELEC_DECOUPLING_DISTANCE"]["metadata"]["source"], "host-agent")

    def test_p1_legitimate_empty_semantic_overrides_static_regex(self) -> None:
        """Valid empty `critical_nets: []` / `decoupling_pairs: {}` from host-agent must NOT fall back to static regex."""
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(name="empty_sem", defects=[{"type": "critical_ref_gnd"}]),
            )
            sem_file = Path(tmp) / "empty_sem.json"
            sem_file.write_text(
                json.dumps(
                    {
                        "critical_nets": [],
                        "decoupling_pairs": {},
                        "power_rail_min_width_mm": {},
                        "notes": ["低速信号板，无需参考地与去耦约束"],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proc = self._run_cli(
                "check",
                str(proj),
                "--semantic",
                str(sem_file),
                "--offline-supply",
                "--no-doctor",
                "--json",
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["semantic_source"], "host-agent")
            self.assertFalse(report["semantic_degraded"])
            self.assertNotIn("ELEC_CRITICAL_REF_GND", {f["rule_id"] for f in report["findings"]})

    def test_p1_topological_guardrails_and_invalidated_fallback(self) -> None:
        """Hallucinated/power nets, unpaired caps, and out-of-range widths are filtered; 100%-invalid fields fall back safely."""
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(name="guard_proj", defects=[{"type": "critical_ref_gnd"}]),
            )
            snap = load_project_snapshot(proj)
            # Partial valid + hallucinated fields
            ctx = validate_semantic_payload(
                {
                    "critical_nets": ["USB_DP", "GND", "VCC", "NONEXISTENT_CLK"],
                    "decoupling_pairs": {"C1": "U1", "R1": "U1", "C1_FAKE": "U1"},
                    "power_rail_min_width_mm": {"VCC": 0.45, "FAKE_RAIL": 0.5, "GND": 25.0},
                    "notes": [],
                },
                known_nets=set(snap.nets),
                known_designators={c.designator for c in snap.components},
                snapshot=snap,
                source="host-agent",
            )
            self.assertEqual(ctx.critical_nets, ["USB_DP"])
            self.assertEqual(ctx.decoupling_pairs, {"C1": "U1"})
            self.assertEqual(ctx.power_rail_min_width_mm, {"VCC": 0.45})
            self.assertEqual(ctx.dropped_count, 7)
            self.assertEqual(ctx.invalidated_fields, [])
            self.assertTrue(any("已过滤 7 项" in n for n in ctx.notes))

            # Pair sharing no non-GND net must be dropped
            ctx_no_share = validate_semantic_payload(
                {"critical_nets": ["FAKE_ONLY"], "decoupling_pairs": {"C1": "R1"}, "power_rail_min_width_mm": {"VCC": 99.0}},
                known_nets=set(snap.nets),
                known_designators={c.designator for c in snap.components},
                snapshot=BoardSnapshot(
                    project_path=Path("."),
                    components=[
                        ComponentInfo(id="c1", designator="C1", footprint="C0603", x_mm=0, y_mm=0),
                        ComponentInfo(id="r1", designator="R1", footprint="R0603", x_mm=5, y_mm=0),
                    ],
                    pads=[
                        PadInfo(id="p1", component_id="c1", designator="C1", pad_number="1", x_mm=0, y_mm=0, width_mm=0.5, height_mm=0.5, net_name="VCC"),
                        PadInfo(id="p2", component_id="c1", designator="C1", pad_number="2", x_mm=1, y_mm=0, width_mm=0.5, height_mm=0.5, net_name="GND"),
                        PadInfo(id="p3", component_id="r1", designator="R1", pad_number="1", x_mm=5, y_mm=0, width_mm=0.5, height_mm=0.5, net_name="SIG_A"),
                        PadInfo(id="p4", component_id="r1", designator="R1", pad_number="2", x_mm=6, y_mm=0, width_mm=0.5, height_mm=0.5, net_name="GND"),
                    ],
                    nets=["VCC", "GND", "SIG_A", "USB_DP"],
                ),
                source="host-agent",
            )
            self.assertEqual(ctx_no_share.decoupling_pairs, {})
            self.assertEqual(sorted(ctx_no_share.invalidated_fields), ["critical_nets", "decoupling_pairs", "power_rail_min_width_mm"])

            # Verify 100%-invalidated critical_nets falls back to static regex on `snap`
            engine = RuleEngine(load_rules_config(), supply_client=default_test_supply_client())
            invalid_crit_ctx = validate_semantic_payload(
                {"critical_nets": ["GND", "NO_SUCH_NET"], "decoupling_pairs": {}, "power_rail_min_width_mm": {}},
                known_nets=set(snap.nets),
                known_designators={c.designator for c in snap.components},
                snapshot=snap,
                source="host-agent",
            )
            rep = engine.run(snap, semantic=invalid_crit_ctx)
            self.assertTrue(rep.semantic_degraded)
            self.assertIn("ELEC_CRITICAL_REF_GND", {f.rule_id for f in rep.findings})
            md = format_check_report(rep)
            self.assertIn("语义降级提示:", md)
            self.assertIn("`ELEC_CRITICAL_REF_GND`", md)
            self.assertNotIn("`ELEC_DECOUPLING_DISTANCE`", md)
            self.assertNotIn("`ELEC_POWER_TRACE_WIDTH`", md)

    def test_p1_cli_error_contracts_and_env_key_priority(self) -> None:
        """Verify conflict errors, invalid JSON errors, and env API key yield to --semantic."""
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(Path(tmp), GoldenSpec(name="err_proj"))
            good_file = Path(tmp) / "good.json"
            good_file.write_text('{"critical_nets": [], "notes": []}', encoding="utf-8")
            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not json", encoding="utf-8")
            arr_json = Path(tmp) / "arr.json"
            arr_json.write_text("[1, 2, 3]", encoding="utf-8")

            for extra_flags in (
                ("--semantic", str(good_file), "--static-only"),
                ("--semantic", str(good_file), "--provider", "deepseek"),
                ("--semantic", str(good_file), "--base-url", "http://127.0.0.1:11434/v1"),
                ("--semantic", str(good_file), "--model", "qwen2.5:7b"),
                ("--semantic", str(Path(tmp) / "missing.json")),
                ("--semantic", str(bad_json)),
                ("--semantic", str(arr_json)),
            ):
                proc = self._run_cli("check", str(proj), *extra_flags, "--offline-supply", "--no-doctor")
                self.assertNotEqual(proc.returncode, 0, msg=f"Expected failure for {extra_flags}")
                self.assertNotIn("Traceback", proc.stderr)

            # Ambient env key + --semantic -> uses host-agent with priority note
            proc_env = self._run_cli(
                "check",
                str(proj),
                "--semantic",
                str(good_file),
                "--offline-supply",
                "--no-doctor",
                "--json",
                extra_env={"DEEPSEEK_API_KEY": "sk-dummy-test-key"},
                clear_provider_keys=False,
            )
            self.assertEqual(proc_env.returncode, 0, msg=proc_env.stderr)
            rep = json.loads(proc_env.stdout)
            self.assertEqual(rep["semantic_source"], "host-agent")
            self.assertTrue(any("已优先使用外部语义输入" in n for n in rep["semantic_context"]["notes"]))

    def test_p2_custom_base_url_and_model_without_api_key(self) -> None:
        """OpenAICompatClient with custom base_url works without api_key and omits Authorization header."""
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-should-not-leak"}, clear=False):
            client = OpenAICompatClient(
                base_url="http://127.0.0.1:11434/v1/",
                model="qwen2.5:7b",
                api_key="",
            )
            self.assertTrue(client.is_configured)
            self.assertEqual(client.base_url, "http://127.0.0.1:11434/v1")

            client_env = OpenAICompatClient(
                base_url="http://127.0.0.1:11434/v1",
                model="qwen2.5:7b",
            )
            self.assertEqual(client_env.api_key, os.environ.get("ZHUOMO_API_KEY", ""))

        captured: dict[str, object] = {}

        class _FakeResp:
            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def read(self) -> bytes:
                body = {"choices": [{"message": {"content": '{"critical_nets": []}'}}]}
                return json.dumps(body).encode("utf-8")

        def _fake_urlopen(req, timeout=60):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["payload"] = json.loads(req.data.decode("utf-8"))
            return _FakeResp()

        with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            res = client.chat_json("sys", "usr")
        self.assertEqual(res, {"critical_nets": []})
        self.assertEqual(captured["url"], "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(captured["payload"]["model"], "qwen2.5:7b")
        self.assertNotIn("authorization", captured["headers"])

    def test_p3_moonshot_temperature_and_provider_record_fields(self) -> None:
        """Moonshot kimi-k3 series requires temperature=1; other providers keep 0.1."""
        captured: dict[str, object] = {}

        class _FakeResp:
            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def read(self) -> bytes:
                body = {"choices": [{"message": {"content": '{"critical_nets": []}'}}]}
                return json.dumps(body).encode("utf-8")

        def _fake_urlopen(req, timeout=60):
            captured["payload"] = json.loads(req.data.decode("utf-8"))
            captured["timeout"] = timeout
            return _FakeResp()

        with mock.patch.dict(os.environ, {"MOONSHOT_API_KEY": "test-key"}, clear=False):
            client = OpenAICompatClient(provider_id="moonshot", model="kimi-k3.1-pro")
            with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                res = client.chat_json("sys", "usr")
        self.assertEqual(res, {"critical_nets": []})
        self.assertEqual(captured["payload"]["temperature"], 1.0)

        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-key"}, clear=False):
            client = OpenAICompatClient(provider_id="deepseek", model="deepseek-flash")
            with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                client.chat_json("sys", "usr")
        self.assertEqual(captured["payload"]["temperature"], 0.1)

        rec = verify_provider("deepseek", {}, dry_run=True, timeout_seconds=180)
        self.assertEqual(rec["timeout_seconds"], 180)
        self.assertEqual(rec["endpoint"], "https://api.deepseek.com/v1")


if __name__ == "__main__":
    unittest.main()
