"""Fetch a portable innoextract build + Inno Setup 6.7.4 installer zip for build tools."""
from __future__ import annotations

import io
import json
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor" / "inno"
UA = {"User-Agent": "Mozilla/5.0"}


def fetch(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


def main() -> int:
    VENDOR.mkdir(parents=True, exist_ok=True)
    # 1. innoextract portable build
    data = fetch("https://api.github.com/repos/UserUnknownFactor/innoextract_win/releases/latest")
    release = json.loads(data)
    assets = release.get("assets", [])
    print("innoextract release:", release.get("tag_name"), [a["name"] for a in assets])
    chosen = next((a for a in assets if a["name"].lower().endswith(".zip")), None)
    if chosen is None:
        print("no zip asset")
        return 1
    exe = VENDOR / "innoextract.exe"
    if not exe.exists():
        blob = fetch(chosen["browser_download_url"])
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            items = [n for n in archive.namelist() if n.lower().endswith("innoextract.exe")]
            print("zip items", archive.namelist())
            if not items:
                return 1
            exe.write_bytes(archive.read(items[0]))
        print("innoextract saved", exe, exe.stat().st_size)
    # 2. Inno Setup 6.7.4 installer
    installer = VENDOR / "innosetup-6.7.4.exe"
    if not installer.exists():
        blob = fetch("https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe")
        installer.write_bytes(blob)
        print("Inno Setup installer saved", installer, installer.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
