"""First-run actions shared by the Windows launcher and the CLI."""
from __future__ import annotations

import io
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

from zhuomo.eda.eprj3_parser import format_log_line
from zhuomo.models import mm_to_mil
from zhuomo.report_output import fresh_folder, local_reports


def packaged_resource(name: str) -> Path | None:
    """Frozen builds must not resolve their resources from the working directory."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "share" / "zhuomo" / name
    return None


def install_windows(source: Path, skill: Path, host: str, home: Path, local: Path) -> dict:
    """Install immutable copies per user. Never replace an existing installation."""
    folder = {"codex": ".agents", "claude": ".claude"}[host]
    exe = local / "Zhuomo/bin/zhuomo.exe"
    guide = home / folder / "skills/zhuomo/SKILL.md"
    new = []
    for target, content in ((exe, source.read_bytes()), (guide, skill.read_bytes())):
        if target.is_symlink() or target.exists():
            if target.is_symlink() or not target.is_file() or target.read_bytes() != content:
                raise FileExistsError(f"已保留原文件，请先备份并移走旧版后重试。\n{target}")
        else:
            new.append((target, content))
    created = []
    try:
        for target, content in new:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                created.append(target)
                stream.write(content)
    except OSError:
        for target in reversed(created):
            target.unlink(missing_ok=True)
        raise
    return dict(executable=str(exe), skill=str(guide), changed=bool(new))


def install_host(host: str) -> dict:
    skill = packaged_resource("skill/SKILL.md")
    if skill is None or sys.platform != "win32" or not os.environ.get("LOCALAPPDATA"):
        raise ValueError("此入口需要 Windows 单文件版。源码或 pip 安装请用 zhuomo skill install。")
    return install_windows(Path(sys.executable), skill, host, Path.home(), Path(os.environ["LOCALAPPDATA"]))


def sample(folder: Path) -> Path:
    """Generate a small, synthetic routed fixture; no third-party design files."""
    project = folder / "琢磨练习板（合成示例）"
    project.mkdir()
    rows = []

    def add(kind, uid, **body):
        rows.append(format_log_line(kind, uid, len(rows) + 1, body))

    mm = mm_to_mil
    add("DOCHEAD", "chip", docType="DEVICE", uuid="chip")
    add("META", "chip-info", attributes={"Symbol": "pins"})
    add("DOCHEAD", "pins", docType="SYMBOL", uuid="pins")
    for i, name in enumerate(("VCC", "GND", "OUT"), 1):
        add("PIN", f"p{i}", partId="A")
        add("ATTR", f"name{i}", parentId=f"p{i}", partId="A", key="Pin Name", value=name)
        add("ATTR", f"num{i}", parentId=f"p{i}", partId="A", key="Pin Number", value=str(i))
    # Deliberate same-net resistor for the offline evidence walkthrough.
    add("DOCHEAD", "res", docType="DEVICE", uuid="res")
    add("META", "res-info", attributes={"Value": "10K"})
    add("DOCHEAD", "demo", docType="PCB", uuid="demo")
    add("ATTR", "res-device", parentId="R1", key="Device", value="res")
    add("ATTR", "chip-ref", parentId="U1", key="Device", value="chip")
    add("META", "meta", title="Zhuomo demo")
    for layer in (1, 2):
        add("LAYER_PHYS", str(layer), layerId=layer, name=f"Layer{layer}")
    for net in ("VCC", "GND", "OUT"):
        add("NET", json.dumps(["NET", net]), name=net)

    def route(prefix, net, width, points, layer=1):
        for i, ((x, y), (u, v)) in enumerate(zip(points, points[1:])):
            add("LINE", f"{prefix}-{i+1}", netName=net, layerId=layer, width=mm(width),
                startX=mm(x), startY=mm(y), endX=mm(u), endY=mm(v))

    route("edge", "", .10, [(0, 0), (36, 0), (36, 20), (0, 20), (0, 0)], 11)
    for ref, x, y, part, pads in [
        ("U1", 24, 10, "C12345", [(22, 12, "VCC"), (22, 8, "GND"), (26, 12, "OUT")]),
        ("C1", 12, 10, "C14663", [(12, 12, "VCC"), (12, 8, "GND")]),
        ("J1", 4, 10, "C23456", [(4, 12, "VCC"), (4, 8, "GND")]),
        ("R1", 17, 4, "C45678", [(16, 4, "GND"), (18, 4, "GND")]),
        ("J2", 32, 10, "C34567", [(32, 12, "OUT"), (32, 8, "GND")]),
    ]:
        add("COMPONENT", ref, x=mm(x), y=mm(y), angle=0, layerId=1)
        add("ATTR", ref+"-name", parentId=ref, layerId=3, key="Designator",
            value=ref, x=mm(x), y=mm(y + 1 if ref == "R1" else y))
        add("ATTR", ref+"-part", parentId=ref, key="Supplier Part", value=part)
        for i, (px, py, net) in enumerate(pads, 1):
            add("PAD", f"{ref}-{i}", componentId=ref, padNumber=str(i), x=mm(px), y=mm(py),
                layerId=1, netName=net, width=mm(1.4), height=mm(1.4))
    route("power", "VCC", .2, [(4, 12), (12, 12), (12, 16), (22, 16), (22, 12)])
    route("ground", "GND", .6, [(4, 8), (12, 8), (22, 8), (32, 8)])
    route("resistor", "GND", .6, [(12, 8), (12, 4), (16, 4), (18, 4)])
    route("signal", "OUT", .25, [(26, 12), (32, 12)])
    (project / "demo.epcb2").write_text("\n".join(rows)+"\n", encoding="utf8")
    return project


def quick_report(project: Path | None, output_dir: Path | None = None) -> Path:
    """Run the normal offline pipeline into a fresh directory on every invocation."""
    from zhuomo.cli import main

    root = output_dir or local_reports()
    source = project if project is not None else sample(fresh_folder(root, "demo-"))
    with redirect_stdout(io.StringIO()) as stream:
        # Only the built-in sample requests a repair preview on startup.
        flags = ["--preview"] if project is None else []
        code = main(["check", str(source), "--quick", *flags, "--report-dir", str(root), "--json"])
    report = Path(json.loads(stream.getvalue())["html"])
    if code or not report.is_file():
        raise ValueError("未能生成报告，请核对工程与 PCB 文件。")
    return report.resolve()


def start(args) -> int:
    try:
        if args.install:
            result = install_host(args.install)
        else:
            result = {"report": str(quick_report(args.project, args.output_dir))}
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(result, ensure_ascii=False))
    return 0
