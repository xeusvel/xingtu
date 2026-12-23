"""Resize & compress dialog for 星图.

Two modes share one layout: ``"adjust"`` (default) and ``"compress"`` only
differ in wording and the initially focused control.  Width/height stay in
sync while the aspect lock is on, quick percentage chips scale the original,
the preview keeps the target proportions, and the output size is estimated
on a background worker (debounced, never blocking the UI).

All file-format and pixel work is delegated to :mod:`xingtu.imaging`.
"""

from __future__ import annotations

import itertools
from pathlib import Path

from PIL import Image as PILImage
from PySide6.QtCore import (
    QObject,
    QRunnable,
    QThreadPool,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import imaging
from ..media import format_size
from . import theme
from .crop_dialog import (
    MAX_DIMENSION,
    _KEEP_FORMATS,
    _EditorDialog,
    _StageWidget,
    _format_filter,
    _pixmap_from_pil,
)
from .widgets import make_button, make_card

_SHORT_FORMAT = {"jpg": "JPG", "png": "PNG", "webp": "WebP"}
_PREVIEW_MAX_W = 1440.0
_PREVIEW_MAX_H = 1000.0
_PREVIEW_PROXY_SIDE = 1800
_ESTIMATE_DELAY_MS = 320
_PREVIEW_DELAY_MS = 130
#: Refuse to encode huge upscales for a mere estimate (the save itself still
#: works — the user asked for that size and got an upscaling warning).
_ESTIMATE_MAX_PIXELS = 30_000_000


# ---------------------------------------------------------------------------
# Background size estimation
# ---------------------------------------------------------------------------


class _EstimateSignals(QObject):
    done = Signal(int, int)  # token, bytes
    failed = Signal(int, str)  # token, message


class _EstimateTask(QRunnable):
    """Encodes a resized copy in memory on a worker thread (read-only access)."""

    def __init__(self, image, size, fmt, quality, token, signals):
        super().__init__()
        self.setAutoDelete(True)
        self._image = image
        self._size = (int(size[0]), int(size[1]))
        self._fmt = fmt
        self._quality = int(quality)
        self._token = int(token)
        self._signals = signals

    def run(self) -> None:
        try:
            image = self._image
            if (image.width, image.height) != self._size:
                image = imaging.resize_image(image, self._size[0], self._size[1])
            size = imaging.estimate_size_bytes(image, self._fmt, self._quality)
        except Exception as exc:  # noqa: BLE001 - reported inline, never fatal
            self._signals.failed.emit(self._token, str(exc))
        else:
            self._signals.done.emit(self._token, int(size))


_ESTIMATE_POOL: QThreadPool | None = None
_ESTIMATE_SIGNALS: _EstimateSignals | None = None
_TOKEN_COUNTER = itertools.count(1)


def _estimate_pool() -> QThreadPool:
    """One shared single-worker pool so estimates run in order and cheaply."""

    global _ESTIMATE_POOL
    if _ESTIMATE_POOL is None:
        pool = QThreadPool()
        pool.setMaxThreadCount(1)
        _ESTIMATE_POOL = pool
    return _ESTIMATE_POOL


def _estimate_signals() -> _EstimateSignals:
    """Process-wide emitter for estimate results.

    A single long-lived QObject avoids destroying a QObject from a worker
    thread; dialogs connect to it for their lifetime and match results by a
    globally unique request token.
    """

    global _ESTIMATE_SIGNALS
    if _ESTIMATE_SIGNALS is None:
        _ESTIMATE_SIGNALS = _EstimateSignals()
    return _ESTIMATE_SIGNALS


# ---------------------------------------------------------------------------
# Preview stage
# ---------------------------------------------------------------------------


class AdjustPreview(_StageWidget):
    """Dark stage showing the image at the target proportions."""

    def set_preview(self, image: PILImage.Image, frame_size: tuple[int, int]) -> None:
        self._frame_size = (int(frame_size[0]), int(frame_size[1]))
        self._pixmap = _pixmap_from_pil(image, max_side=1800)
        self.clear_state()
        self.update()


# ---------------------------------------------------------------------------
# AdjustDialog
# ---------------------------------------------------------------------------


class AdjustDialog(_EditorDialog):
    """Resize, convert and compress a picture, saving it as a new copy.

    ``rotation`` (0/90/180/270 clockwise) is applied to the loaded image first.
    ``mode`` may be ``"adjust"`` or ``"compress"`` — only the wording and the
    initial keyboard focus differ.  ``saved_path`` is set only on success.
    """

    def __init__(
        self,
        source_path,
        rotation: int = 0,
        parent: QWidget | None = None,
        *,
        mode: str = "adjust",
    ):
        normalised = str(mode or "").strip().lower()
        self.mode = "compress" if normalised == "compress" else "adjust"
        self._tag = "压缩" if self.mode == "compress" else "调整"
        self._TITLE = "压缩图片" if self.mode == "compress" else "调整尺寸与压缩"
        self._SUBTITLE = (
            "调低质量或缩小尺寸，让图片更轻巧"
            if self.mode == "compress"
            else "改尺寸、换格式、控制体积，另存为副本"
        )
        self._ICON = "sliders"
        self._SAVE_TEXT = "保存压缩副本" if self.mode == "compress" else "保存副本"
        self._WINDOW_TITLE = f"{self._TITLE} · 星图"
        self._SIDEBAR_WIDTH = 336
        self._FOOTER_HINT = "将另存为副本，不覆盖原图 · 估算值仅供参考"

        # State that _build_ui / signal handlers may touch during construction.
        self._orig_size: tuple[int, int] = (0, 0)
        self._aspect = 1.0
        self._orig_disk_bytes = 0
        self._ratio_locked = True
        self._active_format = "keep"
        self._syncing = False
        self._preview_source: PILImage.Image | None = None
        self._estimate_token = 0
        self._percent_buttons: dict[int, object] = {}
        self.preview: AdjustPreview | None = None
        self.estimated_bytes: int | None = None

        super().__init__(source_path, rotation, parent)

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(_PREVIEW_DELAY_MS)
        self._preview_timer.timeout.connect(self._refresh_preview)

        self._estimate_timer = QTimer(self)
        self._estimate_timer.setSingleShot(True)
        self._estimate_timer.setInterval(_ESTIMATE_DELAY_MS)
        self._estimate_timer.timeout.connect(self._start_estimate)

        # Long-lived emitter; results are matched to this dialog by request token.
        self._estimate_signals = _estimate_signals()
        self._estimate_signals.done.connect(self._on_estimate_done)
        self._estimate_signals.failed.connect(self._on_estimate_failed)
        self.finished.connect(self._on_finished)

    # -- construction --------------------------------------------------
    def _make_stage(self) -> QWidget:
        self.preview = AdjustPreview(self)
        return self.preview

    def _make_sidebar(self) -> QWidget:
        panel = QWidget(self)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # -- size card -------------------------------------------------
        size_card = make_card(panel)
        size_layout = QVBoxLayout(size_card)
        size_layout.setContentsMargins(16, 12, 16, 12)
        size_layout.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        heading = QLabel("输出尺寸", size_card)
        heading.setProperty("role", "subtitle")
        head.addWidget(heading)
        head.addStretch(1)
        self.lock_button = make_button(
            "已锁定比例",
            "chip",
            parent=size_card,
            height=30,
            checkable=True,
            tooltip="锁定宽高比例：修改宽度或高度时，另一个会自动跟随",
        )
        self.lock_button.setChecked(True)
        self.lock_button.toggled.connect(self._on_lock_toggled)
        head.addWidget(self.lock_button)
        size_layout.addLayout(head)

        dims = QHBoxLayout()
        dims.setSpacing(6)
        width_label = QLabel("宽", size_card)
        width_label.setProperty("role", "caption")
        self.width_spin = QSpinBox(size_card)
        self.width_spin.setRange(1, MAX_DIMENSION)
        self.width_spin.setKeyboardTracking(False)
        self.width_spin.setAccelerated(True)
        self.width_spin.setMinimumWidth(78)
        self.width_spin.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.width_spin.setAccessibleName("宽度（像素）")
        self.width_spin.setToolTip("输出宽度，单位为像素（1 – 20000）")
        self.width_spin.valueChanged.connect(self._on_width_changed)
        times = QLabel("×", size_card)
        times.setProperty("role", "muted")
        times.setAlignment(Qt.AlignmentFlag.AlignCenter)
        height_label = QLabel("高", size_card)
        height_label.setProperty("role", "caption")
        self.height_spin = QSpinBox(size_card)
        self.height_spin.setRange(1, MAX_DIMENSION)
        self.height_spin.setKeyboardTracking(False)
        self.height_spin.setAccelerated(True)
        self.height_spin.setMinimumWidth(78)
        self.height_spin.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.height_spin.setAccessibleName("高度（像素）")
        self.height_spin.setToolTip("输出高度，单位为像素（1 – 20000）")
        self.height_spin.valueChanged.connect(self._on_height_changed)
        dims.addWidget(width_label)
        dims.addWidget(self.width_spin, 1)
        dims.addWidget(times)
        dims.addWidget(height_label)
        dims.addWidget(self.height_spin, 1)
        size_layout.addLayout(dims)

        percent_row = QHBoxLayout()
        percent_row.setSpacing(6)
        for pct in (100, 75, 50, 25):
            button = make_button(
                f"{pct}%",
                "chip",
                parent=size_card,
                height=28,
                checkable=True,
                tooltip=f"按原图尺寸的 {pct}% 输出",
            )
            button.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            button.clicked.connect(
                lambda _checked=False, percent=pct: self._on_percent_clicked(percent)
            )
            button.setEnabled(False)
            percent_row.addWidget(button)
            self._percent_buttons[pct] = button
        size_layout.addLayout(percent_row)

        self._size_hint = QLabel("已锁定比例 · 原图 —", size_card)
        self._size_hint.setProperty("role", "hint")
        self._size_hint.setWordWrap(True)
        size_layout.addWidget(self._size_hint)
        layout.addWidget(size_card)

        # -- format & quality card ------------------------------------
        format_card = make_card(panel)
        format_layout = QVBoxLayout(format_card)
        format_layout.setContentsMargins(16, 12, 16, 12)
        format_layout.setSpacing(8)
        format_heading = QLabel("格式与质量", format_card)
        format_heading.setProperty("role", "subtitle")
        format_layout.addWidget(format_heading)

        self.format_combo = QComboBox(format_card)
        self.format_combo.addItem("保持原格式（JPG）", "keep")
        self.format_combo.addItem("JPG", "jpg")
        self.format_combo.addItem("PNG（无损）", "png")
        self.format_combo.addItem("WebP", "webp")
        self.format_combo.setAccessibleName("输出格式")
        self.format_combo.setToolTip("选择输出文件的格式；保持原格式时沿用原图格式")
        self.format_combo.setEnabled(False)
        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        format_layout.addWidget(self.format_combo)

        self._format_hint = QLabel("", format_card)
        self._format_hint.setProperty("role", "warning")
        self._format_hint.setWordWrap(True)
        self._format_hint.setVisible(False)
        format_layout.addWidget(self._format_hint)

        quality_row = QHBoxLayout()
        quality_row.setSpacing(8)
        quality_label = QLabel("质量", format_card)
        quality_label.setProperty("role", "caption")
        self.quality_slider = QSlider(Qt.Orientation.Horizontal, format_card)
        self.quality_slider.setRange(1, 100)
        self.quality_slider.setValue(95)
        self.quality_slider.setSingleStep(1)
        self.quality_slider.setPageStep(5)
        self.quality_slider.setEnabled(False)
        self.quality_slider.setAccessibleName("输出质量")
        self.quality_slider.setToolTip("JPEG / WebP 质量：数值越高越清晰，文件也越大")
        self.quality_slider.valueChanged.connect(self._on_quality_changed)
        self.quality_value = QLabel("95", format_card)
        self.quality_value.setFixedWidth(40)
        self.quality_value.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.quality_value.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {theme.ACCENT_TEXT};"
            " background: transparent;"
        )
        quality_row.addWidget(quality_label)
        quality_row.addWidget(self.quality_slider, 1)
        quality_row.addWidget(self.quality_value)
        format_layout.addLayout(quality_row)

        self._quality_hint = QLabel(
            "数值越高越清晰，文件也越大。JPEG 与 WebP 使用此质量。", format_card
        )
        self._quality_hint.setProperty("role", "hint")
        self._quality_hint.setWordWrap(True)
        format_layout.addWidget(self._quality_hint)
        layout.addWidget(format_card)

        # -- estimate card --------------------------------------------
        estimate_card = make_card(panel)
        estimate_layout = QVBoxLayout(estimate_card)
        estimate_layout.setContentsMargins(16, 12, 16, 12)
        estimate_layout.setSpacing(5)
        estimate_heading = QLabel("预计输出大小", estimate_card)
        estimate_heading.setProperty("role", "subtitle")
        estimate_layout.addWidget(estimate_heading)
        self._estimate_label = QLabel("预计 —", estimate_card)
        self._estimate_label.setStyleSheet(
            f"font-size: 15px; font-weight: 700; color: {theme.TEXT};"
            " background: transparent;"
        )
        self._estimate_label.setWordWrap(True)
        estimate_layout.addWidget(self._estimate_label)
        self._estimate_note = QLabel(
            "估算值，实际大小会因图片内容略有差异。", estimate_card
        )
        self._estimate_note.setProperty("role", "hint")
        self._estimate_note.setWordWrap(True)
        estimate_layout.addWidget(self._estimate_note)
        layout.addWidget(estimate_card)

        self._copy_hint = QLabel("", panel)
        self._copy_hint.setProperty("role", "hint")
        self._copy_hint.setWordWrap(True)
        layout.addWidget(self._copy_hint)
        layout.addStretch(1)

        self._set_controls_enabled(False)
        return panel

    # -- small helpers -------------------------------------------------
    def _target_size(self) -> tuple[int, int]:
        return (int(self.width_spin.value()), int(self.height_spin.value()))

    def _effective_format(self) -> str:
        if self._active_format == "keep":
            source_fmt = imaging.format_from_suffix(self._source.suffix)
            return source_fmt if source_fmt in _KEEP_FORMATS else "jpg"
        return self._active_format if self._active_format in _KEEP_FORMATS else "jpg"

    def _set_controls_enabled(self, enabled: bool) -> None:
        for widget in (
            self.width_spin,
            self.height_spin,
            self.lock_button,
            self.format_combo,
        ):
            widget.setEnabled(enabled)
        for button in self._percent_buttons.values():
            button.setEnabled(enabled)
        lossy = self._effective_format() in ("jpg", "webp")
        self.quality_slider.setEnabled(enabled and lossy)
        if not enabled:
            self.quality_value.setText("—")

    def _set_size_hint(self, text: str, role: str = "hint") -> None:
        self._size_hint.setText(text)
        if self._size_hint.property("role") != role:
            self._size_hint.setProperty("role", role)
            theme.repolish(self._size_hint)

    # -- load hooks ----------------------------------------------------
    def _on_load_started(self) -> None:
        if self.preview is not None:
            self.preview.set_loading(True)
        self._set_controls_enabled(False)
        self._set_size_hint("正在读取图片…")
        self._estimate_label.setText("预计 —")
        self._estimate_note.setText("读取完成后会自动估算输出大小。")
        self._copy_hint.setText("")

    def _on_loaded(self) -> None:
        assert self._image is not None
        self._hide_banner()
        width, height = self._image.size
        self._orig_size = (width, height)
        self._aspect = width / float(height)
        try:
            self._orig_disk_bytes = int(self._source.stat().st_size)
        except OSError:
            self._orig_disk_bytes = 0

        initial_w = max(1, min(MAX_DIMENSION, width))
        initial_h = max(1, min(MAX_DIMENSION, height))
        self._syncing = True
        try:
            self.width_spin.setValue(initial_w)
            self.height_spin.setValue(initial_h)
            self.quality_slider.setValue(95)
        finally:
            self._syncing = False

        if max(width, height) > _PREVIEW_PROXY_SIDE:
            scale = _PREVIEW_PROXY_SIDE / float(max(width, height))
            proxy_w = max(1, int(round(width * scale)))
            proxy_h = max(1, int(round(height * scale)))
            self._preview_source = imaging.resize_image(self._image, proxy_w, proxy_h)
        else:
            self._preview_source = self._image

        self.width_spin.setEnabled(True)
        self.height_spin.setEnabled(True)
        self.lock_button.setEnabled(True)
        self.format_combo.setEnabled(True)
        for button in self._percent_buttons.values():
            button.setEnabled(True)
        self.save_button.setEnabled(True)

        self.estimated_bytes = None
        self._update_format_hints()
        self._update_quality_state()
        self._update_size_info()
        self._update_percent_checks()
        self._update_copy_hint()
        self._refresh_preview()
        self._schedule_estimate(immediate=True)
        QTimer.singleShot(0, self._focus_initial)

    def _on_load_failed(self, message: str) -> None:
        if self.preview is not None:
            self.preview.set_error(message)
        self._show_banner(message)
        self._set_controls_enabled(False)
        self._set_size_hint("图片未能载入，无法调整。")
        self._estimate_label.setText("预计 —")
        self._estimate_note.setText("图片未能载入，无法估算输出大小。")
        self._copy_hint.setText("")
        self.save_button.setEnabled(False)

    def _focus_initial(self) -> None:
        if not self._is_loaded:
            return
        target = self.quality_slider if self.mode == "compress" else self.width_spin
        target.setFocus(Qt.FocusReason.OtherFocusReason)

    # -- format / quality state ---------------------------------------
    def _update_format_hints(self) -> None:
        source_fmt = imaging.format_from_suffix(self._source.suffix)
        keep_fmt = source_fmt if source_fmt in _KEEP_FORMATS else "jpg"
        self.format_combo.setItemText(
            0, f"保持原格式（{_SHORT_FORMAT.get(keep_fmt, 'JPG')}）"
        )
        if source_fmt in _KEEP_FORMATS or self._active_format != "keep":
            # The fallback note only explains what "keep original" will do.
            self._format_hint.setVisible(False)
        else:
            suffix_label = (
                self._source.suffix.upper().lstrip(".") or "未知"
            )
            self._format_hint.setText(
                f"原格式 {suffix_label} 不支持直接导出，将保存为 JPG（透明区域会铺白底）。"
            )
            self._format_hint.setVisible(True)

    def _update_quality_state(self) -> None:
        lossy = self._effective_format() in ("jpg", "webp")
        self.quality_slider.setEnabled(self._is_loaded and lossy)
        self.quality_value.setText(
            str(self.quality_slider.value()) if lossy else "无损"
        )
        if lossy:
            self._quality_hint.setText(
                "数值越高越清晰，文件也越大。JPEG 与 WebP 使用此质量。"
            )
        else:
            self._quality_hint.setText(
                "PNG 为无损格式，无需设置质量；文件大小主要由尺寸决定。"
            )

    def _update_copy_hint(self) -> None:
        fmt = self._effective_format()
        name = imaging.suggested_copy_path(
            self._source, self._tag, imaging.extension_for_format(fmt)
        ).name
        self._copy_hint.setText(f"副本名：{name}（不覆盖原图）")

    def _on_format_changed(self, _index: int = -1) -> None:
        if self._syncing or not self._is_loaded:
            return
        data = self.format_combo.currentData()
        self._active_format = data if data in ("keep", "jpg", "png", "webp") else "keep"
        self._update_format_hints()
        self._update_quality_state()
        self._update_copy_hint()
        self._preview_timer.start()
        self._schedule_estimate()

    def _on_quality_changed(self, _value: int = 95) -> None:
        if self._syncing or not self._is_loaded:
            return
        if self._effective_format() in ("jpg", "webp"):
            self.quality_value.setText(str(self.quality_slider.value()))
        self._schedule_estimate()

    # -- size linkage --------------------------------------------------
    def _on_width_changed(self, value: int) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            if self._ratio_locked and self._is_loaded:
                aspect = self._aspect
                out_w = int(value)
                out_h = int(round(out_w / aspect))
                if out_h > MAX_DIMENSION:
                    out_h = MAX_DIMENSION
                    out_w = max(1, min(MAX_DIMENSION, int(round(out_h * aspect))))
                if out_w != self.width_spin.value():
                    self.width_spin.setValue(out_w)
                if out_h != self.height_spin.value():
                    self.height_spin.setValue(out_h)
        finally:
            self._syncing = False
        self._after_size_changed()

    def _on_height_changed(self, value: int) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            if self._ratio_locked and self._is_loaded:
                aspect = self._aspect
                out_h = int(value)
                out_w = int(round(out_h * aspect))
                if out_w > MAX_DIMENSION:
                    out_w = MAX_DIMENSION
                    out_h = max(1, min(MAX_DIMENSION, int(round(out_w / aspect))))
                if out_w != self.width_spin.value():
                    self.width_spin.setValue(out_w)
                if out_h != self.height_spin.value():
                    self.height_spin.setValue(out_h)
        finally:
            self._syncing = False
        self._after_size_changed()

    def _on_lock_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self._ratio_locked = bool(checked)
        self.lock_button.setText("已锁定比例" if checked else "锁定比例")
        if self._is_loaded and self._ratio_locked:
            self._syncing = True
            try:
                out_w = int(self.width_spin.value())
                out_h = int(round(out_w / self._aspect))
                if out_h > MAX_DIMENSION:
                    out_h = MAX_DIMENSION
                    out_w = max(1, min(MAX_DIMENSION, int(round(out_h * self._aspect))))
                if out_w != self.width_spin.value():
                    self.width_spin.setValue(out_w)
                if out_h != self.height_spin.value():
                    self.height_spin.setValue(out_h)
            finally:
                self._syncing = False
            self._after_size_changed()
        elif self._is_loaded:
            self._update_size_info()

    def _on_percent_clicked(self, percent: int) -> None:
        if not self._is_loaded:
            return
        orig_w, orig_h = self._orig_size
        out_w = max(
            1, min(MAX_DIMENSION, int(round(orig_w * percent / 100.0)))
        )
        out_h = max(
            1, min(MAX_DIMENSION, int(round(orig_h * percent / 100.0)))
        )
        self._syncing = True
        try:
            self.width_spin.setValue(out_w)
            self.height_spin.setValue(out_h)
        finally:
            self._syncing = False
        self._after_size_changed()

    def _update_percent_checks(self) -> None:
        if not self._is_loaded:
            return
        current = self._target_size()
        orig_w, orig_h = self._orig_size
        for percent, button in self._percent_buttons.items():
            expected_w = max(
                1, min(MAX_DIMENSION, int(round(orig_w * percent / 100.0)))
            )
            expected_h = max(
                1, min(MAX_DIMENSION, int(round(orig_h * percent / 100.0)))
            )
            button.setChecked(current == (expected_w, expected_h))

    def _update_size_info(self) -> None:
        if not self._is_loaded:
            return
        width, height = self._target_size()
        orig_w, orig_h = self._orig_size
        prefix = "已锁定比例" if self._ratio_locked else "比例未锁定"
        if width > orig_w or height > orig_h:
            self._set_size_hint(
                f"{prefix} · 原图 {orig_w} × {orig_h} px\n"
                "尺寸大于原图：放大不会增加细节，只会让文件更大。",
                "warning",
            )
        else:
            self._set_size_hint(
                f"{prefix} · 原图 {orig_w} × {orig_h} px", "hint"
            )

    def _after_size_changed(self) -> None:
        if not self._is_loaded:
            return
        self._update_size_info()
        self._update_percent_checks()
        self._preview_timer.start()
        self._schedule_estimate()

    # -- preview -------------------------------------------------------
    def _refresh_preview(self) -> None:
        if (
            not self._is_loaded
            or self._image is None
            or self._preview_source is None
            or self.preview is None
        ):
            return
        width, height = self._target_size()
        if width < 1 or height < 1:
            return
        scale = min(1.0, _PREVIEW_MAX_W / width, _PREVIEW_MAX_H / height)
        preview_w = max(1, int(round(width * scale)))
        preview_h = max(1, int(round(height * scale)))
        image = imaging.resize_image(self._preview_source, preview_w, preview_h)
        fmt = self._effective_format()
        if fmt in ("jpg", "bmp") and (
            image.mode in ("RGBA", "LA", "PA")
            or (image.mode == "P" and "transparency" in image.info)
        ):
            rgba = image.convert("RGBA")
            background = PILImage.new("RGBA", rgba.size, (255, 255, 255, 255))
            background.alpha_composite(rgba)
            image = background.convert("RGB")
        self.preview.set_preview(image, (width, height))

    # -- estimate ------------------------------------------------------
    def _schedule_estimate(self, *, immediate: bool = False) -> None:
        if not self._is_loaded:
            return
        self._estimate_token = next(_TOKEN_COUNTER)
        self.estimated_bytes = None
        self._estimate_timer.start(0 if immediate else _ESTIMATE_DELAY_MS)
        self._estimate_label.setText(
            f"正在估算… · 原图 {format_size(self._orig_disk_bytes)}"
        )
        self._estimate_note.setText("估算值，实际大小会因图片内容略有差异。")

    def _start_estimate(self) -> None:
        if not self._is_loaded or self._image is None:
            return
        width, height = self._target_size()
        if width * height > _ESTIMATE_MAX_PIXELS:
            self.estimated_bytes = None
            self._estimate_label.setText(
                f"尺寸较大，暂不估算 · 原图 {format_size(self._orig_disk_bytes)}"
            )
            self._estimate_note.setText(
                "输出像素数超过 3000 万，保存时才会计算实际大小。"
            )
            return
        fmt = self._effective_format()
        quality = int(self.quality_slider.value())
        token = self._estimate_token
        pool = _estimate_pool()
        pool.clear()
        pool.start(
            _EstimateTask(
                self._image,
                (width, height),
                fmt,
                quality,
                token,
                self._estimate_signals,
            )
        )

    def _on_estimate_done(self, token: int, size: int) -> None:
        if token != self._estimate_token or not self._is_loaded:
            return
        self.estimated_bytes = int(size)
        self._estimate_label.setText(
            f"预计 {format_size(int(size))} · 原图 {format_size(self._orig_disk_bytes)}"
        )
        self._estimate_note.setText("估算值，实际大小会因图片内容略有差异。")

    def _on_estimate_failed(self, token: int, message: str) -> None:
        if token != self._estimate_token or not self._is_loaded:
            return
        self.estimated_bytes = None
        self._estimate_label.setText(
            f"暂时无法估算 · 原图 {format_size(self._orig_disk_bytes)}"
        )
        self._estimate_note.setText(f"估算失败：{message}" if message else "估算失败")

    def _on_finished(self, _result: int) -> None:
        self._preview_timer.stop()
        self._estimate_timer.stop()
        self._estimate_token = 0
        _estimate_pool().clear()
        for signal, slot in (
            (self._estimate_signals.done, self._on_estimate_done),
            (self._estimate_signals.failed, self._on_estimate_failed),
        ):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    # -- saving --------------------------------------------------------
    def _on_save_clicked(self) -> None:
        if self._saving or not self._is_loaded or self._image is None:
            return
        fmt = self._effective_format()
        extension = imaging.extension_for_format(fmt)
        default_path = imaging.suggested_copy_path(self._source, self._tag, extension)
        filter_string = _format_filter(fmt)
        chosen, selected = self._ask_save_path(
            default_path, f"保存{self._tag}副本", filter_string, filter_string
        )
        if chosen is None:
            return
        quality = int(self.quality_slider.value())

        def resolve_format(_path: Path, _selected_filter: str) -> str:
            return fmt

        def save_callback(target: Path, output_fmt: str) -> Path:
            assert self._image is not None
            width, height = self._target_size()
            image = self._image
            if (image.width, image.height) != (width, height):
                image = imaging.resize_image(image, width, height)
            return imaging.save_image(
                image, target, fmt=output_fmt, quality=quality, optimize=True
            )

        self._execute_save(chosen, selected, resolve_format, save_callback)
