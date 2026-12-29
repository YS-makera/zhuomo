"""Command-line interface for 琢磨 Zhuomo."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from zhuomo import __version__
from zhuomo.first_run import packaged_resource, start
from zhuomo.ai.nl_config import generate_nl_override
from zhuomo.ai.providers import PROVIDER_REGISTRY, OpenAICompatClient, ProviderError, list_providers_status, verify_provider
from zhuomo.ai.semantic import (
    annotate_circuit_with_ai,
    build_circuit_summary,
    build_static_semantic_context,
    load_semantic_input,
)
from zhuomo.eda.cli_bridge import LcedaCliBridge, LcedaCliError
from zhuomo.eda.eprj3_parser import load_project_snapshot
from zhuomo.fixer import guided
from zhuomo.fixer.engine import FixEngine
from zhuomo.reporting.formatter import format_check_report, format_fix_report
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.config import load_rules_config
from zhuomo.rules.supply_chain import LcscLookupClient


def _ensure_utf8_stdio() -> None:
    """在 Windows 管道重定向下强制 UTF-8 输入输出。

    Windows 下 stdout/stdin 连到管道时会退化成 cp936，父进程按 UTF-8 读写就会抛
    编解码错误（`zhuomo providers --json` 或 `zhuomo check --semantic -` 含中文时易触发）。
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        encoding = (getattr(stream, "encoding", "") or "").replace("-", "").lower()
        if encoding != "utf8":
            try:
                reconfigure(encoding="utf-8")
            except (LookupError, OSError):
                pass


def _find_open_session(bridge: LcedaCliBridge, project_dir: Path) -> str | None:
    """Reject stale editor state before checking on-disk changes."""
    sessions = bridge.list_sessions()
    target = project_dir.resolve()
    for s in sessions:
        sid = s.get("sessionId")
        raw_path = s.get("path")
        if not sid or not raw_path or s.get("status") != "alive":
            continue
        try:
            sp = Path(str(raw_path)).resolve()
        except OSError:
            continue
        if sp == target or sp.parent == target:
            return str(sid)
    return None


def _check_pcb(bridge: LcedaCliBridge, session_id: str, project_dir: Path) -> dict[str, Any]:
    """把选中的那块 PCB 在当前会话里打开，否则 DRC 没有画布订阅。"""
    from zhuomo.eda.eprj3_parser import parse_log_file, resolve_project_files

    _dir, pcb_file, _sch = resolve_project_files(project_dir)
    doc = parse_log_file(pcb_file).get_primary_doc("PCB") if pcb_file else None
    if not doc or not doc.uuid:
        raise LcedaCliError("无法确定待复检的 PCB")
    js = """
        const uuid = %s;
        const deadline = Date.now() + 20000;
        while (true) {
            const state = await eda.dmt_Project.getReadyState();
            if (state === "ready") {
                const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
                if (pcbs?.some(p => p.uuid === uuid)) break;
            }
            if (Date.now() >= deadline) return "目标 PCB 未就绪 (" + state + ")";
            await new Promise(resolve => setTimeout(resolve, 300));
        }
        const tab = await eda.dmt_EditorControl.openDocument(uuid);
        if (!tab || !await eda.dmt_EditorControl.waitForDocumentReady(tab, 20000))
            return "PCB 画布未就绪";
        const current = await eda.dmt_SelectControl.getCurrentDocumentInfo();
        if (current?.uuid !== uuid) return "活动图页与目标 PCB 不一致";
        return await eda.pcb_Drc.checkDetailed();
    """ % json.dumps(doc.uuid)
    result = bridge.invoke(session_id, js, timeout_ms=140000)
    if isinstance(result, str):
        raise LcedaCliError(f"无法激活目标 PCB: {result}")
    return bridge.validate_pcb_drc(result)


def _make_drc_runner(lceda_path: str | None) -> Any:
    bridge = LcedaCliBridge(executable=lceda_path)
    doc = bridge.doctor()
    if not doc.get("available") or not doc.get("connected"):
        return None

    def _run(project_dir: Path) -> dict[str, Any]:
        session_id = None
        opened_by_us = False
        try:
            session_id = _find_open_session(bridge, project_dir)
            if session_id is not None:
                raise LcedaCliError("请先保存并关闭目标工程，保留 EDA 客户端连接，以免旧画布覆盖磁盘修改")
            target = next(project_dir.glob("*.eprj3"), project_dir)
            session_id = bridge.open_project(target, headless=True)
            opened_by_us = True
            return _check_pcb(bridge, session_id, project_dir)
        except LcedaCliError as exc:
            return {"passed": False, "violationCount": -1, "error": str(exc)}
        finally:
            if session_id and opened_by_us:
                try:
                    bridge.close_session(session_id, destroy=True)
                except LcedaCliError:
                    pass

    return _run


def _parse_lcsc_pairs(items: list[str] | None) -> dict[str, str]:
    """把重复传入的 `位号=立创编号` 解析成映射，供 fix --confirm-lcsc 使用。"""
    pairs: dict[str, str] = {}
    for raw in items or []:
        text = (raw or "").strip()
        if not text:
            continue
        designator, sep, code = text.partition("=")
        designator, code = designator.strip(), code.strip().upper()
        if not sep or not designator or not code:
            raise SystemExit(f"--confirm-lcsc 需要 `位号=立创编号` 形式，例如 R5=C25744；收到: {text!r}")
        pairs[designator.upper()] = code
    return pairs


def _emit_env_preflight(lceda_path: str | None) -> None:
    """只读检查前的环境预检：结果写 stderr，绝不改变退出码。

    检查本身不依赖编辑器，因此连不上也继续跑；这里只把「DRC 联动不可用」提前讲清楚，
    避免用户跑完才发现需要开客户端。超时压到 4 秒，不让预检拖住只读命令。
    """
    try:
        doc = LcedaCliBridge(executable=lceda_path).doctor(timeout_seconds=4)
    except Exception:  # noqa: BLE001 - 预检失败绝不该打断正式检查
        return
    if doc.get("available") and doc.get("connected"):
        return
    reason = doc.get("error") or (
        "lceda-pro 已找到但未响应 doctor 探测" if doc.get("executable") else "未找到 lceda-pro.exe"
    )
    print(f"[预检] 嘉立创 EDA 未连接（{reason}）。只读检查继续；如需 DRC 联动请先启动客户端。", file=sys.stderr)


def _skill_status() -> dict[str, str]:
    """Compare managed Skill copies without updating user files."""
    source = _locate_skill_file()
    statuses = {}
    for host in ("agents", "claude"):
        path = Path.home() / f".{host}/skills/zhuomo/SKILL.md"
        try:
            if not source:
                status = "unavailable"
            elif not path.is_file():
                status = "missing"
            elif path.read_text(encoding="utf-8-sig") == source.read_text(encoding="utf-8-sig"):
                status = "current"
            else:
                status = "outdated"
        except (OSError, UnicodeError):
            status = "unreadable"
        statuses[host] = status
    return statuses


def _cmd_doctor(args: argparse.Namespace) -> int:
    bridge = LcedaCliBridge(executable=args.lceda_path)
    eda_status = bridge.doctor()
    deps = {
        "python": sys.version.split()[0],
        "yaml": importlib.util.find_spec("yaml") is not None,
        "shapely": importlib.util.find_spec("shapely") is not None,
    }
    providers = list_providers_status()
    payload = {
        "zhuomo_version": __version__,
        "platform": sys.platform,
        "dependencies": deps,
        "lceda_pro": eda_status,
        "providers_configured": [p["id"] for p in providers if p["configured"]],
        "providers_total": len(providers),
        "skills": _skill_status(),
    }

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"琢磨 Zhuomo v{__version__} 环境诊断")
        print(f"- Python: {deps['python']} | PyYAML: {deps['yaml']} | Shapely: {deps['shapely']}")
        print(f"- lceda-pro.exe: {eda_status.get('executable') or '未找到'}")
        print(f"- 端点状态: available={eda_status.get('available')}, connected={eda_status.get('connected')}, endpoint={eda_status.get('endpoint')}")
        if eda_status.get("error"):
            print(f"- 提示: {eda_status['error']}")
        for host, status in payload["skills"].items():
            print(f"- Skill ~/.{host}/skills/zhuomo: {status}")
        cfg_list = payload["providers_configured"]
        print(f"- 已配置模型厂商 ({len(cfg_list)}/{len(providers)}): {', '.join(cfg_list) if cfg_list else '暂无（将使用静态规则）'}")
    return 0


def _load_snapshot_checked(project: str | Path) -> Any:
    """载入工程快照，并把「路径不存在 / 不是 .eprj3 / 空板」变成可读错误而非 Python 堆栈。

    这层存在的理由：陌生人第一次用最常见的失败是路径给错或指向空目录，
    而空目录过去会一路跑到底并输出「未发现问题」——比报错更危险，等于给假结论。
    """
    project_path = Path(project)
    if not project_path.exists():
        raise SystemExit(f"工程路径不存在: {project_path}\n  请传入 .eprj3 工程根目录或 .eprj3 文件本身。")
    try:
        snapshot = load_project_snapshot(project_path)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - 任何解析异常都转成可读提示
        raise SystemExit(
            f"解析工程失败: {project_path}\n  {type(exc).__name__}: {exc}"
        ) from exc

    if snapshot.pcb_file is None:
        raise SystemExit(
            f"未能定位 PCB 源文件（期望 {project_path}\\pcb\\*.epcb2）。\n"
            f"  请确认传入的是 .eprj3 工程根目录；若工程只有原理图，本工具的投板检查无法进行。"
        )

    primitives = (
        len(snapshot.components)
        + len(snapshot.pads)
        + len(snapshot.tracks)
        + len(snapshot.vias)
        + len(snapshot.outlines)
        + len(snapshot.silkscreens)
    )
    if primitives == 0:
        raise SystemExit(
            f"解析成功但读不到任何图元（器件/焊盘/走线/过孔/板框均为 0），这不是可检查的板子: {project_path}\n"
            f"  已解析 PCB 文件: {snapshot.pcb_file}\n"
            f"  如果工程确实还没画完，请先在嘉立创 EDA 里完成布局布线再检查。"
        )
    return snapshot


def _cmd_summary(args: argparse.Namespace) -> int:
    if args.all_pins and not args.json:
        raise SystemExit("--all-pins 需要 --json")
    snapshot = _load_snapshot_checked(args.project)
    try:
        summary = build_circuit_summary(snapshot, max_components=args.max_components,
                                        offset=args.offset, all_pins=args.all_pins)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    summary["source"] = snapshot.source
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    lines = [
        "# 琢磨 Zhuomo 电路摘要",
        f"- 层数: {summary['layer_count']} | 网络数: {len(summary['nets'])} | 器件总数: {summary['total_components']}"
        f" (offset: {summary.get('offset', 0)}, 输出: {len(summary['components'])}, truncated={summary['truncated']},"
        f" next_offset={summary.get('next_offset')})",
        f"- 网络列表: {', '.join(summary['nets']) if summary['nets'] else '无'}",
        "",
        "提示：请加 `--json` 获取完整结构化摘要，供 `zhuomo check --semantic` 使用。",
    ]
    print("\n".join(lines))
    return 0


def _cmd_path(args: argparse.Namespace) -> int:
    from zhuomo.eda.route import measure_path

    result = measure_path(_load_snapshot_checked(args.project), args.start, args.end, args.layer)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(result["scope"])
        if result["ok"]:
            print(f"{args.start} → {args.end} · {result['net']} · 层 {args.layer} · "
                  f"直线 {result['direct_mm']} mm · 路径 {result['length_mm']} mm")
            for seg in result["segments"]:
                print(f"- {seg['id']} · 长 {seg['length_mm']} mm · 宽 {seg['width_mm']:g} mm")
        else:
            print(f"待核 · {result['reason']}")
    return 0 if result["ok"] else 1


def _cmd_check(args: argparse.Namespace) -> int:
    from zhuomo.width_review import prepare_width_review

    if args.quick:
        if args.html is not None or args.output is not None:
            raise SystemExit("--quick 自动生成 HTML 和 JSON，请移除 --html、--output。"
                             "指定位置只需 --report-dir <工程外可写父目录>。")
        if any(v is not None for v in (args.provider, args.base_url, args.model, args.timeout,
                                      args.review, args.rules)):
            raise SystemExit("--quick 仅使用本地规则或宿主语义，输出到全新目录。请用 --report-dir 指定父目录。")
        if args.semantic is not None and not args.expect_source:
            raise SystemExit("快速复检需用 --expect-source 传入首次报告的 source.sha256")
        args.no_doctor = args.offline_supply = True
        if args.semantic is None:
            args.static_only = True
        from zhuomo.quick import progress
        progress("离线检查工程")
    elif args.preview or args.report_dir:
        raise SystemExit("--preview 和 --report-dir 需要配合 --quick")
    if args.review is not None:
        if not args.review or (args.semantic is None and not args.static_only):
            raise SystemExit("--review 需配合原 --semantic 文件或 --static-only，不能重新请求模型")
        if args.provider or args.base_url or args.model:
            raise SystemExit("--review 不接受在线模型参数")
        # 复核不发起新的模型、查料或本机 EDA 请求。
        args.offline_supply = args.no_doctor = True

    inputs = [Path(f).resolve() for f in (args.semantic, args.review, args.config) if f and f != "-"]
    for filename in (args.output, args.html):
        if filename:
            path = Path(filename).resolve()
            if args.review and path.exists():
                raise SystemExit("复检输出文件已存在，请另选文件名以保留原报告")
            if (path.suffix.lower() in {".eprj3", ".epcb2", ".esch2", ".epro2", ".eprj2", ".epru", ".ecfg", ".epan2"} or path in inputs
                    or (path.exists() and path.stat().st_nlink > 1)):
                raise SystemExit("输出路径不得覆盖工程文件、输入文件或多重硬链接")

    if args.timeout is not None:
        if args.timeout < 1:
            print("--timeout 必须为正整数（秒）", file=sys.stderr)
            return 2
        if args.static_only or args.semantic is not None:
            print("--timeout 仅用于模型接口，不能与 --static-only 或 --semantic 同用", file=sys.stderr)
            return 2
    semantic_arg = getattr(args, "semantic", None)
    base_url = getattr(args, "base_url", None)
    model = getattr(args, "model", None)
    if semantic_arg is not None:
        conflicts: list[str] = []
        if args.static_only:
            conflicts.append("--static-only")
        if args.provider:
            conflicts.append("--provider")
        if base_url:
            conflicts.append("--base-url")
        if model:
            conflicts.append("--model")
        if conflicts:
            raise SystemExit(f"参数冲突：--semantic 不能与 {', '.join(conflicts)} 同时使用。")

    cfg = load_rules_config(override_path=args.config)
    snapshot = _load_snapshot_checked(args.project)
    if args.expect_source is not None:
        from zhuomo.quick import check_binding
        check_binding(snapshot, args.expect_source)
    supply_client = LcscLookupClient(enable_network=not args.offline_supply)

    if not getattr(args, "no_doctor", False):
        _emit_env_preflight(getattr(args, "lceda_path", None))

    client: OpenAICompatClient | None = None
    raw_semantic = None
    if semantic_arg is not None:
        try:
            semantic, raw_semantic = load_semantic_input(semantic_arg, snapshot)
        except (ValueError, OSError) as exc:
            raise SystemExit(f"加载 --semantic 失败: {exc}") from exc
        if any(p["configured"] for p in list_providers_status()):
            semantic.notes.append("已优先使用外部语义输入（host-agent），忽略环境变量密钥")
    elif args.static_only:
        semantic = build_static_semantic_context(
            snapshot,
            cfg,
            reason="已显式指定 --static-only，跳过大模型语义标注",
        )
    else:
        use_ai = bool(args.provider or base_url or model or cfg.get("ai", {}).get("enabled_by_default", True))
        if use_ai:
            try:
                client = OpenAICompatClient(
                    provider_id=args.provider,
                    model=model,
                    base_url=base_url,
                    timeout_seconds=args.timeout if args.timeout is not None else 60,
                )
            except ProviderError as exc:
                raise SystemExit(f"模型配置错误: {exc}") from exc
        semantic = annotate_circuit_with_ai(snapshot, cfg, client=client)

    only_rules = set(args.rules) if args.rules else None
    try:
        review = prepare_width_review(snapshot, cfg, semantic, only_rules, raw_semantic=raw_semantic,
                                      static_only=args.static_only, review_path=args.review, client=client)
    except (OSError, ValueError, RecursionError) as exc:
        raise SystemExit(f"线宽复核失败: {exc}") from exc
    if review and args.review:
        semantic.reviewed_widths_mm = {n["net"]: n["effective_mm"] for n in review["networks"]
                                       if n["action"] != "pending"}
    engine = RuleEngine(cfg, supply_client=supply_client)
    report = engine.run(snapshot, semantic=semantic, only_rules=only_rules)
    report.width_review = review
    if report.semantic_degraded and not args.static_only:
        print(f"语义降级提示: {report.semantic_degraded_reason}", file=sys.stderr)
    baseline = None
    if semantic.is_model_driven:
        electrical = {r.rule_id for r in engine.rules if r.category == "electrical"}
        # 只跑被选中的电气规则；一条电气规则都没选中时不生成 baseline，
        # 否则报告会显示「电气对照　仅语义 0　仅静态 0」这种没有意义的空对照
        selected_electrical = electrical if only_rules is None else electrical & only_rules
        if selected_electrical:
            baseline = engine.run(snapshot, semantic=build_static_semantic_context(snapshot, cfg),
                                  only_rules=selected_electrical)
    if baseline is not None:
        for finding, state in report.compared_findings(baseline):
            if state in ("仅静态", "仅语义", "仅复核"):
                report.review_items.append(f"{state} · {finding.rule_id} · {finding.message}")
    if args.quick:
        from zhuomo.quick import publish
        try:
            return publish(snapshot, report, baseline, cfg, supply_client, args)
        except (ValueError, OSError) as exc:
            raise SystemExit(f"首检失败，未修改工程。{exc}") from exc

    def write_report(path: Path, content: str) -> None:
        try:
            with path.open("x" if args.review else "w", encoding="utf-8") as stream:
                stream.write(content)
        except OSError as exc:
            raise SystemExit(f"无法写入检查报告: {exc}") from exc

    if args.html:
        from zhuomo.reporting.html_report import render_html

        target = Path(args.html)
        if target.suffix.lower() != ".html" or (args.output and Path(args.output).resolve() == target.resolve()):
            raise SystemExit("--html 请指定独立的 .html 文件")
        write_report(target, render_html(snapshot, report, baseline, args.offline_supply,
                                         static_only=args.static_only))
    rendered = format_check_report(report, as_json=args.json)

    if args.output:
        write_report(Path(args.output), rendered)
    print(rendered)
    return 0


def _cmd_fix(args: argparse.Namespace) -> int:
    cfg = load_rules_config(override_path=args.config)
    if Path(args.project).suffix.lower() == ".epro2":
        raise SystemExit("导出包只读，请在官方客户端将原工程另存为 .eprj3 再预览修复。")
    original = _load_snapshot_checked(args.project)
    only_rules = set(args.rules) if args.rules else None
    try:
        selection = guided.read_selection(args.selection, original.source["sha256"]) if args.selection else None
    except (OSError, ValueError, RecursionError) as exc:
        raise SystemExit(f"选择文件不可用。{exc}") from exc
    if original.source["issues"]:
        if selection is not None and only_rules is None:
            only_rules = {guided.SILK}
        if guided.isolated_outline(original) is None or only_rules != {guided.SILK}:
            raise SystemExit("工程完整性待核，已阻止修复。" + "；".join(original.source["issues"]))
        if args.apply and (selection is None or args.no_drc):
            raise SystemExit("原理图连接待核。丝印写入需要 --selection 和原生 DRC。")
    if args.expect_source is not None:
        from zhuomo.quick import check_binding
        check_binding(original, args.expect_source)
    supply_client = LcscLookupClient(enable_network=not args.offline_supply)
    drc_runner = None if (args.no_drc or not args.apply) else _make_drc_runner(args.lceda_path)

    if args.apply and not args.no_drc and drc_runner is None:
        raise SystemExit("原生 DRC 未连接，已阻止写入。连接 EDA 或明确指定 --no-drc 仅做内置复检。")
    confirmed_lcsc = _parse_lcsc_pairs(getattr(args, "confirm_lcsc", None))
    fixer = FixEngine(cfg, supply_client=supply_client, drc_runner=drc_runner)

    if args.open_progress and not (args.apply and args.html):
        raise SystemExit("--open-progress 需要 --apply 和独立的 --html 报告")
    target = Path(args.html) if args.html else None
    if target:
        if target.suffix.lower() != ".html" or (args.fix_log and Path(args.fix_log).resolve() == target.resolve()):
            raise SystemExit("--html 需要独立的新 .html 文件")
        try:
            target.touch(exist_ok=False)
        except OSError as exc:
            raise SystemExit(f"无法新建修复报告，尚未执行修复 {exc}") from exc

    from contextlib import nullcontext
    from zhuomo.reporting.progress import FixProgress
    from zhuomo.fixer.engine import _replace_bytes

    with (FixProgress(target, args.open_progress) if args.apply else nullcontext()) as live:
        report = fixer.run(args.project, apply=args.apply, only_rules=only_rules,
                           confirmed_lcsc=confirmed_lcsc or None, fix_log_path=args.fix_log,
                           expected_source=original.source["sha256"], selection=selection,
                           progress=live.update if live else None)
        if target:
            from zhuomo.reporting.fix_view import render_fix
            try:
                html = render_fix(original, report, elapsed=live.elapsed if live else None)
                _replace_bytes(target, html.encode("utf-8"))
            except (OSError, ValueError) as exc:
                print(format_fix_report(report, as_json=args.json))
                raise SystemExit(f"修复流程已结束，HTML 输出失败，请核对修复结果 {exc}") from exc
    if live:
        live.finish(report)
    rendered = format_fix_report(report, as_json=args.json)
    print(rendered)
    return 1 if report.rollback_reason else 0


def _cmd_undo(args: argparse.Namespace) -> int:
    from zhuomo.fixer.undo import undo
    try:
        result = undo(args.project, apply=args.apply, expected=args.expect_source, fix_log=args.fix_log)
    except (ValueError, OSError, RecursionError) as exc:
        raise SystemExit(f"撤销失败。{exc}") from exc
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("已撤销" if args.apply else "撤销预览 · 未写入", result["pcb"], result["removed_bytes"], "字节")
        if not args.apply:
            print("确认后追加 --apply --expect-source", result["source_sha256"])
    return 0


def _cmd_nl_config(args: argparse.Namespace) -> int:
    try:
        client = OpenAICompatClient(
            provider_id=args.provider,
            model=getattr(args, "model", None),
            base_url=getattr(args, "base_url", None),
        )
    except ProviderError:
        client = None
    override = generate_nl_override(args.instruction, client=client)
    if args.json:
        rendered = json.dumps(override, indent=2, ensure_ascii=False)
    else:
        rendered = yaml.safe_dump(override, sort_keys=False, allow_unicode=True)

    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0


def _cmd_providers(args: argparse.Namespace) -> int:
    statuses = list_providers_status()
    if args.provider:
        statuses = [row for row in statuses if row["id"] == args.provider]
    if args.model and not args.provider:
        print("--model 须指定单一 --provider", file=sys.stderr)
        return 2
    if args.timeout < 1:
        print("--timeout 必须为正整数（秒）", file=sys.stderr)
        return 2
    if not args.verify and (args.model or args.benchmark or args.dry_run or args.replay is not None
                            or args.timeout != 60):
        print("预检、模型选择、任务核对和自定义超时须指定 --verify 工程", file=sys.stderr)
        return 2
    if args.verify:
        replay = None
        if args.replay is not None:
            if args.provider or not args.benchmark:
                print("--replay 须指定 --benchmark 且不能指定厂商", file=sys.stderr)
                return 2
            try:
                replay = json.loads(Path(args.replay).read_text(encoding="utf-8-sig"))
                if not isinstance(replay, dict):
                    raise ValueError("需要语义 JSON 对象")
            except (OSError, ValueError) as exc:
                print(f"无法加载回放文件 {exc}", file=sys.stderr)
                return 2
        snapshot = load_project_snapshot(args.verify)
        summary = build_circuit_summary(snapshot)
        if replay is not None:
            results = [verify_provider(None, summary, task=args.benchmark, replay=replay)]
        else:
            out_dir = Path("reports") / "provider_verification"
            results = [
                verify_provider(row["id"], summary, output_dir=out_dir,
                                model=args.model if args.provider else row["default_model"],
                                task=args.benchmark, dry_run=args.dry_run,
                                timeout_seconds=args.timeout)
                for row in statuses
            ]
        if args.json:
            print(json.dumps(results, indent=2, ensure_ascii=False))
        else:
            print("| 厂商 | 请求模型 | 返回模型 | 配置 | 传输 | 字段 | 任务 | 说明 |")
            print("| --- | --- | --- | --- | --- | --- | --- | --- |")
            for r in results:
                task = r.get("task")
                checks = task["checks"] if task else {}
                score = f"{sum(checks.values())}/{len(checks)}" if checks else "—"
                label = r.get("error") or ("仅预检" if args.dry_run else r["scope"])
                if r["mode"] == "replay":
                    label = "仅回放，" + label
                transport = "—" if r["mode"] != "live" or not r["configured"] else str(r["transport_ok"])
                fields = str(r["validation_ok"]) if "validation" in r else "—"
                print(f"| {r['display_name']} | {r['model'] or '—'} | {r['returned_model'] or '—'} "
                      f"| {r['configured']} | {transport} | {fields} | {score} | {label} |")
            for r in results:
                if r.get("saved_to"):
                    print(f"- {r['saved_to']}")
        if args.dry_run or replay is not None:
            return int(any("error" in row for row in results))
        return 0 if any(r["ok"] for r in results) else 1

    if args.json:
        print(json.dumps(statuses, indent=2, ensure_ascii=False))
    else:
        print("| Provider ID | 厂商 | 环境变量 | 默认模型 | 已配置 |")
        print("| --- | --- | --- | --- | --- |")
        for row in statuses:
            flag = "是" if row["configured"] else "否"
            print(f"| `{row['id']}` | {row['display_name']} | `{row['env_var']}` | `{row['default_model']}` | {flag} |")
    return 0


SKILL_DIR_NAME = "zhuomo"


def _locate_skill_file() -> Path | None:
    """定位打包好的 SKILL.md：先找仓库内，再找 pip data-files。"""
    bundled = packaged_resource("skill/SKILL.md")
    if bundled:
        return bundled
    candidates = [
        Path(__file__).resolve().parents[2] / "skill" / "SKILL.md",
        Path(sys.prefix) / "share" / "zhuomo" / "skill" / "SKILL.md",
        Path(sys.base_prefix) / "share" / "zhuomo" / "skill" / "SKILL.md",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _cmd_skill_install(args: argparse.Namespace) -> int:
    src = _locate_skill_file()
    if src is None:
        print(
            "找不到 skill/SKILL.md：请在仓库内运行，或先用 pip/pipx 正常安装 zhuomo 再试。",
            file=sys.stderr,
        )
        return 2
    target_dir = Path(args.target).expanduser() if args.target else (Path.home() / ".claude" / "skills" / SKILL_DIR_NAME)
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / "SKILL.md"
    dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    if args.json:
        print(json.dumps({"installed": str(dest), "source": str(src)}, ensure_ascii=False, indent=2))
    else:
        print(f"已安装 Agent Skill: {dest}")
        print(f"来源: {src}")
        print("下一步：重启宿主 Agent 或新开会话让它加载该 Skill；也可用 --target 装到别的 skills 目录。")
    return 0


def _cmd_skill_show(args: argparse.Namespace) -> int:
    src = _locate_skill_file()
    if src is None:
        print("找不到 skill/SKILL.md", file=sys.stderr)
        return 2
    print(src.read_text(encoding="utf-8"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zhuomo",
        description="琢磨 Zhuomo — EasyEDA Pro (.eprj3) 投板前检查与安全局部自动修复工具",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    first = sub.add_parser("start", help="首次体验，离线检查样板或本地工程")
    actions = first.add_mutually_exclusive_group(required=True)
    actions.add_argument("--demo", action="store_true", help="生成合成示例并运行静态检查")
    actions.add_argument("--project", type=Path, help="只读检查实际工程")
    actions.add_argument("--install", choices=["codex", "claude"], help="Windows 单文件版安装到当前用户")
    first.add_argument("--output-dir", type=Path, help="报告存放目录，每次新建子目录")
    first.set_defaults(func=start)

    p_doc = sub.add_parser("doctor", help="检查 lceda-pro CLI 端点、Python 依赖及模型密钥")
    p_doc.add_argument("--lceda-path", default=None, help="显式指定 lceda-pro.exe 路径")
    p_doc.add_argument("--json", action="store_true", help="输出 JSON")
    p_doc.set_defaults(func=_cmd_doctor)

    p_sum = sub.add_parser("summary", help="导出精简电路摘要（供宿主 Agent 零配置生成语义标注）")
    p_sum.add_argument("project", help="工程目录、.eprj3、.epcb2 或可读 .epro2")
    p_sum.add_argument("--max-components", type=int, default=None, help="默认导出全部器件，指定上限仅供预览，优先保留 U*/C*")
    p_sum.add_argument("--json", action="store_true", help="输出 JSON")
    p_sum.add_argument("--offset", type=int, default=0, help="按器件偏移分页，从 0 开始")
    p_sum.add_argument("--all-pins", action="store_true", help="JSON 包含空网焊盘、原理图 NC 证据与整板拓扑复核提示")
    p_sum.set_defaults(func=_cmd_summary)

    p_path = sub.add_parser("path", help="只读测量两焊盘之间的同层直线段路径")
    p_path.add_argument("project", help="工程目录、.eprj3、.epcb2 或可读 .epro2")
    p_path.add_argument("start", help="起点 位号.脚号，如 C3.1")
    p_path.add_argument("end", help="终点 位号.脚号，如 U2.8")
    p_path.add_argument("--layer", type=int, default=1, help="铜层 ID，默认 1 顶层")
    p_path.add_argument("--json", action="store_true", help="输出 JSON")
    p_path.set_defaults(func=_cmd_path)

    p_chk = sub.add_parser("check", help="只读运行 14 条投板前检查规则")
    p_chk.add_argument("project", help="工程目录、.eprj3、.epcb2 或可读 .epro2")
    p_chk.add_argument("--config", default=None, help="自定义 YAML 规则覆盖文件")
    p_chk.add_argument("--static-only", action="store_true", help="仅使用纯静态规则，不调用 AI 语义标注")
    p_chk.add_argument("--semantic", default=None, metavar="FILE_OR_DASH", help="传入外部语义标注 JSON 文件路径或 '-' 从 stdin 读取（host-agent 零配置模式）")
    p_chk.add_argument("--offline-supply", action="store_true", help="跳过在线立创商城库存查询")
    p_chk.add_argument("--review", metavar="FILE", help="用离线复核决定重算线宽，须保留原 --semantic 或 --static-only")
    p_chk.add_argument("--provider", default=None, help="指定 AI 模型厂商 ID")
    p_chk.add_argument("--base-url", default=None, help="自定义 OpenAI 兼容端点 Base URL，如 http://127.0.0.1:11434/v1")
    p_chk.add_argument("--model", default=None, help="覆盖默认模型名称")
    p_chk.add_argument("--timeout", type=int, metavar="SECONDS",
                       help="模型接口读超时（正整数秒，默认 60），仅用于在线语义标注")
    p_chk.add_argument("--rules", nargs="*", default=None, help="只运行指定规则 ID")
    p_chk.add_argument("--html", metavar="FILE", help="另存离线交互板图与电气告警对照报告")
    p_chk.add_argument("--json", action="store_true", help="输出 JSON")
    p_chk.add_argument("--output", default=None, help="保存报告至文件")
    p_chk.add_argument("--lceda-path", default=None, help="显式指定 lceda-pro.exe 路径（用于环境预检）")
    p_chk.add_argument("--no-doctor", action="store_true", help="跳过执行前的 lceda-pro 环境预检")
    p_chk.add_argument("--quick", action="store_true", help="离线首检，生成板图、分组清单与全引脚摘要")
    p_chk.add_argument("--report-dir", type=Path, help="首检输出的工程外父目录，默认优先使用工作区 reports/zhuomo，每次新建子目录")
    p_chk.add_argument("--preview", action="store_true", help="同时预览局部修复，不写原件")
    p_chk.add_argument("--expect-source", help="绑定首检 source.sha256，工程变化则停止")
    p_chk.set_defaults(func=_cmd_check)

    p_fix = sub.add_parser("fix", help="安全局部修复（默认只输出 diff 预览，传 --apply 才落盘）")
    p_fix.add_argument("--expect-source", help="绑定首检 source.sha256，工程变化则停止")
    p_fix.add_argument("project", help="可写工程目录、.eprj3 或 .epcb2")
    p_fix.add_argument("--apply", action="store_true", help="确认落盘写入工程（默认仅预览）")
    p_fix.add_argument("--config", default=None, help="自定义 YAML 规则覆盖文件")
    p_fix.add_argument("--rules", nargs="*", default=None, help="只修复指定规则 ID")
    p_fix.add_argument("--fix-log", default=None, help="fix_log.json 输出路径")
    p_fix.add_argument("--no-drc", action="store_true", help="跳过外部 lceda-pro DRC 复跑，仅使用内置复检")
    p_fix.add_argument("--offline-supply", action="store_true", help="跳过在线立创商城查询")
    p_fix.add_argument("--lceda-path", default=None, help="显式指定 lceda-pro.exe 路径")
    p_fix.add_argument(
        "--confirm-lcsc",
        action="append",
        metavar="位号=编号",
        help="人工确认的立创编号补填，可重复传入，如 --confirm-lcsc R5=C25744",
    )
    p_fix.add_argument("--json", action="store_true", help="输出 JSON")
    p_fix.add_argument("--html", help="新建独立的修复前后对比 .html，默认仅预览")
    p_fix.add_argument("--selection", type=Path, help="只处理预览页导出的所选操作 JSON")
    p_fix.add_argument("--open-progress", action="store_true", help="写入时打开本地进度页，结束后显示 --html 报告")
    p_fix.set_defaults(func=_cmd_fix)

    p_undo = sub.add_parser("undo", help="预览撤销最近一次可验证的修复，仅恢复目标 PCB")
    p_undo.add_argument("project")
    p_undo.add_argument("--apply", action="store_true", help="确认撤销，需绑定预览版本")
    p_undo.add_argument("--expect-source", help="撤销预览返回的 source_sha256")
    p_undo.add_argument("--fix-log", help="指定修复时生成的日志")
    p_undo.add_argument("--json", action="store_true")
    p_undo.set_defaults(func=_cmd_undo)

    p_nl = sub.add_parser("nl-config", help="将自然语言工艺要求转为 YAML 规则覆盖配置")
    p_nl.add_argument("instruction", help="自然语言要求，如 '四层板，过孔离板边 0.4mm'")
    p_nl.add_argument("--output", default=None, help="输出 YAML 文件路径")
    p_nl.add_argument("--provider", default=None, help="指定 AI 模型厂商 ID")
    p_nl.add_argument("--base-url", default=None, help="自定义 OpenAI 兼容端点 Base URL")
    p_nl.add_argument("--model", default=None, help="覆盖默认模型名称")
    p_nl.add_argument("--json", action="store_true", help="输出 JSON")
    p_nl.set_defaults(func=_cmd_nl_config)

    p_prov = sub.add_parser("providers", help="查看 6 家模型厂商配置并在同一工程上执行兼容性实测")
    p_prov.add_argument("--verify", default=None, help="指定一个工程路径，跨已配置厂商运行验证并保存记录")
    p_prov.add_argument("--provider", choices=sorted(PROVIDER_REGISTRY), help="仅检查指定厂商")
    p_prov.add_argument("--model", help="为指定厂商选择请求模型")
    p_prov.add_argument("--benchmark", choices=["555"], help="校验固定 555 摘要并对照预标注任务")
    p_prov.add_argument("--timeout", type=int, default=60,
                        help="单次模型请求读超时秒数（默认 60；思考型模型可设 180）")
    modes = p_prov.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true", help="仅预检输入与配置，不联网、不留实测记录")
    modes.add_argument("--replay", help="离线核对语义 JSON，不能计入厂商实测")
    p_prov.add_argument("--json", action="store_true", help="输出 JSON")
    p_prov.set_defaults(func=_cmd_providers)

    p_skill = sub.add_parser("skill", help="Agent Skill 安装 / 查看（配合宿主 Agent 直接使用）")
    skill_sub = p_skill.add_subparsers(dest="skill_command", required=True)
    p_si = skill_sub.add_parser("install", help="把 SKILL.md 安装到宿主 Agent 的 skills 目录")
    p_si.add_argument("--target", default=None, help="目标目录，默认 ~/.claude/skills/zhuomo")
    p_si.add_argument("--json", action="store_true", help="输出 JSON")
    p_si.set_defaults(func=_cmd_skill_install)
    p_ss = skill_sub.add_parser("show", help="打印内置 SKILL.md 内容")
    p_ss.set_defaults(func=_cmd_skill_show)

    return parser


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
