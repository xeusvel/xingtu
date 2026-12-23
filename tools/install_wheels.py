"""Install pinned wheels directly from PyPI into a local directory.

The bundled pip hangs during dependency resolution in this environment, so this
small installer resolves an explicit list of packages and unpacks their wheels.
It is a development-only helper; the shipped app does not need it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import time
import urllib.request
import zipfile
from pathlib import Path


PACKAGES = [
    # name, version (None = latest)
    ("PySide6-Essentials", "6.12.1"),
    ("shiboken6", "6.12.1"),
    ("Pillow", "12.3.0"),
    ("numpy", "2.3.5"),
    ("pypdfium2", "5.15.2"),
    ("psd-tools", "1.28.0"),
    ("pillow-heif", "1.9.0"),
    ("rawpy", "0.28.0"),
    ("resvg-py", "0.5.0"),
    ("pycadkit", "0.5.8"),
    ("OpenImageIO", "3.2.3.0"),
    ("attrs", None),
    ("PyInstaller", "6.22.3"),
    ("altgraph", None),
    ("packaging", None),
    ("pefile", None),
    ("pyinstaller-hooks-contrib", None),
    ("pywin32-ctypes", None),
    ("setuptools", None),
]


def fetch_json(name: str, retries: int = 5) -> dict:
    url = f"https://pypi.org/pypi/{name}/json"
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "xingtu-wheel-installer/1.0"})
            with urllib.request.urlopen(req, timeout=45) as response:
                return json.load(response)
        except Exception as exc:  # noqa: BLE001
            last = exc
            print(f"  metadata retry {attempt + 1}/{retries}: {exc}", flush=True)
            time.sleep(2 + attempt * 2)
    raise RuntimeError(f"Could not fetch metadata for {name}: {last}")


def wheel_score(filename: str) -> tuple[int, ...] | None:
    """Return a preference score for a wheel on CPython 3.12 / Windows x64."""
    if not filename.endswith(".whl"):
        return None
    low = filename.lower()
    if any(x in low for x in ("win_arm64", "macosx", "manylinux", "musllinux", "android", "ios")):
        return None
    parts = filename[:-4].split("-")
    if len(parts) < 5:
        return None
    py_tag, abi_tag, plat_tag = parts[-3], parts[-2], parts[-1]
    if plat_tag not in ("win_amd64", "any"):
        return None
    # Prefer a native win_amd64 wheel over a pure-Python fallback.
    native = 10 if plat_tag == "win_amd64" else 0
    if abi_tag == "cp312" and re.fullmatch(r"cp312", py_tag):
        return (native + 9,)
    if abi_tag == "abi3":
        m = re.search(r"cp(\d+)", py_tag)
        if m and int(m.group(1)) <= 312:
            return (native + 8, -int(m.group(1)))
    if py_tag in ("py3", "py2.py3") and abi_tag == "none":
        return (native + 1,)
    return None


def choose_file(meta: dict, name: str) -> dict:
    version = meta["info"]["version"]
    candidates = []
    # The project endpoint has "releases"; the version-specific endpoint
    # (/pypi/<name>/<version>/json) exposes the files under "urls" instead.
    files = meta.get("releases", {}).get(version) or meta.get("urls", [])
    for f in files:
        score = wheel_score(f["filename"])
        if score is not None:
            candidates.append((score, f))
    if not candidates:
        raise RuntimeError(f"No compatible wheel for {name} {version}")
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates[0][1]


def download(url: str, destination: Path, expected_sha: str | None, retries: int = 5) -> None:
    if destination.exists() and expected_sha:
        if hashlib.sha256(destination.read_bytes()).hexdigest() == expected_sha:
            print(f"  cached: {destination.name}", flush=True)
            return
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "xingtu-wheel-installer/1.0"})
            with urllib.request.urlopen(req, timeout=90) as response:
                payload = response.read()
            if expected_sha and hashlib.sha256(payload).hexdigest() != expected_sha:
                raise RuntimeError("sha256 mismatch")
            destination.write_bytes(payload)
            print(f"  downloaded {destination.name} ({len(payload) / 1e6:.1f} MB)", flush=True)
            return
        except Exception as exc:  # noqa: BLE001
            last = exc
            print(f"  download retry {attempt + 1}/{retries}: {exc}", flush=True)
            time.sleep(2 + attempt * 2)
    raise RuntimeError(f"Could not download {url}: {last}")


def install_wheel(wheel: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        for name in names:
            if name.endswith("/"):
                continue
            parts = Path(name).parts
            if parts and parts[0].endswith(".data"):
                # wheel data dirs: <dist>.data/{purelib,platlib,scripts,data,headers}
                if len(parts) >= 3 and parts[1] in ("purelib", "platlib"):
                    dest = target.joinpath(*parts[2:])
                elif len(parts) >= 3 and parts[1] == "data":
                    dest = target.joinpath(*parts[2:])
                else:
                    continue
            else:
                dest = target.joinpath(*parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as source, open(dest, "wb") as output:
                shutil.copyfileobj(source, output)


def installed(target: Path, name: str) -> bool:
    normalized = re.sub(r"[-_.]+", "_", name).lower()
    return any(
        re.sub(r"[-_.]+", "_", d.name).lower().startswith(normalized + "-")
        for d in target.glob("*.dist-info")
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", default=".deps")
    parser.add_argument("--wheels", default="vendor/wheels")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    target = Path(args.target).resolve()
    wheels_dir = Path(args.wheels).resolve()
    wheels_dir.mkdir(parents=True, exist_ok=True)
    for name, version in PACKAGES:
        if not args.force and installed(target, name):
            print(f"[skip] {name} already installed", flush=True)
            continue
        print(f"[install] {name}" + (f"=={version}" if version else ""), flush=True)
        meta = fetch_json(name)
        if version and meta["info"]["version"] != version:
            # The release-specific JSON endpoint is stable even if a newer
            # release appears while this script is being maintained.
            try:
                meta = fetch_json(f"{name}/{version}")
            except RuntimeError:
                raise RuntimeError(f"{name} {version} is not available") from None
        file = choose_file(meta, name)
        wheel_path = wheels_dir / file["filename"]
        download(file["url"], wheel_path, file.get("digests", {}).get("sha256"))
        install_wheel(wheel_path, target)
        print(f"  installed {file['filename']}", flush=True)
    print("DONE", target, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
