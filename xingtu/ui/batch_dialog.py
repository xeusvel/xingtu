"""Batch processing dialog for 星图: convert formats or rename files in bulk.

``BatchDialog`` wraps :mod:`xingtu.batch` (pure logic) in a calm, card based
UI that matches the rest of the app.  Conversions run on a ``QThread`` and
report progress through queued signals; renames are instant two-phase
operations with a live old → new preview and an undo for the latest run.
"""

from __future__ import annotations

import threading
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSize, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import batch
from ..media import FolderScanError, MediaItem, scan_folder
from . import icons, theme
from .widgets import (
    ElidedLabel,
    make_button,
    make_card,
    make_notice,
    make_tool_button,
)

#: How many rename preview rows are put into the tree at most.
PREVIEW_LIMIT = 150
#: How many failure reasons are listed under the conversion summary.
MAX_FAILURE_LINES = 3

FORMAT_LABELS = {"jpg": "JPG", "png": "PNG", "webp": "WebP"}
FORMAT_TIPS = {
    "jpg": "JPG：体积小、兼容性好，适合分享",
    "png": "PNG：无损，保留透明通道",
    "webp": "WebP：体积更小，画质均衡",
}
_FORMAT_ROW_HINT = "JPG 通用 · PNG 无损 · WebP 更轻"
_PNG_QUALITY_HINT = "PNG 无损，无需设置质量"


def _human_error(exc: BaseException | str) -> str:
    text = str(exc).strip()
    return text or (type(exc).__name__ if isinstance(exc, BaseException) else "未知错误")


def _label(
    text: str,
    role: str | None = None,
    parent: QWidget | None = None,
    *,
    wrap: bool = False,
) -> QLabel:
    label = QLabel(text, parent)
    if role:
        label.setProperty("role", role)
    label.setWordWrap(wrap)
    return label


def _form_label(text: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setProperty("role", "secondary")
    label.setFixedWidth(80)
    label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return label


def _failure_lines(failures: list[batch.BatchFailure], limit: int = MAX_FAILURE_LINES) -> list[str]:
    lines: list[str] = []
    for failure in failures[:limit]:
        source_text = str(failure.source)
        name = Path(source_text).name if source_text not in ("", ".") else ""
        lines.append(f"· {name}：{failure.message}" if name else f"· {failure.message}")
    if len(failures) > limit:
        lines.append(f"另有 {len(failures) - limit} 项问题未列出。")
    return lines


class _ConvertThread(QThread):
    """Runs ``batch.batch_convert`` off the UI thread.

    ``progress`` / ``completed`` / ``crashed`` are emitted from the worker and
    delivered to the dialog through queued connections.  Cancellation is a
    thread-safe event polled by ``batch_convert``.
    """

    progress = Signal(int, int, str)
    completed = Signal(object)  # batch.BatchConvertResult
    crashed = Signal(str)

    def __init__(
        self,
        sources: list[Path],
        options: batch.BatchConvertOptions,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._sources = [Path(source) for source in sources]
        self._options = options
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def is_cancel_requested(self) -> bool:
        return self._cancel_event.is_set()

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            result = batch.batch_convert(
                self._sources,
                self._options,
                progress=lambda index, total, source: self.progress.emit(
                    int(index), int(total), str(source)
                ),
                should_cancel=self._cancel_event.is_set,
            )
        except Exception as exc:  # noqa: BLE001 - reported to the UI, never fatal
            self.crashed.emit(_human_error(exc))
        else:
            self.completed.emit(result)


class BatchDialog(QDialog):
    """Batch convert / batch rename dialog.

    Parameters
    ----------
    folder:
        The folder currently shown in the main window.  Used for the default
        output directory and for re-scanning after a rename/undo.
    all_items, selected_items:
        ``MediaItem`` objects from the main window.  When a proper non-empty
        subset is selected the user can pick between the selection and the
        whole list; otherwise the whole list is used.
    initial_tab:
        ``"convert"`` (default) or ``"rename"``.

    Attributes
    ----------
    changed:
        ``True`` once any operation in this dialog succeeded in modifying
        files (at least one converted output, a rename, or an undo).  The main
        window reads it after ``exec()`` to decide whether to refresh.
    all_items:
        Current list of items; re-scanned from ``folder`` after renames/undo.
    """

    #: Emitted after every conversion run: ``BatchConvertResult`` or ``None``
    #: when the worker crashed unexpectedly.
    convert_finished = Signal(object)
    #: Emitted after a rename attempt: ``(succeeded, failures)``.
    rename_finished = Signal(object)
    #: Emitted after an undo attempt: ``(restored, failures)``.
    undo_finished = Signal(object)

    def __init__(
        self,
        folder: Path,
        all_items: list[MediaItem],
        selected_items: list[MediaItem] | None = None,
        parent: QWidget | None = None,
        *,
        initial_tab: str = "convert",
    ):
        super().__init__(parent)
        self.folder = Path(folder).expanduser()
        self.all_items: list[MediaItem] = list(all_items or [])
        self.changed = False

        selected_list = list(selected_items or [])
        self._selected_keys: set[str] = {self._item_key(item) for item in selected_list}
        self._scope_mode = (
            "selected"
            if self._selected_keys and len(selected_list) < len(self.all_items)
            else "all"
        )
        self._has_subset = False
        self._syncing_scope = False
        self._active_tab = "convert"

        self._fmt = "jpg"
        self._convert_running = False
        self._convert_thread: _ConvertThread | None = None
        self._convert_total = 0
        self._closing = False
        self._last_output_dir: Path | None = None

        self._plan: batch.RenamePlan | None = None
        self._plan_items: list[MediaItem] = []
        self._can_undo = False

        self.setWindowTitle("批量处理 · 星图")
        self.setWindowIcon(icons.app_icon())
        self.setModal(True)
        self.resize(920, 700)
        self.setMinimumSize(840, 620)

        self._build_ui()
        self._refresh_scope_ui()
        self._refresh_rename_preview()
        self._set_tab(initial_tab)

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _item_key(item: MediaItem) -> str:
        return str(item.path).casefold()

    def _default_output_dir(self) -> Path:
        return self.folder / batch.DEFAULT_OUTPUT_DIR_NAME

    def _scope_items(self) -> list[MediaItem]:
        if self._scope_mode == "selected":
            selected = [
                item for item in self.all_items if self._item_key(item) in self._selected_keys
            ]
            if selected and len(selected) < len(self.all_items):
                return selected
        return list(self.all_items)

    # ------------------------------------------------------------- UI building
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)
        root.addLayout(self._build_header())
        root.addLayout(self._build_tab_row())

        self.stack = QStackedWidget(self)
        self.stack.setObjectName("batchStack")
        self.convert_page = self._build_convert_page()
        self.rename_page = self._build_rename_page()
        self.stack.addWidget(self.convert_page)
        self.stack.addWidget(self.rename_page)
        root.addWidget(self.stack, 1)

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)

        tile = QLabel(self)
        tile.setFixedSize(44, 44)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setStyleSheet(
            f"background-color: {theme.ACCENT_SOFT}; border-radius: 13px;"
        )
        tile.setPixmap(icons.pixmap("sliders", theme.ACCENT, 24))
        row.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        title = QLabel("批量处理", self)
        title.setStyleSheet(
            f"font-size: 21px; font-weight: 700; color: {theme.TEXT};"
            " background: transparent;"
        )
        folder_name = self.folder.name or str(self.folder)
        subtitle = ElidedLabel(
            f"批量转换格式或按模板重命名 · {folder_name}", self
        )
        subtitle.setStyleSheet(
            f"font-size: 12px; color: {theme.TEXT_2}; background: transparent;"
        )
        subtitle.setToolTip(str(self.folder))
        subtitle.setMinimumWidth(60)
        self._subtitle_label = subtitle
        column.addWidget(title)
        column.addWidget(subtitle)
        row.addLayout(column, 1)

        self.close_button = make_tool_button(
            "close", "关闭", parent=self, size=36, icon_size=18
        )
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        return row

    def _build_tab_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)

        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        self.tab_convert_button = make_button(
            "批量转换",
            "chip",
            icon_name="swap",
            checkable=True,
            height=34,
            min_width=112,
            icon_size=15,
            parent=self,
        )
        self.tab_rename_button = make_button(
            "批量重命名",
            "chip",
            icon_name="rename",
            checkable=True,
            height=34,
            min_width=124,
            icon_size=15,
            parent=self,
        )
        self.tab_group.addButton(self.tab_convert_button, 0)
        self.tab_group.addButton(self.tab_rename_button, 1)
        self.tab_convert_button.setChecked(True)
        self.tab_group.idClicked.connect(self._on_tab_clicked)
        row.addWidget(self.tab_convert_button)
        row.addWidget(self.tab_rename_button)
        row.addStretch(1)

        scope_caption = QLabel("处理范围", self)
        scope_caption.setProperty("role", "caption")
        row.addWidget(scope_caption)

        self.scope_group = QButtonGroup(self)
        self.scope_group.setExclusive(True)
        self.scope_selected_button = make_button(
            "选中的 0 项", "chip", checkable=True, height=32, parent=self
        )
        self.scope_all_button = make_button(
            "当前列表全部 0 项", "chip", checkable=True, height=32, parent=self
        )
        self.scope_group.addButton(self.scope_selected_button, 0)
        self.scope_group.addButton(self.scope_all_button, 1)
        self.scope_group.idToggled.connect(self._on_scope_toggled)
        row.addWidget(self.scope_selected_button)
        row.addWidget(self.scope_all_button)
        return row

    # ------------------------------------------------------------ convert page
    def _build_convert_page(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("convertPage")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        # ---- settings card ------------------------------------------------
        settings = make_card(page)
        s = QVBoxLayout(settings)
        s.setContentsMargins(18, 12, 18, 14)
        s.setSpacing(9)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(_label("转换设置", "subtitle", settings))
        head.addStretch(1)
        self.convert_count_label = _label("", "caption", settings)
        head.addWidget(self.convert_count_label)
        s.addLayout(head)

        # target format
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(_form_label("目标格式", settings))
        self.format_group = QButtonGroup(self)
        self.format_group.setExclusive(True)
        self.format_buttons: dict[str, QPushButton] = {}
        for fmt in batch.CONVERT_FORMATS:
            button = make_button(
                FORMAT_LABELS[fmt],
                "chip",
                checkable=True,
                height=32,
                min_width=66,
                parent=settings,
                tooltip=FORMAT_TIPS[fmt],
            )
            self.format_group.addButton(button)
            self.format_buttons[fmt] = button
            row.addWidget(button)
        self.format_buttons["jpg"].setChecked(True)
        row.addStretch(1)
        row.addWidget(_label(_FORMAT_ROW_HINT, "hint", settings))
        s.addLayout(row)
        for fmt, button in self.format_buttons.items():
            button.clicked.connect(partial(self._on_format_clicked, fmt))

        # quality
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(_form_label("图片质量", settings))
        self.quality_slider = QSlider(Qt.Orientation.Horizontal, settings)
        self.quality_slider.setRange(1, 100)
        self.quality_slider.setValue(batch.DEFAULT_CONVERT_QUALITY)
        self.quality_slider.setSingleStep(1)
        self.quality_slider.setPageStep(5)
        self.quality_slider.setFixedWidth(280)
        self.quality_slider.setAccessibleName("图片质量")
        self.quality_slider.setToolTip("数值越高画质越好、文件越大（JPG / WebP 生效）")
        self.quality_value_label = _label("", "caption", settings)
        self.quality_value_label.setMinimumWidth(166)
        row.addWidget(self.quality_slider)
        row.addWidget(self.quality_value_label)
        row.addStretch(1)
        self.quality_slider.valueChanged.connect(self._on_quality_changed)
        s.addLayout(row)

        # optional max long edge
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(_form_label("输出尺寸", settings))
        self.max_edge_check = QCheckBox("最长边不超过", settings)
        self.max_edge_check.setChecked(False)
        self.max_edge_check.setToolTip("只缩小，不放大；适合把一批图压到统一尺寸")
        self.max_edge_spin = QSpinBox(settings)
        self.max_edge_spin.setRange(1, 20000)
        self.max_edge_spin.setValue(batch.DEFAULT_MAX_EDGE)
        self.max_edge_spin.setSingleStep(100)
        self.max_edge_spin.setKeyboardTracking(False)
        self.max_edge_spin.setFixedWidth(96)
        self.max_edge_spin.setAccessibleName("最长边像素上限")
        self.max_edge_spin.setEnabled(False)
        self.max_edge_check.toggled.connect(self._on_max_edge_toggled)
        row.addWidget(self.max_edge_check)
        row.addWidget(self.max_edge_spin)
        row.addWidget(_label("像素", "secondary", settings))
        row.addSpacing(4)
        row.addWidget(_label("只缩小，不放大", "hint", settings))
        row.addStretch(1)
        s.addLayout(row)

        # output directory
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(_form_label("输出目录", settings))
        self.output_edit = QLineEdit(settings)
        self.output_edit.setText(str(self._default_output_dir()))
        self.output_edit.setCursorPosition(0)
        self.output_edit.setPlaceholderText("选择或输入输出文件夹")
        self.output_edit.setClearButtonEnabled(True)
        self.output_edit.setAccessibleName("输出文件夹")
        self.output_edit.setToolTip("转换结果会写入这个文件夹；不存在时会自动创建")
        self.output_edit.textChanged.connect(self._on_output_text_changed)
        self.choose_output_button = make_button(
            "选择…", "secondary", icon_name="folder", height=36, parent=settings
        )
        self.choose_output_button.clicked.connect(self._on_choose_output)
        self.reset_output_button = make_button(
            "恢复默认", "ghost", height=36, parent=settings
        )
        self.reset_output_button.setToolTip(f"恢复为 {self._default_output_dir()}")
        self.reset_output_button.clicked.connect(self._on_reset_output)
        row.addWidget(self.output_edit, 1)
        row.addWidget(self.choose_output_button)
        row.addWidget(self.reset_output_button)
        s.addLayout(row)

        self.output_error_label = _label("", "error", settings, wrap=True)
        self.output_error_label.setVisible(False)
        self.output_error_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        s.addWidget(self.output_error_label)

        s.addWidget(
            make_notice(
                "PDF / AI 只转换第一页；PSD 导出合成图；同名文件会自动追加序号，不覆盖已有文件。",
                "info",
                settings,
            )
        )
        v.addWidget(settings)

        # ---- progress / result card --------------------------------------
        result_card = make_card(page)
        r = QVBoxLayout(result_card)
        r.setContentsMargins(18, 12, 18, 14)
        r.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(_label("进度与结果", "subtitle", result_card))
        self.convert_status_label = ElidedLabel(
            "尚未开始", result_card, alignment=Qt.AlignmentFlag.AlignRight
        )
        self.convert_status_label.setStyleSheet(
            f"font-size: 12px; color: {theme.TEXT_2}; background: transparent;"
        )
        self.convert_status_label.setMinimumWidth(60)
        head.addWidget(self.convert_status_label, 1)
        r.addLayout(head)

        self.progress_bar = QProgressBar(result_card)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setAccessibleName("转换进度")
        r.addWidget(self.progress_bar)

        self.convert_summary_label = _label(
            "点击「开始转换」，进度和结果会显示在这里。", "caption", result_card, wrap=True
        )
        self.convert_summary_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        r.addWidget(self.convert_summary_label)

        self.convert_failures_label = _label("", "error", result_card, wrap=True)
        self.convert_failures_label.setVisible(False)
        self.convert_failures_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        r.addWidget(self.convert_failures_label)
        r.addStretch(1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.open_output_button = make_button(
            "打开输出文件夹",
            "secondary",
            icon_name="folder-open",
            height=34,
            parent=result_card,
        )
        self.open_output_button.setEnabled(False)
        self.open_output_button.clicked.connect(self._on_open_output_clicked)
        bottom.addWidget(self.open_output_button)
        bottom.addStretch(1)
        r.addLayout(bottom)
        v.addWidget(result_card, 1)

        # ---- action row ---------------------------------------------------
        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addWidget(
            _label("转换在后台进行，可随时取消；完成后可再次转换。", "hint", page), 1
        )
        self.cancel_convert_button = make_button(
            "取消", "secondary", height=38, min_width=82, parent=page
        )
        self.cancel_convert_button.setEnabled(False)
        self.cancel_convert_button.clicked.connect(self._on_cancel_convert_clicked)
        self.start_convert_button = make_button(
            "开始转换", "primary", icon_name="swap", height=38, min_width=128, parent=page
        )
        self.start_convert_button.clicked.connect(self._on_start_convert_clicked)
        actions.addWidget(self.cancel_convert_button)
        actions.addWidget(self.start_convert_button)
        v.addLayout(actions)
        return page

    # ------------------------------------------------------------- rename page
    def _build_rename_page(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("renamePage")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        # ---- rules card ---------------------------------------------------
        rules = make_card(page)
        s = QVBoxLayout(rules)
        s.setContentsMargins(18, 12, 18, 14)
        s.setSpacing(9)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(_label("重命名规则", "subtitle", rules))
        head.addStretch(1)
        head.addWidget(_label("扩展名自动保留，只修改文件名", "hint", rules))
        s.addLayout(head)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(_form_label("文件名模板", rules))
        self.template_edit = QLineEdit(rules)
        self.template_edit.setText(batch.DEFAULT_RENAME_TEMPLATE)
        self.template_edit.setPlaceholderText("例如 {name}_{n:03d}")
        self.template_edit.setClearButtonEnabled(True)
        self.template_edit.setAccessibleName("重命名模板")
        self.template_edit.setToolTip("可用占位符：{name}、{n}、{n:03d}、{date}")
        row.addWidget(self.template_edit, 1)
        s.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(_form_label("插入占位符", rules))
        self.insert_name_button = make_button(
            "原文件名 {name}",
            "chip",
            height=30,
            parent=rules,
            tooltip="在光标处插入 {name}：原文件名（不含扩展名）",
        )
        self.insert_n_button = make_button(
            "序号 {n:03d}",
            "chip",
            height=30,
            parent=rules,
            tooltip="在光标处插入 {n:03d}：三位补零序号，例如 001",
        )
        self.insert_date_button = make_button(
            "日期 {date}",
            "chip",
            height=30,
            parent=rules,
            tooltip="在光标处插入 {date}：今天的日期，例如 2026-12-21",
        )
        self._placeholder_buttons = [
            self.insert_name_button,
            self.insert_n_button,
            self.insert_date_button,
        ]
        self.insert_name_button.clicked.connect(
            lambda: self._insert_placeholder("{name}")
        )
        self.insert_n_button.clicked.connect(
            lambda: self._insert_placeholder("{n:03d}")
        )
        self.insert_date_button.clicked.connect(
            lambda: self._insert_placeholder("{date}")
        )
        for button in self._placeholder_buttons:
            row.addWidget(button)
        row.addStretch(1)
        s.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(_form_label("起始序号", rules))
        self.start_spin = QSpinBox(rules)
        self.start_spin.setRange(0, 999999)
        self.start_spin.setValue(1)
        self.start_spin.setSingleStep(1)
        self.start_spin.setKeyboardTracking(False)
        self.start_spin.setFixedWidth(96)
        self.start_spin.setAccessibleName("起始序号")
        self.start_spin.setToolTip("序号从当前范围的第一项开始递增")
        row.addWidget(self.start_spin)
        row.addSpacing(4)
        self.rename_example_label = _label(
            "示例：旅行_{n:03d} → 旅行_001.jpg", "hint", rules
        )
        row.addWidget(self.rename_example_label)
        row.addStretch(1)
        s.addLayout(row)

        self.rename_template_error_label = _label("", "error", rules, wrap=True)
        self.rename_template_error_label.setVisible(False)
        self.rename_template_error_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        s.addWidget(self.rename_template_error_label)
        v.addWidget(rules)

        # ---- preview card -------------------------------------------------
        preview = make_card(page)
        p = QVBoxLayout(preview)
        p.setContentsMargins(18, 12, 18, 12)
        p.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(_label("重命名预览", "subtitle", preview))
        head.addStretch(1)
        self.rename_meta_label = _label("", "caption", preview)
        head.addWidget(self.rename_meta_label)
        p.addLayout(head)

        self.rename_preview = QTreeWidget(preview)
        self.rename_preview.setObjectName("renamePreview")
        self.rename_preview.setColumnCount(2)
        self.rename_preview.setHeaderLabels(["原文件名", "新文件名"])
        self.rename_preview.setRootIsDecorated(False)
        self.rename_preview.setUniformRowHeights(True)
        self.rename_preview.setIndentation(0)
        self.rename_preview.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.rename_preview.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.rename_preview.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.rename_preview.setAlternatingRowColors(False)
        self.rename_preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rename_preview.setAccessibleName("重命名预览")
        # The two columns always share the width; long names elide in the
        # middle (keeping the extension visible) and show a full tooltip.
        self.rename_preview.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.rename_preview.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        header = self.rename_preview.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        header.setMinimumSectionSize(80)
        self.rename_preview.setMinimumHeight(140)
        p.addWidget(self.rename_preview, 1)

        self.rename_error_label = _label("", "error", preview, wrap=True)
        self.rename_error_label.setVisible(False)
        self.rename_error_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        p.addWidget(self.rename_error_label)
        v.addWidget(preview, 1)

        # ---- result summary + action row ---------------------------------
        self.rename_summary_label = _label("", "caption", page, wrap=True)
        self.rename_summary_label.setVisible(False)
        self.rename_summary_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        v.addWidget(self.rename_summary_label)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addWidget(
            _label("先看预览，再执行；存在冲突时不会改动任何文件。", "hint", page), 1
        )
        self.undo_button = make_button(
            "撤销本次重命名",
            "secondary",
            icon_name="undo",
            height=38,
            min_width=142,
            parent=page,
        )
        self.undo_button.setEnabled(False)
        self.undo_button.setToolTip("把最近一次重命名恢复为原来的文件名")
        self.undo_button.clicked.connect(self._on_undo_clicked)
        self.rename_button = make_button(
            "重命名 0 个文件",
            "primary",
            icon_name="rename",
            height=38,
            min_width=156,
            parent=page,
        )
        self.rename_button.clicked.connect(self._on_rename_clicked)
        actions.addWidget(self.undo_button)
        actions.addWidget(self.rename_button)
        v.addLayout(actions)

        # Connect preview-triggering signals only after all widgets exist.
        self.template_edit.textChanged.connect(self._on_template_changed)
        self.start_spin.valueChanged.connect(self._on_start_changed)
        return page

    # ------------------------------------------------------------ state syncing
    def _refresh_scope_ui(self) -> None:
        all_keys = {self._item_key(item) for item in self.all_items}
        self._selected_keys &= all_keys
        all_count = len(self.all_items)
        selected_count = len(self._selected_keys)
        self._has_subset = 0 < selected_count < all_count
        if self._scope_mode == "selected" and not self._has_subset:
            self._scope_mode = "all"
        if self._scope_mode not in ("selected", "all"):
            self._scope_mode = "all"

        self._syncing_scope = True
        try:
            self.scope_selected_button.setText(f"选中的 {selected_count} 项")
            self.scope_all_button.setText(f"当前列表全部 {all_count} 项")
            self.scope_selected_button.setVisible(self._has_subset)
            if self._has_subset and self._scope_mode == "selected":
                self.scope_selected_button.setChecked(True)
            else:
                self.scope_all_button.setChecked(True)
        finally:
            self._syncing_scope = False

        self._update_convert_scope_text()
        self._sync_controls()

    def _update_convert_scope_text(self) -> None:
        count = len(self._scope_items())
        if count == 0:
            text = "没有可转换的文件"
        elif self._scope_mode == "selected" and self._has_subset:
            text = f"将转换选中的 {count} 项"
        else:
            text = f"将转换当前列表全部 {count} 项"
        self.convert_count_label.setText(text)

    def _sync_controls(self) -> None:
        """Recompute enabled states / small labels from the current state."""

        running = self._convert_running
        for button in self.format_buttons.values():
            button.setEnabled(not running)
        self.quality_slider.setEnabled(not running and self._fmt != "png")
        if self._fmt == "png":
            quality_text = _PNG_QUALITY_HINT
        else:
            quality_text = str(self.quality_slider.value())
        if self.quality_value_label.text() != quality_text:
            self.quality_value_label.setText(quality_text)
        self.max_edge_check.setEnabled(not running)
        self.max_edge_spin.setEnabled(not running and self.max_edge_check.isChecked())
        self.output_edit.setEnabled(not running)
        self.choose_output_button.setEnabled(not running)
        self.reset_output_button.setEnabled(not running)

        self.tab_convert_button.setEnabled(not running)
        self.tab_rename_button.setEnabled(not running)

        has_items = bool(self.all_items)
        self.scope_selected_button.setEnabled(not running and has_items)
        self.scope_all_button.setEnabled(not running and has_items)

        self.cancel_convert_button.setEnabled(running)
        self.start_convert_button.setEnabled(not running and bool(self._scope_items()))
        self.start_convert_button.setText("转换中…" if running else "开始转换")

        self.template_edit.setEnabled(not running)
        self.start_spin.setEnabled(not running)
        for button in self._placeholder_buttons:
            button.setEnabled(not running)

        plan_ready = self._plan is not None and self._plan.ok
        self.rename_button.setEnabled(not running and plan_ready)
        self.undo_button.setEnabled(not running and self._can_undo)

        can_open = (
            not running
            and self._last_output_dir is not None
            and self._last_output_dir.is_dir()
        )
        self.open_output_button.setEnabled(can_open)

    def _set_convert_running(self, running: bool) -> None:
        self._convert_running = bool(running)
        self._sync_controls()

    # ------------------------------------------------------------------- tabs
    def _set_tab(self, tab: str) -> None:
        name = "rename" if str(tab or "").strip().lower() in ("rename", "重命名", "批量重命名") else "convert"
        self._active_tab = name
        index = 1 if name == "rename" else 0
        self.stack.setCurrentIndex(index)
        self.tab_convert_button.setChecked(index == 0)
        self.tab_rename_button.setChecked(index == 1)

    def _on_tab_clicked(self, index: int) -> None:
        if self._convert_running:
            return
        self._set_tab("rename" if index == 1 else "convert")

    # ------------------------------------------------------------------ scope
    def _on_scope_toggled(self, button_id: int, checked: bool) -> None:
        if not checked or self._syncing_scope or self._convert_running:
            return
        mode = "selected" if button_id == 0 else "all"
        if mode == "selected" and not self._has_subset:
            mode = "all"
        if mode == self._scope_mode:
            return
        self._scope_mode = mode
        self._on_scope_changed()

    def _on_scope_changed(self) -> None:
        self._clear_rename_summary()
        self._update_convert_scope_text()
        self._refresh_rename_preview()

    # -------------------------------------------------------- convert: settings
    def _apply_format(self, fmt: str) -> None:
        if fmt not in batch.CONVERT_FORMATS:
            fmt = "jpg"
        self._fmt = fmt
        for name, button in self.format_buttons.items():
            button.setChecked(name == fmt)
        self.quality_value_label.setProperty(
            "role", "hint" if fmt == "png" else "caption"
        )
        theme.repolish(self.quality_value_label)
        self._sync_controls()

    def _on_format_clicked(self, fmt: str) -> None:
        if self._convert_running:
            return
        self._apply_format(fmt)

    def _on_quality_changed(self, _value: int) -> None:
        self._sync_controls()

    def _on_max_edge_toggled(self, _checked: bool) -> None:
        self._sync_controls()

    def _show_output_error(self, text: str) -> None:
        self.output_error_label.setText(text)
        self.output_error_label.setVisible(bool(text))

    def _hide_output_error(self) -> None:
        self.output_error_label.setText("")
        self.output_error_label.setVisible(False)

    def _on_output_text_changed(self, _text: str) -> None:
        self._hide_output_error()

    def _on_choose_output(self) -> None:
        if self._convert_running:
            return
        start_dir = self.output_edit.text().strip() or str(self._default_output_dir())
        picked = QFileDialog.getExistingDirectory(self, "选择输出文件夹", start_dir)
        if picked:
            try:
                normalized = str(Path(picked).expanduser())
            except (TypeError, ValueError):
                normalized = str(picked)
            self.output_edit.setText(normalized)
            self.output_edit.setCursorPosition(0)

    def _on_reset_output(self) -> None:
        if self._convert_running:
            return
        self.output_edit.setText(str(self._default_output_dir()))
        self.output_edit.setCursorPosition(0)

    # ------------------------------------------------------- convert: progress
    def _set_convert_status(self, text: str) -> None:
        self.convert_status_label.set_full_text(text)

    def _set_convert_summary(self, text: str, kind: str = "caption") -> None:
        self.convert_summary_label.setText(text)
        self.convert_summary_label.setProperty("role", kind)
        theme.repolish(self.convert_summary_label)

    def _set_convert_failures(self, failures: list[batch.BatchFailure]) -> None:
        if not failures:
            self.convert_failures_label.setText("")
            self.convert_failures_label.setVisible(False)
            return
        lines = ["失败原因："]
        for failure in failures[:MAX_FAILURE_LINES]:
            lines.append(f"· {Path(failure.source).name}：{failure.message}")
        if len(failures) > MAX_FAILURE_LINES:
            lines.append(f"另有 {len(failures) - MAX_FAILURE_LINES} 个失败未列出。")
        self.convert_failures_label.setText("\n".join(lines))
        self.convert_failures_label.setVisible(True)

    def _reap_convert_thread(self, wait_ms: int = 8000) -> bool:
        """Join the finished worker (it emits its result at the end of run())."""

        thread = self._convert_thread
        if thread is None:
            return True
        try:
            running = thread.isRunning()
            if running:
                running = not thread.wait(wait_ms)
        except RuntimeError:
            running = False
        if running:
            return False
        self._convert_thread = None
        try:
            thread.deleteLater()
        except RuntimeError:
            pass
        return True

    def _on_start_convert_clicked(self) -> None:
        if self._convert_running:
            return
        if self._convert_thread is not None:
            # A previous run emitted its result but has not been reaped yet.
            if not self._reap_convert_thread(3000):
                return

        items = self._scope_items()
        if not items:
            self._set_convert_status("没有可转换的文件")
            self._set_convert_summary("当前范围内没有可转换的文件。", "warning")
            return

        raw_dir = self.output_edit.text().strip()
        if not raw_dir:
            self._show_output_error("请填写输出文件夹，或点击「恢复默认」。")
            self.output_edit.setFocus()
            return
        try:
            out_dir = Path(raw_dir).expanduser()
        except (TypeError, ValueError):
            self._show_output_error("输出文件夹路径无效，请重新选择。")
            return
        if not out_dir.is_absolute():
            out_dir = self.folder / out_dir
        if out_dir.exists() and not out_dir.is_dir():
            self._show_output_error("输出目录指向的是一个文件，请换一个文件夹。")
            self.output_edit.setFocus()
            return
        self._hide_output_error()

        fmt = self._fmt if self._fmt in batch.CONVERT_FORMATS else "jpg"
        edge: int | None = (
            int(self.max_edge_spin.value()) if self.max_edge_check.isChecked() else None
        )
        if edge is not None and edge < 1:
            self._show_output_error("最长边必须是大于 0 的整数。")
            return
        options = batch.BatchConvertOptions(
            fmt=fmt,
            quality=int(self.quality_slider.value()),
            max_long_edge=edge,
            output_dir=out_dir,
            overwrite=False,
        )
        sources = [item.path for item in items]
        self._convert_total = len(sources)
        self._last_output_dir = None
        self.progress_bar.setRange(0, len(sources))
        self.progress_bar.setValue(0)
        self._set_convert_status(f"准备转换 {len(sources)} 项…")
        self._set_convert_summary("正在转换，请稍候…", "caption")
        self._set_convert_failures([])

        thread = _ConvertThread(sources, options, self)
        thread.progress.connect(self._on_convert_progress)
        thread.completed.connect(self._on_convert_completed)
        thread.crashed.connect(self._on_convert_crashed)
        self._convert_thread = thread
        self._set_convert_running(True)
        thread.start()

    def _on_convert_progress(self, index: int, total: int, source_name: str) -> None:
        if self._closing:
            return
        thread = self._convert_thread
        if thread is None:
            return
        sender = self.sender()
        if isinstance(sender, QThread) and sender is not thread:
            return
        try:
            total_i = max(1, int(total))
            index_i = max(0, min(int(index), total_i))
        except (TypeError, ValueError):
            return
        self._convert_total = max(self._convert_total, total_i)
        self.progress_bar.setRange(0, total_i)
        self.progress_bar.setValue(index_i)
        self._set_convert_status(
            f"正在处理 {index_i} / {total_i}：{Path(str(source_name)).name}"
        )

    def _on_convert_completed(self, result) -> None:
        if self._closing:
            return
        thread = self._convert_thread
        if thread is None:
            return
        sender = self.sender()
        if isinstance(sender, QThread) and sender is not thread:
            return
        self._reap_convert_thread()
        self._handle_convert_result(result)

    def _on_convert_crashed(self, message: str) -> None:
        if self._closing:
            return
        thread = self._convert_thread
        if thread is None:
            return
        sender = self.sender()
        if isinstance(sender, QThread) and sender is not thread:
            return
        self._reap_convert_thread()
        self._handle_convert_crash(message)

    def _handle_convert_result(self, result: batch.BatchConvertResult) -> None:
        success = len(result.succeeded)
        failed = len(result.failed)
        processed = success + failed
        total = max(self._convert_total, processed)

        self._convert_running = False
        self.progress_bar.setRange(0, max(1, total))
        if result.cancelled:
            self.progress_bar.setValue(min(processed, total))
            self._set_convert_status(f"已取消 · 已处理 {processed} / {total} 项")
        else:
            self.progress_bar.setValue(total)
            self._set_convert_status(f"转换完成 · 已处理 {processed} / {total} 项")

        if result.cancelled:
            summary = f"已取消 · 成功 {success} 个 · 失败 {failed} 个（已完成的文件已保留）"
            kind = "warning" if not failed else "error"
        elif failed == 0:
            summary = f"全部完成 · 成功 {success} 个" + (
                "，已写入输出目录。" if success else "。"
            )
            kind = "success" if success else "caption"
        else:
            summary = f"转换完成 · 成功 {success} 个 · 失败 {failed} 个"
            kind = "error"
        self._set_convert_summary(summary, kind)
        self._set_convert_failures(list(result.failed))

        self._last_output_dir = (
            Path(result.output_dir).expanduser()
            if result.output_dir is not None
            else None
        )
        if result.succeeded:
            self.changed = True
        self._sync_controls()
        self.convert_finished.emit(result)

    def _handle_convert_crash(self, message: str) -> None:
        self._convert_running = False
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self._set_convert_status("转换中断")
        self._set_convert_summary(f"转换失败：{message}", "error")
        self._set_convert_failures([])
        self._last_output_dir = None
        self._sync_controls()
        self.convert_finished.emit(None)

    def _on_cancel_convert_clicked(self) -> None:
        if not self._convert_running or self._convert_thread is None:
            return
        self._convert_thread.request_cancel()
        self.cancel_convert_button.setEnabled(False)
        self._set_convert_status("正在取消，请稍候…")

    def _on_open_output_clicked(self) -> None:
        target = self._last_output_dir
        if target is None or not target.is_dir():
            self._show_output_error("还没有可打开的输出文件夹，请先完成一次转换。")
            return
        self._hide_output_error()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    # ---------------------------------------------------------- rename: preview
    def _clear_rename_summary(self) -> None:
        self.rename_summary_label.setText("")
        self.rename_summary_label.setVisible(False)

    def _set_rename_summary(self, text: str, kind: str = "caption") -> None:
        self.rename_summary_label.setText(text)
        self.rename_summary_label.setProperty(
            "role",
            kind if kind in ("success", "error", "warning", "caption") else "caption",
        )
        theme.repolish(self.rename_summary_label)
        self.rename_summary_label.setVisible(bool(text))

    def _on_template_changed(self, _text: str) -> None:
        self._clear_rename_summary()
        self._refresh_rename_preview()

    def _on_start_changed(self, _value: int) -> None:
        self._clear_rename_summary()
        self._refresh_rename_preview()

    def _insert_placeholder(self, token: str) -> None:
        if self._convert_running:
            return
        self.template_edit.insert(token)
        self.template_edit.setFocus()

    def _build_rename_plan(self) -> batch.RenamePlan:
        items = self._scope_items()
        template = self.template_edit.text()
        try:
            plan = batch.plan_rename(
                [item.path for item in items],
                template,
                start=int(self.start_spin.value()),
            )
        except Exception as exc:  # noqa: BLE001 - preview must never crash
            plan = batch.RenamePlan(
                entries=[], template=template, errors=[_human_error(exc)]
            )
        self._plan = plan
        self._plan_items = list(items)
        return plan

    def _refresh_rename_preview(self) -> batch.RenamePlan:
        plan = self._build_rename_plan()
        tree = self.rename_preview
        tree.setUpdatesEnabled(False)
        try:
            tree.clear()
            for index, entry in enumerate(plan.entries):
                if index >= PREVIEW_LIMIT:
                    break
                old_name = entry.source.name
                new_name = entry.target.name if entry.target.name else "—"
                row = QTreeWidgetItem([old_name, new_name])
                row.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                error = entry.error
                old_brush = QBrush(QColor(theme.DANGER if error else theme.TEXT))
                if error:
                    new_brush = QBrush(QColor(theme.DANGER))
                    tip = f"{old_name} → {new_name}\n{error}"
                else:
                    # Compare names as text: a case-only rename is a real change.
                    unchanged = entry.source.name == entry.target.name
                    new_brush = QBrush(
                        QColor(theme.TEXT_2 if unchanged else theme.TEXT)
                    )
                    tip = f"{old_name} → {new_name}" + (
                        "（名称未变化）" if unchanged else ""
                    )
                row.setForeground(0, old_brush)
                row.setForeground(1, new_brush)
                row.setToolTip(0, tip)
                row.setToolTip(1, tip)
                row.setSizeHint(0, QSize(120, 30))
                tree.addTopLevelItem(row)
            tree.clearSelection()
            tree.setCurrentItem(None)
            tree.scrollToTop()
        finally:
            tree.setUpdatesEnabled(True)

        total = len(plan.entries)
        error_count = sum(1 for entry in plan.entries if entry.error)
        meta_parts = [f"共 {total} 项"]
        if error_count:
            meta_parts.append(f"{error_count} 项待修正")
        if total > PREVIEW_LIMIT:
            meta_parts.append(
                f"仅显示前 {PREVIEW_LIMIT} 条，剩余 {total - PREVIEW_LIMIT} 条未显示"
            )
        self.rename_meta_label.setText(" · ".join(meta_parts))

        if plan.errors:
            self.rename_template_error_label.setText("；".join(plan.errors))
            self.rename_template_error_label.setVisible(True)
        else:
            self.rename_template_error_label.setText("")
            self.rename_template_error_label.setVisible(False)

        problems = [entry for entry in plan.entries if entry.error]
        if problems and not plan.errors:
            lines = ["请先修正以下问题，修正前不会执行重命名："]
            for entry in problems[:3]:
                lines.append(f"· {entry.source.name}：{entry.error}")
            if len(problems) > 3:
                lines.append(f"另有 {len(problems) - 3} 项存在问题未列出。")
            self.rename_error_label.setText("\n".join(lines))
            self.rename_error_label.setVisible(True)
        else:
            self.rename_error_label.setText("")
            self.rename_error_label.setVisible(False)

        self.rename_button.setText(f"重命名 {total} 个文件")
        self._sync_controls()
        return plan

    # ------------------------------------------------------------- rename: run
    def _rescan_folder(self, key_map: dict[str, str] | None = None) -> str | None:
        """Re-scan ``self.folder`` after rename/undo; remap selection keys."""

        try:
            items = scan_folder(self.folder)
        except FolderScanError as exc:
            return str(exc).strip() or "刷新文件列表失败。"
        except Exception as exc:  # noqa: BLE001 - keep the dialog usable
            return f"刷新文件列表失败：{_human_error(exc)}"

        self.all_items = list(items)
        new_keys = {self._item_key(item) for item in self.all_items}
        if key_map:
            mapped = {key_map.get(key, key) for key in self._selected_keys}
        else:
            mapped = set(self._selected_keys)
        self._selected_keys = mapped & new_keys
        self._refresh_scope_ui()
        return None

    def _on_rename_clicked(self) -> None:
        if self._convert_running:
            return
        # Always re-plan from the current widgets/files: never trust a stale plan.
        plan = self._refresh_rename_preview()
        items = list(self._plan_items)
        if not items:
            self._set_rename_summary("当前范围内没有可重命名的文件。", "warning")
            return
        if not plan.ok:
            self._set_rename_summary("请先修正上面标红的问题，再执行重命名。", "error")
            return

        noop_count = sum(
            1 for entry in plan.entries if entry.source.name == entry.target.name
        )
        try:
            succeeded, failures = batch.execute_rename(plan)
        except Exception as exc:  # noqa: BLE001 - never crash on unexpected IO errors
            succeeded, failures = [], [
                batch.BatchFailure(self.folder, f"重命名失败：{_human_error(exc)}")
            ]

        key_map = {
            str(source).casefold(): str(target).casefold()
            for source, target in succeeded
        }
        scan_error = self._rescan_folder(key_map=key_map)

        if succeeded:
            self.changed = True
            self._can_undo = True
        if succeeded and failures:
            lines = [f"已重命名 {len(succeeded)} 个文件，但有附带问题："]
            lines.extend(_failure_lines(failures))
            text, kind = "\n".join(lines), "warning"
        elif succeeded:
            text = f"已重命名 {len(succeeded)} 个文件。"
            if noop_count:
                text += f"（{noop_count} 个文件名未变化，已跳过）"
            kind = "success"
        elif failures:
            lines = ["未能完成重命名，原文件保持不变。"]
            lines.extend(_failure_lines(failures))
            text, kind = "\n".join(lines), "error"
        else:
            text, kind = "文件名没有变化，无需重命名。", "caption"
        if scan_error:
            text += f"\n注意：重命名后刷新文件列表失败：{scan_error}"
            kind = "warning" if succeeded else "error"

        self._set_rename_summary(text, kind)
        self._refresh_rename_preview()
        self.rename_finished.emit((succeeded, failures))

    def _on_undo_clicked(self) -> None:
        if self._convert_running or not self._can_undo:
            return
        try:
            restored, failures = batch.undo_last_rename()
        except Exception as exc:  # noqa: BLE001 - never crash on unexpected IO errors
            restored, failures = [], [
                batch.BatchFailure(self.folder, f"撤销失败：{_human_error(exc)}")
            ]

        key_map = {
            str(current).casefold(): str(target).casefold()
            for current, target in restored
        }
        scan_error = self._rescan_folder(key_map=key_map)
        consumed = (not restored) and any(
            ("没有可撤销" in f.message or "已经撤销" in f.message or "已损坏" in f.message)
            for f in failures
        )
        if restored or consumed:
            self._can_undo = False

        if restored:
            self.changed = True
            text = f"已撤销上一次重命名，恢复了 {len(restored)} 个文件名。"
            kind = "success"
        elif failures:
            text = "无法撤销上一次重命名：\n" + "\n".join(_failure_lines(failures))
            kind = "error"
        else:
            text, kind = "没有可撤销的重命名记录。", "caption"
        if restored and failures:
            text += "\n" + "\n".join(_failure_lines(failures))
            kind = "warning"
        if scan_error:
            text += f"\n注意：撤销后刷新文件列表失败：{scan_error}"
            kind = "warning" if restored else "error"

        self._set_rename_summary(text, kind)
        self._refresh_rename_preview()
        self.undo_finished.emit((restored, failures))

    # --------------------------------------------------------------- closing
    def _prepare_close(self) -> None:
        """Cancel any running conversion and wait for its thread to finish."""

        self._closing = True
        thread = self._convert_thread
        if thread is not None:
            try:
                thread.request_cancel()
            except RuntimeError:
                pass
            try:
                if thread.isRunning():
                    thread.wait()
            except RuntimeError:
                pass
            self._convert_thread = None
            try:
                thread.deleteLater()
            except RuntimeError:
                pass
        self._convert_running = False

    def reject(self) -> None:  # noqa: N802 - Qt override
        self._prepare_close()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._prepare_close()
        super().closeEvent(event)

    def done(self, result: int) -> None:  # noqa: N802 - Qt override
        self._prepare_close()
        super().done(result)
