"""设置：外观、浏览、默认打开格式、资源管理器缩略图与存储。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import associations, config
from ..settings import AppSettings, SettingsStore
from . import icons, theme
from .widgets import make_button

_SHELL_EXT_CLSID = "{B1C9AB4F-7953-4015-B99B-93FAF7654C5E}"

_EXT_LABELS: dict[str, str] = {
    ".jpg": "JPG",
    ".jpeg": "JPEG",
    ".jpe": "JPE",
    ".jfif": "JFIF",
    ".png": "PNG",
    ".webp": "WebP",
    ".gif": "GIF",
    ".bmp": "BMP",
    ".tif": "TIF",
    ".tiff": "TIFF",
    ".ico": "ICO",
    ".tga": "TGA",
    ".dds": "DDS",
    ".heic": "HEIC",
    ".heif": "HEIF",
    ".avif": "AVIF",
    ".jp2": "JP2",
    ".hdr": "HDR",
    ".exr": "EXR",
    ".svg": "SVG",
    ".svgz": "SVGZ",
    ".cr2": "CR2",
    ".cr3": "CR3",
    ".nef": "NEF",
    ".arw": "ARW",
    ".dng": "DNG",
    ".orf": "ORF",
    ".rw2": "RW2",
    ".raf": "RAF",
    ".dwg": "DWG",
    ".dxf": "DXF",
    ".psd": "PSD",
    ".psb": "PSB",
    ".ai": "AI",
    ".pdf": "PDF",
}
_COMMON_IMAGE_EXTS = (".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".ico")
_DESIGN_EXTS = (".psd", ".psb", ".ai", ".pdf")


def _shell_ext_script_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "shell_ext" / "install_admin.ps1"
    return Path(__file__).resolve().parents[2] / "shell_ext" / "install_admin.ps1"


def _shell_ext_installed() -> bool:
    try:
        import winreg

        winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            rf"Software\Classes\CLSID\{_SHELL_EXT_CLSID}\InprocServer32",
        ).Close()
        return True
    except Exception:  # noqa: BLE001
        return False


class ToggleSwitch(QAbstractButton):
    """Small neutral toggle; clickable and keyboard-accessible."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(46, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(1, 1, -1, -1)
        checked = self.isChecked()
        enabled = self.isEnabled()
        track = QColor(theme.ACCENT if checked else theme.BORDER_STRONG)
        if not enabled:
            track.setAlpha(110)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
        knob_color = QColor(theme.ACCENT_FG if checked else (theme.CARD if not theme.is_dark() else "#D0D0D0"))
        if not enabled:
            knob_color.setAlpha(170)
        painter.setBrush(knob_color)
        knob = 20
        x = rect.right() - knob - 2 if checked else rect.left() + 2
        y = rect.top() + (rect.height() - knob) / 2.0
        painter.drawEllipse(int(x), int(y), knob, knob)
        if self.hasFocus():
            painter.setPen(QPen(QColor(theme.ACCENT), 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 13, 13)


class SettingsDialog(QDialog):
    """设置界面。exec() 返回 Accepted 后，调用方读取 ``settings``。"""

    def __init__(
        self,
        settings: AppSettings,
        store: SettingsStore,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._store = store
        self._theme_choice = settings.theme_mode if settings.theme_mode in ("light", "dark") else "light"
        self._selected_theme_buttons: dict[str, QPushButton] = {}
        self._format_buttons: dict[str, QPushButton] = {}
        self._assoc_status = None
        self._last_assoc_result = None
        self._cache_cleared = False
        self._shell_installed = False
        self._bulk_format_update = False
        self._more_formats_expanded = False

        self.setWindowTitle(f"设置 — {config.APP_NAME}")
        self.setWindowIcon(icons.app_icon())
        self.setModal(True)
        self.setMinimumSize(720, 620)
        self.resize(820, 930)
        self.setSizeGripEnabled(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 24, 20)
        root.setSpacing(16)
        root.addWidget(self._build_header())

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(scroll)
        content.setObjectName("settingsContent")
        content.setStyleSheet(f"QWidget#settingsContent {{ background-color: {theme.BG}; }}")
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setContentsMargins(2, 2, 10, 8)
        self._content_layout.setSpacing(16)

        self._build_appearance_card()
        self._build_browsing_card()
        self._build_formats_card()
        self._build_shell_card()
        self._build_storage_card()
        self._build_about_card()
        self._content_layout.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)
        root.addLayout(self._build_footer())

        self._refresh_association_status()
        self._refresh_shell_status()
        self._refresh_cache_stats()

    # ------------------------------------------------------------------ chrome
    def _build_header(self) -> QWidget:
        header = QWidget(self)
        row = QHBoxLayout(header)
        row.setContentsMargins(2, 0, 6, 0)
        row.setSpacing(11)
        logo = QLabel(header)
        logo.setPixmap(icons.logo_pixmap(34))
        logo.setFixedSize(34, 34)
        row.addWidget(logo)
        title = QLabel("设置", header)
        title.setStyleSheet(
            f"color: {theme.TEXT}; font-size: 24px; font-weight: 700; background: transparent;"
        )
        row.addWidget(title)
        row.addSpacing(4)
        hint = QLabel("外观、文件关联与存储", header)
        hint.setStyleSheet(
            f"color: {theme.TEXT_3}; font-size: 12px; background: transparent;"
        )
        row.addWidget(hint)
        row.addStretch(1)
        return header

    def _card(self, title: str, subtitle: str = "") -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(self)
        card.setProperty("card", "true")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 18, 22, 20)
        layout.setSpacing(13)
        title_label = QLabel(title, card)
        title_label.setStyleSheet(
            f"color: {theme.TEXT}; font-size: 15px; font-weight: 600; background: transparent;"
        )
        layout.addWidget(title_label)
        if subtitle:
            sub = QLabel(subtitle, card)
            sub.setWordWrap(True)
            sub.setStyleSheet(
                f"color: {theme.TEXT_3}; font-size: 12px; background: transparent;"
            )
            layout.addWidget(sub)
        return card, layout

    def _row(self, label_text: str, control: QWidget, tooltip: str) -> QWidget:
        row = QWidget(self)
        row.setMinimumHeight(40)
        row.setToolTip(tooltip)
        row.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 3, 0, 3)
        layout.setSpacing(14)
        label = QLabel(label_text, row)
        label.setStyleSheet(
            f"color: {theme.TEXT}; font-size: 13px; font-weight: 500; background: transparent;"
        )
        label.setToolTip(tooltip)
        layout.addWidget(label)
        layout.addStretch(1)
        control.setToolTip(tooltip)
        layout.addWidget(control)
        return row

    def _feedback(self) -> QLabel:
        label = QLabel("", self)
        label.setWordWrap(True)
        label.setStyleSheet(
            f"color: {theme.TEXT_2}; font-size: 12px; background: transparent;"
        )
        return label

    # ------------------------------------------------------------------ cards
    def _build_appearance_card(self) -> None:
        card, layout = self._card("外观")
        group = QButtonGroup(self)
        group.setExclusive(True)
        self._theme_group = group
        choices = QHBoxLayout()
        choices.setSpacing(8)
        for mode, label in (("light", "浅色"), ("dark", "深色")):
            button = make_button(
                label,
                "select-chip",
                parent=card,
                height=38,
                checkable=True,
                tooltip="切换浅色或深色界面；保存并应用后立即生效，下次启动也会记住。",
            )
            button.setMinimumWidth(86)
            button.setChecked(mode == self._theme_choice)
            button.clicked.connect(lambda checked=False, value=mode: self._choose_theme(value))
            group.addButton(button)
            self._selected_theme_buttons[mode] = button
            choices.addWidget(button)
        control = QWidget(card)
        control.setLayout(choices)
        layout.addWidget(
            self._row(
                "主题",
                control,
                "切换浅色或深色界面；保存并应用后立即生效。查看照片时画布仍保持深色，让画面更突出。",
            )
        )
        self._content_layout.addWidget(card)

    def _build_browsing_card(self) -> None:
        card, layout = self._card("浏览")
        self._filmstrip_check = ToggleSwitch(card)
        self._filmstrip_check.setChecked(bool(self._settings.show_filmstrip))
        self._filmstrip_check.setAccessibleName("底部缩略图条")
        layout.addWidget(
            self._row(
                "底部缩略图条",
                self._filmstrip_check,
                "在看图界面底部显示当前文件夹的缩略图条，点击缩略图即可切换。关闭后界面更简洁。",
            )
        )
        self._autoplay_check = ToggleSwitch(card)
        self._autoplay_check.setChecked(bool(self._settings.autoplay_animations))
        self._autoplay_check.setAccessibleName("动图自动播放")
        layout.addWidget(
            self._row(
                "动图自动播放",
                self._autoplay_check,
                "打开 GIF / APNG / 动态 WebP 时自动播放。关闭后停在第一帧，仍可点播放或拖动滑块逐帧查看。",
            )
        )
        self._content_layout.addWidget(card)

    def _format_chip(self, ext: str) -> QPushButton:
        label = _EXT_LABELS.get(ext, ext.lstrip(".").upper())
        button = QPushButton(label, self)
        button.setProperty("variant", "select-chip")
        button.setCheckable(True)
        button.setFixedHeight(32)
        button.setMinimumWidth(58)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.setIconSize(QSize(12, 12))
        button.setChecked(ext in self._settings.default_extensions)
        button.toggled.connect(lambda checked, b=button, e=ext: self._on_format_toggled(b, e, checked))
        self._format_buttons[ext] = button
        self._style_format_chip(button, button.isChecked())
        return button

    def _style_format_chip(self, button: QPushButton, checked: bool) -> None:
        ext = next((e for e, b in self._format_buttons.items() if b is button), "")
        if checked:
            button.setIcon(icons.icon("check", theme.ACCENT_FG, 12))
            button.setToolTip(f"已勾选：{ext} 文件可交给星图打开")
        else:
            button.setIcon(QIcon())
            button.setToolTip(f"勾选后，{ext} 文件会注册为星图可打开的格式")

    def _on_format_toggled(self, button: QPushButton, ext: str, checked: bool) -> None:
        self._style_format_chip(button, checked)
        if self._bulk_format_update:
            return
        self._update_format_count()
        self._refresh_association_status()

    def _format_group(self, layout: QVBoxLayout, title: str, exts: tuple[str, ...]) -> None:
        label = QLabel(title, self)
        label.setStyleSheet(
            f"color: {theme.TEXT_3}; font-size: 11px; font-weight: 600; background: transparent;"
        )
        layout.addWidget(label)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        for index, ext in enumerate(exts):
            grid.addWidget(self._format_chip(ext), index // 6, index % 6)
        for col in range(6):
            grid.setColumnStretch(col, 0)
        grid.setColumnStretch(6, 1)
        layout.addLayout(grid)

    def _build_formats_card(self) -> None:
        card, layout = self._card("默认打开格式", "勾选希望由星图打开的格式，再点“设为默认”。")
        formats = QVBoxLayout()
        formats.setContentsMargins(0, 2, 0, 0)
        formats.setSpacing(8)
        self._format_group(formats, "常见图片", _COMMON_IMAGE_EXTS)
        self._format_group(formats, "设计稿与文档", _DESIGN_EXTS)
        self._format_group(formats, "CAD 图纸", config.CAD_EXTENSIONS)
        layout.addLayout(formats)

        tools = QHBoxLayout()
        tools.setContentsMargins(0, 2, 0, 0)
        tools.setSpacing(6)
        all_btn = make_button("全选", "ghost", parent=card, height=28, min_width=44)
        all_btn.setStyleSheet("font-size: 12px; padding: 0 8px;")
        all_btn.setToolTip("勾选全部支持的文件格式。")
        all_btn.clicked.connect(lambda: self._set_all_formats(True))
        clear_btn = make_button("清空", "ghost", parent=card, height=28, min_width=44)
        clear_btn.setStyleSheet("font-size: 12px; padding: 0 8px;")
        clear_btn.setToolTip("取消全部勾选。")
        clear_btn.clicked.connect(lambda: self._set_all_formats(False))
        tools.addWidget(all_btn)
        tools.addWidget(clear_btn)
        tools.addSpacing(6)
        self._format_count = QLabel("", card)
        self._format_count.setStyleSheet(
            f"color: {theme.TEXT_3}; font-size: 11px; background: transparent;"
        )
        tools.addWidget(self._format_count)
        tools.addStretch(1)
        self._more_formats_btn = make_button(
            "更多格式",
            "ghost",
            icon_name="chevron-down",
            parent=card,
            height=28,
            min_width=104,
            icon_size=13,
        )
        self._more_formats_btn.setStyleSheet("font-size: 12px; padding: 0 8px;")
        self._more_formats_btn.setToolTip(
            "展开 HEIC/HEIF、AVIF、JP2、HDR、EXR、TGA、DDS、SVG 与相机 RAW 等 18 种格式。"
        )
        self._more_formats_btn.clicked.connect(self._toggle_more_formats)
        tools.addWidget(self._more_formats_btn)
        layout.addLayout(tools)

        self._more_formats_widget = QWidget(card)
        extras = QVBoxLayout(self._more_formats_widget)
        extras.setContentsMargins(0, 2, 0, 0)
        extras.setSpacing(8)
        self._format_group(extras, "现代图片", config.EXTRA_IMAGE_EXTENSIONS)
        self._format_group(extras, "HDR / 3D 渲染", config.HDR_EXTENSIONS)
        self._format_group(extras, "相机 RAW", config.RAW_EXTENSIONS)
        self._more_formats_widget.hide()
        layout.addWidget(self._more_formats_widget)

        self._assoc_status_label = QLabel("", card)
        self._assoc_status_label.setWordWrap(True)
        self._assoc_status_label.setStyleSheet(
            f"color: {theme.TEXT_2}; font-size: 12px; background: transparent;"
        )
        self._assoc_status_label.setToolTip(
            "Windows 11 会保护默认应用设置：注册后可能仍需要在系统“默认应用”里确认一次星图。"
            "如果某个格式已在系统设置里确认给星图，之后取消勾选还需要在系统默认应用里改回。"
        )
        layout.addWidget(self._assoc_status_label)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 2, 0, 0)
        buttons.setSpacing(8)
        self._set_default_btn = make_button(
            "设为默认", "primary", icon_name="check", parent=card, height=38, icon_size=15, min_width=100
        )
        self._set_default_btn.setToolTip(
            "把勾选的格式注册为星图默认。Windows 11 可能还需要在“默认应用”里确认一次。"
        )
        self._set_default_btn.clicked.connect(self._on_set_default)
        buttons.addWidget(self._set_default_btn)
        self._open_defaults_btn = make_button(
            "打开系统默认应用",
            "secondary",
            icon_name="external",
            parent=card,
            height=38,
            icon_size=14,
        )
        self._open_defaults_btn.setToolTip("打开 Windows 设置 → 默认应用，手动确认星图。")
        self._open_defaults_btn.clicked.connect(self._on_open_windows_defaults)
        buttons.addWidget(self._open_defaults_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self._assoc_feedback = self._feedback()
        layout.addWidget(self._assoc_feedback)
        self._content_layout.addWidget(card)
        self._update_format_count()

    def _build_shell_card(self) -> None:
        card, layout = self._card("资源管理器缩略图", "为 PSD、AI、PDF 显示预览。")
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self._shell_status_label = QLabel("", card)
        self._shell_status_label.setStyleSheet(
            f"color: {theme.TEXT_2}; font-size: 12px; background: transparent;"
        )
        self._shell_status_label.setToolTip(
            "Windows 要求管理员权限注册。请先把星图设为默认，再点“启用”；在 UAC 弹窗里点“是”。"
            "完成后重新打开资源管理器文件夹；旧缩略图可能被缓存，必要时重启资源管理器。"
        )
        row.addWidget(self._shell_status_label)
        row.addStretch(1)
        self._shell_install_btn = make_button(
            "启用", "secondary", parent=card, height=34, min_width=64
        )
        self._shell_install_btn.setToolTip(
            "通过管理员权限（UAC）启用 PSD / AI / PDF 的资源管理器缩略图。"
        )
        self._shell_install_btn.clicked.connect(self._on_install_shell_ext)
        row.addWidget(self._shell_install_btn)
        self._shell_remove_btn = make_button(
            "移除", "ghost", parent=card, height=34, min_width=56
        )
        self._shell_remove_btn.setToolTip("移除缩略图扩展（需要管理员确认）。")
        self._shell_remove_btn.clicked.connect(self._on_remove_shell_ext)
        row.addWidget(self._shell_remove_btn)
        refresh_btn = make_button(
            "刷新", "ghost", parent=card, height=34, min_width=56
        )
        refresh_btn.setToolTip("重新读取缩略图扩展状态。")
        refresh_btn.clicked.connect(self._refresh_shell_status)
        row.addWidget(refresh_btn)
        layout.addLayout(row)
        self._shell_feedback = self._feedback()
        layout.addWidget(self._shell_feedback)
        self._content_layout.addWidget(card)

    def _build_storage_card(self) -> None:
        card, layout = self._card("存储")
        self._cache_stats_label = QLabel("", card)
        self._cache_stats_label.setStyleSheet(
            f"color: {theme.TEXT_2}; font-size: 12px; background: transparent;"
        )
        self._cache_stats_label.setToolTip("缩略图缓存和设置都保存在这台电脑的本地数据文件夹里。")
        layout.addWidget(self._cache_stats_label)
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(8)
        open_data_btn = make_button(
            "打开数据文件夹", "secondary", parent=card, height=34
        )
        open_data_btn.setToolTip(f"打开数据文件夹：{config.app_data_dir()}")
        open_data_btn.clicked.connect(self._on_open_data_folder)
        row.addWidget(open_data_btn)
        clear_btn = make_button(
            "清除缩略图", "secondary", parent=card, height=34
        )
        clear_btn.setToolTip("清除缩略图缓存；下次浏览文件夹时会重新生成。")
        clear_btn.clicked.connect(self._on_clear_cache)
        row.addWidget(clear_btn)
        row.addStretch(1)
        layout.addLayout(row)
        self._cache_feedback = self._feedback()
        layout.addWidget(self._cache_feedback)
        self._content_layout.addWidget(card)

    def _build_about_card(self) -> None:
        card, layout = self._card("关于")
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        version = QLabel(f"星图 {config.APP_VERSION} · {config.APP_TAGLINE}", card)
        version.setStyleSheet(
            f"color: {theme.TEXT_2}; font-size: 12px; background: transparent;"
        )
        row.addWidget(version)
        row.addStretch(1)
        guide_btn = make_button("使用说明", "ghost", parent=card, height=34)
        guide_btn.setToolTip("打开使用说明（安装目录或项目根目录里的 使用说明.txt）。")
        guide_btn.clicked.connect(self._on_open_guide)
        row.addWidget(guide_btn)
        self._guide_btn = guide_btn
        layout.addLayout(row)
        if not self._guide_path().is_file():
            guide_btn.setVisible(False)
        self._content_layout.addWidget(card)

    def _build_footer(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(2, 0, 4, 0)
        row.setSpacing(8)
        row.addStretch(1)
        cancel = make_button("取消", "ghost", parent=self, height=38, min_width=82)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self._apply_btn = make_button(
            "保存并应用", "primary", parent=self, height=38, min_width=118
        )
        self._apply_btn.setToolTip("保存这里的设置并关闭。主题更改会立即生效。")
        self._apply_btn.clicked.connect(self._on_apply)
        row.addWidget(self._apply_btn)
        return row

    # ------------------------------------------------------------------ behaviour
    def _choose_theme(self, mode: str) -> None:
        if mode not in ("light", "dark"):
            return
        self._theme_choice = mode
        for key, button in self._selected_theme_buttons.items():
            button.setChecked(key == mode)

    def _on_apply(self) -> None:
        self._settings.theme_mode = self._theme_choice
        self._settings.show_filmstrip = bool(self._filmstrip_check.isChecked())
        self._settings.autoplay_animations = bool(self._autoplay_check.isChecked())
        self._settings.default_extensions = self._selected_extensions()
        if not self._store.save(self._settings):
            self._cache_feedback.setText("保存失败，请检查数据文件夹是否可写。")
            return
        self.accept()

    # -- format selection
    def _selected_extensions(self) -> list[str]:
        return [ext for ext in config.ALL_EXTENSIONS if ext in self._format_buttons and self._format_buttons[ext].isChecked()]

    def _set_all_formats(self, checked: bool) -> None:
        self._bulk_format_update = True
        try:
            for button in self._format_buttons.values():
                button.setChecked(checked)
        finally:
            self._bulk_format_update = False
        self._update_format_count()
        self._refresh_association_status()

    def _toggle_more_formats(self) -> None:
        self._more_formats_expanded = not self._more_formats_expanded
        self._more_formats_widget.setVisible(self._more_formats_expanded)
        self._more_formats_btn.setText(
            "收起格式" if self._more_formats_expanded else "更多格式"
        )
        self._more_formats_btn.setIcon(
            icons.icon(
                "chevron-up" if self._more_formats_expanded else "chevron-down",
                theme.TEXT_2,
                13,
            )
        )

    def _update_format_count(self) -> None:
        if hasattr(self, "_format_count"):
            self._format_count.setText(f"已选 {len(self._selected_extensions())} 种")

    # -- default viewer
    def _refresh_association_status(self) -> None:
        selected = self._selected_extensions()
        if not selected:
            self._assoc_status_label.setText("先勾选格式")
            self._set_default_btn.setEnabled(False)
            return
        self._set_default_btn.setEnabled(True)
        try:
            status = associations.get_status(include_pdf=True, extensions=selected)
        except Exception as exc:  # noqa: BLE001
            self._assoc_status_label.setText(f"无法读取关联状态：{exc}")
            return
        self._assoc_status = status
        total = len(selected)
        defaults = sum(
            1
            for ext in selected
            if (item := status.extensions.get(ext)) is not None and item.is_default
        )
        if defaults == total:
            self._assoc_status_label.setText(f"已生效：{total} 种格式均由星图打开。")
        elif status.registered:
            self._assoc_status_label.setText(
                f"已注册；{defaults} 种已生效，{total - defaults} 种待 Windows 确认。"
            )
        else:
            self._assoc_status_label.setText("尚未注册为默认。")

    def _on_set_default(self) -> None:
        selected = self._selected_extensions()
        if not selected:
            self._assoc_feedback.setStyleSheet(
                f"color: {theme.WARN}; font-size: 12px; background: transparent;"
            )
            self._assoc_feedback.setText("请先勾选至少一种格式。")
            return
        self._set_default_btn.setEnabled(False)
        self._assoc_feedback.setText("正在应用…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            result = associations.set_default_viewer(include_pdf=True, extensions=selected)
            self._last_assoc_result = result
            status = associations.get_status(include_pdf=True, extensions=selected)
            self._assoc_status = status
            defaults = sum(
                1
                for ext in selected
                if (item := status.extensions.get(ext)) is not None and item.is_default
            )
            if result.needs_user_confirmation:
                self._assoc_feedback.setStyleSheet(
                    f"color: {theme.TEXT_2}; font-size: 12px; background: transparent;"
                )
                self._assoc_feedback.setText(
                    f"已提交；{defaults} 种已生效，其余需在 Windows 默认应用里确认。"
                )
            elif result.success:
                self._assoc_feedback.setStyleSheet(
                    f"color: {theme.TEXT_2}; font-size: 12px; background: transparent;"
                )
                self._assoc_feedback.setText(f"已设为默认（{defaults} 种格式）。")
            else:
                self._assoc_feedback.setStyleSheet(
                    f"color: {theme.TEXT_2}; font-size: 12px; background: transparent;"
                )
                self._assoc_feedback.setText(result.message or "应用失败，请稍后重试。")
        except Exception as exc:  # noqa: BLE001
            self._assoc_feedback.setText(f"应用失败：{exc}")
        finally:
            QApplication.restoreOverrideCursor()
            self._set_default_btn.setEnabled(True)
            self._refresh_association_status()

    def _on_open_windows_defaults(self) -> None:
        try:
            opened = associations.open_default_apps_settings()
        except Exception as exc:  # noqa: BLE001
            opened = False
            self._assoc_feedback.setText(f"无法打开系统默认应用：{exc}")
        if not opened:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl("ms-settings:defaultapps"))

    # -- shell thumbnail extension
    def _refresh_shell_status(self) -> None:
        self._shell_installed = _shell_ext_installed()
        script = _shell_ext_script_path()
        if self._shell_installed:
            self._shell_status_label.setText("已启用")
            self._shell_install_btn.setVisible(False)
            self._shell_remove_btn.setVisible(True)
        else:
            self._shell_status_label.setText("未启用")
            self._shell_install_btn.setVisible(True)
            self._shell_remove_btn.setVisible(False)
        self._shell_install_btn.setEnabled(script.is_file())
        if not script.is_file():
            self._shell_feedback.setText("当前版本未包含 shell_ext 组件。")

    def _run_shell_admin(self, uninstall: bool) -> None:
        script = _shell_ext_script_path()
        if not script.is_file():
            self._shell_feedback.setText("找不到 shell_ext 安装脚本，请使用安装版或完整绿色版。")
            return
        try:
            import ctypes

            params = (
                f'-NoProfile -ExecutionPolicy Bypass -File "{script}"'
                + (" -Uninstall" if uninstall else "")
            )
            rc = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", "powershell.exe", params, str(script.parent), 1
            )
            if int(rc) <= 32:
                self._shell_feedback.setText("未能打开管理员确认窗口，请稍后重试。")
            else:
                self._shell_feedback.setText(
                    "请在管理员确认窗口点“是”；完成后点“刷新”。"
                )
        except Exception as exc:  # noqa: BLE001
            self._shell_feedback.setText(f"打开管理员确认窗口失败：{exc}")

    def _on_install_shell_ext(self) -> None:
        self._run_shell_admin(False)

    def _on_remove_shell_ext(self) -> None:
        self._run_shell_admin(True)

    # -- storage
    def _refresh_cache_stats(self) -> None:
        folder = config.thumbnail_cache_dir()
        count = 0
        size = 0
        try:
            for path in folder.rglob("*"):
                if path.is_file():
                    count += 1
                    try:
                        size += path.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass
        if size >= 1024 * 1024:
            size_text = f"{size / (1024 * 1024):.1f} MB"
        elif size >= 1024:
            size_text = f"{size / 1024:.0f} KB"
        else:
            size_text = f"{size} B"
        self._cache_stats_label.setText(f"缩略图缓存 {count} 项 · {size_text}")
        self._cache_stats_label.setToolTip(f"数据文件夹：{config.app_data_dir()}")

    def _on_clear_cache(self) -> None:
        answer = QMessageBox.question(
            self,
            "清除缩略图",
            "清除后，下次浏览文件夹时会重新生成缩略图。确定清除吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        removed = 0
        failed = 0
        try:
            for path in sorted(config.thumbnail_cache_dir().rglob("*"), reverse=True):
                if path.is_file():
                    try:
                        path.unlink()
                        removed += 1
                    except OSError:
                        failed += 1
        except OSError:
            pass
        self._cache_cleared = True
        self._cache_feedback.setText(
            f"已清除 {removed} 项。" + (f" {failed} 项正被占用。" if failed else "")
        )
        self._refresh_cache_stats()

    def _on_open_data_folder(self) -> None:
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            folder = config.app_data_dir()
            folder.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        except OSError as exc:
            self._cache_feedback.setText(f"无法打开数据文件夹：{exc}")

    def _guide_path(self) -> Path:
        if getattr(sys, "frozen", False):
            return Path(sys.executable).resolve().parent / "使用说明.txt"
        return Path(__file__).resolve().parents[2] / "使用说明.txt"

    def _on_open_guide(self) -> None:
        guide = self._guide_path()
        if guide.is_file():
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(guide)))
