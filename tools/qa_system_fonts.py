"""Run the QA driver offscreen with the real Microsoft YaHei UI font loaded.

Offscreen Qt normally cannot see .ttc fonts from the system font folder, so we
register msyh*.ttc with QFontDatabase directly. This makes layout/typography
screenshots much closer to a real Windows desktop than the DengXian fallback.

Usage (from project root):
  XINGTU_QA_DIR=... XINGTU_QA_FOLDER=... XINGTU_DATA_DIR=... python tools/qa_system_fonts.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / ".deps"):
    if extra.is_dir() and str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.pop("XINGTU_UI_FONT", None)
os.environ.pop("QT_QPA_FONTDIR", None)

from PySide6.QtGui import QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from xingtu.qa import run_qa  # noqa: E402
from xingtu.ui import theme  # noqa: E402
from xingtu.ui.main_window import MainWindow  # noqa: E402


def main() -> int:
    qa_dir = Path(os.environ["XINGTU_QA_DIR"])
    qa_dir.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    loaded = []
    for filename in ("msyh.ttc", "msyhbd.ttc", "msyhl.ttc"):
        font_path = font_dir / filename
        if font_path.is_file():
            font_id = QFontDatabase.addApplicationFont(str(font_path))
            loaded.extend(QFontDatabase.applicationFontFamilies(font_id))
    print("loaded fonts:", sorted(set(loaded)))
    theme.apply_theme(app)
    window = MainWindow()
    window.resize(1320, 860)
    window.show()
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    return run_qa(window, app, qa_dir)


if __name__ == "__main__":
    raise SystemExit(main())
