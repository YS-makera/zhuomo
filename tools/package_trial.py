"""Create the shareable, portable Skill ZIP from an existing Windows build."""
import hashlib
import html
import json
from pathlib import Path
import re
import subprocess
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist/windows"
EXE = OUT / "Zhuomo.exe"
ARCHIVE = OUT / "Zhuomo-Skill-Windows-x64-Trial.zip"


def build():
    binary = EXE.read_bytes()
    sha = hashlib.sha256(binary).hexdigest()
    if sha != (OUT / "SHA256SUMS.txt").read_text(encoding="ascii").split()[0]:
        raise ValueError("可执行文件的摘要不匹配，请重新构建")
    guide = Path(__file__).with_name("trial_start.html").read_text(encoding="utf8")
    prompt = html.unescape(re.search(r"<textarea[^>]*>(.*?)</textarea>", guide, re.S)[1])
    with tempfile.TemporaryDirectory(prefix="Zhuomo-trial-") as tmp:
        def run(*args):
            return subprocess.run([EXE, *args], cwd=tmp, check=True, capture_output=True,
                                  timeout=90, encoding="utf8").stdout

        skill = run("skill", "show").strip()
        if skill != (ROOT / "skill/SKILL.md").read_text(encoding="utf8").strip():
            raise ValueError("仓库 Skill 与程序版本不同，请先重建 Windows 包")
        # The trial uses its adjacent executable even if an older install exists.
        marker = "Windows 单文件版安装后"
        if marker not in skill:
            raise ValueError("请核对便携版命令说明")
        skill = skill.replace(marker, (
            "便携试用时，如本文件旁有 `Zhuomo.exe`，请优先使用它。以本文件所在目录为工作目录，"
            '在 PowerShell 将下文开头的 `zhuomo` 换成 `& ".\\Zhuomo.exe"`。'
            "只读检查无需额外模型 Key。试用样板位于 `sample/demo.epcb2`。\n\n"
            "本文件旁没有该程序时，" + marker), 1)
        report = Path(json.loads(run("start", "--demo", "--output-dir", tmp))["report"])
        board, = report.parent.rglob("*.epcb2")
        files = {
            "00-点我开始.html": guide.encode("utf8"),
            "01-发给AI.txt": (prompt + "\n").encode("utf-8-sig"),
            "SKILL.md": (skill + "\n").encode("utf8"),
            "Zhuomo.exe": binary,
            "sample/demo.epcb2": board.read_bytes(),
            "sample/report.html": report.read_bytes(),
            "使用说明.txt": (ROOT / "docs/Windows试用说明.txt").read_text(encoding="utf8").encode("utf-8-sig"),
            "LICENSE": (ROOT / "LICENSE").read_bytes(),
            "NOTICE.txt": (OUT / "NOTICE.txt").read_bytes(),
        }
        files["SHA256SUMS.txt"] = "".join(
            f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in files.items()
        ).encode("utf8")
        for name, content in files.items():
            if name != "Zhuomo.exe" and re.search(rb"[A-Za-z]:[\\/]Users[\\/]|[A-Za-z]:[\\/]Desktop[\\/]", content, re.I):
                raise ValueError(f"{name} 包含本机路径")
        with tempfile.TemporaryDirectory(dir=OUT) as stage:
            output = Path(stage) / ARCHIVE.name
            with ZipFile(output, "w", ZIP_DEFLATED) as z:
                for name, content in files.items():
                    z.writestr("zhuomo/" + name, content)
            with ZipFile(output) as z:
                if z.testzip() or len(z.namelist()) != len(files):
                    raise ValueError("试用包解压校验失败")
            output.replace(ARCHIVE)
    print(ARCHIVE, ARCHIVE.stat().st_size, hashlib.sha256(ARCHIVE.read_bytes()).hexdigest())


if __name__ == "__main__":
    build()
