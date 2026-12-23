"""Generate app icons and tiny raster assets used by the stylesheet."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / ".deps"):
    if extra.is_dir() and str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from PySide6.QtGui import QGuiApplication  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from xingtu import config  # noqa: E402
from xingtu.ui import icons, theme  # noqa: E402


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication([])
    assets = config.asset_dir()
    assets.mkdir(parents=True, exist_ok=True)

    # Combo-box chevrons and checkbox indicators for both light and dark modes.
    # QSS needs real image files for these subcontrols; dark mode has its own
    # files so the arrows/checks stay visible against dark cards.
    for mode, suffix in (("light", ""), ("dark", "_dark")):
        theme.set_mode(mode)
        chevron = icons.pixmap("chevron-down", theme.TEXT_2, 12)
        chevron.save(str(assets / f"chevron_down{suffix}.png"))

        scale = 4
        side = 18 * scale
        for checked, base in ((False, "check_off"), (True, "check_on")):
            canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            draw = ImageDraw.Draw(canvas)
            box = (2 * scale, 2 * scale, (18 - 2) * scale - 1, (18 - 2) * scale - 1)
            radius = 5 * scale
            if checked:
                draw.rounded_rectangle(box, radius=radius, fill=theme.ACCENT)
                draw.line(
                    [(5.2 * scale, 9.2 * scale), (8.0 * scale, 12.0 * scale), (13.0 * scale, 6.6 * scale)],
                    fill=theme.ACCENT_FG,
                    width=int(2.2 * scale),
                    joint="curve",
                )
            else:
                draw.rounded_rectangle(
                    box,
                    radius=radius,
                    fill=theme.CARD,
                    outline=theme.BORDER_STRONG,
                    width=int(1.5 * scale),
                )
            canvas.resize((18, 18), Image.Resampling.LANCZOS).save(
                assets / f"{base}{suffix}.png"
            )
    theme.set_mode("light")

    # Brand mark at large size, then a multi-resolution Windows .ico.
    large = icons.render_logo(512, scale=1)
    png_path = assets / "xingtu_512.png"
    large.save(str(png_path))
    image = Image.open(png_path).convert("RGBA")
    image.save(
        assets / "xingtu.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("assets written:", sorted(p.name for p in assets.iterdir()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
