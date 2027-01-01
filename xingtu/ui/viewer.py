"""Immersive image / PDF viewer with smooth zoom, pan, rotation and paging."""

from __future__ import annotations

import io
import os
import shutil
import tempfile
from datetime import datetime
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image as PILImage
from PySide6.QtCore import (
    QEvent,
    QBuffer,
    QIODevice,
    QMimeData,
    QObject,
    QPointF,
    QRunnable,
    QRectF,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QDrag,
    QImage,
    QIntValidator,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import animation, config, imaging, rendering
from ..media import MediaItem
from . import icons, theme
from .convert_dialog import ConvertDialog
from .filmstrip import FilmstripWidget
from .gallery import pil_to_qimage
from .info_dialog import ImageInfoDialog
from .widgets import (
    ElidedLabel,
    Spinner,
    make_button,
    make_tool_button,
    set_tool_icon,
)

PDF_RENDER_MAX_SIDE = 2800
PDF_SLIDER_DEBOUNCE_MS = 140
ANIM_MAX_SIDE = animation.DEFAULT_MAX_SIDE
ANIM_MAX_FRAMES = animation.DEFAULT_MAX_FRAMES
_LIMITED_LOAD_EXTS = frozenset(
    (
        *config.RAW_EXTENSIONS,
        *config.CAD_EXTENSIONS,
        *config.HDR_EXTENSIONS,
        ".svg",
        ".svgz",
    )
)
PSD_VIEW_MAX_SIDE = 4096
MAX_SCALE = 16.0
ZOOM_STEP = 1.25
SAVEABLE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


class _LoadSignals(QObject):
    finished = Signal(int, object, object, object, str, object)


class _MediaLoadTask(QRunnable):
    def __init__(
        self,
        generation: int,
        item: MediaItem,
        page: int,
        signals: _LoadSignals,
    ) -> None:
        super().__init__()
        self.generation = generation
        self.item = item
        self.page = page
        self.signals = signals

    def run(self) -> None:
        item = self.item
        try:
            anim_info: animation.AnimationInfo | None = None
            if item.kind in config.DOCUMENT_KINDS:
                info = rendering.probe_media(item.path, item.kind)
                page = max(0, min(self.page, max(0, info.page_count - 1)))
                image = rendering.load_media(
                    item.path,
                    item.kind,
                    page=page,
                    max_side=PDF_RENDER_MAX_SIDE,
                )
            elif item.kind == config.KIND_PSD:
                info = rendering.probe_media(item.path, item.kind)
                # Large PSDs are composited at up to 4096 px on the long side;
                # the info bar still reports the original probe dimensions.
                image = rendering.load_media(
                    item.path, item.kind, max_side=PSD_VIEW_MAX_SIDE
                )
            else:
                info = rendering.probe_media(item.path, item.kind)
                if item.kind == config.KIND_IMAGE:
                    suffix = item.path.suffix.lower()
                    if suffix in config.ANIMATED_IMAGE_EXTENSIONS:
                        try:
                            anim_info = animation.probe_animation(item.path)
                        except animation.AnimationError:
                            # Not readable as an animation: let the normal static
                            # load surface the friendly error overlay.
                            anim_info = None
                    if anim_info is not None:
                        # Use the same target size as the animation frames so
                        # the first displayed frame and later frames match.
                        image = rendering.load_media(
                            item.path, item.kind, max_side=ANIM_MAX_SIDE
                        )
                    else:
                        limit = 2600 if suffix in _LIMITED_LOAD_EXTS else None
                        if limit is None:
                            image = rendering.load_media(item.path, item.kind)
                        else:
                            image = rendering.load_media(
                                item.path, item.kind, max_side=limit
                            )
                else:
                    image = rendering.load_media(item.path, item.kind)
            qimage = pil_to_qimage(image)
            if qimage.isNull():
                raise rendering.MediaRenderError("无法显示这个文件。")
            self.signals.finished.emit(
                self.generation, qimage, info, image, "", anim_info
            )
        except Exception as exc:  # noqa: BLE001
            message = str(exc).strip() or "无法打开这个文件。"
            self.signals.finished.emit(
                self.generation, None, None, None, message, None
            )


@dataclass
class _AnimationPayload:
    """Background-decoded animation frames, ready for the GUI thread."""

    frames: list[QImage]
    durations: list[int]
    loop: int
    frame_count: int
    total_duration_ms: int
    truncated: bool
    format: str


class _AnimationSignals(QObject):
    finished = Signal(int, object, str)  # generation, payload | None, error


class _AnimationLoadTask(QRunnable):
    """Decode every animation frame off the UI thread."""

    def __init__(
        self,
        generation: int,
        item: MediaItem,
        signals: _AnimationSignals,
    ) -> None:
        super().__init__()
        self.generation = generation
        self.item = item
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        generation = self.generation
        payload: _AnimationPayload | None = None
        error = ""
        try:
            result = animation.load_animation_frames(
                self.item.path,
                max_side=ANIM_MAX_SIDE,
                max_frames=ANIM_MAX_FRAMES,
            )
            qimages: list[QImage] = []
            # Release each Pillow frame as soon as it has been converted so
            # peak memory stays close to the animation module's frame budget.
            for index, frame in enumerate(result.frames):
                qimages.append(pil_to_qimage(frame))
                result.frames[index] = None  # type: ignore[call-overload]
            durations = [int(value) for value in result.durations]
            if len(durations) != len(qimages):
                durations = (
                    durations + [animation.DEFAULT_FRAME_MS] * len(qimages)
                )[: len(qimages)]
            payload = _AnimationPayload(
                frames=qimages,
                durations=durations,
                loop=int(result.loop),
                frame_count=int(result.frame_count),
                total_duration_ms=int(sum(durations)),
                truncated=bool(result.truncated),
                format=str(result.format),
            )
        except Exception as exc:  # noqa: BLE001
            error = str(exc).strip() or "无法加载动图帧。"
        try:
            self.signals.finished.emit(generation, payload, error)
        except RuntimeError:
            # The viewer was destroyed while this job was still decoding.
            pass


@lru_cache(maxsize=2)
def _dark_checker_brush(mode: str = "dark") -> QPixmap:
    square = 10
    pixmap = QPixmap(square * 2, square * 2)
    if mode == "light":
        base, alt = QColor("#FFFFFF"), QColor("#ECECEC")
    else:
        base, alt = QColor("#1A1A1A"), QColor("#242424")
    pixmap.fill(base)
    painter = QPainter(pixmap)
    painter.fillRect(0, 0, square, square, alt)
    painter.fillRect(square, square, square, square, alt)
    painter.end()
    return pixmap


class ImageCanvas(QWidget):
    """Custom-painted canvas: fit, anchored wheel zoom, drag pan, double-click toggle."""

    zoom_changed = Signal()
    context_menu_requested = Signal(object)
    navigate_requested = Signal(int)  # +1 = next image, -1 = previous image
    drag_out_requested = Signal()  # user dragged the picture toward another app

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._image = QImage()
        self._scale = 1.0
        self._fit_scale = 1.0
        self._fit_mode = True
        self._offset = QPointF(0.0, 0.0)
        self._dragging = False
        self._drag_last = QPointF()
        self._drag_out_armed = False
        self._drag_out_start = QPointF()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(220, 200)
        self.setToolTip(
            "适合窗口时直接按住图片拖到 Photoshop 等软件；放大后按住 Alt 拖动"
        )

    # -- geometry -----------------------------------------------------------
    def _image_size(self) -> QSize:
        return self._image.size()

    def has_image(self) -> bool:
        return not self._image.isNull()

    def image(self) -> QImage:
        """The currently displayed QImage (already rotated in memory)."""

        return self._image

    def fit_mode(self) -> bool:
        return self._fit_mode

    def scale(self) -> float:
        return self._scale

    def _fit_margin(self) -> float:
        return 28.0

    def _recompute_fit(self) -> None:
        if self._image.isNull():
            self._fit_scale = 1.0
            return
        iw, ih = max(1, self._image.width()), max(1, self._image.height())
        margin = self._fit_margin()
        avail_w = max(1.0, self.width() - margin * 2)
        avail_h = max(1.0, self.height() - margin * 2)
        # Small images are shown at 100% in fit mode, not stretched blurry.
        self._fit_scale = max(1e-5, min(avail_w / iw, avail_h / ih, 1.0))

    def _image_rect(self) -> QRectF:
        if self._image.isNull():
            return QRectF()
        return QRectF(
            self._offset.x(),
            self._offset.y(),
            self._image.width() * self._scale,
            self._image.height() * self._scale,
        )

    def _center_image(self) -> None:
        if self._image.isNull():
            self._offset = QPointF(0.0, 0.0)
            return
        w = self._image.width() * self._scale
        h = self._image.height() * self._scale
        self._offset = QPointF((self.width() - w) / 2.0, (self.height() - h) / 2.0)

    def _can_pan(self) -> bool:
        if self._image.isNull():
            return False
        return (
            self._image.width() * self._scale > self.width() + 1
            or self._image.height() * self._scale > self.height() + 1
        )

    def _clamp_offset(self) -> None:
        if self._image.isNull():
            return
        w = self._image.width() * self._scale
        h = self._image.height() * self._scale
        vw, vh = float(self.width()), float(self.height())
        if w <= vw:
            ox = (vw - w) / 2.0
        else:
            ox = min(0.0, max(vw - w, self._offset.x()))
        if h <= vh:
            oy = (vh - h) / 2.0
        else:
            oy = min(0.0, max(vh - h, self._offset.y()))
        self._offset = QPointF(ox, oy)

    def _update_cursor(self) -> None:
        if self._dragging:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._can_pan():
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self.has_image():
            self.setCursor(Qt.CursorShape.DragCopyCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    # -- public API ---------------------------------------------------------
    def set_image(self, image: QImage, *, fit: bool = True) -> None:
        self._image = image
        self._dragging = False
        self._drag_out_armed = False
        self._fit_mode = True if fit else False
        self._recompute_fit()
        if self._fit_mode or self._scale <= 0:
            self._scale = self._fit_scale
        self._center_image()
        self._clamp_offset()
        self._update_cursor()
        self.zoom_changed.emit()
        self.update()

    def clear(self) -> None:
        self._image = QImage()
        self._fit_mode = True
        self._scale = 1.0
        self._fit_scale = 1.0
        self._offset = QPointF(0.0, 0.0)
        self._dragging = False
        self._drag_out_armed = False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def replace_image(self, image: QImage) -> None:
        """Swap the displayed pixels without resetting zoom or pan.

        Animation frames all share one size, so during playback the current
        fit scale / zoom / offset simply stays put.  If a frame does have a
        different size, keep the mode but re-fit safely.
        """

        if image.isNull():
            return
        previous = self._image.size()
        self._image = image
        self._drag_out_armed = False
        if image.size() != previous:
            self._recompute_fit()
            if self._fit_mode:
                self._scale = self._fit_scale
                self._center_image()
            else:
                self._scale = max(self._fit_scale, min(MAX_SCALE, self._scale))
                self._clamp_offset()
            self._update_cursor()
            self.zoom_changed.emit()
        self.update()

    def fit(self) -> None:
        if self._image.isNull():
            return
        self._fit_mode = True
        self._recompute_fit()
        self._scale = self._fit_scale
        self._center_image()
        self._update_cursor()
        self.zoom_changed.emit()
        self.update()

    def _apply_scale(self, new_scale: float, anchor: QPointF | None = None) -> None:
        if self._image.isNull():
            return
        self._recompute_fit()
        new_scale = max(self._fit_scale, min(MAX_SCALE, new_scale))
        if new_scale <= self._fit_scale * 1.0001:
            self.fit()
            return
        if anchor is None:
            anchor = QPointF(self.width() / 2.0, self.height() / 2.0)
        if self._fit_mode:
            # Establish the current on-screen position before changing scale.
            self._scale = self._fit_scale
            self._center_image()
        image_x = (anchor.x() - self._offset.x()) / max(self._scale, 1e-9)
        image_y = (anchor.y() - self._offset.y()) / max(self._scale, 1e-9)
        self._fit_mode = False
        self._scale = new_scale
        self._offset = QPointF(
            anchor.x() - image_x * new_scale, anchor.y() - image_y * new_scale
        )
        self._clamp_offset()
        self._update_cursor()
        self.zoom_changed.emit()
        self.update()

    def zoom_by(self, factor: float, anchor: QPointF | None = None) -> None:
        if self._image.isNull():
            return
        base = self._fit_scale if self._fit_mode else self._scale
        self._apply_scale(base * factor, anchor)

    def actual_size(self, anchor: QPointF | None = None) -> None:
        if self._image.isNull():
            return
        self._recompute_fit()
        self._apply_scale(1.0, anchor)

    def rotate(self, clockwise: bool) -> None:
        if self._image.isNull():
            return
        was_fit = self._fit_mode
        transform = QTransform()
        transform.rotate(90 if clockwise else -90)
        self._image = self._image.transformed(transform)
        self._recompute_fit()
        if was_fit or self._scale <= self._fit_scale * 1.0001:
            self._fit_mode = True
            self._scale = self._fit_scale
        else:
            self._fit_mode = False
        self._center_image()
        self._clamp_offset()
        self._update_cursor()
        self.zoom_changed.emit()
        self.update()

    # -- Qt events ----------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.CANVAS))
        if self._image.isNull():
            painter.end()
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        target = self._image_rect()
        if self._image.hasAlphaChannel():
            painter.save()
            painter.setClipRect(target)
            painter.fillRect(target, _dark_checker_brush(theme.current_mode()))
            painter.restore()
        painter.drawImage(target, self._image, QRectF(self._image.rect()))
        # A single hairline helps white pages and very dark photos keep an edge.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QColor(theme.CANVAS_BORDER))
        painter.drawRect(target.adjusted(-0.5, -0.5, 0.5, 0.5))
        painter.end()

    def resizeEvent(self, event):  # noqa: N802
        old_size = event.oldSize()
        super().resizeEvent(event)
        self._recompute_fit()
        if self._image.isNull():
            return
        if self._fit_mode:
            self._scale = self._fit_scale
            self._center_image()
        else:
            if old_size.isValid():
                self._offset += QPointF(
                    (self.width() - old_size.width()) / 2.0,
                    (self.height() - old_size.height()) / 2.0,
                )
            self._scale = max(self._fit_scale, min(MAX_SCALE, self._scale))
            if self._scale <= self._fit_scale * 1.0001:
                self._fit_mode = True
                self._scale = self._fit_scale
            self._clamp_offset()
        self._update_cursor()
        self.zoom_changed.emit()

    def wheelEvent(self, event):  # noqa: N802
        if self._image.isNull():
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y() * 2
        if delta == 0:
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            # Zoom is still available on Ctrl+wheel (plus buttons/keys).
            steps = max(-3.0, min(3.0, delta / 120.0))
            self.zoom_by(1.22**steps, event.position())
        else:
            # Plain wheel browses the folder: wheel down -> next, up -> previous.
            self.navigate_requested.emit(1 if delta < 0 else -1)
        event.accept()

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.has_image():
            self.setFocus()
            alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            if self._can_pan() and not alt:
                # Zoomed-in: plain left drag keeps panning as before.
                self._dragging = True
                self._drag_last = event.position()
                self._update_cursor()
                event.accept()
                return
            if self._image_rect().contains(event.position()):
                # Fit mode: left drag is free, so use it for drag-out.  When
                # zoomed in, hold Alt to drag out instead of panning.
                self._drag_out_armed = True
                self._drag_out_start = event.position()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag_out_armed and self.has_image():
            distance = (event.position() - self._drag_out_start).manhattanLength()
            if distance >= QApplication.startDragDistance():
                self._drag_out_armed = False
                self.drag_out_requested.emit()
            event.accept()
            return
        if self._dragging and self.has_image():
            delta = event.position() - self._drag_last
            self._drag_last = event.position()
            self._offset += delta
            self._clamp_offset()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._drag_out_armed:
                self._drag_out_armed = False
                self._update_cursor()
                event.accept()
                return
            if self._dragging:
                self._dragging = False
                self._update_cursor()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.has_image():
            if self._fit_mode:
                self.actual_size(event.position())
            else:
                self.fit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):  # noqa: N802
        if self.has_image():
            self.context_menu_requested.emit(event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)


class _StageOverlay(QWidget):
    """Centered loading / error state drawn over the canvas."""

    retry_requested = Signal()
    external_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("stageOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(0)
        layout.addStretch(1)

        self._loading_box = QWidget(self)
        loading_layout = QHBoxLayout(self._loading_box)
        loading_layout.setContentsMargins(0, 0, 0, 0)
        loading_layout.setSpacing(12)
        self._spinner = Spinner(self._loading_box, size=26, color=theme.CANVAS_MUTED)
        self._loading_label = QLabel("正在打开…", self._loading_box)
        self._loading_label.setProperty("role", "dark-body")
        loading_layout.addWidget(self._spinner)
        loading_layout.addWidget(self._loading_label)
        layout.addWidget(self._loading_box, 0, Qt.AlignmentFlag.AlignHCenter)

        self._error_box = QWidget(self)
        error_layout = QVBoxLayout(self._error_box)
        error_layout.setContentsMargins(0, 0, 0, 0)
        error_layout.setSpacing(10)
        error_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._error_icon = QLabel(self._error_box)
        self._error_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._error_icon.setPixmap(icons.pixmap("warning", theme.CANVAS_MUTED, 36))
        self._error_title = QLabel("无法预览这个文件", self._error_box)
        self._error_title.setProperty("role", "dark-heading")
        self._error_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._error_detail = QLabel("", self._error_box)
        self._error_detail.setProperty("role", "dark-body")
        self._error_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._error_detail.setWordWrap(True)
        # wordWrap labels otherwise collapse to their narrow sizeHint when a
        # layout centres them, clipping the explanation to a couple of words.
        self._error_detail.setFixedWidth(540)
        self._error_detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.setContentsMargins(0, 8, 0, 0)
        self._retry_btn = make_button(
            "重试", "dark-soft", icon_name="refresh", height=36, icon_size=16
        )
        self._external_btn = make_button(
            "用默认程序打开",
            "dark-soft",
            icon_name="external",
            height=36,
            icon_size=16,
        )
        buttons.addStretch(1)
        buttons.addWidget(self._retry_btn)
        buttons.addWidget(self._external_btn)
        buttons.addStretch(1)
        error_layout.addWidget(self._error_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        error_layout.addWidget(self._error_title, 0, Qt.AlignmentFlag.AlignHCenter)
        error_layout.addWidget(self._error_detail, 0, Qt.AlignmentFlag.AlignHCenter)
        error_layout.addLayout(buttons)
        layout.addWidget(self._error_box, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        self._retry_btn.clicked.connect(self.retry_requested.emit)
        self._external_btn.clicked.connect(self.external_requested.emit)
        self._error_box.hide()
        self.hide()

    def show_loading(self, text: str) -> None:
        self._loading_label.setText(text)
        self._error_box.hide()
        self._loading_box.show()
        self.show()
        self.raise_()
        self._spinner.show()

    def show_error(self, title: str, detail: str) -> None:
        self._error_title.setText(title)
        self._error_detail.setText(detail)
        self._loading_box.hide()
        self._error_box.show()
        self.show()
        self.raise_()


class ViewerPage(QWidget):
    back_requested = Signal()
    edit_requested = Signal(str)  # "crop" | "adjust"
    copy_saved = Signal(str)  # path of a saved rotated copy
    current_changed = Signal()
    settings_requested = Signal()
    reveal_requested = Signal(object)
    toast_requested = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        show_filmstrip: bool = True,
        autoplay_animations: bool = True,
    ):
        super().__init__(parent)
        self.setObjectName("viewerRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._items: list[MediaItem] = []
        self._index = -1
        self._page_index = 0
        self._page_count = 0
        self._rotation = 0
        self._loading = False
        self._has_error = False
        self._info: rendering.MediaInfo | None = None
        self._current_pil: PILImage.Image | None = None
        self._generation = 0
        self._is_fullscreen = False
        self._was_maximized = False
        self._show_filmstrip = bool(show_filmstrip)
        self._autoplay_animations = bool(autoplay_animations)
        self._drag_temp_dir: Path | None = None

        # -- animation state (only set while the current item is animated) --
        self._anim_info: animation.AnimationInfo | None = None
        self._anim_frames: list[QImage] = []
        self._anim_durations: list[int] = []
        self._anim_loop = 1
        self._anim_total_frames = 0
        self._anim_truncated = False
        self._anim_frame = 0
        self._anim_cycles = 0
        self._anim_playing = False
        self._anim_finished = False
        self._anim_loading = False
        self._anim_loaded = False
        self._anim_error = ""
        self._anim_generation = 0
        self._anim_syncing_slider = False
        self._pdf_page_syncing = False

        self._signals = _LoadSignals(self)
        self._signals.finished.connect(
            self._on_load_finished, Qt.ConnectionType.QueuedConnection
        )
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)

        self._anim_signals = _AnimationSignals(self)
        self._anim_signals.finished.connect(
            self._on_animation_loaded, Qt.ConnectionType.QueuedConnection
        )
        self._anim_pool = QThreadPool(self)
        self._anim_pool.setMaxThreadCount(1)
        self._anim_timer = QTimer(self)
        self._anim_timer.setSingleShot(True)
        self._anim_timer.timeout.connect(self._on_anim_timer_timeout)
        self._pdf_slider_timer = QTimer(self)
        self._pdf_slider_timer.setSingleShot(True)
        self._pdf_slider_timer.setInterval(PDF_SLIDER_DEBOUNCE_MS)
        self._pdf_slider_timer.timeout.connect(self._commit_pdf_slider)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_topbar())
        root.addWidget(self._build_dirty_banner())
        root.addWidget(self._build_stage(), 1)
        self._anim_bar = self._build_animation_bar()
        root.addWidget(self._anim_bar)
        self._pdf_page_bar = self._build_pdf_page_bar()
        root.addWidget(self._pdf_page_bar)
        self._filmstrip = FilmstripWidget(self)
        self._filmstrip.activated.connect(self._on_filmstrip_activated)
        root.addWidget(self._filmstrip)
        root.addWidget(self._build_bottom_bar())

        self._connect_shortcuts()
        self._refresh_controls()
        self._update_texts()
        self._update_filmstrip_visibility()

    # -- construction -------------------------------------------------------
    def _build_topbar(self) -> QWidget:
        bar = QFrame(self)
        bar.setObjectName("viewerTopBar")
        bar.setFixedHeight(66)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(20, 10, 20, 6)
        layout.setSpacing(12)

        left = QWidget(bar)
        left.setFixedWidth(190)
        left_layout = QHBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)
        self._back_btn = make_button(
            "返回",
            "dark-soft",
            icon_name="arrow-left",
            height=34,
            icon_size=18,
            tooltip="返回文件夹 (Esc)",
        )
        self._back_btn.clicked.connect(self._request_back)
        logo = QLabel(left)
        logo.setPixmap(icons.logo_pixmap(26))
        logo.setFixedSize(26, 26)
        brand = QLabel("星图", left)
        brand.setStyleSheet(
            f"color: {theme.CANVAS_TEXT}; font-size: 14px; font-weight: 700; background: transparent;"
        )
        left_layout.addWidget(self._back_btn)
        left_layout.addSpacing(2)
        left_layout.addWidget(logo)
        left_layout.addWidget(brand)
        left_layout.addStretch(1)

        center = QWidget(bar)
        center.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(1)
        self._title_label = ElidedLabel(
            "",
            center,
            mode=Qt.TextElideMode.ElideMiddle,
            alignment=Qt.AlignmentFlag.AlignHCenter,
        )
        self._title_label.setObjectName("viewerTitle")
        self._title_label.setProperty("role", "dark-title")
        self._subtitle_label = QLabel("", center)
        self._subtitle_label.setProperty("role", "dark-caption")
        self._subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center_layout.addWidget(self._title_label)
        center_layout.addWidget(self._subtitle_label)

        right = QWidget(bar)
        right.setFixedWidth(190)
        right_layout = QHBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        right_layout.addStretch(1)
        self._settings_btn = make_button(
            "设置",
            "dark",
            icon_name="settings",
            parent=right,
            height=34,
            icon_size=16,
            min_width=66,
            tooltip="设置（Ctrl+,）",
        )
        self._settings_btn.clicked.connect(self.settings_requested.emit)
        right_layout.addWidget(self._settings_btn)
        self._external_btn = make_tool_button(
            "external",
            "用默认程序打开",
            variant="dark",
            size=36,
            icon_size=19,
            parent=right,
        )
        self._external_btn.clicked.connect(self._open_externally)
        right_layout.addWidget(self._external_btn)

        layout.addWidget(left)
        layout.addWidget(center, 1)
        layout.addWidget(right)
        return bar

    def _build_dirty_banner(self) -> QWidget:
        self._dirty_wrap = QWidget(self)
        wrap_layout = QHBoxLayout(self._dirty_wrap)
        wrap_layout.setContentsMargins(0, 0, 0, 10)
        wrap_layout.setSpacing(0)
        wrap_layout.addStretch(1)
        banner = QFrame(self._dirty_wrap)
        banner.setObjectName("dirtyBanner")
        banner_layout = QHBoxLayout(banner)
        banner_layout.setContentsMargins(14, 6, 8, 6)
        banner_layout.setSpacing(8)
        self._dirty_label = QLabel("已旋转 90° · 尚未保存", banner)
        self._restore_btn = make_button(
            "还原", "dark", icon_name="undo", height=30, icon_size=14
        )
        self._restore_btn.clicked.connect(self._restore_rotation)
        self._save_copy_btn = make_button(
            "保存副本…", "dark-accent", icon_name="save", height=30, icon_size=14
        )
        self._save_copy_btn.clicked.connect(self._save_rotation_copy)
        banner_layout.addWidget(self._dirty_label)
        banner_layout.addSpacing(4)
        banner_layout.addWidget(self._restore_btn)
        banner_layout.addWidget(self._save_copy_btn)
        wrap_layout.addWidget(banner)
        wrap_layout.addStretch(1)
        self._dirty_wrap.hide()
        return self._dirty_wrap

    def _build_stage(self) -> QWidget:
        self._stage = QWidget(self)
        self._stage.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        stage_layout = QVBoxLayout(self._stage)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.setSpacing(0)
        self._canvas = ImageCanvas(self._stage)
        self._canvas.context_menu_requested.connect(self._show_image_context_menu)
        self._canvas.navigate_requested.connect(self._on_canvas_wheel)
        self._canvas.drag_out_requested.connect(self._start_drag_out)
        stage_layout.addWidget(self._canvas)
        self._overlay = _StageOverlay(self._stage)
        self._overlay.retry_requested.connect(self._load_current)
        self._overlay.external_requested.connect(self._open_externally)
        self._prev_btn = make_tool_button(
            "chevron-left",
            "上一张 (←)",
            variant="dark",
            size=46,
            icon_size=25,
            parent=self._stage,
            object_name="viewerNavButton",
            icon_color=theme.CANVAS_TEXT,
            active_icon_color=theme.CANVAS_TEXT,
            icon_disabled_color=theme.CANVAS_DISABLED,
        )
        self._next_btn = make_tool_button(
            "chevron-right",
            "下一张 (→)",
            variant="dark",
            size=46,
            icon_size=25,
            parent=self._stage,
            object_name="viewerNavButton",
            icon_color=theme.CANVAS_TEXT,
            active_icon_color=theme.CANVAS_TEXT,
            icon_disabled_color=theme.CANVAS_DISABLED,
        )
        self._prev_btn.clicked.connect(self._go_previous)
        self._next_btn.clicked.connect(self._go_next)
        self._prev_btn.hide()
        self._next_btn.hide()
        self._stage.installEventFilter(self)
        self._canvas.zoom_changed.connect(self._on_zoom_changed)
        return self._stage

    def _separator(self) -> QFrame:
        line = QFrame()
        line.setFixedSize(1, 22)
        line.setStyleSheet(f"background-color: {theme.CANVAS_BORDER}; border: none;")
        return line

    def _build_bottom_bar(self) -> QWidget:
        wrap = QWidget(self)
        wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        h = QHBoxLayout(wrap)
        h.setContentsMargins(16, 6, 16, 14)
        h.setSpacing(0)
        h.addStretch(1)
        pill = QFrame(wrap)
        pill.setObjectName("viewerBar")
        pill_layout = QHBoxLayout(pill)
        pill_layout.setContentsMargins(10, 5, 10, 5)
        pill_layout.setSpacing(2)
        h.addWidget(pill)
        h.addStretch(1)

        self._fit_btn = make_tool_button(
            "fit", "适合窗口 (0)", variant="dark", size=36, icon_size=20
        )
        self._fit_btn.clicked.connect(self._fit_image)
        self._zoom_out_btn = make_tool_button(
            "zoom-out", "缩小 (-)", variant="dark", size=36, icon_size=20
        )
        self._zoom_out_btn.clicked.connect(self._zoom_out)
        self._zoom_label = QPushButton("适合", pill)
        self._zoom_label.setProperty("variant", "dark")
        self._zoom_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self._zoom_label.setFixedHeight(34)
        self._zoom_label.setMinimumWidth(58)
        self._zoom_label.setToolTip("当前缩放比例 · 点击恢复适合窗口")
        self._zoom_label.clicked.connect(self._fit_image)
        self._zoom_in_btn = make_tool_button(
            "zoom-in", "放大 (+)", variant="dark", size=36, icon_size=20
        )
        self._zoom_in_btn.clicked.connect(self._zoom_in)
        for widget in (
            self._fit_btn,
            self._zoom_out_btn,
            self._zoom_label,
            self._zoom_in_btn,
        ):
            pill_layout.addWidget(widget)

        self._edit_sep = self._separator()
        pill_layout.addWidget(self._edit_sep)
        self._rotate_left_btn = make_button(
            "左转 90°",
            "dark",
            icon_name="rotate-ccw",
            parent=pill,
            height=34,
            icon_size=18,
            min_width=94,
            tooltip="向左旋转 90° (Shift+R)",
        )
        self._rotate_left_btn.clicked.connect(lambda: self._rotate(False))
        self._rotate_right_btn = make_button(
            "右转 90°",
            "dark",
            icon_name="rotate-cw",
            parent=pill,
            height=34,
            icon_size=18,
            min_width=94,
            tooltip="向右旋转 90° (R)",
        )
        self._rotate_right_btn.clicked.connect(lambda: self._rotate(True))
        self._crop_btn = make_tool_button(
            "crop", "裁剪图片", variant="dark", size=36, icon_size=20
        )
        self._crop_btn.clicked.connect(lambda: self._request_edit("crop"))
        self._adjust_btn = make_tool_button(
            "sliders", "调整尺寸 / 压缩", variant="dark", size=36, icon_size=20
        )
        self._adjust_btn.clicked.connect(lambda: self._request_edit("adjust"))
        self._edit_widgets = [
            self._rotate_left_btn,
            self._rotate_right_btn,
            self._crop_btn,
            self._adjust_btn,
        ]
        for widget in self._edit_widgets:
            pill_layout.addWidget(widget)

        self._fs_sep = self._separator()
        pill_layout.addWidget(self._fs_sep)
        self._fullscreen_btn = make_tool_button(
            "maximize", "全屏 (F11)", variant="dark", size=36, icon_size=20
        )
        self._fullscreen_btn.clicked.connect(self._toggle_fullscreen)
        pill_layout.addWidget(self._fullscreen_btn)

        self._pill = pill
        return wrap

    def _build_pdf_page_bar(self) -> QWidget:
        """PDF transport bar: prev/next, page slider and a manual page input."""

        wrap = QWidget(self)
        wrap.setObjectName("pdfPageBarWrap")
        wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        outer = QHBoxLayout(wrap)
        outer.setContentsMargins(16, 4, 16, 6)
        outer.setSpacing(0)
        outer.addStretch(1)

        pill = QFrame(wrap)
        pill.setObjectName("pdfPageBar")
        pill.setStyleSheet(
            "QFrame#pdfPageBar { "
            f"background-color: {theme.CANVAS_BAR}; "
            f"border: 1px solid {theme.CANVAS_BORDER}; "
            "border-radius: 19px; }"
        )
        layout = QHBoxLayout(pill)
        layout.setContentsMargins(8, 4, 14, 4)
        layout.setSpacing(8)

        self._page_prev_btn = make_tool_button(
            "chevron-left",
            "上一页 (PageUp)",
            variant="dark",
            size=34,
            icon_size=18,
            parent=pill,
        )
        self._page_prev_btn.clicked.connect(lambda: self._go_page(-1))
        self._page_next_btn = make_tool_button(
            "chevron-right",
            "下一页 (PageDown)",
            variant="dark",
            size=34,
            icon_size=18,
            parent=pill,
        )
        self._page_next_btn.clicked.connect(lambda: self._go_page(1))

        self._pdf_slider = QSlider(Qt.Orientation.Horizontal, pill)
        self._pdf_slider.setObjectName("pdfPageSlider")
        self._pdf_slider.setFixedWidth(300)
        self._pdf_slider.setFixedHeight(24)
        self._pdf_slider.setRange(0, 0)
        self._pdf_slider.setSingleStep(1)
        self._pdf_slider.setPageStep(1)
        self._pdf_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._pdf_slider.setAccessibleName("PDF 页码")
        self._pdf_slider.setToolTip("拖动滑块选择页码；右侧可直接输入页码后按 Enter 跳转")
        self._pdf_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; border-radius: 2px; "
            f"background: {theme.CANVAS_BORDER}; }}"
            "QSlider::sub-page:horizontal { border-radius: 2px; "
            f"background: {theme.ACCENT}; }}"
            "QSlider::handle:horizontal { width: 12px; height: 12px; "
            "margin: -5px 0; border-radius: 7px; "
            f"background: {theme.CANVAS_TEXT}; border: 2px solid {theme.ACCENT}; }}"
            "QSlider::handle:horizontal:hover { "
            f"background: {theme.ACCENT}; border-color: {theme.CANVAS_TEXT}; }}"
            "QSlider::handle:horizontal:disabled { "
            f"background: {theme.CANVAS_DIM}; border-color: {theme.CANVAS_BORDER}; }}"
            "QSlider::sub-page:horizontal:disabled { "
            f"background: {theme.CANVAS_BORDER}; }}"
        )
        self._pdf_slider.valueChanged.connect(self._on_pdf_slider_changed)
        self._pdf_slider.sliderReleased.connect(self._on_pdf_slider_released)

        page_prefix = QLabel("第", pill)
        page_prefix.setStyleSheet(
            f"color: {theme.CANVAS_MUTED}; font-size: 12px; background: transparent;"
        )
        self._pdf_page_input = QLineEdit(pill)
        self._pdf_page_input.setObjectName("pdfPageInput")
        self._pdf_page_input.setProperty("role", "dark")
        self._pdf_page_input.setFixedWidth(48)
        self._pdf_page_input.setFixedHeight(28)
        self._pdf_page_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pdf_page_input.setAccessibleName("PDF 页码输入")
        self._pdf_page_input.setToolTip(
            "输入页码后按 Enter 跳转；超出范围会自动取最近的有效页"
        )
        self._pdf_page_input.setMaxLength(6)
        # Allow typing an out-of-range page and clamp it on commit, so the
        # field never silently swallows the user's number mid-entry.
        self._pdf_page_validator = QIntValidator(1, 999999, self)
        self._pdf_page_input.setValidator(self._pdf_page_validator)
        self._pdf_page_input.setText("1")
        self._pdf_page_input.setStyleSheet(
            "QLineEdit#pdfPageInput { min-height: 26px; max-height: 26px; padding: 0 4px; "
            "border-radius: 8px; font-weight: 700; "
            f"border: 1px solid {theme.CANVAS_BORDER}; }}"
            "QLineEdit#pdfPageInput:focus { "
            f"border: 1px solid {theme.ACCENT}; }}"
        )
        self._pdf_page_input.returnPressed.connect(self._on_pdf_page_input_committed)
        self._pdf_page_input.editingFinished.connect(self._on_pdf_page_input_committed)

        self._page_label = QLabel("/ 1 页", pill)
        self._page_label.setObjectName("pdfPageTotal")
        self._page_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self._page_label.setMinimumWidth(52)
        self._page_label.setStyleSheet(
            f"color: {theme.CANVAS_MUTED}; font-size: 12px; background: transparent;"
        )

        layout.addWidget(self._page_prev_btn)
        layout.addWidget(self._pdf_slider)
        layout.addWidget(self._page_next_btn)
        layout.addSpacing(4)
        layout.addWidget(page_prefix)
        layout.addWidget(self._pdf_page_input)
        layout.addWidget(self._page_label)
        outer.addWidget(pill)
        outer.addStretch(1)
        self._pdf_pill = pill
        wrap.hide()
        return wrap

    def _build_animation_bar(self) -> QWidget:
        """Dark animation transport: play/pause, frame slider, n / N, timing."""

        wrap = QWidget(self)
        wrap.setObjectName("animationBarWrap")
        wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        outer = QHBoxLayout(wrap)
        outer.setContentsMargins(16, 4, 16, 6)
        outer.setSpacing(0)
        outer.addStretch(1)

        pill = QFrame(wrap)
        pill.setObjectName("animationBar")
        pill.setStyleSheet(
            "QFrame#animationBar { "
            f"background-color: {theme.CANVAS_BAR}; "
            f"border: 1px solid {theme.CANVAS_BORDER}; "
            "border-radius: 19px; }"
        )
        layout = QHBoxLayout(pill)
        layout.setContentsMargins(8, 4, 14, 4)
        layout.setSpacing(8)

        self._anim_play_btn = make_tool_button(
            "play", "播放", variant="dark", size=34, icon_size=16, parent=pill
        )
        self._anim_play_btn.setObjectName("animPlayButton")
        self._anim_play_btn.clicked.connect(self._toggle_animation_playback)

        self._anim_slider = QSlider(Qt.Orientation.Horizontal, pill)
        self._anim_slider.setObjectName("animSlider")
        self._anim_slider.setFixedWidth(280)
        self._anim_slider.setFixedHeight(24)
        self._anim_slider.setRange(0, 0)
        self._anim_slider.setSingleStep(1)
        self._anim_slider.setPageStep(1)
        self._anim_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._anim_slider.setAccessibleName("动画帧")
        self._anim_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; border-radius: 2px; "
            f"background: {theme.CANVAS_BORDER}; }}"
            "QSlider::sub-page:horizontal { border-radius: 2px; "
            f"background: {theme.ACCENT}; }}"
            "QSlider::handle:horizontal { width: 12px; height: 12px; "
            "margin: -5px 0; border-radius: 7px; "
            f"background: {theme.CANVAS_TEXT}; border: 2px solid {theme.ACCENT}; }}"
            "QSlider::handle:horizontal:hover { "
            f"background: {theme.ACCENT}; border-color: {theme.CANVAS_TEXT}; }}"
            "QSlider::handle:horizontal:disabled { "
            f"background: {theme.CANVAS_DIM}; border-color: {theme.CANVAS_BORDER}; }}"
            "QSlider::sub-page:horizontal:disabled { "
            f"background: {theme.CANVAS_BORDER}; }}"
        )
        self._anim_slider.valueChanged.connect(self._on_anim_slider_changed)

        self._anim_frame_label = QLabel("", pill)
        self._anim_frame_label.setObjectName("animFrameLabel")
        self._anim_frame_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._anim_frame_label.setMinimumWidth(52)
        self._anim_frame_label.setStyleSheet(
            f"color: {theme.CANVAS_TEXT}; font-size: 12px; font-weight: 600; "
            "background: transparent;"
        )
        self._anim_meta_label = QLabel("", pill)
        self._anim_meta_label.setObjectName("animMetaLabel")
        self._anim_meta_label.setStyleSheet(
            f"color: {theme.CANVAS_MUTED}; font-size: 12px; background: transparent;"
        )
        self._anim_meta_label.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )

        layout.addWidget(self._anim_play_btn)
        layout.addWidget(self._anim_slider)
        layout.addWidget(self._anim_frame_label)
        layout.addWidget(self._anim_meta_label)
        outer.addWidget(pill)
        outer.addStretch(1)
        self._anim_pill = pill
        wrap.hide()
        return wrap

    def _connect_shortcuts(self) -> None:
        bindings = [
            ("Left", self._go_previous),
            ("Right", self._go_next),
            ("PgUp", lambda: self._go_page(-1)),
            ("PgDown", lambda: self._go_page(1)),
            ("Esc", self._on_escape),
            ("F11", self._toggle_fullscreen),
            ("+", self._zoom_in),
            ("=", self._zoom_in),
            ("-", self._zoom_out),
            ("0", self._fit_image),
            ("1", self._actual_size),
            ("R", lambda: self._rotate(True)),
            ("Shift+R", lambda: self._rotate(False)),
            ("Ctrl+S", self._save_rotation_copy),
            ("Ctrl+C", self._copy_current_image),
            ("Ctrl+Return", self._reveal_current),
            ("Ctrl+Enter", self._reveal_current),
        ]
        self._shortcuts: list[QShortcut] = []
        for key, slot in bindings:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
            self._shortcuts.append(shortcut)

    # -- data & state -------------------------------------------------------
    @property
    def rotation(self) -> int:
        """Clockwise rotation in degrees (0, 90, 180, 270) relative to the file."""

        return self._rotation

    def current_item(self) -> MediaItem | None:
        if 0 <= self._index < len(self._items):
            return self._items[self._index]
        return None

    def current_index(self) -> int:
        return self._index

    def is_loading(self) -> bool:
        return self._loading

    def filmstrip(self) -> FilmstripWidget:
        """The bottom thumbnail strip (always created; hidden when disabled)."""

        return self._filmstrip

    def set_show_filmstrip(self, enabled: bool) -> None:
        """Turn the bottom thumbnail strip on/off at runtime (settings toggle)."""

        enabled = bool(enabled)
        if enabled == self._show_filmstrip:
            return
        self._show_filmstrip = enabled
        self._sync_filmstrip_items()

    def set_autoplay_animations(self, enabled: bool) -> None:
        """Whether newly loaded animations start playing automatically."""

        self._autoplay_animations = bool(enabled)
        if (
            self._autoplay_animations
            and self._anim_loaded
            and not self._anim_playing
            and not self._anim_finished
        ):
            self._start_animation_playback()

    def _update_filmstrip_visibility(self) -> None:
        self._filmstrip.setVisible(bool(self._show_filmstrip and self._items))

    def _sync_filmstrip_items(self) -> None:
        if self._show_filmstrip:
            self._filmstrip.set_items(self._items, self._index)
        else:
            self._filmstrip.set_items([])
        self._update_filmstrip_visibility()

    def _sync_filmstrip_current(self) -> None:
        if self._show_filmstrip and self._items:
            self._filmstrip.set_current(self._index)

    def set_items(self, items: list[MediaItem], index: int = 0) -> None:
        self._pdf_slider_timer.stop()
        self._items = list(items)
        self._index = max(0, min(index, len(self._items) - 1)) if self._items else -1
        self._page_index = 0
        self._page_count = 0
        self._rotation = 0
        self._info = None
        self._current_pil = None
        self._has_error = False
        self._release_animation()
        self._sync_filmstrip_items()
        self._update_dirty_ui()
        self._update_nav_buttons()
        self.current_changed.emit()
        if not self._items:
            self._generation += 1
            self._pool.clear()
            self._canvas.clear()
            self._overlay.hide()
            self._loading = False
            self._title_label.set_full_text("")
            self._subtitle_label.setText("")
            self._refresh_controls()
            return
        self._load_current()

    def exit_fullscreen(self) -> None:
        if self._is_fullscreen:
            self._set_fullscreen(False)

    def shutdown(self) -> None:
        self._generation += 1
        self._pdf_slider_timer.stop()
        self._pool.clear()
        self._release_animation()
        self._anim_pool.clear()
        self._filmstrip.shutdown()
        if self._drag_temp_dir is not None:
            shutil.rmtree(self._drag_temp_dir, ignore_errors=True)
            self._drag_temp_dir = None

    def wait_for_background_tasks(self, timeout_ms: int = 3000) -> bool:
        """Wait for loader threads to finish (tests / clean teardown)."""

        ok = bool(self._pool.waitForDone(int(timeout_ms)))
        ok = bool(self._anim_pool.waitForDone(int(timeout_ms))) and ok
        ok = self._filmstrip.wait_for_idle(int(timeout_ms)) and ok
        return ok

    # -- loading ------------------------------------------------------------
    def _load_current(self) -> None:
        item = self.current_item()
        if item is None:
            return
        # A pending slider jump belongs to the page/item being left behind.
        self._pdf_slider_timer.stop()
        self._generation += 1
        self._pool.clear()
        self._release_animation()
        self._sync_filmstrip_current()
        self._loading = True
        self._has_error = False
        self._info = None
        self._current_pil = None
        self._rotation = 0
        self._update_dirty_ui()
        self._canvas.clear()
        loading_text = {
            config.KIND_IMAGE: "正在打开图片…",
            config.KIND_PSD: "正在合成 PSD…",
            config.KIND_PDF: "正在打开 PDF…",
            config.KIND_AI: "正在打开 AI 文件…",
        }.get(item.kind, "正在打开…")
        if item.kind in config.DOCUMENT_KINDS and self._page_count > 1:
            loading_text = f"正在打开第 {self._page_index + 1} 页…"
        self._overlay.show_loading(loading_text)
        self._update_texts()
        self._refresh_controls()
        self._layout_overlays()
        self._pool.start(
            _MediaLoadTask(self._generation, item, self._page_index, self._signals)
        )

    def _on_load_finished(
        self,
        generation: int,
        qimage: object,
        info: object,
        pil_image: object,
        error: str,
        anim_info: object = None,
    ) -> None:
        if generation != self._generation:
            return
        item = self.current_item()
        self._loading = False
        if item is None:
            return
        if error or not isinstance(qimage, QImage) or qimage.isNull():
            self._has_error = True
            self._info = None
            self._current_pil = None
            self._page_count = 0
            self._anim_info = None
            self._canvas.clear()
            title = "无法预览这个文件"
            detail = error or "无法打开这个文件。"
            if item.kind == config.KIND_AI and "PDF" not in detail:
                detail = detail + "\n如果这是旧版 AI 文件，可在 Illustrator 中勾选“创建 PDF 兼容文件”后重新保存。"
            self._overlay.show_error(title, detail)
            self._update_nav_buttons()
            self._update_texts()
            self._refresh_controls()
            self._layout_overlays()
            return
        self._has_error = False
        self._info = info if isinstance(info, rendering.MediaInfo) else None
        self._current_pil = pil_image if isinstance(pil_image, PILImage.Image) else None
        self._anim_info = (
            anim_info if isinstance(anim_info, animation.AnimationInfo) else None
        )
        if self._info is not None and item.kind in config.DOCUMENT_KINDS:
            self._page_count = max(1, int(self._info.page_count))
            self._page_index = max(0, min(self._page_index, self._page_count - 1))
        else:
            self._page_count = 1
        self._overlay.hide()
        self._rotation = 0
        self._canvas.set_image(qimage, fit=True)
        self._canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        self._update_dirty_ui()
        self._update_nav_buttons()
        self._update_page_buttons()
        self._update_texts()
        self._refresh_controls()
        if self._anim_info is not None:
            self._begin_animation_loading(item, self._anim_info)

    # -- text / controls ----------------------------------------------------
    def _subtitle_text(self) -> str:
        item = self.current_item()
        if item is None:
            return ""
        parts = [f"{self._index + 1} / {len(self._items)}"]
        if (
            item.kind in config.DOCUMENT_KINDS
            and self._page_count > 1
            and not self._loading
        ):
            parts.append(f"第 {self._page_index + 1} / {self._page_count} 页")
        parts.append(item.format_label)
        if (
            self._info is not None
            and not self._has_error
            and item.kind in (config.KIND_IMAGE, config.KIND_PSD)
        ):
            width, height = self._info.width, self._info.height
            if self._rotation in (90, 270):
                width, height = height, width
            parts.append(f"{width} × {height}")
        if self._anim_info is not None and not self._has_error:
            parts.append(f"{self._anim_info.frame_count} 帧")
        parts.append(item.size_label)
        return "  ·  ".join(parts)

    def _update_texts(self) -> None:
        item = self.current_item()
        if item is None:
            self._title_label.set_full_text("")
            self._title_label.setToolTip("")
            self._subtitle_label.setText("")
            return
        self._title_label.set_full_text(item.name)
        self._title_label.setToolTip(str(item.path))
        self._subtitle_label.setText(self._subtitle_text())

    def _update_dirty_ui(self) -> None:
        self._rotation %= 360
        self._dirty_label.setText(f"已旋转 {self._rotation}° · 尚未保存")
        self._refresh_controls()

    def _update_nav_buttons(self) -> None:
        has_items = bool(self._items)
        # Browsing loops: at the last image "next" returns to the first one and
        # at the first image "previous" jumps to the last one.
        self._prev_btn.setEnabled(len(self._items) > 1)
        self._next_btn.setEnabled(len(self._items) > 1)
        self._prev_btn.setVisible(has_items)
        self._next_btn.setVisible(has_items)
        tooltip_prev = "上一张 (←)"
        tooltip_next = "下一张 (→)"
        self._prev_btn.setToolTip(tooltip_prev)
        self._next_btn.setToolTip(tooltip_next)

    def _is_paged_document(self) -> bool:
        item = self.current_item()
        return bool(
            item is not None
            and item.kind in config.DOCUMENT_KINDS
            and self._page_count > 1
            and not self._has_error
        )

    def _update_page_buttons(self) -> None:
        visible = self._is_paged_document()
        self._pdf_page_bar.setVisible(visible)
        if not visible:
            return
        count = max(1, int(self._page_count))
        index = max(0, min(self._page_index, count - 1))
        sliding = self._pdf_slider.isSliderDown()
        self._pdf_page_syncing = True
        try:
            self._pdf_slider.setRange(0, count - 1)
            self._pdf_slider.setSingleStep(1)
            self._pdf_slider.setPageStep(1)
            self._pdf_slider.setEnabled(True)
            self._pdf_page_input.setEnabled(True)
            self._pdf_page_validator.setRange(1, 999999)
            if not sliding:
                self._pdf_slider.setValue(index)
                typing = (
                    self._pdf_page_input.hasFocus()
                    and self._pdf_page_input.isModified()
                )
                if not typing:
                    self._pdf_page_input.setText(str(index + 1))
                    self._pdf_page_input.setModified(False)
            self._page_label.setText(f"/ {count} 页")
        finally:
            self._pdf_page_syncing = False
        self._page_prev_btn.setEnabled(index > 0)
        self._page_next_btn.setEnabled(index < count - 1)

    def _refresh_controls(self) -> None:
        item = self.current_item()
        loaded = (
            item is not None
            and not self._loading
            and not self._has_error
            and self._current_pil is not None
        )
        # Animations are read-only playback: never offer rotate / crop / adjust.
        is_raster = bool(
            loaded
            and item is not None
            and item.kind == config.KIND_IMAGE
            and self._anim_info is None
            and not item.is_hdr
        )
        for widget in self._edit_widgets:
            widget.setVisible(is_raster)
        self._edit_sep.setVisible(is_raster)
        for widget in (
            self._fit_btn,
            self._zoom_out_btn,
            self._zoom_label,
            self._zoom_in_btn,
        ):
            widget.setEnabled(loaded)
        self._fullscreen_btn.setEnabled(True)
        self._external_btn.setEnabled(item is not None)
        self._dirty_wrap.setVisible(is_raster and self._rotation != 0)
        self._update_page_buttons()
        self._zoom_label.setEnabled(loaded)
        self._refresh_animation_ui()

    def _on_zoom_changed(self) -> None:
        if self._canvas.fit_mode():
            self._zoom_label.setText("适合")
            percent = int(round(self._canvas.scale() * 100))
            self._zoom_label.setToolTip(
                f"适合窗口（实际 {percent}%） · 点击恢复适合窗口"
            )
        else:
            percent = int(round(self._canvas.scale() * 100))
            self._zoom_label.setText(f"{percent}%")
            self._zoom_label.setToolTip("当前缩放比例 · 点击恢复适合窗口")

    # -- navigation ---------------------------------------------------------
    def _confirm_discard_rotation(self) -> bool:
        if self._rotation % 360 == 0:
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("旋转尚未保存")
        box.setText("这张图片的旋转还没有保存。")
        box.setInformativeText("继续操作会放弃这次旋转；如需保留，请先点“保存副本…”。")
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        discard = box.addButton("放弃旋转", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is discard

    def _go_to_index(self, index: int) -> bool:
        """Switch to *index*, honouring the unsaved-rotation confirmation."""

        if not self._items or index < 0 or index >= len(self._items):
            return False
        if index == self._index:
            self._sync_filmstrip_current()
            return False
        if not self._confirm_discard_rotation():
            # The strip must not keep a rejected target highlighted.
            self._sync_filmstrip_current()
            return False
        self._index = index
        self._page_index = 0
        self._page_count = 0
        self._has_error = False
        self._update_nav_buttons()
        self._load_current()
        self.current_changed.emit()
        return True

    def _go_previous(self) -> None:
        if not self._items:
            return
        self._go_to_index((self._index - 1) % len(self._items))

    def _go_next(self) -> None:
        if not self._items:
            return
        self._go_to_index((self._index + 1) % len(self._items))

    def _on_canvas_wheel(self, direction: int) -> None:
        """Plain mouse wheel in the image area browses next/previous with wrap."""

        if len(self._items) < 2:
            return
        if direction > 0:
            self._go_next()
        elif direction < 0:
            self._go_previous()

    def _on_filmstrip_activated(self, index: int) -> None:
        self._go_to_index(int(index))

    def _go_page(self, delta: int) -> None:
        if not self._is_paged_document():
            return
        new_page = self._page_index + delta
        if new_page < 0 or new_page >= self._page_count:
            return
        self._pdf_slider_timer.stop()
        self._jump_to_pdf_page(new_page)

    def _jump_to_pdf_page(self, page_index: int) -> None:
        if not self._is_paged_document():
            return
        target = max(0, min(int(page_index), self._page_count - 1))
        if target == self._page_index:
            self._update_page_buttons()
            return
        self._pdf_slider_timer.stop()
        self._page_index = target
        self._load_current()

    def _on_pdf_slider_changed(self, value: int) -> None:
        if self._pdf_page_syncing or not self._is_paged_document():
            return
        target = max(0, min(int(value), self._page_count - 1))
        self._pdf_page_syncing = True
        try:
            self._pdf_page_input.setText(str(target + 1))
            self._pdf_page_input.setModified(False)
        finally:
            self._pdf_page_syncing = False
        # Rendering a PDF page is heavier than swapping an animation frame;
        # debounce while dragging and also commit immediately on release.
        self._pdf_slider_timer.start()

    def _on_pdf_slider_released(self) -> None:
        if self._pdf_page_syncing:
            return
        self._pdf_slider_timer.stop()
        self._commit_pdf_slider()

    def _commit_pdf_slider(self) -> None:
        if self._pdf_page_syncing or not self._is_paged_document():
            return
        self._jump_to_pdf_page(int(self._pdf_slider.value()))

    def _on_pdf_page_input_committed(self) -> None:
        if self._pdf_page_syncing or not self._is_paged_document():
            return
        text = self._pdf_page_input.text().strip()
        count = self._page_count
        try:
            value = int(text)
        except ValueError:
            self._pdf_page_syncing = True
            try:
                self._pdf_page_input.setText(str(self._page_index + 1))
                self._pdf_page_input.setModified(False)
            finally:
                self._pdf_page_syncing = False
            return
        target = max(0, min(value - 1, count - 1))
        self._pdf_slider_timer.stop()
        self._pdf_page_syncing = True
        try:
            self._pdf_page_input.setText(str(target + 1))
            self._pdf_page_input.setModified(False)
            self._pdf_slider.setValue(target)
        finally:
            self._pdf_page_syncing = False
        self._jump_to_pdf_page(target)

    def _request_back(self) -> None:
        if not self._confirm_discard_rotation():
            return
        # Confirmed discard: clear the pending rotation so closing the window
        # (single-file quick view) does not ask a second time in closeEvent.
        self._rotation = 0
        if self._is_fullscreen:
            self._set_fullscreen(False)
        # Stop the timer and release the decoded frames; the next visit goes
        # through set_items() and reloads the animation from scratch.
        self._release_animation()
        self.back_requested.emit()

    def set_back_mode(self, single_file: bool) -> None:
        """Show "退出" for quick single-file views, "返回" for the library."""

        if single_file:
            self._back_btn.setText("退出")
            self._back_btn.setToolTip("退出星图 (Esc)")
        else:
            self._back_btn.setText("返回")
            self._back_btn.setToolTip("返回文件夹 (Esc)")

    def _on_escape(self) -> None:
        if self._is_fullscreen:
            self._set_fullscreen(False)
        else:
            self._request_back()

    # -- animation playback -------------------------------------------------
    def _is_animation(self) -> bool:
        return self._anim_info is not None

    def is_animated(self) -> bool:
        """True when the current item is an animation (read-only playback)."""

        return self._anim_info is not None

    def is_animation_loading(self) -> bool:
        return self._anim_loading

    def is_animation_playing(self) -> bool:
        return self._anim_playing

    def animation_frame_index(self) -> int:
        return self._anim_frame

    def animation_frame_count(self) -> int:
        return len(self._anim_frames)

    def _release_animation(self) -> None:
        """Stop the timer, drop decoded frames and invalidate in-flight jobs."""

        self._anim_generation += 1
        self._anim_timer.stop()
        self._anim_pool.clear()
        self._anim_playing = False
        self._anim_loading = False
        self._anim_loaded = False
        self._anim_finished = False
        self._anim_error = ""
        self._anim_info = None
        self._anim_frames = []
        self._anim_durations = []
        self._anim_loop = 1
        self._anim_total_frames = 0
        self._anim_truncated = False
        self._anim_frame = 0
        self._anim_cycles = 0
        self._anim_syncing_slider = True
        if hasattr(self, "_anim_slider"):
            self._anim_slider.setRange(0, 0)
            self._anim_slider.setValue(0)
        self._anim_syncing_slider = False
        if hasattr(self, "_anim_bar"):
            self._anim_meta_label.setText("")
            self._anim_bar.hide()

    def _begin_animation_loading(
        self, item: MediaItem, info: animation.AnimationInfo
    ) -> None:
        """The first frame is already on canvas; decode the rest off-thread."""

        self._anim_info = info
        self._anim_loading = True
        self._anim_loaded = False
        self._anim_error = ""
        self._anim_frames = []
        self._anim_durations = []
        self._anim_loop = info.loop
        self._anim_total_frames = info.frame_count
        self._anim_truncated = False
        self._anim_frame = 0
        self._anim_cycles = 0
        self._anim_playing = False
        self._anim_finished = False
        self._refresh_animation_ui()
        self._anim_pool.start(
            _AnimationLoadTask(self._anim_generation, item, self._anim_signals)
        )

    def _on_animation_loaded(
        self, generation: int, payload: object, error: str
    ) -> None:
        if generation != self._anim_generation:
            return
        if self._anim_info is None:
            return
        self._anim_loading = False
        if (
            error
            or not isinstance(payload, _AnimationPayload)
            or not payload.frames
        ):
            # Keep whatever static first frame is on the canvas.
            self._anim_loaded = False
            self._anim_frames = []
            self._anim_error = error or "无法加载动图帧。"
            self._refresh_animation_ui()
            return
        self._anim_frames = list(payload.frames)
        self._anim_durations = list(payload.durations)
        if len(self._anim_durations) != len(self._anim_frames):
            self._anim_durations = (
                self._anim_durations
                + [animation.DEFAULT_FRAME_MS] * len(self._anim_frames)
            )[: len(self._anim_frames)]
        self._anim_loop = int(payload.loop)
        self._anim_total_frames = int(payload.frame_count)
        self._anim_truncated = bool(payload.truncated)
        self._anim_loaded = True
        self._anim_error = ""
        self._anim_frame = 0
        self._anim_cycles = 0
        self._anim_finished = False
        self._anim_playing = False
        self._apply_anim_frame(0)
        self._refresh_animation_ui()
        self._update_texts()
        if self._autoplay_animations and len(self._anim_frames) > 1:
            self._start_animation_playback()

    def _set_anim_play_icon(self, icon_name: str) -> None:
        disabled = getattr(theme, "CANVAS_DISABLED", theme.CANVAS_DIM)
        self._anim_play_btn.setIcon(
            icons.icon(
                icon_name,
                theme.CANVAS_TEXT,
                16,
                active_color=theme.CANVAS_TEXT,
                disabled_color=disabled,
            )
        )

    def _refresh_animation_ui(self) -> None:
        """Single place that syncs the transport bar with the playback state."""

        if not hasattr(self, "_anim_bar"):
            return
        info = self._anim_info
        if info is None:
            self._anim_bar.hide()
            return
        if self._anim_error and not self._anim_loaded:
            self._anim_play_btn.hide()
            self._anim_slider.hide()
            self._anim_frame_label.hide()
            self._anim_meta_label.setText(
                f"动图加载失败，已显示静态首帧：{self._anim_error}"
            )
            self._anim_meta_label.setToolTip(self._anim_error)
            self._anim_bar.show()
            return
        self._anim_play_btn.show()
        self._anim_slider.show()
        self._anim_frame_label.show()
        self._anim_meta_label.setToolTip("")
        if not self._anim_loaded:
            self._set_anim_play_icon("play")
            self._anim_play_btn.setEnabled(False)
            self._anim_play_btn.setToolTip("正在载入动图…")
            self._anim_play_btn.setAccessibleName("正在载入动图")
            self._anim_slider.setEnabled(False)
            self._anim_syncing_slider = True
            self._anim_slider.setRange(0, 0)
            self._anim_slider.setValue(0)
            self._anim_syncing_slider = False
            self._anim_frame_label.setText(f"1 / {max(1, info.frame_count)}")
            self._anim_meta_label.setText(f"正在载入 {info.frame_count} 帧动图…")
            self._anim_bar.show()
            return
        count = len(self._anim_frames)
        self._anim_play_btn.setEnabled(count > 1)
        if self._anim_playing:
            self._set_anim_play_icon("pause")
            tooltip = "暂停"
        else:
            self._set_anim_play_icon("play")
            tooltip = "重播" if self._anim_finished else "播放"
        self._anim_play_btn.setToolTip(tooltip)
        self._anim_play_btn.setAccessibleName(tooltip)
        self._anim_slider.setEnabled(count > 1)
        self._anim_syncing_slider = True
        self._anim_slider.setRange(0, max(0, count - 1))
        self._anim_slider.setValue(self._anim_frame)
        self._anim_syncing_slider = False
        self._anim_frame_label.setText(f"{self._anim_frame + 1} / {max(1, count)}")
        total = sum(self._anim_durations)
        parts = [
            f"总时长 {total / 1000:.1f} 秒"
            if total >= 1000
            else f"总时长 {total} 毫秒"
        ]
        parts.append(
            "循环播放" if self._anim_loop == 0 else f"播放 {self._anim_loop} 次"
        )
        if self._anim_truncated:
            parts.append(f"已载入前 {count} / 共 {self._anim_total_frames} 帧")
        if self._anim_finished:
            parts.append("已播放完，点击重播")
        self._anim_meta_label.setText(" · ".join(parts))
        self._anim_bar.show()

    def _apply_anim_frame(self, index: int) -> None:
        if not (0 <= index < len(self._anim_frames)):
            return
        self._anim_frame = index
        self._canvas.replace_image(self._anim_frames[index])

    def _schedule_anim_tick(self) -> None:
        if not self._anim_playing or not self._anim_loaded:
            return
        if not self._anim_frames:
            return
        index = max(0, min(self._anim_frame, len(self._anim_durations) - 1))
        duration = (
            self._anim_durations[index] if self._anim_durations else 100
        )
        # Re-arm the single-shot timer for the duration of the current frame.
        self._anim_timer.start(max(animation.MIN_FRAME_MS, int(duration)))

    def _start_animation_playback(self, restart: bool = False) -> None:
        if not self._anim_loaded or len(self._anim_frames) <= 1:
            return
        if restart or self._anim_finished:
            self._anim_frame = 0
            self._anim_cycles = 0
            self._anim_finished = False
            self._apply_anim_frame(0)
        self._anim_playing = True
        self._schedule_anim_tick()
        self._refresh_animation_ui()

    def _pause_animation(self) -> None:
        self._anim_timer.stop()
        was_playing = self._anim_playing
        self._anim_playing = False
        if was_playing:
            self._refresh_animation_ui()

    def _toggle_animation_playback(self) -> None:
        if not self._anim_loaded:
            return
        if self._anim_playing:
            self._pause_animation()
        else:
            last = len(self._anim_frames) - 1
            # Resting on the last frame (finished, or after dragging the slider
            # there) and pressing play means "replay from the start".
            restart = self._anim_finished or self._anim_frame >= last
            self._start_animation_playback(restart=restart)

    def _on_anim_timer_timeout(self) -> None:
        if not self._anim_playing or not self._anim_loaded:
            return
        count = len(self._anim_frames)
        if count <= 1:
            self._pause_animation()
            return
        next_frame = self._anim_frame + 1
        if next_frame >= count:
            self._anim_cycles += 1
            if self._anim_loop > 0 and self._anim_cycles >= self._anim_loop:
                # Finite loop finished: rest on the last frame, keep replayable.
                self._anim_frame = count - 1
                self._anim_playing = False
                self._anim_finished = True
                self._apply_anim_frame(self._anim_frame)
                self._refresh_animation_ui()
                return
            next_frame = 0
        self._anim_frame = next_frame
        self._apply_anim_frame(next_frame)
        self._schedule_anim_tick()
        self._refresh_animation_ui()

    def _on_anim_slider_changed(self, value: int) -> None:
        if self._anim_syncing_slider or not self._anim_loaded:
            return
        # Dragging / clicking the slider pauses playback on the chosen frame.
        self._anim_timer.stop()
        self._anim_playing = False
        self._anim_finished = False
        self._anim_cycles = 0
        self._apply_anim_frame(
            max(0, min(int(value), len(self._anim_frames) - 1))
        )
        self._refresh_animation_ui()

    def set_animation_frame(self, index: int) -> None:
        """Pause playback and show frame *index* (programmatic slider use)."""

        if not self._anim_loaded or not self._anim_frames:
            return
        target = max(0, min(int(index), len(self._anim_frames) - 1))
        self._anim_syncing_slider = True
        self._anim_slider.setValue(target)
        self._anim_syncing_slider = False
        self._on_anim_slider_changed(target)

    # -- zoom / rotate / edit ----------------------------------------------
    def _fit_image(self) -> None:
        self._canvas.fit()

    def _zoom_in(self) -> None:
        self._canvas.zoom_by(ZOOM_STEP)

    def _zoom_out(self) -> None:
        self._canvas.zoom_by(1.0 / ZOOM_STEP)

    def _actual_size(self) -> None:
        self._canvas.actual_size()

    def _rotate(self, clockwise: bool) -> None:
        item = self.current_item()
        if (
            item is None
            or item.kind != config.KIND_IMAGE
            or self._loading
            or self._has_error
            or self._current_pil is None
            or self._is_animation()
            or item.is_hdr
        ):
            return
        self._canvas.rotate(clockwise)
        self._rotation = (self._rotation + (90 if clockwise else -90)) % 360
        self._update_dirty_ui()
        self._update_texts()

    def _restore_rotation(self) -> None:
        self._rotation = 0
        self._load_current()

    def _request_edit(self, kind: str) -> None:
        item = self.current_item()
        if (
            item is None
            or item.kind != config.KIND_IMAGE
            or self._loading
            or self._has_error
            or self._current_pil is None
            or self._is_animation()
            or item.is_hdr
        ):
            return
        self.edit_requested.emit(kind)

    def _open_externally(self) -> None:
        item = self.current_item()
        if item is None:
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(item.path))):
            QMessageBox.warning(
                self,
                "无法打开",
                "没有找到能打开这个文件的默认程序。",
            )

    def _reveal_current(self) -> None:
        item = self.current_item()
        if item is not None:
            self.reveal_requested.emit(item)

    def _write_drag_temp_png(self, item: MediaItem, image: QImage) -> Path | None:
        """Write the current (possibly rotated) view for apps that need a file."""

        try:
            if self._drag_temp_dir is None:
                self._drag_temp_dir = Path(tempfile.mkdtemp(prefix="xingtu-drag-"))
            stem = (item.path.stem or "image")[:80].strip(" .") or "image"
            target = self._drag_temp_dir / f"{stem}-preview.png"
            if image.save(str(target), "PNG") and target.is_file():
                return target
        except Exception:  # noqa: BLE001
            return None
        return None

    def _build_drag_mime_data(self) -> QMimeData | None:
        """The file URL + image bitmap for dragging out to Photoshop and friends.

        Unmodified files are handed over as the original path so Photoshop can
        open them natively (layers, RAW, EXR, ...).  If the viewer has an
        unsaved rotation, a temporary PNG of the current display is used so
        the receiving app sees exactly what is on screen.
        """

        item = self.current_item()
        image = self._canvas.image()
        if item is None or image.isNull() or self._loading or self._has_error:
            return None
        mime = QMimeData()
        drop_path: Path | None = None
        if self._rotation % 360 == 0 and item.path.is_file():
            drop_path = item.path
        else:
            drop_path = self._write_drag_temp_png(item, image)
        if drop_path is not None:
            mime.setUrls([QUrl.fromLocalFile(str(drop_path))])
            mime.setText(str(drop_path))
        mime.setImageData(image)
        return mime

    def _start_drag_out(self) -> None:
        """Start an OLE drag with the currently displayed picture."""

        mime = self._build_drag_mime_data()
        if mime is None:
            return
        drag = QDrag(self)
        drag.setMimeData(mime)
        image = self._canvas.image()
        if not image.isNull():
            pixmap = QPixmap.fromImage(image)
            if not pixmap.isNull():
                if pixmap.width() > 180 or pixmap.height() > 140:
                    pixmap = pixmap.scaled(
                        180,
                        140,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                drag.setPixmap(pixmap)
                drag.setHotSpot(pixmap.rect().center())
        drag.exec(Qt.DropAction.CopyAction)

    # -- image context menu, clipboard, conversion, information -------------
    def _build_image_context_menu(self):
        item = self.current_item()
        if item is None:
            return None, {}
        ready = (
            not self._loading
            and not self._has_error
            and self._current_pil is not None
            and self._canvas.has_image()
        )
        can_crop = (
            ready
            and item.kind == config.KIND_IMAGE
            and not self._is_animation()
            and not item.is_hdr
        )
        menu = QMenu(self)
        reveal_action = menu.addAction(
            icons.icon("folder-open", theme.TEXT_2, 17), "打开图片所在位置\tCtrl+Enter"
        )
        menu.addSeparator()
        convert_action = menu.addAction(
            icons.icon("swap", theme.TEXT_2, 17), "转换格式…"
        )
        convert_action.setEnabled(ready)
        crop_action = menu.addAction(icons.icon("crop", theme.TEXT_2, 17), "裁剪")
        crop_action.setEnabled(can_crop)
        copy_action = menu.addAction(
            icons.icon("images", theme.TEXT_2, 17), "复制图片    Ctrl+C"
        )
        copy_action.setEnabled(
            self._canvas.has_image() and not self._loading and not self._has_error
        )
        menu.addSeparator()
        info_action = menu.addAction(icons.icon("info", theme.TEXT_2, 17), "图片信息")
        actions = {
            "item": item,
            "reveal": reveal_action,
            "convert": convert_action,
            "crop": crop_action,
            "copy": copy_action,
            "info": info_action,
        }
        return menu, actions

    def _show_image_context_menu(self, global_pos) -> None:
        menu, actions = self._build_image_context_menu()
        if menu is None:
            return
        item = actions["item"]
        chosen = self._exec_image_menu(menu, global_pos)
        menu.deleteLater()
        if chosen is actions["reveal"]:
            self.reveal_requested.emit(item)
        elif chosen is actions["convert"]:
            self._convert_current_image()
        elif chosen is actions["crop"]:
            self._request_edit("crop")
        elif chosen is actions["copy"]:
            self._copy_current_image()
        elif chosen is actions["info"]:
            self._show_image_info()

    def _exec_image_menu(self, menu: QMenu, global_pos):
        """Small seam used by tests; a real menu is modal here."""

        return menu.exec(global_pos)

    def _current_export_image(self) -> PILImage.Image | None:
        """Image matching what is on screen (rotation / current anim frame)."""

        if self._is_animation():
            qimage = self._canvas.image()
            if qimage.isNull():
                return None
            buffer = QBuffer()
            if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
                return None
            try:
                if not qimage.save(buffer, "PNG"):
                    return None
                data = bytes(buffer.data())
            finally:
                buffer.close()
            try:
                image = PILImage.open(io.BytesIO(data))
                image.load()
                return image
            except Exception:  # noqa: BLE001
                return None
        if self._current_pil is None:
            return None
        turns = self._rotation // 90
        return (
            imaging.rotate_image(self._current_pil, turns)
            if turns
            else self._current_pil.copy()
        )

    def _copy_current_image(self) -> None:
        qimage = self._canvas.image()
        if qimage.isNull() or self._loading or self._has_error:
            return
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        clipboard.setImage(qimage)
        self.toast_requested.emit("已复制图片到剪贴板")

    def _convert_current_image(self) -> None:
        item = self.current_item()
        if (
            item is None
            or self._loading
            or self._has_error
            or self._current_pil is None
        ):
            return
        dialog = ConvertDialog(
            self,
            file_name=item.name,
            current_format=item.ext,
            is_animation=self._is_animation(),
        )
        if not dialog.exec():
            return
        fmt = dialog.selected_format()
        quality = dialog.quality()
        image = self._current_export_image()
        if image is None:
            QMessageBox.warning(
                self, "无法转换", "当前画面还没有加载完成，请稍后再试。"
            )
            return
        ext = ".pdf" if fmt == "pdf" else imaging.extension_for_format(fmt)
        default_path = imaging.suggested_copy_path(item.path, "转换", ext)
        filters = {
            "jpg": "JPEG (*.jpg *.jpeg)",
            "png": "PNG (*.png)",
            "webp": "WebP (*.webp)",
            "bmp": "BMP (*.bmp)",
            "tiff": "TIFF (*.tif *.tiff)",
            "gif": "GIF (*.gif)",
            "pdf": "PDF 文档 (*.pdf)",
        }
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            f"转换并保存为 {dialog.selected_label()}",
            str(default_path),
            filters.get(fmt, f"{dialog.selected_label()} (*{ext})"),
        )
        if not chosen:
            return
        target = Path(chosen)
        if target.suffix.lower() != ext:
            target = target.with_suffix(ext)
        try:
            same_as_original = os.path.normcase(
                os.path.abspath(target)
            ) == os.path.normcase(os.path.abspath(item.path))
        except OSError:
            same_as_original = False
        if same_as_original:
            reply = QMessageBox.question(
                self,
                "覆盖原文件？",
                "你选择的是原文件。继续会用转换后的图片覆盖它，且无法恢复。\n\n确定要覆盖吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            if fmt == "pdf":
                imaging.save_pdf(image, target, quality=quality)
            else:
                imaging.save_image(image, target, fmt=fmt, quality=quality)
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(
                self,
                "转换失败",
                f"没有转换成功：{exc}\n\n请换一个位置或格式再试。",
            )
            return
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        self._rotation = 0
        self._update_dirty_ui()
        self.copy_saved.emit(str(target))

    def _image_info_rows(self) -> list[tuple[str, str]] | None:
        item = self.current_item()
        if item is None:
            return None
        qimage = self._canvas.image()
        rows: list[tuple[str, str]] = [("文件位置", str(item.path))]
        rows.append(("格式", f"{item.format_label} · {item.kind_label}"))
        info = self._info
        if info is not None:
            if item.kind in config.DOCUMENT_KINDS:
                page_text = f"共 {info.page_count} 页"
                if not self._has_error and self._page_count > 1:
                    page_text += f" · 当前第 {self._page_index + 1} 页"
                rows.append(("页面", page_text))
                rows.append(("页面尺寸", f"{info.width} × {info.height} pt"))
            else:
                rows.append(("原始尺寸", f"{info.width} × {info.height} 像素"))
        if not qimage.isNull():
            rows.append(("当前显示", f"{qimage.width()} × {qimage.height()} 像素"))
        rows.append(("文件大小", f"{item.size_label}（{item.size:,} 字节）"))
        try:
            modified = datetime.fromtimestamp(item.mtime).strftime("%Y-%m-%d %H:%M:%S")
        except (OSError, OverflowError, ValueError):
            modified = "未知"
        rows.append(("修改时间", modified))
        if self._current_pil is not None and not self._has_error:
            mode = str(self._current_pil.mode)
            alpha = (
                "有"
                if (info is not None and info.has_alpha)
                or mode in ("RGBA", "LA", "PA")
                else "无"
            )
            rows.append(("颜色", f"{mode} · 透明通道：{alpha}"))
        if self._rotation % 360:
            rows.append(("旋转", f"{self._rotation % 360}°（尚未保存）"))
        if info is not None and info.is_hdr:
            rows.append(("显示", "HDR / EXR 已自动曝光并压缩高光，作为 SDR 预览显示"))
            rows.append(("编辑", "只读：可查看、复制、转换格式；不提供旋转 / 裁剪 / 调整"))
        if self._anim_info is not None and not self._has_error:
            anim = self._anim_info
            loop_text = (
                "无限循环"
                if anim.loop == 0
                else (f"循环 {anim.loop} 次" if anim.loop > 1 else "播放一次")
            )
            frame_text = ""
            if not self._loading and self._is_animation():
                frame_text = f" · 当前第 {self.animation_frame_index() + 1} 帧"
            rows.append(
                (
                    "动图",
                    f"{anim.frame_count} 帧 · 共 {anim.total_duration_ms / 1000:.1f} 秒 · {loop_text}{frame_text}",
                )
            )
        if item.kind == config.KIND_PSD:
            rows.append(("说明", "PSB/PSD 显示合并预览；大文件按最长边 4096 像素合成。"))
        elif item.ext in config.CAD_EXTENSIONS:
            rows.append(("说明", "CAD 图纸按矢量渲染为图像，可旋转或转换格式。"))
        elif item.ext in (".svg", ".svgz"):
            rows.append(("说明", "SVG 矢量图按当前大小渲染为图像，可缩放或转换格式。"))
        elif item.ext in config.RAW_EXTENSIONS:
            rows.append(("说明", "相机 RAW 由 LibRaw 解码，并使用相机白平衡渲染。"))
        return rows

    def _build_image_info_dialog(self) -> ImageInfoDialog | None:
        item = self.current_item()
        rows = self._image_info_rows()
        if item is None or rows is None:
            return None
        return ImageInfoDialog(
            self,
            title="图片信息",
            file_name=item.name,
            rows=rows,
            path_text=str(item.path),
        )

    def _show_image_info(self) -> None:
        dialog = self._build_image_info_dialog()
        if dialog is not None:
            dialog.exec()

    # -- saving a rotated copy ---------------------------------------------
    def _save_rotation_copy(self) -> bool:
        item = self.current_item()
        if (
            item is None
            or item.kind != config.KIND_IMAGE
            or self._rotation % 360 == 0
            or self._current_pil is None
            or self._is_animation()
            or item.is_hdr
        ):
            return False
        ext = item.ext if item.ext in SAVEABLE_EXTENSIONS else ".png"
        if ext not in SAVEABLE_EXTENSIONS:
            ext = ".png"
        default_path = imaging.suggested_copy_path(item.path, "旋转", ext)
        filters = (
            "图片 (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff);;"
            "JPEG (*.jpg *.jpeg);;PNG (*.png);;WebP (*.webp);;"
            "BMP (*.bmp);;TIFF (*.tif *.tiff)"
        )
        chosen, _ = QFileDialog.getSaveFileName(
            self, "保存旋转副本", str(default_path), filters
        )
        if not chosen:
            return False
        target = Path(chosen)
        if not target.suffix:
            target = target.with_suffix(ext)
        if target.suffix.lower() not in SAVEABLE_EXTENSIONS:
            QMessageBox.warning(
                self,
                "不支持的格式",
                "请选择 JPG、PNG、WebP、BMP 或 TIFF 格式。",
            )
            return False
        try:
            same_as_original = os.path.normcase(
                os.path.abspath(target)
            ) == os.path.normcase(os.path.abspath(item.path))
        except OSError:
            same_as_original = False
        if same_as_original:
            reply = QMessageBox.question(
                self,
                "覆盖原图？",
                "你选择的是原图文件。继续会用旋转后的图片覆盖原图，且无法恢复。\n\n确定要覆盖吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            rotated = imaging.rotate_image(self._current_pil, self._rotation // 90)
            imaging.save_image(rotated, target, fmt=None, quality=95)
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(
                self, "保存失败", f"没有保存成功：{exc}\n\n请换一个位置或格式再试。"
            )
            return False
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        self._rotation = 0
        self._update_dirty_ui()
        self.copy_saved.emit(str(target))
        return True

    # -- fullscreen ---------------------------------------------------------
    def _set_fullscreen(self, enabled: bool) -> None:
        if enabled == self._is_fullscreen:
            return
        window = self.window()
        self._is_fullscreen = enabled
        if enabled:
            self._was_maximized = window.isMaximized()
            window.showFullScreen()
            set_tool_icon(
                self._fullscreen_btn,
                "minimize",
                variant="dark",
                tooltip="退出全屏 (F11)",
            )
        else:
            if self._was_maximized:
                window.showMaximized()
            else:
                window.showNormal()
            set_tool_icon(
                self._fullscreen_btn,
                "maximize",
                variant="dark",
                tooltip="全屏 (F11)",
            )

    def _toggle_fullscreen(self) -> None:
        self._set_fullscreen(not self._is_fullscreen)

    # -- layout helpers -----------------------------------------------------
    def _layout_overlays(self) -> None:
        if not hasattr(self, "_stage") or not hasattr(self, "_overlay"):
            return
        geo = self._canvas.geometry()
        if geo.width() <= 0 or geo.height() <= 0:
            return
        self._overlay.setGeometry(geo)
        y = geo.center().y() - self._prev_btn.height() // 2
        self._prev_btn.move(geo.left() + 18, y)
        self._next_btn.move(
            geo.right() - 18 - self._next_btn.width() + 1, y
        )
        if self._overlay.isVisible():
            self._overlay.raise_()
        if self._items:
            self._prev_btn.raise_()
            self._next_btn.raise_()

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self._stage and event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self._layout_overlays)
        return super().eventFilter(watched, event)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self._layout_overlays)

    def hideEvent(self, event):  # noqa: N802
        # Leaving the viewer (back to the gallery, stack switch, minimise) must
        # not leave a timer ticking in the background.  Frames are kept so the
        # user can resume where they paused if the page is shown again.
        if self._anim_playing:
            self._pause_animation()
        super().hideEvent(event)
