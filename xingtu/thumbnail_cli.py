"""Headless thumbnail generation for the Windows Explorer thumbnail provider.

Usage:
    XingTu.exe --thumb <input-file> <output-png> <max-side>

The command runs without importing or starting Qt so Explorer's in-process
thumbnail handler can call it quickly. Exit code 0 means the PNG was written.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def run_thumbnail_cli(argv: list[str]) -> int:
    args = list(argv)
    if "--thumb" not in args:
        return 2
    index = args.index("--thumb")
    rest = args[index + 1 :]
    if len(rest) < 3:
        return 2
    source = Path(rest[0]).expanduser()
    target = Path(rest[1]).expanduser()
    try:
        max_side = max(16, min(1024, int(rest[2])))
    except ValueError:
        return 2
    try:
        from . import rendering
        from .media import kind_for_path

        kind = kind_for_path(source)
        if kind is None:
            return 3
        image = rendering.render_quality_thumbnail(source, kind, max_side=max_side)
        # The shell handler wants a plain RGBA/RGB PNG it can load with GDI+.
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + f".{os.getpid()}.tmp")
        image.save(temp, format="PNG")
        os.replace(temp, target)
        return 0
    except Exception:  # noqa: BLE001 - the provider treats non-zero as "no thumbnail"
        try:
            if "temp" in locals() and temp.exists():
                temp.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(run_thumbnail_cli(sys.argv))
