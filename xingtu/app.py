"""Application entry point for 星图."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from . import config
from .settings import SettingsStore
from .single_instance import SingleInstance
from .ui import icons, theme
from .ui.main_window import MainWindow


def _set_windows_identity() -> None:
    """Give the process its own AppUserModelID so the taskbar groups correctly."""

    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            f"{config.APP_ID}.Viewer.{config.APP_VERSION}"
        )
    except Exception:  # noqa: BLE001 - cosmetic only
        pass


def _apply_caption_colors(window: MainWindow) -> None:
    """Match the native Windows 11 title bar to the active (light/dark) theme."""

    if sys.platform != "win32":
        return
    try:
        import ctypes

        def colorref(value: str) -> int:
            raw = value.lstrip("#")
            red, green, blue = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
            return red | (green << 8) | (blue << 16)

        hwnd = int(window.winId())
        bg = colorref(theme.BG)
        fg = colorref(theme.TEXT)
        border = colorref(theme.BORDER)
        dwm = ctypes.windll.dwmapi
        for attribute, value in ((35, bg), (36, fg), (34, border)):
            data = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))
    except Exception:  # noqa: BLE001 - older Windows builds simply keep the default
        pass


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    # Headless mode for the Explorer thumbnail provider: never starts Qt.
    if "--thumb" in argv:
        from .thumbnail_cli import run_thumbnail_cli

        return run_thumbnail_cli(argv)
    # Installer / command-line helpers: register file types without showing UI.
    if "--register-defaults" in argv or "--register-types" in argv:
        from . import associations

        try:
            saved = SettingsStore().load()
            selected = saved.default_extensions or list(config.ALL_EXTENSIONS)
            if "--register-defaults" in argv:
                result = associations.set_default_viewer(extensions=selected)
            else:
                result = associations.register_file_types(extensions=selected)
            return 0 if (result.success or result.needs_user_confirmation) else 1
        except Exception:
            return 1
    _set_windows_identity()
    try:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    except Exception:  # noqa: BLE001
        pass

    app = QApplication(argv)
    app.setApplicationName(config.APP_ID)
    app.setApplicationDisplayName(config.APP_NAME)
    app.setOrganizationName(config.APP_ID)
    app.setApplicationVersion(config.APP_VERSION)
    app.setWindowIcon(icons.app_icon())

    # One main window per user: a second launch talks to the first instance.
    guard = SingleInstance(parent=app)
    try:
        if guard.notify_existing(argv[1:]):
            return 0
        if not guard.listen():
            guard = None
    except Exception:  # noqa: BLE001 - never lose the app over a socket issue
        guard = None

    theme.set_mode(SettingsStore().load().theme_mode)
    theme.apply_theme(app)

    window = MainWindow()

    # File association / shell "Open with" passes the target as the first argument.
    target = _first_existing_path(argv[1:])
    if target is not None:
        window.open_target(target)

    window.show()
    _apply_caption_colors(window)
    if guard is not None:
        def on_second_launch(args: list[str]) -> None:
            target_path = _first_existing_path(args)
            if target_path is not None:
                window.open_target(target_path)
            _activate_window(window)

        guard.message_received.connect(on_second_launch)
        app.aboutToQuit.connect(guard.close)
    qa_dir = os.environ.get("XINGTU_QA_DIR")
    if qa_dir:
        from .qa import schedule_qa

        schedule_qa(window, app, Path(qa_dir))
    return app.exec()


def _first_existing_path(args: list[str]) -> str | None:
    """Return the first existing file/folder in command-line arguments."""

    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
            continue
        if arg == "--":
            continue
        if arg.startswith("-"):
            if arg in ("--open", "-o"):
                skip_next = False
            continue
        try:
            if Path(arg).exists():
                return arg
        except OSError:
            continue
    return None


def _activate_window(window: MainWindow) -> None:
    """Bring the existing main window to the front (restore if minimized)."""

    try:
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            hwnd = int(window.winId())
            user32 = ctypes.windll.user32
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE only when minimized
            user32.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001 - focus is best-effort
            pass
