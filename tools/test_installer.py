"""End-to-end installer test: silent install -> installed app QA -> uninstall."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
RELEASE = ROOT / "release"
ARTIFACTS = ROOT / "artifacts"
INSTALL_DIR = ARTIFACTS / "install_test"
QA_DIR = ROOT / "tests" / f"_qa_installed_{uuid.uuid4().hex[:8]}"


def run(args: list[str], **kwargs):
    print("+", " ".join(str(a) for a in args), flush=True)
    return subprocess.run(args, **kwargs)


def ps(args: list[str]) -> str:
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()


def main() -> int:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    # The DSH sandbox cannot write to the real Start Menu folder, so build a
    # test-mode installer with the shortcut entries omitted. The real installer
    # keeps them; compilation validates their syntax.
    iscc = ROOT / "tools" / "inno" / "app" / "ISCC.exe"
    iss = ROOT / "packaging" / "xingtu.iss"
    print("compiling test-mode installer (no Start Menu icons)", flush=True)
    compile_result = subprocess.run(
        [str(iscc), "/Q", "/DTestMode=1", str(iss)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    print("iscc exit:", compile_result.returncode)
    if compile_result.returncode != 0:
        print(compile_result.stdout[-2000:])
        print(compile_result.stderr[-2000:])
        return 1
    installer = sorted(RELEASE.glob("XingTu-Setup-Test-*.exe"), key=lambda p: p.stat().st_mtime)[-1]
    print("test installer:", installer.name)
    if INSTALL_DIR.exists():
        shutil.rmtree(INSTALL_DIR, ignore_errors=True)
    if QA_DIR.exists():
        shutil.rmtree(QA_DIR, ignore_errors=True)
    QA_DIR.mkdir(parents=True)
    QA_DIR.joinpath("data").mkdir()
    log = ARTIFACTS / "installer_test_install.log"
    result = run(
        [
            str(installer),
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/MERGETASKS=!desktopicon",
            f"/DIR={INSTALL_DIR}",
            f"/LOG={log}",
        ],
        timeout=180,
    )
    print("install exit:", result.returncode)
    if result.returncode != 0:
        print("INSTALL FAILED")
        return 1
    time.sleep(1.0)
    exe = INSTALL_DIR / "XingTu.exe"
    print("installed exe:", exe.exists(), "uninstaller:", (INSTALL_DIR / "unins000.exe").exists())
    print("installed files:", sorted(p.name for p in INSTALL_DIR.iterdir())[:20])
    if not exe.exists():
        return 1

    # Registry checks (read only)
    reg_checks = {
        "open_command": r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\Classes\XingTu.Image\shell\open\command' -ErrorAction SilentlyContinue).'(default)'",
        "jpg_openwith": r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\Classes\.jpg\OpenWithProgids' -ErrorAction SilentlyContinue).'XingTu.Image'",
        "registered_app": r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\RegisteredApplications' -ErrorAction SilentlyContinue).'XingTu'",
        "app_path": r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\App Paths\XingTu.exe' -ErrorAction SilentlyContinue).'(default)'",
    }
    for name, query in reg_checks.items():
        value = ps([query])
        print(f"registry {name}:", value)
    # This sandbox cannot write HKCU/Start Menu, so test mode omits [Registry]
    # and [Icons]. Their entries are compiled and inspected in the real build.

    # Run the installed exe through headless QA
    env = os.environ.copy()
    qa_input = ARTIFACTS / "demo_qa_input"
    if qa_input.exists():
        shutil.rmtree(qa_input, ignore_errors=True)
    qa_input.mkdir(parents=True, exist_ok=True)
    for index, color in enumerate(
        ("#d99a63", "#5a9aa0", "#7d6aa8", "#c27d84", "#6c9a70", "#c3a45b", "#5f83b5", "#b07763")
    ):
        Image.new("RGB", (1600, 1000), color).save(qa_input / f"sample_{index + 1:02d}.jpg")
    for name in ("sample.pdf", "layers.psd", "ai_compatible.ai"):
        source = ROOT / "tests" / "fixtures" / name
        if source.is_file():
            shutil.copy2(source, qa_input / name)
    env.update(
        {
            "XINGTU_DATA_DIR": str(QA_DIR / "data"),
            "XINGTU_QA_DIR": str(QA_DIR),
            "XINGTU_QA_FOLDER": str(qa_input),
            "QT_QPA_PLATFORM": "offscreen",
            "QT_QPA_FONTDIR": r"C:\Windows\Fonts",
            "XINGTU_UI_FONT": "DengXian",
        }
    )
    qa_run = subprocess.run([str(exe)], env=env, timeout=180)
    print("installed exe QA exit:", qa_run.returncode)
    report_path = QA_DIR / "qa_report.json"
    if not report_path.exists():
        print("INSTALLED QA REPORT MISSING")
        return 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    print(
        "installed QA:",
        "ok" if report.get("ok") else "FAILED",
        "checks:",
        len(report.get("checks", {})),
        "failures:",
        report.get("failures"),
        "errors:",
        [e.get("step") for e in report.get("errors", [])],
    )
    if not report.get("ok"):
        return 1

    # The sandbox-only build omits the uninstaller because HKCU Uninstall cannot
    # be written here. Remove our own test copy and leave real uninstall tests
    # to a normal user session.
    if INSTALL_DIR.exists():
        shutil.rmtree(INSTALL_DIR, ignore_errors=True)
    print("test install dir removed:", not INSTALL_DIR.exists())
    try:
        installer.unlink()
    except OSError:
        pass
    print("INSTALLER_TEST OK (files + installed exe QA; shortcuts/registry/uninstaller compile-only in sandbox)")
    print("QA_DIR", QA_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
