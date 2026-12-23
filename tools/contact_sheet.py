"""Render a visual check sheet for the hand-drawn SVG icon set."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / ".deps"):
    if extra.is_dir() and str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtCore import QByteArray  # noqa: E402

from xingtu.ui import icons, theme  # noqa: E402


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication([])
    names = icons.icon_names()
    cols = 8
    cell_w, cell_h = 132, 100
    rows = (len(names) + cols - 1) // cols
    image = QImage(cols * cell_w, rows * cell_h + 260, QImage.Format.Format_ARGB32)
    image.fill(QColor(theme.BG))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    font = QFont("Segoe UI", 8)
    painter.setFont(font)

    # brand preview
    painter.drawPixmap(24, 24, icons.logo_pixmap(128))
    painter.setPen(QColor(theme.TEXT))
    painter.setFont(QFont("Segoe UI", 18, QFont.Weight.Bold))
    painter.drawText(QRectF(172, 38, 400, 44), Qt.AlignmentFlag.AlignLeft, "XingTu")
    painter.setFont(QFont("Segoe UI", 10))
    painter.setPen(QColor(theme.TEXT_2))
    painter.drawText(QRectF(174, 86, 500, 32), Qt.AlignmentFlag.AlignLeft, "Calm, local image viewer")
    for idx, size in enumerate((16, 24, 32, 48, 64)):
        painter.drawPixmap(640 + idx * 58, 52, icons.logo_pixmap(size))

    for i, name in enumerate(names):
        col, row = i % cols, i // cols
        x, y = col * cell_w, row * cell_h + 184
        painter.setPen(QColor(theme.BORDER))
        painter.setBrush(QColor(theme.CARD))
        painter.drawRoundedRect(QRectF(x + 10, y + 8, cell_w - 20, cell_h - 16), 12, 12)
        svg = icons._svg_body(name, theme.ACCENT)  # noqa: SLF001
        svg = svg.replace("{color}", theme.ACCENT)
        r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        r.render(painter, QRectF(x + cell_w / 2 - 14, y + 22, 28, 28))
        painter.setPen(QColor(theme.TEXT_2))
        painter.setFont(font)
        painter.drawText(
            QRectF(x + 12, y + 58, cell_w - 24, 24),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            name,
        )
    painter.end()
    out = ROOT / "artifacts" / "icon_sheet.png"
    out.parent.mkdir(exist_ok=True)
    image.save(str(out))
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
