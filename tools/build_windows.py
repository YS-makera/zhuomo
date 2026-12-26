"""Build from the repository, without adding project data or user credentials."""
from pathlib import Path
from importlib import metadata
import hashlib
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def package(out: Path) -> Path:
    archive = out / "Zhuomo-Windows-x64.zip"
    with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
        for name in ("Zhuomo.exe", "SHA256SUMS.txt", "NOTICE.txt"):
            bundle.write(out / name, name)
        bundle.write(ROOT / "docs/Windows试用说明.txt", "Windows试用说明.txt")
    return archive


def main():
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise SystemExit("请用 64 位 Windows Python 构建")
    sys.path.insert(0, str(SRC))
    from zhuomo.ai.benchmark import source_digest

    work = ROOT / "build/windows"
    work.mkdir(parents=True, exist_ok=True)
    out = ROOT / "dist/windows"
    out.mkdir(parents=True, exist_ok=True)
    (work / "source.sha256").write_text(source_digest(), encoding="ascii")
    notices = [("Zhuomo", ROOT / "LICENSE"), ("Python", Path(sys.base_prefix) / "LICENSE.txt")]
    for lib in ("shapely", "numpy", "PyYAML", "pyinstaller"):
        dist = metadata.distribution(lib)
        for f in dist.files or []:
            if ".dist-info/licenses/" in str(f):
                notices.append((f"{lib} {dist.version} · {f.name}", Path(dist.locate_file(f))))
    for path in sorted((Path(sys.base_prefix) / "tcl").glob("*/license.terms")):
        notices.append((path.parent.name, path))
    license_file = out / "NOTICE.txt"
    license_file.write_text("\n\n".join(
        f"=== {label} ===\n{path.read_text(encoding='utf8', errors='replace')}"
        for label, path in notices), encoding="utf8")
    args = [sys.executable, "-m", "PyInstaller", "--onefile", "--noupx", "--noconfirm",
            "--name", "Zhuomo", "--hide-console", "hide-early", "--paths", str(SRC),
            "--specpath", str(work), "--workpath", str(work / "cache"), "--distpath", str(out)]
    for file, folder in [(ROOT / "config/rules.default.yaml", "/config"),
                         (ROOT / "skill/SKILL.md", "/skill"),
                         (work / "source.sha256", ""), (license_file, "")]:
        args.extend(["--add-data", f"{file}:share/zhuomo{folder}"])
    subprocess.run([*args, str(ROOT / "tools/windows_entry.py")], cwd=ROOT, check=True)
    exe = out / "Zhuomo.exe"
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    (out / "SHA256SUMS.txt").write_text(f"{digest}  {exe.name}\n", encoding="ascii")
    print(exe, exe.stat().st_size, digest)
    print(package(out))


if __name__ == "__main__":
    main()
