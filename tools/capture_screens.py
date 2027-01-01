"""Capture branded screenshots (light/dark, settings, viewer, animation) offscreen.

Run from the project root with a throw-away XINGTU_DATA_DIR (screenshots use
``artifacts/demo_gallery`` and never the user's own photo folders).
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

os.environ.pop("XINGTU_UI_FONT", None)
os.environ.pop("QT_QPA_FONTDIR", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / ".deps"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QFontDatabase, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from xingtu.settings import AppSettings, SettingsStore  # noqa: E402
from xingtu.ui import theme  # noqa: E402
from xingtu.ui.main_window import MainWindow  # noqa: E402
from xingtu.ui.convert_dialog import ConvertDialog  # noqa: E402
from xingtu.ui.settings_dialog import SettingsDialog  # noqa: E402

OUT = ROOT / "docs" / "screenshots_v2"
DEMO = Path(
    os.environ.get("XINGTU_CAPTURE_DEMO") or (ROOT / "artifacts" / "demo_gallery")
).expanduser().resolve()
HDR_DEMO = Path(
    os.environ.get("XINGTU_CAPTURE_HDR_DEMO") or (ROOT / "artifacts" / "hdr_demo")
).expanduser().resolve()


def wait(app: QApplication, ms: int) -> None:
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.008)


def snap(widget, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    widget.grab().save(str(path))
    print("saved", name, widget.width(), widget.height(), flush=True)


def main() -> int:
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    for filename in ("msyh.ttc", "msyhbd.ttc", "msyhl.ttc"):
        font_path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / filename
        if font_path.is_file():
            QFontDatabase.addApplicationFont(str(font_path))

    if not DEMO.is_dir():
        raise SystemExit("Run tools/make_demo_gallery.py first")
    OUT.mkdir(parents=True, exist_ok=True)

    store = SettingsStore()
    store.save(
        AppSettings(
            recent_folders=[str(DEMO)],
            last_folder="",
            theme_mode="light",
            show_filmstrip=True,
            autoplay_animations=True,
        )
    )
    theme.set_mode("light")
    theme.apply_theme(app)

    w = MainWindow()
    w.resize(1320, 860)
    w.show()
    wait(app, 700)
    snap(w, "01_welcome_light.png")

    w.open_folder(str(DEMO))
    wait(app, 2200)
    snap(w, "02_folder_light.png")

    index = next(
        (i for i, item in enumerate(w._visible_items) if item.name == "海边日落.jpg"), 0
    )
    w._open_viewer_at(index)
    wait(app, 1400)
    snap(w, "03_viewer_light.png")
    viewer = w._viewer
    try:
        item = viewer.current_item()
        convert = ConvertDialog(
            w,
            file_name=item.name if item else "photo.jpg",
            current_format=item.ext if item else ".jpg",
        )
        convert.show()
        wait(app, 350)
        snap(convert, "11_convert_light.png")
        convert.close()
        wait(app, 120)

        info = viewer._build_image_info_dialog()
        if info is not None:
            info.show()
            wait(app, 350)
            snap(info, "12_image_info_light.png")
            info.close()
            wait(app, 120)

        menu, actions = viewer._build_image_context_menu()
        if menu is not None:
            pos = viewer._canvas.mapToGlobal(QPoint(420, 250))
            menu.popup(pos)
            wait(app, 300)
            base = w.grab()
            painter = QPainter(base)
            painter.drawPixmap(w.mapFromGlobal(pos), menu.grab())
            painter.end()
            OUT.mkdir(parents=True, exist_ok=True)
            base.save(str(OUT / "13_context_menu_light.png"))
            print("saved 13_context_menu_light.png", base.width(), base.height(), flush=True)
            menu.close()
            wait(app, 120)
    except Exception as exc:  # noqa: BLE001 - extra screenshots are optional
        print("extra screenshot skipped:", type(exc).__name__, exc, flush=True)

    anim_index = next(
        (i for i, item in enumerate(w._visible_items) if item.name == "星轨动画.gif"), None
    )
    if anim_index is not None:
        w._open_viewer_at(anim_index)
        wait(app, 2200)
        viewer = w._viewer
        print(
            "animation:",
            viewer.is_animated(),
            "frames",
            viewer.animation_frame_count(),
            "loading",
            viewer.is_animation_loading(),
            flush=True,
        )
        if viewer.animation_frame_count() > 1:
            viewer._anim_slider.setValue(min(2, viewer.animation_frame_count() - 1))
            wait(app, 400)
        snap(w, "04_viewer_animation_light.png")

    pdf_index = next(
        (i for i, item in enumerate(w._visible_items) if item.name == "设计稿.pdf"), None
    )
    if pdf_index is not None:
        w._open_viewer_at(pdf_index)
        wait(app, 1600)
        viewer = w._viewer
        if viewer._page_count > 1:
            viewer._pdf_slider.setValue(min(2, viewer._page_count - 1))
            wait(app, 700)
            snap(w, "15_pdf_pager_light.png")

    w._show_folder_page()
    wait(app, 300)
    dlg = SettingsDialog(w._settings, w._store, w)
    dlg.show()
    wait(app, 500)
    snap(dlg, "05_settings_light.png")
    dlg.close()
    wait(app, 150)

    # A real Poly Haven sky HDRI, opened through the normal viewer/tonemap path.
    if HDR_DEMO.is_dir():
        hdr_files = sorted(HDR_DEMO.iterdir())
        if hdr_files:
            hdr_file = next(
                (p for p in hdr_files if p.suffix.lower() == ".hdr"), hdr_files[0]
            )
            w.open_folder(str(HDR_DEMO))
            wait(app, 1200)
            hdr_index = next(
                (i for i, item in enumerate(w._visible_items) if item.name == hdr_file.name),
                0,
            )
            w._open_viewer_at(hdr_index)
            wait(app, 1400)
            snap(w, "14_viewer_hdr_light.png")
            w.open_folder(str(DEMO))
            wait(app, 900)
            w._show_folder_page()
            wait(app, 250)

    # Drive the real theme-switch path: save the setting, rebuild the window.
    w._settings.theme_mode = "dark"
    w._store.save(w._settings)
    w._rebuild_for_theme("dark")
    wait(app, 2500)
    windows = [
        top
        for top in app.topLevelWidgets()
        if isinstance(top, MainWindow) and top.isVisible()
    ]
    if not windows:
        raise RuntimeError("theme rebuild did not leave a visible main window")
    dark = windows[-1]
    dark.resize(1320, 860)
    wait(app, 700)
    snap(dark, "06_folder_dark.png")

    dlg2 = SettingsDialog(dark._settings, dark._store, dark)
    dlg2.show()
    wait(app, 500)
    snap(dlg2, "07_settings_dark.png")
    dlg2.close()
    wait(app, 150)

    dark._show_welcome()
    wait(app, 600)
    snap(dark, "08_welcome_dark.png")

    dark.open_folder(str(DEMO))
    wait(app, 1200)
    index = next(
        (i for i, item in enumerate(dark._visible_items) if item.name == "城市夜色.png"), 0
    )
    dark._open_viewer_at(index)
    wait(app, 1500)
    snap(dark, "09_viewer_dark.png")

    dark.close()
    print("capture complete", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
