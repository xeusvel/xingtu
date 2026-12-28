"""Main window: sidebar, folder browsing, welcome screen and flow wiring."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QByteArray, QPoint, QRectF, QSize, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QColor,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPen,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import config
from ..media import (
    SORT_LABELS,
    FolderScanError,
    MediaItem,
    filter_items,
    format_size,
    kind_for_path,
    scan_folder,
    sort_items,
    summary_text,
)
from ..settings import AppSettings, SettingsStore
from . import icons, theme
from .gallery import GalleryView
from .viewer import ViewerPage
from .welcome import WelcomePage
from .widgets import (
    ElidedLabel,
    SearchField,
    Toast,
    make_button,
    make_tool_button,
)


def _same_path(first: str | os.PathLike[str], second: str | os.PathLike[str]) -> bool:
    try:
        return os.path.normcase(os.path.abspath(str(first))) == os.path.normcase(
            os.path.abspath(str(second))
        )
    except OSError:
        return False


class _DropOverlay(QWidget):
    """A calm full-window prompt shown while files/folders are dragged over us."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor(20, 20, 20, 220))
        inset = 28.0
        frame = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        pen = QPen(QColor("#E6E6E6"), 2.0, Qt.PenStyle.DashLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(QColor(255, 255, 255, 10))
        painter.drawRoundedRect(frame, 24, 24)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        logo = icons.logo_pixmap(72)
        painter.drawPixmap(int(cx - 36), int(cy - 128), logo)
        painter.setPen(QColor("#F7F7F7"))
        painter.setFont(theme.make_font(23, 600))
        painter.drawText(
            QRectF(cx - 300, cy - 34, 600, 42),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            "松开，打开它",
        )
        painter.setPen(QColor("#BFBFBF"))
        painter.setFont(theme.make_font(13, 400))
        painter.drawText(
            QRectF(cx - 340, cy + 14, 680, 26),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            "文件夹会被打开浏览，图片会直接进入查看器",
        )
        painter.end()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{config.APP_NAME} · {config.APP_TAGLINE}")
        self.setWindowIcon(icons.app_icon())
        self.resize(1320, 860)
        self.setMinimumSize(1120, 720)
        self.setAcceptDrops(True)

        self._store = SettingsStore()
        self._settings: AppSettings = self._store.load()
        self._folder: Path | None = None
        # True while the viewer was entered from a single file (Explorer,
        # "打开一张图片", drag-drop or second-instance file).  Going back in
        # that mode exits XingTu instead of revealing the folder library.
        self._single_file_mode = False
        self._all_items: list[MediaItem] = []
        self._visible_items: list[MediaItem] = []
        self._filter_text = ""
        self._history: list[Path] = []
        self._history_index = -1
        self._empty_action_cb = None
        self._toast: Toast | None = None
        self._drop_overlay: _DropOverlay | None = None

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(160)
        self._search_timer.timeout.connect(self._apply_filter_now)

        self._build_ui()
        self._connect_signals()
        self._build_shortcuts()
        self._restore_window_state()
        self._startup()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        self._root_stack = QStackedWidget(self)
        self._root_stack.setStyleSheet(f"QStackedWidget {{ background-color: {theme.BG}; }}")
        self.setCentralWidget(self._root_stack)

        self._shell = QWidget(self._root_stack)
        self._shell.setObjectName("shellRoot")
        self._shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        shell_layout = QHBoxLayout(self._shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        self._sidebar = self._build_sidebar()
        shell_layout.addWidget(self._sidebar)

        content_host = QWidget(self._shell)
        content_host.setObjectName("contentRoot")
        content_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        content_layout = QVBoxLayout(content_host)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        top_row = QWidget(content_host)
        top_row.setStyleSheet("background: transparent;")
        top_layout = QHBoxLayout(top_row)
        top_layout.setContentsMargins(0, 12, 22, 0)
        top_layout.setSpacing(0)
        top_layout.addStretch(1)
        self._settings_btn = make_button(
            "设置",
            "ghost",
            icon_name="settings",
            parent=top_row,
            height=36,
            icon_size=17,
            tooltip="设置（Ctrl+,）",
        )
        self._settings_btn.clicked.connect(self._open_settings)
        top_layout.addWidget(self._settings_btn)
        content_layout.addWidget(top_row)

        self._content_stack = QStackedWidget(content_host)
        self._content_stack.setStyleSheet(f"QStackedWidget {{ background-color: {theme.BG}; }}")
        self._welcome_page = WelcomePage(self._content_stack)
        self._folder_page = self._build_folder_page()
        self._content_stack.addWidget(self._welcome_page)
        self._content_stack.addWidget(self._folder_page)
        content_layout.addWidget(self._content_stack, 1)
        shell_layout.addWidget(content_host, 1)

        self._viewer = ViewerPage(
            self._root_stack,
            show_filmstrip=self._settings.show_filmstrip,
            autoplay_animations=self._settings.autoplay_animations,
        )
        self._root_stack.addWidget(self._shell)
        self._root_stack.addWidget(self._viewer)

        self._toast = Toast(self._root_stack)
        self._drop_overlay = _DropOverlay(self._root_stack)
        self._refresh_sort_ui()

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame(self._shell)
        sidebar.setObjectName("sidebar")
        sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        sidebar.setFixedWidth(224)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 22, 16, 18)
        layout.setSpacing(0)

        brand = QWidget(sidebar)
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(8, 0, 0, 0)
        brand_layout.setSpacing(10)
        logo = QLabel(brand)
        logo.setPixmap(icons.logo_pixmap(42))
        logo.setFixedSize(42, 42)
        wordmark_box = QVBoxLayout()
        wordmark_box.setContentsMargins(0, 0, 0, 0)
        wordmark_box.setSpacing(0)
        wordmark = QLabel(config.APP_NAME, brand)
        wordmark.setStyleSheet(
            f"color: {theme.TEXT}; font-size: 22px; font-weight: 700; background: transparent;"
        )
        tagline = QLabel(config.APP_TAGLINE, brand)
        tagline.setStyleSheet(
            f"color: {theme.TEXT_3}; font-size: 11px; background: transparent;"
        )
        wordmark_box.addWidget(wordmark)
        wordmark_box.addWidget(tagline)
        brand_layout.addWidget(logo)
        brand_layout.addLayout(wordmark_box)
        brand_layout.addStretch(1)
        layout.addWidget(brand)
        layout.addSpacing(26)

        eyebrow = QLabel("快速访问", sidebar)
        eyebrow.setProperty("role", "eyebrow")
        eyebrow.setContentsMargins(10, 0, 0, 0)
        layout.addWidget(eyebrow)
        layout.addSpacing(8)

        quick_locations = [
            (
                QStandardPaths.StandardLocation.PicturesLocation,
                "图片",
                "images",
            ),
            (QStandardPaths.StandardLocation.DesktopLocation, "桌面", "desktop"),
            (
                QStandardPaths.StandardLocation.DownloadLocation,
                "下载",
                "download",
            ),
        ]
        added_quick = 0
        for location, label, icon_name in quick_locations:
            location_path = QStandardPaths.writableLocation(location)
            if not location_path or not Path(location_path).is_dir():
                continue
            button = make_button(
                label,
                "nav",
                icon_name=icon_name,
                parent=sidebar,
                height=38,
                icon_size=18,
                tooltip=location_path,
            )
            button.clicked.connect(
                lambda checked=False, path=location_path: self.open_folder(path)
            )
            layout.addWidget(button)
            added_quick += 1
        if not added_quick:
            fallback = make_button(
                "主文件夹",
                "nav",
                icon_name="folder",
                parent=sidebar,
                height=38,
                icon_size=18,
                tooltip=str(Path.home()),
            )
            fallback.clicked.connect(
                lambda checked=False, path=str(Path.home()): self.open_folder(path)
            )
            layout.addWidget(fallback)

        layout.addSpacing(22)
        recent_title = QLabel("最近打开", sidebar)
        recent_title.setProperty("role", "eyebrow")
        recent_title.setContentsMargins(10, 0, 0, 0)
        layout.addWidget(recent_title)
        layout.addSpacing(8)
        self._recents_host = QWidget(sidebar)
        self._recents_layout = QVBoxLayout(self._recents_host)
        self._recents_layout.setContentsMargins(0, 0, 0, 0)
        self._recents_layout.setSpacing(2)
        layout.addWidget(self._recents_host)
        layout.addStretch(1)
        return sidebar

    def _build_folder_page(self) -> QWidget:
        page = QWidget(self._content_stack)
        page.setObjectName("folderPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)

        # --- slim top bar: history, current path, search -------------------
        top = QWidget(page)
        top.setFixedHeight(56)
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(28, 12, 28, 6)
        top_layout.setSpacing(8)
        self._history_back_btn = make_tool_button(
            "arrow-left", "后退到上一个文件夹", variant="ghost", size=34, icon_size=19
        )
        self._history_forward_btn = make_tool_button(
            "arrow-right", "前进", variant="ghost", size=34, icon_size=19
        )
        self._history_back_btn.setEnabled(False)
        self._history_forward_btn.setEnabled(False)
        top_layout.addWidget(self._history_back_btn)
        top_layout.addWidget(self._history_forward_btn)
        top_layout.addSpacing(2)

        self._path_frame = QFrame(top)
        self._path_frame.setObjectName("pathBar")
        self._path_frame.setFixedHeight(36)
        self._path_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        path_layout = QHBoxLayout(self._path_frame)
        path_layout.setContentsMargins(10, 0, 12, 0)
        path_layout.setSpacing(6)
        path_icon = QLabel(self._path_frame)
        path_icon.setPixmap(icons.pixmap("folder", theme.TEXT_3, 17))
        path_icon.setFixedSize(18, 18)
        path_layout.addWidget(path_icon)
        self._path_label = ElidedLabel("", self._path_frame, mode=Qt.TextElideMode.ElideMiddle)
        self._path_label.setObjectName("pathLabel")
        path_layout.addWidget(self._path_label, 1)
        top_layout.addWidget(self._path_frame, 1)

        self._search = SearchField(top, placeholder="搜索当前文件夹")
        top_layout.addWidget(self._search)
        page_layout.addWidget(top)

        # --- headline + primary actions ------------------------------------
        header = QWidget(page)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(28, 8, 28, 12)
        header_layout.setSpacing(10)
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(2)
        self._folder_title = ElidedLabel("", header, mode=Qt.TextElideMode.ElideMiddle)
        self._folder_title.setObjectName("folderTitle")
        self._folder_title.setMinimumHeight(38)
        self._summary_label = QLabel("", header)
        self._summary_label.setProperty("role", "secondary")
        self._summary_label.setStyleSheet(f"color: {theme.TEXT_2}; font-size: 12px;")
        title_column.addWidget(self._folder_title)
        title_column.addWidget(self._summary_label)
        header_layout.addLayout(title_column, 1)

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(6)
        self._sort_btn = make_button(
            "按名称",
            "secondary",
            icon_name="sort",
            parent=header,
            height=36,
            icon_size=17,
            tooltip="排序方式",
        )
        self._sort_btn.setProperty("hasMenu", "true")
        self._sort_menu = QMenu(self)
        self._sort_actions: dict[str, QAction] = {}
        for key, label in (("name", "名称"), ("date", "修改时间"), ("size", "文件大小"), ("kind", "文件类型")):
            action = self._sort_menu.addAction(label)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked=False, sort_key=key: self._set_sort(sort_key)
            )
            self._sort_actions[key] = action
        self._sort_menu.addSeparator()
        self._sort_desc_action = self._sort_menu.addAction("倒序排列")
        self._sort_desc_action.setCheckable(True)
        self._sort_desc_action.triggered.connect(self._on_sort_desc_triggered)
        self._sort_btn.setMenu(self._sort_menu)

        self._refresh_btn = make_tool_button(
            "refresh", "重新读取当前文件夹 (F5)", variant="ghost", size=36, icon_size=19
        )
        self._batch_btn = make_button(
            "批量处理",
            "secondary",
            icon_name="sliders",
            parent=header,
            height=36,
            icon_size=17,
            min_width=104,
            tooltip="批量转换 / 批量重命名",
        )
        self._open_folder_btn = make_button(
            "打开文件夹",
            "primary",
            icon_name="folder",
            parent=header,
            height=36,
            icon_size=17,
            min_width=122,
            tooltip="选择要浏览的文件夹 (Ctrl+O)",
        )
        controls.addWidget(self._sort_btn)
        controls.addWidget(self._refresh_btn)
        controls.addSpacing(2)
        controls.addWidget(self._batch_btn)
        controls.addWidget(self._open_folder_btn)
        header_layout.addLayout(controls)
        page_layout.addWidget(header)

        # --- gallery / empty state -----------------------------------------
        self._gallery_stack = QStackedWidget(page)
        self._gallery_stack.setStyleSheet("QStackedWidget { background: transparent; }")
        self._gallery = GalleryView(self._gallery_stack)
        self._empty_page = self._build_empty_state()
        self._gallery_stack.addWidget(self._gallery)
        self._gallery_stack.addWidget(self._empty_page)
        page_layout.addWidget(self._gallery_stack, 1)
        return page

    def _build_empty_state(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 24, 24, 36)
        layout.setSpacing(0)
        layout.addStretch(1)
        icon_wrap = QFrame(page)
        icon_wrap.setObjectName("emptyIconWrap")
        icon_wrap.setFixedSize(68, 68)
        wrap_layout = QHBoxLayout(icon_wrap)
        wrap_layout.setContentsMargins(0, 0, 0, 0)
        self._empty_icon = QLabel(icon_wrap)
        self._empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        wrap_layout.addWidget(self._empty_icon, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon_wrap, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(16)
        self._empty_title = QLabel("", page)
        self._empty_title.setProperty("role", "subtitle")
        self._empty_title.setStyleSheet(
            f"color: {theme.TEXT}; font-size: 17px; font-weight: 600; background: transparent;"
        )
        self._empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._empty_title)
        layout.addSpacing(8)
        self._empty_subtitle = QLabel("", page)
        self._empty_subtitle.setProperty("role", "caption")
        self._empty_subtitle.setStyleSheet(
            f"color: {theme.TEXT_2}; font-size: 13px; background: transparent;"
        )
        self._empty_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_subtitle.setWordWrap(True)
        self._empty_subtitle.setMaximumWidth(540)
        layout.addWidget(self._empty_subtitle, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(18)
        self._empty_action = make_button(
            "打开文件夹",
            "secondary",
            icon_name="folder",
            parent=page,
            height=38,
            icon_size=17,
            min_width=124,
        )
        self._empty_action.clicked.connect(self._on_empty_action)
        layout.addWidget(self._empty_action, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        return page

    def _connect_signals(self) -> None:
        self._welcome_page.open_folder_requested.connect(self._choose_folder)
        self._welcome_page.open_file_requested.connect(self._choose_file)
        self._welcome_page.recent_requested.connect(self._open_recent)
        self._gallery.item_activated.connect(self._open_viewer_for_item)
        self._gallery.selection_changed.connect(self._update_summary)
        self._gallery.batch_requested.connect(self._open_batch_dialog)
        self._gallery.reveal_requested.connect(self._reveal_item)
        self._gallery.toast_requested.connect(self._show_toast)
        self._history_back_btn.clicked.connect(lambda: self._go_history(-1))
        self._history_forward_btn.clicked.connect(lambda: self._go_history(1))
        self._search.textChanged.connect(self._on_search_text_changed)
        self._sort_btn.setMenu(self._sort_menu)
        self._refresh_btn.clicked.connect(self._refresh_folder)
        self._batch_btn.clicked.connect(lambda: self._open_batch_dialog(None))
        self._open_folder_btn.clicked.connect(self._choose_folder)
        self._viewer.back_requested.connect(self._on_viewer_back)
        self._viewer.edit_requested.connect(self._on_viewer_edit_requested)
        self._viewer.copy_saved.connect(
            lambda path: self._on_copy_saved(path, "已保存旋转副本")
        )
        self._viewer.current_changed.connect(self._update_window_title)
        self._viewer.settings_requested.connect(self._open_settings)
        self._viewer.reveal_requested.connect(self._reveal_item)
        self._viewer.toast_requested.connect(
            lambda text: self._show_toast(text, kind="success")
        )

    def _build_shortcuts(self) -> None:
        self._shortcuts: list[QShortcut] = []
        for key, slot in (
            ("Ctrl+O", self._shortcut_open_folder),
            ("Ctrl+Shift+O", self._shortcut_open_file),
            ("Ctrl+F", self._shortcut_search),
            ("F5", self._shortcut_refresh),
            ("Ctrl+,", self._open_settings),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(slot)
            self._shortcuts.append(shortcut)

    # --------------------------------------------------------- window setup
    def _restore_window_state(self) -> None:
        encoded = self._settings.window_geometry
        if encoded:
            try:
                geometry = QByteArray.fromBase64(encoded.encode("ascii"))
                if not geometry.isEmpty():
                    self.restoreGeometry(geometry)
            except Exception:  # noqa: BLE001
                pass
        self._welcome_page.set_recents(self._settings.recent_folders)
        self._refresh_sort_ui()
        self._rebuild_recents()

    def _startup(self) -> None:
        last = self._settings.last_folder
        if last and Path(last).is_dir():
            if self.open_folder(last, push_history=True):
                return
        self._show_welcome()

    # --------------------------------------------------------- settings / theme
    def _open_settings(self) -> None:
        if self._root_stack.currentWidget() is self._viewer:
            # Keep the settings dialog above whatever page is currently visible.
            self._viewer.exit_fullscreen()
        from .settings_dialog import SettingsDialog

        dialog = SettingsDialog(self._settings, self._store, self)
        if not dialog.exec():
            return
        self._viewer.set_show_filmstrip(self._settings.show_filmstrip)
        self._viewer.set_autoplay_animations(self._settings.autoplay_animations)
        if dialog.cache_cleared and self._root_stack.currentWidget() is self._shell:
            if self._folder is not None:
                self._refresh_folder()
        if self._settings.theme_mode != theme.current_mode():
            self._rebuild_for_theme(self._settings.theme_mode)
            return
        self._show_toast("设置已保存")

    def _rebuild_for_theme(self, mode: str) -> None:
        """Apply a new appearance by rebuilding the window (clean, instant)."""

        app = QApplication.instance()
        viewer_open = self._root_stack.currentWidget() is self._viewer
        single_file = self._single_file_mode
        viewer_item = self._viewer.current_item() if viewer_open else None
        viewer_path = str(viewer_item.path) if viewer_item is not None else None
        self._save_settings()
        theme.set_mode(mode)
        if app is not None:
            theme.apply_theme(app)
        # Avoid the unsaved-rotation prompt: the viewer is being replaced, not
        # closed by the user.  The new window opens the same folder/item.
        self._viewer.shutdown()
        new_window = MainWindow()
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        new_window.show()
        try:
            from ..app import _apply_caption_colors

            _apply_caption_colors(new_window)
        except Exception:  # noqa: BLE001 - cosmetic
            pass
        if viewer_path is not None:
            new_window._set_single_file_mode(single_file)
            new_window._open_viewer_by_path(viewer_path)
        self.hide()
        self.deleteLater()

    def _save_settings(self) -> None:
        if not self.isFullScreen():
            try:
                self._settings.window_geometry = bytes(
                    self.saveGeometry().toBase64()
                ).decode("ascii")
            except Exception:  # noqa: BLE001
                pass
        if self._folder is not None:
            self._settings.last_folder = str(self._folder)
        self._store.save(self._settings)

    def closeEvent(self, event):  # noqa: N802
        if (
            self._root_stack.currentWidget() is self._viewer
            and self._viewer.rotation % 360 != 0
            and not self._viewer._confirm_discard_rotation()
        ):
            event.ignore()
            return
        self._viewer.shutdown()
        self._save_settings()
        super().closeEvent(event)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if self._drop_overlay is not None:
            self._drop_overlay.setGeometry(self._root_stack.rect())

    # --------------------------------------------------------- page switching
    def _show_welcome(self) -> None:
        self._viewer.exit_fullscreen()
        self._set_single_file_mode(False)
        self._root_stack.setCurrentWidget(self._shell)
        self._content_stack.setCurrentWidget(self._welcome_page)
        self._update_window_title()

    def _show_folder_page(self) -> None:
        self._viewer.exit_fullscreen()
        self._set_single_file_mode(False)
        self._root_stack.setCurrentWidget(self._shell)
        self._content_stack.setCurrentWidget(self._folder_page)
        self._update_window_title()
        QTimer.singleShot(0, self._focus_library)

    def _set_single_file_mode(self, enabled: bool) -> None:
        """Remember whether the viewer is a quick single-file view."""

        self._single_file_mode = bool(enabled)
        self._viewer.set_back_mode(self._single_file_mode)

    def _focus_library(self) -> None:
        if (
            self._root_stack.currentWidget() is self._shell
            and self._content_stack.currentWidget() is self._folder_page
        ):
            self._gallery.setFocus()

    def _update_window_title(self) -> None:
        if self._root_stack.currentWidget() is self._viewer:
            item = self._viewer.current_item()
            self.setWindowTitle(
                f"{item.name} — {config.APP_NAME}" if item is not None else config.APP_NAME
            )
            return
        if (
            self._content_stack.currentWidget() is self._folder_page
            and self._folder is not None
        ):
            name = self._folder.name or str(self._folder)
            self.setWindowTitle(f"{name} — {config.APP_NAME}")
        else:
            self.setWindowTitle(f"{config.APP_NAME} · {config.APP_TAGLINE}")

    # --------------------------------------------------------- folder loading
    def open_target(self, path: str | os.PathLike[str]) -> bool:
        """Open a folder, or open a single file in the viewer."""

        target = Path(path).expanduser()
        if target.is_dir():
            return self.open_folder(target)
        if target.is_file():
            return self._open_single_file(target)
        self._show_toast("找不到这个路径，它可能已被移动或删除。", kind="error")
        return False

    def open_folder(
        self,
        path: str | os.PathLike[str],
        *,
        push_history: bool = True,
        select_path: str | os.PathLike[str] | None = None,
        open_viewer: bool = False,
        clear_filter: bool = True,
        single_file: bool = False,
    ) -> bool:
        folder = Path(path).expanduser()
        if not folder.is_dir():
            self._show_toast("找不到这个文件夹，它可能已被移动或删除。", kind="error", duration=4000)
            return False
        ok = self._scan_and_set(
            folder, push_history=push_history, clear_filter=clear_filter
        )
        if not ok:
            return False
        self._show_folder_page()
        # _show_folder_page resets quick-view; re-apply for single-file opens.
        self._set_single_file_mode(single_file)
        if select_path is not None:
            self._gallery.select_path(select_path)
        if open_viewer:
            wanted = select_path
            if wanted is None and self._visible_items:
                wanted = self._visible_items[0].path
            if wanted is not None and not self._open_viewer_by_path(wanted):
                self._show_toast("没有找到这个文件，它可能已被移动或删除。", kind="error")
        return True

    def _scan_and_set(
        self, folder: Path, *, push_history: bool, clear_filter: bool
    ) -> bool:
        try:
            items = scan_folder(folder)
        except FolderScanError as exc:
            self._show_toast(str(exc), kind="error", duration=4200)
            return False
        self._folder = folder.resolve()
        self._all_items = items
        if clear_filter:
            self._reset_filter()
        if push_history:
            self._push_history(self._folder)
        self._remember_folder(self._folder)
        self._refresh_sort_ui()
        self._apply_view()
        self._update_history_buttons()
        return True

    def _remember_folder(self, folder: Path) -> None:
        self._settings.add_recent(folder, limit=8)
        self._store.save(self._settings)
        self._rebuild_recents()
        self._welcome_page.set_recents(self._settings.recent_folders)

    def _reset_filter(self) -> None:
        self._search_timer.stop()
        self._search.blockSignals(True)
        self._search.clear()
        self._search.blockSignals(False)
        self._filter_text = ""

    def _apply_view(self) -> None:
        ordered = sort_items(
            self._all_items, self._settings.sort_key, self._settings.sort_desc
        )
        query = self._filter_text.strip()
        visible = filter_items(ordered, query) if query else ordered
        self._visible_items = list(visible)
        self._gallery.set_items(self._visible_items)
        if not self._all_items:
            self._gallery_stack.setCurrentWidget(self._empty_page)
            self._set_empty_state(
                "images",
                "这个文件夹里还没有可看的图片",
                "支持 JPG、PNG、WebP、HEIC、AVIF、HDR/EXR、RAW、SVG、CAD、PSD/PSB、PDF 和 AI。\n换一个装图片的文件夹试试。",
                "换个文件夹",
                self._choose_folder,
                "folder",
            )
        elif not self._visible_items:
            self._gallery_stack.setCurrentWidget(self._empty_page)
            self._set_empty_state(
                "search",
                "没有找到匹配的图片",
                f"没有名称包含“{query}”的文件。\n试试更短的关键词，或者清空搜索。",
                "清空搜索",
                self._clear_search,
                "close",
            )
        else:
            self._gallery_stack.setCurrentWidget(self._gallery)
        self._update_folder_header()
        self._update_summary()

    def _update_folder_header(self) -> None:
        if self._folder is None:
            self._folder_title.set_full_text("")
            self._path_label.set_full_text("")
            self._folder_title.setToolTip("")
            self._path_frame.setToolTip("")
            return
        name = self._folder.name or str(self._folder)
        self._folder_title.set_full_text(name)
        self._folder_title.setToolTip(str(self._folder))
        self._path_label.set_full_text(str(self._folder))
        self._path_label.setToolTip(str(self._folder))
        self._path_frame.setToolTip(str(self._folder))
        self._update_window_title()

    def _update_summary(self) -> None:
        selected_count = len(self._gallery.selected_items())
        query = self._filter_text.strip()
        if query:
            text = f"找到 {len(self._visible_items)} 项（共 {len(self._all_items)} 项）"
        else:
            text = summary_text(self._all_items)
        if selected_count:
            text += f" · 已选 {selected_count} 项"
        self._summary_label.setText(text)
        has_items = bool(self._visible_items)
        self._batch_btn.setEnabled(has_items)
        if selected_count:
            self._batch_btn.setToolTip(
                f"对选中的 {selected_count} 项（或当前全部 {len(self._visible_items)} 项）批量转换 / 重命名"
            )
        else:
            self._batch_btn.setToolTip("批量转换 / 批量重命名当前列表中的文件")

    def _set_empty_state(
        self,
        icon_name: str,
        title: str,
        subtitle: str,
        action_text: str,
        callback,
        action_icon: str,
    ) -> None:
        self._empty_icon.setPixmap(icons.pixmap(icon_name, theme.ACCENT, 34))
        self._empty_title.setText(title)
        self._empty_subtitle.setText(subtitle)
        self._empty_action_cb = callback
        self._empty_action.setText(action_text)
        self._empty_action.setIcon(icons.icon(action_icon, theme.TEXT_2, 17, active_color=theme.TEXT))
        self._empty_action.setIconSize(QSize(17, 17))
        self._empty_action.setVisible(bool(action_text))

    def _on_empty_action(self) -> None:
        callback = self._empty_action_cb
        if callable(callback):
            callback()

    # --------------------------------------------------------- history
    def _push_history(self, folder: Path) -> None:
        if (
            0 <= self._history_index < len(self._history)
            and _same_path(self._history[self._history_index], folder)
        ):
            return
        self._history = self._history[: self._history_index + 1]
        self._history.append(folder)
        self._history_index = len(self._history) - 1
        self._update_history_buttons()

    def _update_history_buttons(self) -> None:
        self._history_back_btn.setEnabled(self._history_index > 0)
        self._history_forward_btn.setEnabled(
            0 <= self._history_index < len(self._history) - 1
        )

    def _go_history(self, delta: int) -> None:
        target = self._history_index + delta
        if target < 0 or target >= len(self._history):
            return
        folder = self._history[target]
        if not folder.is_dir():
            self._show_toast("这个文件夹已经不存在了。", kind="error")
            return
        if self._scan_and_set(folder, push_history=False, clear_filter=True):
            self._history_index = target
            self._update_history_buttons()
            self._show_folder_page()

    # --------------------------------------------------------- sorting/search
    def _refresh_sort_ui(self) -> None:
        key = self._settings.sort_key
        for sort_key, action in self._sort_actions.items():
            action.setChecked(sort_key == key)
        self._sort_desc_action.setChecked(bool(self._settings.sort_desc))
        self._sort_btn.setText(f"按{SORT_LABELS.get(key, '名称')}")
        self._sort_btn.setToolTip(
            f"排序方式：{SORT_LABELS.get(key, '名称')}"
            + ("（倒序）" if self._settings.sort_desc else "（正序）")
        )

    def _set_sort(self, key: str) -> None:
        if key not in SORT_LABELS:
            return
        if self._settings.sort_key == key:
            self._refresh_sort_ui()
            return
        self._settings.sort_key = key
        self._store.save(self._settings)
        self._refresh_sort_ui()
        self._apply_view()

    def _on_sort_desc_triggered(self, checked: bool) -> None:
        self._settings.sort_desc = bool(checked)
        self._store.save(self._settings)
        self._refresh_sort_ui()
        self._apply_view()

    def _on_search_text_changed(self, text: str) -> None:
        del text
        self._search_timer.start()

    def _apply_filter_now(self) -> None:
        query = self._search.text().strip()
        if query == self._filter_text:
            return
        self._filter_text = query
        self._apply_view()

    def _clear_search(self) -> None:
        self._reset_filter()
        self._apply_view()
        self._search.setFocus()

    def _refresh_folder(self) -> None:
        if self._folder is None:
            return
        if self._scan_and_set(
            self._folder, push_history=False, clear_filter=False
        ):
            self._show_toast("文件夹已刷新", kind="success", duration=1700)

    # --------------------------------------------------------- recents / quick actions
    def _rebuild_recents(self) -> None:
        while self._recents_layout.count():
            item = self._recents_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        folders = self._settings.recent_folders[:5]
        if not folders:
            empty = QLabel("打开过的文件夹会出现在这里", self._recents_host)
            empty.setProperty("role", "hint")
            empty.setWordWrap(True)
            empty.setContentsMargins(10, 2, 4, 2)
            self._recents_layout.addWidget(empty)
            return
        metrics = QFontMetrics(theme.make_font(13, 500))
        for entry in folders:
            path = Path(entry)
            name = path.name or str(path)
            display = metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, 136)
            button = make_button(
                display,
                "nav",
                icon_name="folder",
                parent=self._recents_host,
                height=38,
                icon_size=17,
                tooltip=str(path),
            )
            button.clicked.connect(
                lambda checked=False, value=entry: self._open_recent(value)
            )
            self._recents_layout.addWidget(button)

    def _open_recent(self, entry: str) -> None:
        path = Path(entry)
        if path.is_dir():
            self.open_folder(path)
            return
        self._settings.remove_recent(entry)
        self._store.save(self._settings)
        self._rebuild_recents()
        self._welcome_page.set_recents(self._settings.recent_folders)
        self._show_toast("这个文件夹已经不存在了，已从最近列表移除。", kind="error", duration=3600)

    def _choose_folder(self) -> None:
        start = self._folder if self._folder and self._folder.is_dir() else None
        if start is None:
            pictures = QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.PicturesLocation
            )
            start = Path(pictures) if pictures and Path(pictures).is_dir() else Path.home()
        chosen = QFileDialog.getExistingDirectory(
            self, "选择要浏览的文件夹", str(start)
        )
        if chosen:
            self.open_folder(chosen)

    def _choose_file(self) -> None:
        start = self._folder if self._folder and self._folder.is_dir() else None
        if start is None:
            pictures = QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.PicturesLocation
            )
            start = Path(pictures) if pictures and Path(pictures).is_dir() else Path.home()
        chosen, _ = QFileDialog.getOpenFileName(
            self, "打开一个文件", str(start), config.OPEN_FILE_FILTER
        )
        if chosen:
            self._open_single_file(chosen)

    def _open_single_file(self, path: str | os.PathLike[str]) -> bool:
        file_path = Path(path).expanduser()
        if not file_path.is_file():
            self._show_toast("找不到这个文件，它可能已被移动或删除。", kind="error")
            return False
        if kind_for_path(file_path) is None:
            self._show_toast(
                "这个文件格式暂时不支持预览。支持常见图片、HEIC/AVIF、HDR/EXR、相机 RAW、SVG、CAD 图纸、PSD/PSB、PDF 和 PDF 兼容的 AI。",
                kind="error",
                duration=4000,
            )
            return False
        return self.open_folder(
            file_path.parent,
            push_history=True,
            select_path=file_path,
            open_viewer=True,
            single_file=True,
        )

    # --------------------------------------------------------- viewer
    def _open_viewer_for_item(self, item: MediaItem) -> None:
        self._set_single_file_mode(False)
        for index, candidate in enumerate(self._visible_items):
            if _same_path(candidate.path, item.path):
                self._open_viewer_at(index)
                return

    def _open_viewer_by_path(self, path: str | os.PathLike[str]) -> bool:
        for index, candidate in enumerate(self._visible_items):
            if _same_path(candidate.path, path):
                self._open_viewer_at(index)
                return True
        return False

    def _open_viewer_at(self, index: int) -> None:
        if not self._visible_items or index < 0 or index >= len(self._visible_items):
            return
        self._viewer.exit_fullscreen()
        self._root_stack.setCurrentWidget(self._viewer)
        self._viewer.set_items(self._visible_items, index)
        self._update_window_title()

    def _on_viewer_back(self) -> None:
        self._viewer.exit_fullscreen()
        if self._single_file_mode:
            # Single-file quick view: leaving the viewer exits the app instead
            # of dropping the user into the folder library behind it.
            self.close()
            return
        item = self._viewer.current_item()
        path = item.path if item is not None else None
        self._root_stack.setCurrentWidget(self._shell)
        self._content_stack.setCurrentWidget(self._folder_page)
        if path is not None:
            self._gallery.select_path(path)
        self._update_window_title()
        QTimer.singleShot(0, self._focus_library)

    def _on_viewer_edit_requested(self, kind: str) -> None:
        item = self._viewer.current_item()
        if item is None or item.kind != config.KIND_IMAGE:
            return
        rotation = self._viewer.rotation
        try:
            if kind == "crop":
                from .crop_dialog import CropDialog

                dialog = CropDialog(item.path, rotation=rotation, parent=self)
            else:
                from .adjust_dialog import AdjustDialog

                dialog = AdjustDialog(
                    item.path, rotation=rotation, parent=self, mode="adjust"
                )
        except Exception as exc:  # noqa: BLE001
            self._show_toast(f"无法打开编辑窗口：{exc}", kind="error", duration=4000)
            return
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.saved_path:
            label = "已保存裁剪副本" if kind == "crop" else "已保存调整后的副本"
            self._on_copy_saved(dialog.saved_path, label)

    def _on_copy_saved(self, path: str | os.PathLike[str], message: str) -> None:
        target = Path(path).expanduser()
        parent = target.parent
        if self._folder is None or not _same_path(self._folder, parent):
            if not self._scan_and_set(parent, push_history=True, clear_filter=True):
                return
        else:
            if not self._scan_and_set(
                self._folder, push_history=False, clear_filter=True
            ):
                return
        self._root_stack.setCurrentWidget(self._viewer)
        self._content_stack.setCurrentWidget(self._folder_page)
        self._update_history_buttons()
        opened = self._open_viewer_by_path(target)
        if opened:
            self._show_toast(message, kind="success")
        else:
            self._show_toast("副本已保存，但没能在当前文件夹中定位到它。", kind="info")

    # --------------------------------------------------------- batch / misc
    def _open_batch_dialog(self, items_from_signal: list[MediaItem] | None) -> None:
        if self._folder is None or not self._visible_items:
            return
        selected = self._gallery.selected_items()
        try:
            from .batch_dialog import BatchDialog

            dialog = BatchDialog(
                self._folder,
                list(self._visible_items),
                selected,
                parent=self,
                initial_tab="convert",
            )
        except Exception as exc:  # noqa: BLE001
            self._show_toast(f"无法打开批量处理窗口：{exc}", kind="error", duration=4000)
            return
        dialog.exec()
        if getattr(dialog, "changed", False):
            if self._scan_and_set(
                self._folder, push_history=False, clear_filter=True
            ):
                self._show_folder_page()
                self._show_toast("批量处理完成，文件夹已刷新。", kind="success")

    def _reveal_item(self, item: MediaItem) -> None:
        try:
            subprocess.Popen(
                ["explorer.exe", "/select,", os.path.normpath(str(item.path))]
            )
        except Exception as exc:  # noqa: BLE001
            self._show_toast(f"无法在资源管理器中显示：{exc}", kind="error")

    def _show_toast(self, text: str, kind: str = "info", duration: int = 2800) -> None:
        if self._toast is not None:
            self._toast.show_message(text, kind=kind, duration=duration)

    # --------------------------------------------------------- shortcuts
    def _library_active(self) -> bool:
        return self._root_stack.currentWidget() is self._shell

    def _shortcut_open_folder(self) -> None:
        if self._library_active():
            self._choose_folder()

    def _shortcut_open_file(self) -> None:
        if self._library_active():
            self._choose_file()

    def _shortcut_search(self) -> None:
        if self._library_active() and self._content_stack.currentWidget() is self._folder_page:
            self._search.setFocus()
            self._search.selectAll()

    def _shortcut_refresh(self) -> None:
        if self._library_active() and self._content_stack.currentWidget() is self._folder_page:
            self._refresh_folder()

    # --------------------------------------------------------- drag & drop
    @staticmethod
    def _local_paths(mime) -> list[Path]:  # noqa: ANN001
        if not mime.hasUrls():
            return []
        result: list[Path] = []
        for url in mime.urls():
            if url.isLocalFile():
                value = url.toLocalFile()
                if value:
                    result.append(Path(value))
        return result

    def _acceptable_drop(self, paths: list[Path]) -> bool:
        for path in paths:
            if path.is_dir():
                return True
            if path.is_file() and kind_for_path(path) is not None:
                return True
        return False

    def _show_drop_overlay(self) -> None:
        if self._drop_overlay is None:
            return
        self._drop_overlay.setGeometry(self._root_stack.rect())
        self._drop_overlay.show()
        self._drop_overlay.raise_()

    def _hide_drop_overlay(self) -> None:
        if self._drop_overlay is not None:
            self._drop_overlay.hide()

    def dragEnterEvent(self, event):  # noqa: N802
        paths = self._local_paths(event.mimeData())
        if paths and self._acceptable_drop(paths):
            event.acceptProposedAction()
            self._show_drop_overlay()
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802
        paths = self._local_paths(event.mimeData())
        if paths and self._acceptable_drop(paths):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):  # noqa: N802
        self._hide_drop_overlay()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):  # noqa: N802
        self._hide_drop_overlay()
        paths = self._local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        for path in paths:
            if path.is_dir():
                event.acceptProposedAction()
                self.open_folder(path)
                return
        for path in paths:
            if path.is_file() and kind_for_path(path) is not None:
                event.acceptProposedAction()
                self._open_single_file(path)
                return
        event.ignore()
