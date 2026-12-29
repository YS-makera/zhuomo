"""Offline smoke check of the Windows executable using a disposable user profile."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


def smoke(exe, home):
    win = Path(os.environ["SystemRoot"])
    local = home / "AppData/Local"
    temp = local / "Temp"
    temp.mkdir(parents=True)
    env = {"SYSTEMROOT": str(win), "WINDIR": str(win), "PATH": str(win / "System32"),
           "USERPROFILE": str(home), "APPDATA": str(home / "AppData/Roaming"), "LOCALAPPDATA": str(local),
           "TEMP": str(temp), "TMP": str(temp), "COMSPEC": str(win / "System32/cmd.exe")}
    copied = home / "琢磨 试用版.exe"
    shutil.copyfile(exe, copied)

    def run(*args, binary=copied, fails=False):
        p = subprocess.run([str(binary), *map(str, args)], cwd=home, env=env, timeout=90,
                           capture_output=True, encoding="utf8", creationflags=subprocess.CREATE_NO_WINDOW)
        if fails:
            assert p.returncode != 0, p.stdout
            return p.stderr
        if p.returncode:
            raise RuntimeError(p.stderr)
        return json.loads(p.stdout)

    start = time.monotonic()
    demo = Path(run("start", "--demo")["report"])
    assert demo.is_relative_to(local)
    data = json.JSONDecoder().raw_decode(demo.read_text(encoding="utf8").split("const data=", 1)[1])[0]
    assert data["offline"] and data["mode"] == "static"
    assert [r["length_mm"] for row in data["priority"] for r in row["routes"]] == [18, 10]
    print(f"DEMO {time.monotonic() - start:.2f}s, {data['count']} findings", flush=True)
    pcb = next(demo.parent.rglob("*.epcb2"))
    old = pcb.read_bytes()
    for host, directory in (("codex", ".agents"), ("claude", ".claude")):
        installed = run("start", "--install", host)
        target = Path(installed["executable"])
        guide = home / directory / "skills/zhuomo/SKILL.md"
        assert target == local / "Zhuomo/bin/zhuomo.exe"
        assert installed["changed"] and guide.is_file()
        assert "LOCALAPPDATA" in guide.read_text(encoding="utf8")
        assert not run("start", "--install", host)["changed"]
        print(host, "installed + repeat ok", flush=True)
    assert hashlib.sha256(target.read_bytes()).digest() == hashlib.sha256(copied.read_bytes()).digest()
    copied.unlink()
    # A decoy developer-tree config must never shadow the bundled defaults.
    (home / "config").mkdir()
    (home / "config/rules.default.yaml").write_text("[broken", encoding="utf8")
    report = Path(run("start", "--project", pcb, binary=target)["report"])
    assert report != demo and report.exists() and pcb.read_bytes() == old
    summary = run("summary", pcb, "--all-pins", "--json", binary=target)
    assert len(summary["components"]) == 5
    assert any(c["designator"] == "R1" and c["value"] == "10K" for c in summary["components"])
    assert any(row["rule"] == "ELEC_PASSIVE_SAME_NET" for row in data["priority"])
    labels = home / "手工输入.json"
    labels.write_text(json.dumps(dict(critical_nets=[], power_rail_min_width_mm={"VCC": .5},
        decoupling_pairs=[dict(capacitor="C1", target="U1", target_pin="1", power_net="VCC")])), encoding="utf8")
    result = run("check", pcb, "--semantic", labels, "--offline-supply", "--no-doctor",
                 "--html", home / "host.html", "--json", binary=target)
    assert result["semantic_source"] == "host-agent" and not result["semantic_degraded"]
    assert pcb.read_bytes() == old
    guide.write_text("用户自定义", encoding="utf8")
    assert "已保留" in run("start", "--install", "claude", binary=target, fails=True)
    assert guide.read_text(encoding="utf8") == "用户自定义"
    print("INSTALLED CLI, CONFIG, HOST REPLAY, CUSTOM SKILL PRESERVED", flush=True)


if __name__ == "__main__":
    binary = Path(__file__).resolve().parents[1] / "dist/windows/Zhuomo.exe"
    with tempfile.TemporaryDirectory(prefix="琢磨 隔离 ") as directory:
        smoke(binary, Path(directory))
