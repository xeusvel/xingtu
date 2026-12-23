"""Offscreen visual/dev smoke driver.

Usage: python tools/smoke_gui.py welcome|folder|viewer|viewer_pdf [folder]
Requires QT_QPA_PLATFORM=offscreen, QT_QPA_FONTDIR=artifacts/fonts,
XINGTU_UI_FONT=DengXian and XINGTU_DATA_DIR=<temp>.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / ".deps"):
    if extra.is_dir() and str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
os.environ.setdefault("XINGTU_UI_FONT", "DengXian")

from PySide6.QtWidgets import QApplication  # noqa: E402

from xingtu.ui import theme  # noqa: E402
from xingtu.ui.main_window import MainWindow  # noqa: E402


def pump(app: QApplication, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "welcome"
    folder_arg = sys.argv[2] if len(sys.argv) > 2 else str(ROOT / "tests" / "fixtures")
    app = QApplication([])
    theme.apply_theme(app)
    outdir = ROOT / "artifacts"
    outdir.mkdir(exist_ok=True)
    window = MainWindow()
    window.resize(1320, 860)
    window.show()
    pump(app, 0.4)
    if mode == "welcome":
        window._show_welcome()
        pump(app, 0.4)
        path = outdir / "shot_welcome.png"
    elif mode in ("folder", "viewer", "viewer_pdf", "viewer_psd", "viewer_doc"):
        window.open_folder(folder_arg, push_history=True)
        pump(app, 3.0)
        path = outdir / f"shot_{mode}.png"
        if mode != "folder":
            items = window._visible_items
            wanted = None
            for i, item in enumerate(items):
                if mode == "viewer" and item.kind == "image":
                    wanted = i
                    break
                if mode == "viewer_pdf" and item.kind == "pdf":
                    wanted = i
                    break
                if mode == "viewer_psd" and item.kind == "psd":
                    wanted = i
                    break
                if mode == "viewer_doc" and item.kind == "pdf":
                    wanted = i
                    break
            if wanted is None:
                wanted = 0
            window._open_viewer_at(wanted)
            pump(app, 3.0)
            if mode == "viewer_doc":
                window._viewer._go_page(1)
                pump(app, 2.0)
            path = outdir / f"shot_{mode}.png"
    else:
        raise SystemExit(f"unknown mode {mode}")
    window.grab().save(str(path))
    print("saved", path)
    window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
