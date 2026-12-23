"""Full production-installer test (needs normal user access to HKCU + Start Menu).

Installs release/XingTu-Setup-0.4.1.exe silently into a scratch folder, checks
shortcuts and registry entries, runs the installed exe's headless QA, then runs
the uninstaller and checks cleanup. Run only in a normal user desktop session.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import uuid
import winreg
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
RELEASE = ROOT / "release"
ARTIFACTS = ROOT / "artifacts"
INSTALL_DIR = ARTIFACTS / "install_prod_test"
QA_DIR = ROOT / "tests" / f"_qa_installed_prod_{uuid.uuid4().hex[:8]}"
START_MENU_GROUP = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "星图"


def ps(command: str) -> str:
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()


def main() -> int:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    print("cwd:", os.getcwd(), "python:", sys.executable)
    print("LOCALAPPDATA:", os.environ.get("LOCALAPPDATA"))
    print("APPDATA:", os.environ.get("APPDATA"))
    print("TEMP:", os.environ.get("TEMP"))
    # Diagnostic: can this process actually write where the installer must?
    probe = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "XingTuProbe.txt"
    try:
        probe.write_text("probe", encoding="utf-8")
        probe.unlink()
        print("start-menu write probe: OK")
    except Exception as exc:  # noqa: BLE001
        print("start-menu write probe FAILED:", repr(exc))
    try:
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\XingTuApprovalProbe")
        winreg.SetValueEx(key, "probe", 0, winreg.REG_SZ, "ok")
        winreg.CloseKey(key)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\XingTuApprovalProbe")
        print("HKCU write probe: OK")
    except Exception as exc:  # noqa: BLE001
        print("HKCU write probe FAILED:", repr(exc))
installer = RELEASE / "XingTu-Setup-0.4.1.exe"
    if not installer.is_file():
        print("installer missing")
        return 1
    for path in (INSTALL_DIR, QA_DIR):
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
    QA_DIR.mkdir(parents=True)
    (QA_DIR / "data").mkdir()
    install_log = ARTIFACTS / "installer_prod_install.log"
    print("Installing production build silently...", flush=True)
    result = subprocess.run(
        [
            str(installer),
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/MERGETASKS=!desktopicon",
            f"/DIR={INSTALL_DIR}",
            f"/LOG={install_log}",
        ],
        timeout=240,
    )
    print("install exit:", result.returncode)
    if result.returncode != 0:
        print("install stdout:", repr(result.stdout[:500]) if result.stdout else "None")
        print("install stderr:", repr(result.stderr[:500]) if result.stderr else "None")
        print("install log exists:", install_log.exists())
        for candidate in Path(os.environ.get("TEMP", ".")).glob("Setup Log*.txt"):
            if candidate.stat().st_mtime > time.time() - 300:
                print("recent setup log:", candidate)
                print(candidate.read_text(encoding="utf-8", errors="replace")[-1500:])
    time.sleep(1.0)
    ok = True
    exe = INSTALL_DIR / "XingTu.exe"
    uninstaller = INSTALL_DIR / "unins000.exe"
    shortcuts = sorted(START_MENU_GROUP.glob("*.lnk")) if START_MENU_GROUP.is_dir() else []
    checks = {
        "install_exit_0": result.returncode == 0,
        "installed_exe": exe.is_file(),
        "uninstaller": uninstaller.is_file(),
        "start_menu_shortcuts": len(shortcuts) >= 3,
        "open_command": bool(
            ps(r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\Classes\XingTu.Image\shell\open\command' -ErrorAction SilentlyContinue).'(default)'")
        ),
        "jpg_openwith": bool(
            ps(r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\Classes\.jpg\OpenWithProgids' -ErrorAction SilentlyContinue).'XingTu.Image'")
        ),
        "registered_app": bool(
            ps(r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\RegisteredApplications' -ErrorAction SilentlyContinue).'XingTu'")
        ),
        "app_path": bool(
            ps(r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\App Paths\XingTu.exe' -ErrorAction SilentlyContinue).'(default)'")
        ),
    }
    print("shortcuts:", [p.name for p in shortcuts])
    for name, value in checks.items():
        print(f"check {name}: {value}")
        ok = ok and value
    if not ok:
        print("INSTALL PROD CHECKS FAILED")
        return 1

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
    qa_run = subprocess.run([str(exe)], env=env, timeout=240)
    report_path = QA_DIR / "qa_report.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
    print("installed QA exit:", qa_run.returncode, "ok:", report.get("ok"), "checks:", len(report.get("checks", {})))
    ok = ok and qa_run.returncode == 0 and bool(report.get("ok"))

    print("Uninstalling...", flush=True)
    un = subprocess.run(
        [str(uninstaller), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
        timeout=240,
    )
    print("uninstall exit:", un.returncode)
    time.sleep(2.5)
    remaining_shortcuts = sorted(START_MENU_GROUP.glob("*.lnk")) if START_MENU_GROUP.is_dir() else []
    cleanup = {
        "install_dir_removed": not INSTALL_DIR.exists(),
        "shortcuts_removed": not remaining_shortcuts and not START_MENU_GROUP.exists(),
        "open_command_removed": not ps(
            r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\Classes\XingTu.Image\shell\open\command' -ErrorAction SilentlyContinue).'(default)'"
        ),
        "registered_app_removed": not ps(
            r"(Get-ItemProperty -LiteralPath 'HKCU:\Software\RegisteredApplications' -ErrorAction SilentlyContinue).'XingTu'"
        ),
    }
    for name, value in cleanup.items():
        print(f"cleanup {name}: {value}")
        ok = ok and value
    print("PROD INSTALLER TEST", "OK" if ok else "NEEDS_REVIEW")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
