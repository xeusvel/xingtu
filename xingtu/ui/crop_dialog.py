"""Crop dialog for 星图 — a dark stage, 8-handle selection and a light control rail.

The module also hosts the small shared base used by ``adjust_dialog`` (dialog
chrome, loading state, save-path normalisation, source-overwrite confirmation)
so both editor dialogs stay visually and behaviourally consistent.

Only Qt/Pillow are used here; all pixel work lives in :mod:`xingtu.imaging`.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

from PIL import Image as PILImage
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import imaging, rendering
from . import icons, theme
from .widgets import (
    Spinner,
    make_button,
    make_card,
    make_notice,
    make_tool_button,
    restore_cursor,
    with_busy_cursor,
)

# ---------------------------------------------------------------------------
# Shared module-level helpers
# ---------------------------------------------------------------------------

MAX_DIMENSION = 20000

_FORMAT_LABEL = {
    "jpg": "JPG 图片",
    "png": "PNG 图片（无损）",
    "webp": "WebP 图片",
    "bmp": "BMP 图片",
    "tiff": "TIFF 图片",
    "gif": "GIF 图片",
}
_FORMAT_PATTERNS = {
    "jpg": "*.jpg *.jpeg *.jpe *.jfif",
    "png": "*.png",
    "webp": "*.webp",
    "bmp": "*.bmp",
    "tiff": "*.tif *.tiff",
    "gif": "*.gif",
}
#: The formats the "keep original" option can map to; anything else becomes JPG.
_KEEP_FORMATS = ("jpg", "png", "webp")


def _format_filter(fmt: str) -> str:
    return f"{_FORMAT_LABEL[fmt]} ({_FORMAT_PATTERNS[fmt]})"


def _format_from_filter(text: str) -> str | None:
    """Read a format key back out of a QFileDialog filter string."""

    text = text or ""
    for fmt, patterns in _FORMAT_PATTERNS.items():
        for token in patterns.split():
            if token in text:
                return fmt
    return None


def _same_path(a: str | os.PathLike[str], b: str | os.PathLike[str]) -> bool:
    try:
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(
            os.path.realpath(str(b))
        )
    except (OSError, ValueError):
        return False


def _pixmap_from_pil(image: PILImage.Image, max_side: int = 1800) -> QPixmap:
    """Convert a Pillow image to a crisp display pixmap, downscaling if huge."""

    img = image
    width, height = img.size
    if max(width, height) > max_side:
        scale = max_side / float(max(width, height))
        new_w = max(1, int(round(width * scale)))
        new_h = max(1, int(round(height * scale)))
        img = imaging.resize_image(img, new_w, new_h)
    if img.mode == "RGBA":
        raw = img.tobytes()
        qimage = QImage(
            raw, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888
        ).copy()
    else:
        if img.mode != "RGB":
            has_alpha = img.mode in ("LA", "PA") or (
                img.mode == "P" and "transparency" in img.info
            )
            img = img.convert("RGBA" if has_alpha else "RGB")
        if img.mode == "RGBA":
            raw = img.tobytes()
            qimage = QImage(
                raw, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888
            ).copy()
        else:
            raw = img.tobytes()
            qimage = QImage(
                raw, img.width, img.height, img.width * 3, QImage.Format.Format_RGB888
            ).copy()
    return QPixmap.fromImage(qimage)


# ---------------------------------------------------------------------------
# Crop geometry — pure integer pixel maths, independent of any widget
# ---------------------------------------------------------------------------
# A crop box is a tuple ``(left, top, right, bottom)`` in *image pixels*,
# right/bottom exclusive, exactly like Pillow's ``crop``.  Keeping the box in
# integer source pixels makes the final crop exact.


def crop_dimensions(crop: tuple[int, int, int, int]) -> tuple[int, int]:
    return (int(crop[2]) - int(crop[0]), int(crop[3]) - int(crop[1]))


def _clamp_int(value, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def clamp_crop_box(
    crop, image_size: tuple[int, int], min_size: int = 1
) -> tuple[int, int, int, int]:
    """Clamp/round a crop box to the image and enforce a minimum size."""

    width, height = int(image_size[0]), int(image_size[1])
    if width < 1 or height < 1:
        return (0, 0, 0, 0)
    x0, y0, x1, y1 = (int(round(float(v))) for v in crop)
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    x0 = _clamp_int(x0, 0, width)
    x1 = _clamp_int(x1, 0, width)
    y0 = _clamp_int(y0, 0, height)
    y1 = _clamp_int(y1, 0, height)
    minimum = max(1, min(int(min_size), width, height))
    if x1 - x0 < minimum:
        if x0 + minimum <= width:
            x1 = x0 + minimum
        else:
            x0 = max(0, width - minimum)
            x1 = width
    if y1 - y0 < minimum:
        if y0 + minimum <= height:
            y1 = y0 + minimum
        else:
            y0 = max(0, height - minimum)
            y1 = height
    return (x0, y0, x1, y1)


def move_crop_box(
    crop, dx: float, dy: float, image_size: tuple[int, int]
) -> tuple[int, int, int, int]:
    """Translate a crop box, keeping its size and staying inside the image."""

    width, height = int(image_size[0]), int(image_size[1])
    x0, y0, x1, y1 = clamp_crop_box(crop, image_size)
    box_w = x1 - x0
    box_h = y1 - y0
    new_x = _clamp_int(x0 + int(round(dx)), 0, max(0, width - box_w))
    new_y = _clamp_int(y0 + int(round(dy)), 0, max(0, height - box_h))
    return (new_x, new_y, new_x + box_w, new_y + box_h)


def _fit_ratio(
    raw_w: float,
    raw_h: float,
    ratio: float,
    max_w: float,
    max_h: float,
    min_size: int,
    prefer_width: bool,
) -> tuple[int, int]:
    """Best integer ``(w, h)`` for *ratio* inside ``max_w x max_h``.

    The driving axis (width or height) is taken from the pointer; the other
    follows the locked ratio.  Sizes are clamped to the available space and
    lifted to ``min_size`` in both directions whenever the space allows.
    """

    ratio = float(ratio)
    cap_w = max(1, int(max_w))
    cap_h = max(1, int(max_h))
    minimum = max(1, min(int(min_size), cap_w, cap_h))
    w_cap = min(cap_w, max(1, int(math.floor(cap_h * ratio + 1e-9))))
    w_floor = min(
        w_cap, max(minimum, int(math.ceil(minimum * ratio - 1e-9)))
    )
    wanted = raw_w if prefer_width else raw_h * ratio
    w = int(round(wanted))
    if w < w_floor:
        w = w_floor
    if w > w_cap:
        w = w_cap
    h = max(1, int(round(w / ratio)))
    if h > cap_h:
        h = cap_h
        w = max(1, min(w_cap, int(round(h * ratio))))
    if h < minimum:
        h = min(minimum, cap_h)
        w = max(1, min(w_cap, int(round(h * ratio))))
        if w < w_floor and w_floor <= w_cap:
            w = w_floor
            h = min(cap_h, max(1, int(round(w / ratio))))
    return (w, h)


def resize_crop_box(
    crop,
    handle: str,
    pointer: tuple[float, float],
    image_size: tuple[int, int],
    ratio: float | None = None,
    min_size: int = 8,
) -> tuple[int, int, int, int]:
    """Resize *crop* by dragging one of the 8 handles to *pointer* (image px).

    The opposite edge/corner stays anchored.  With ``ratio`` the other
    dimension follows the locked aspect ratio, clamped to the image.
    """

    width, height = int(image_size[0]), int(image_size[1])
    x0, y0, x1, y1 = clamp_crop_box(crop, image_size)
    px, py = float(pointer[0]), float(pointer[1])
    start_w = max(1, x1 - x0)
    start_h = max(1, y1 - y0)
    minimum = max(1, min(int(min_size), width, height))

    if ratio is None:
        min_w = min(minimum, start_w)
        min_h = min(minimum, start_h)
        if "w" in handle:
            x0 = _clamp_int(round(px), 0, x1 - min_w)
        if "e" in handle:
            x1 = _clamp_int(round(px), x0 + min_w, width)
        if "n" in handle:
            y0 = _clamp_int(round(py), 0, y1 - min_h)
        if "s" in handle:
            y1 = _clamp_int(round(py), y0 + min_h, height)
        return (x0, y0, x1, y1)

    ratio = float(ratio)

    if handle in ("e", "w"):
        sign = 1 if handle == "e" else -1
        anchor_x = x0 if sign > 0 else x1
        anchor_y = y0
        max_w = (width - anchor_x) if sign > 0 else anchor_x
        max_h = height - anchor_y
        raw_w = (px - anchor_x) * sign
        out_w, out_h = _fit_ratio(
            raw_w, 0.0, ratio, max_w, max_h, minimum, True
        )
        new_x0 = anchor_x if sign > 0 else anchor_x - out_w
        return (new_x0, anchor_y, new_x0 + out_w, anchor_y + out_h)

    if handle in ("n", "s"):
        sign = 1 if handle == "s" else -1
        anchor_y = y0 if sign > 0 else y1
        anchor_x = x0
        max_h = (height - anchor_y) if sign > 0 else anchor_y
        max_w = width - anchor_x
        raw_h = (py - anchor_y) * sign
        out_w, out_h = _fit_ratio(
            0.0, raw_h, ratio, max_w, max_h, minimum, False
        )
        new_y0 = anchor_y if sign > 0 else anchor_y - out_h
        return (anchor_x, new_y0, anchor_x + out_w, new_y0 + out_h)

    # Corner handles: the opposite corner is the anchor.
    sign_x = 1 if "e" in handle else -1
    sign_y = 1 if "s" in handle else -1
    anchor_x = x0 if sign_x > 0 else x1
    anchor_y = y0 if sign_y > 0 else y1
    max_w = (width - anchor_x) if sign_x > 0 else anchor_x
    max_h = (height - anchor_y) if sign_y > 0 else anchor_y
    raw_w = (px - anchor_x) * sign_x
    raw_h = (py - anchor_y) * sign_y
    prefer_width = (max(raw_w, 1.0) / start_w) >= (max(raw_h, 1.0) / start_h)
    out_w, out_h = _fit_ratio(
        raw_w, raw_h, ratio, max_w, max_h, minimum, prefer_width
    )
    new_x0 = anchor_x if sign_x > 0 else anchor_x - out_w
    new_y0 = anchor_y if sign_y > 0 else anchor_y - out_h
    return (new_x0, new_y0, new_x0 + out_w, new_y0 + out_h)


def _min_span(a: int, b: int, limit: int, minimum: int) -> tuple[int, int]:
    """Smallest span >= minimum covering the drag between *a* and *b*."""

    low, high = sorted((a, b))
    if high - low < minimum:
        if a <= b:
            high = low + minimum
            if high > limit:
                high = limit
                low = max(0, high - minimum)
        else:
            low = high - minimum
            if low < 0:
                low = 0
                high = min(limit, minimum)
    return (low, high)


def new_crop_box(
    anchor: tuple[float, float],
    pointer: tuple[float, float],
    image_size: tuple[int, int],
    ratio: float | None = None,
    min_size: int = 8,
) -> tuple[int, int, int, int]:
    """Build a brand-new selection dragged from *anchor* to *pointer*."""

    width, height = int(image_size[0]), int(image_size[1])
    ax = _clamp_int(round(float(anchor[0])), 0, width)
    ay = _clamp_int(round(float(anchor[1])), 0, height)
    px = _clamp_int(round(float(pointer[0])), 0, width)
    py = _clamp_int(round(float(pointer[1])), 0, height)
    minimum = max(1, min(int(min_size), width, height))

    if ratio is None:
        x0, x1 = _min_span(ax, px, width, minimum)
        y0, y1 = _min_span(ay, py, height, minimum)
        return (x0, y0, x1, y1)

    ratio = float(ratio)
    raw_w = abs(px - ax)
    raw_h = abs(py - ay)
    sign_x = 1 if px >= ax else -1
    sign_y = 1 if py >= ay else -1
    if px == ax:
        sign_x = 1
    if py == ay:
        sign_y = 1
    max_w = (width - ax) if sign_x > 0 else ax
    max_h = (height - ay) if sign_y > 0 else ay
    prefer_width = raw_w >= raw_h * ratio
    out_w, out_h = _fit_ratio(
        raw_w, raw_h, ratio, max_w, max_h, minimum, prefer_width
    )
    new_x0 = ax if sign_x > 0 else ax - out_w
    new_y0 = ay if sign_y > 0 else ay - out_h
    return (new_x0, new_y0, new_x0 + out_w, new_y0 + out_h)


def apply_ratio_to_crop(
    crop,
    image_size: tuple[int, int],
    ratio: float,
    min_size: int = 8,
) -> tuple[int, int, int, int]:
    """Re-shape an existing selection to *ratio* around its centre."""

    width, height = int(image_size[0]), int(image_size[1])
    x0, y0, x1, y1 = clamp_crop_box(crop, image_size)
    cur_w = max(1, x1 - x0)
    cur_h = max(1, y1 - y0)
    ratio = float(ratio)
    minimum = max(1, min(int(min_size), width, height))

    # Shrink along the axis that makes the box too elongated.
    if cur_w / cur_h > ratio:
        out_h = cur_h
        out_w = cur_h * ratio
    else:
        out_w = cur_w
        out_h = cur_w / ratio
    w_hi = min(width, max(1, int(math.floor(height * ratio + 1e-9))))
    w_floor = min(w_hi, max(minimum, int(math.ceil(minimum * ratio - 1e-9))))
    raw_w = int(round(out_w))
    out_w = max(w_floor, min(w_hi, raw_w))
    out_h = max(1, min(height, int(round(out_w / ratio))))
    if out_h < minimum:
        out_h = min(minimum, height)
        out_w = max(1, min(w_hi, int(round(out_h * ratio))))
    if raw_w < w_floor:
        # The crop had to grow to the minimum size: pick the nearby integer
        # pair that keeps the locked ratio closest (e.g. 16x9, not 15x8).
        best: tuple[float, int, int] | None = None
        for candidate in range(w_floor, min(w_hi, w_floor + 3) + 1):
            candidate_h = max(1, min(height, int(round(candidate / ratio))))
            if candidate_h < minimum:
                continue
            error = abs(candidate / candidate_h - ratio)
            if best is None or error < best[0] - 1e-12:
                best = (error, candidate, candidate_h)
        if best is not None:
            _, out_w, out_h = best

    center_x = (x0 + x1) / 2.0
    center_y = (y0 + y1) / 2.0
    new_x0 = _clamp_int(round(center_x - out_w / 2.0), 0, width - out_w)
    new_y0 = _clamp_int(round(center_y - out_h / 2.0), 0, height - out_h)
    return (new_x0, new_y0, new_x0 + out_w, new_y0 + out_h)


# ---------------------------------------------------------------------------
# Dark stage shared by both dialogs
# ---------------------------------------------------------------------------


class _StageWidget(QWidget):
    """Rounded dark canvas: checkerboard, fitted preview, loading and error states."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self._frame_size: tuple[int, int] = (0, 0)
        self._loading = False
        self._error = ""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(360, 300)
        self._spinner = Spinner(self, size=28, color="#DADADA")
        self._spinner.hide()

    # -- state ---------------------------------------------------------
    def set_loading(self, loading: bool) -> None:
        self._loading = bool(loading)
        if self._loading:
            self._error = ""
        self._spinner.setVisible(self._loading)
        self._position_spinner()
        self.update()

    def set_error(self, message: str) -> None:
        self._error = str(message or "")
        self._loading = False
        self._spinner.hide()
        self.update()

    def clear_state(self) -> None:
        self._loading = False
        self._error = ""
        self._spinner.hide()
        self.update()

    # -- geometry ------------------------------------------------------
    def _content_rect(self) -> QRectF:
        pad = 20.0
        return QRectF(
            pad,
            pad,
            max(1.0, self.width() - 2 * pad),
            max(1.0, self.height() - 2 * pad),
        )

    def _fit_rect(self) -> QRectF:
        frame_w, frame_h = self._frame_size
        if frame_w <= 0 or frame_h <= 0:
            return QRectF()
        area = self._content_rect()
        scale = min(area.width() / frame_w, area.height() / frame_h)
        fit_w = frame_w * scale
        fit_h = frame_h * scale
        x = area.x() + (area.width() - fit_w) / 2.0
        y = area.y() + (area.height() - fit_h) / 2.0
        return QRectF(x, y, fit_w, fit_h)

    def _image_rect(self) -> QRectF:
        return self._fit_rect()

    def _position_spinner(self) -> None:
        x = max(0, (self.width() - self._spinner.width()) // 2)
        y = max(0, (self.height() - self._spinner.height()) // 2 - 14)
        self._spinner.move(x, y)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._position_spinner()

    # -- painting ------------------------------------------------------
    def _paint_shell(self, painter: QPainter) -> QPainterPath:
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 16.0, 16.0)
        painter.fillPath(path, QColor(theme.CANVAS))
        painter.save()
        painter.setClipPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 11))
        step = 26
        for x in range(20, self.width() - 8, step):
            for y in range(20, self.height() - 8, step):
                painter.drawEllipse(QPointF(x, y), 1.0, 1.0)
        painter.restore()
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        return path

    def _paint_checker(self, painter: QPainter, rect: QRectF) -> None:
        if rect.isEmpty():
            return
        painter.save()
        painter.setClipRect(rect)
        tile = 12
        painter.fillRect(rect, QColor("#181818"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#242424"))
        left = int(rect.left())
        top = int(rect.top())
        right = int(math.ceil(rect.right()))
        bottom = int(math.ceil(rect.bottom()))
        row = 0
        y = top
        while y < bottom:
            x = left + (tile if row % 2 else 0)
            while x < right:
                painter.drawRect(QRectF(x, y, tile, tile))
                x += tile * 2
            y += tile
            row += 1
        painter.restore()

    def _paint_empty_state(self, painter: QPainter) -> bool:
        width = self.width()
        height = self.height()
        if self._error:
            icon = icons.pixmap("warning", "#C4C4C4", 30)
            painter.drawPixmap(int((width - 30) / 2), int(height / 2 - 76), icon)
            painter.setFont(theme.make_font(14, 600))
            painter.setPen(QColor(theme.CANVAS_TEXT))
            painter.drawText(
                QRectF(36, height / 2 - 38, width - 72, 24),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                "无法显示这张图片",
            )
            painter.setFont(theme.make_font(12))
            painter.setPen(QColor(theme.CANVAS_MUTED))
            painter.drawText(
                QRectF(44, height / 2 - 8, width - 88, max(30, height / 2 - 20)),
                Qt.AlignmentFlag.AlignHCenter
                | Qt.AlignmentFlag.AlignTop
                | Qt.TextFlag.TextWordWrap,
                self._error,
            )
            return True
        if self._loading or self._pixmap is None or self._frame_size[0] <= 0:
            if self._loading:
                painter.setFont(theme.make_font(12))
                painter.setPen(QColor(theme.CANVAS_MUTED))
                painter.drawText(
                    QRectF(20, height / 2 + 22, width - 40, 24),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    "正在读取图片…",
                )
            return True
        return False

    def _paint_content(self, painter: QPainter) -> None:
        rect = self._image_rect()
        if rect.isEmpty() or self._pixmap is None:
            return
        self._paint_checker(painter, rect)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(rect, self._pixmap, QRectF(self._pixmap.rect()))
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_shell(painter)
        if not self._paint_empty_state(painter):
            self._paint_content(painter)
        painter.end()


# ---------------------------------------------------------------------------
# Crop canvas
# ---------------------------------------------------------------------------

_HANDLE_NAMES = ("nw", "ne", "se", "sw", "n", "e", "s", "w")
_HANDLE_PAINT_ORDER = ("n", "e", "s", "w", "nw", "ne", "se", "sw")
_HANDLE_CURSORS = {
    "nw": Qt.CursorShape.SizeFDiagCursor,
    "se": Qt.CursorShape.SizeFDiagCursor,
    "ne": Qt.CursorShape.SizeBDiagCursor,
    "sw": Qt.CursorShape.SizeBDiagCursor,
    "n": Qt.CursorShape.SizeVerCursor,
    "s": Qt.CursorShape.SizeVerCursor,
    "e": Qt.CursorShape.SizeHorCursor,
    "w": Qt.CursorShape.SizeHorCursor,
}


class CropCanvas(_StageWidget):
    """Interactive crop selection over a fitted image with 8 drag handles."""

    cropChanged = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._image_size: tuple[int, int] = (0, 0)
        self._crop: tuple[int, int, int, int] = (0, 0, 0, 0)
        self._ratio: float | None = None
        self._drag: dict | None = None
        self._hover_handle: str | None = None
        self._hover_inside = False

    # -- model ---------------------------------------------------------
    def set_image(self, image: PILImage.Image) -> None:
        self._image_size = (int(image.width), int(image.height))
        self._frame_size = self._image_size
        self._pixmap = _pixmap_from_pil(image)
        self._crop = (0, 0, self._image_size[0], self._image_size[1])
        self._ratio = None
        self._drag = None
        self._hover_handle = None
        self._hover_inside = False
        self.clear_state()
        self.update()

    def crop_box(self) -> tuple[int, int, int, int]:
        return self._crop

    def set_crop_box(self, crop) -> None:
        if self._image_size[0] <= 0:
            return
        self._apply_crop(clamp_crop_box(crop, self._image_size, 1))

    def reset_crop(self) -> None:
        if self._image_size[0] <= 0:
            return
        self._apply_crop((0, 0, self._image_size[0], self._image_size[1]))
        self.update()

    def ratio(self) -> float | None:
        return self._ratio

    def set_ratio(self, ratio: float | None) -> None:
        self._ratio = None if ratio is None else float(ratio)

    def min_crop_pixels(self) -> int:
        """Smallest sensible crop in *image* pixels (~9 screen pixels)."""

        width, height = self._image_size
        if width <= 0 or height <= 0:
            return 1
        fit = self._fit_rect()
        if fit.width() <= 0:
            return 1
        scale = fit.width() / float(width)
        if scale <= 0:
            return 1
        return max(1, min(width, height, int(round(9.0 / scale))))

    def _apply_crop(self, box) -> None:
        box = clamp_crop_box(box, self._image_size, 1)
        if box != self._crop:
            self._crop = box
            self.cropChanged.emit()
            self.update()

    # -- coordinate mapping -------------------------------------------
    def _image_rect(self) -> QRectF:
        return self._fit_rect()

    def img_to_widget(self, x: float, y: float) -> QPointF:
        """Map image pixel coordinates to logical widget coordinates."""

        rect = self._fit_rect()
        width, height = self._image_size
        if width <= 0 or height <= 0 or rect.width() <= 0:
            return QPointF(0.0, 0.0)
        return QPointF(
            rect.left() + (float(x) / width) * rect.width(),
            rect.top() + (float(y) / height) * rect.height(),
        )

    def widget_to_img(self, x: float, y: float) -> tuple[float, float]:
        """Map logical widget coordinates back to (float) image pixels."""

        rect = self._fit_rect()
        width, height = self._image_size
        if width <= 0 or height <= 0 or rect.width() <= 0 or rect.height() <= 0:
            return (0.0, 0.0)
        return (
            (float(x) - rect.left()) * width / rect.width(),
            (float(y) - rect.top()) * height / rect.height(),
        )

    def _clamp_img_point(self, point: tuple[float, float]) -> tuple[int, int]:
        width, height = self._image_size
        return (
            _clamp_int(round(point[0]), 0, width),
            _clamp_int(round(point[1]), 0, height),
        )

    def _crop_widget_rect(self) -> QRectF:
        rect = self._image_rect()
        width, height = self._image_size
        if width <= 0 or height <= 0 or rect.isEmpty():
            return QRectF()
        x0, y0, x1, y1 = self._crop
        sx = rect.width() / width
        sy = rect.height() / height
        return QRectF(
            rect.left() + x0 * sx,
            rect.top() + y0 * sy,
            (x1 - x0) * sx,
            (y1 - y0) * sy,
        )

    def _handle_points(self) -> list[tuple[str, float, float]]:
        x0, y0, x1, y1 = self._crop
        mid_x = (x0 + x1) / 2.0
        mid_y = (y0 + y1) / 2.0
        points = {
            "nw": (x0, y0),
            "ne": (x1, y0),
            "se": (x1, y1),
            "sw": (x0, y1),
            "n": (mid_x, y0),
            "e": (x1, mid_y),
            "s": (mid_x, y1),
            "w": (x0, mid_y),
        }
        return [(name, points[name][0], points[name][1]) for name in _HANDLE_NAMES]

    def _hit_handle(self, pos: QPointF) -> str | None:
        if self._image_size[0] <= 0:
            return None
        best: str | None = None
        best_distance = 1e9
        for name, hx, hy in self._handle_points():
            point = self.img_to_widget(hx, hy)
            dx = abs(pos.x() - point.x())
            dy = abs(pos.y() - point.y())
            if dx <= 8.5 and dy <= 8.5:
                distance = dx + dy
                if distance < best_distance:
                    best, best_distance = name, distance
        return best

    def _update_cursor(self) -> None:
        if self._drag is not None:
            return
        if self._hover_handle is not None:
            self.setCursor(_HANDLE_CURSORS[self._hover_handle])
        elif self._hover_inside:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)

    # -- painting ------------------------------------------------------
    def _paint_content(self, painter: QPainter) -> None:
        width, height = self._image_size
        if width <= 0 or height <= 0:
            return
        image_rect = self._image_rect()
        if image_rect.isEmpty():
            return

        self._paint_checker(painter, image_rect)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(
            image_rect, self._pixmap, QRectF(self._pixmap.rect())
        )
        painter.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(image_rect)

        crop_rect = self._crop_widget_rect()
        if crop_rect.isEmpty():
            return

        # Dim everything outside the selection (still inside the image).
        outer = QPainterPath()
        outer.addRect(image_rect)
        inner = QPainterPath()
        inner.addRect(crop_rect)
        painter.fillPath(outer.subtracted(inner), QColor(4, 9, 11, 168))

        # Rule-of-thirds guides.
        painter.save()
        painter.setClipRect(crop_rect)
        painter.setPen(QPen(QColor(255, 255, 255, 62), 1.0))
        for index in (1, 2):
            gx = crop_rect.left() + crop_rect.width() * index / 3.0
            gy = crop_rect.top() + crop_rect.height() * index / 3.0
            painter.drawLine(
                QPointF(gx, crop_rect.top()), QPointF(gx, crop_rect.bottom())
            )
            painter.drawLine(
                QPointF(crop_rect.left(), gy), QPointF(crop_rect.right(), gy)
            )
        painter.restore()

        # Border: dark under-stroke for contrast on bright photos + a white line.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(5, 16, 18, 190), 4.0))
        painter.drawRect(crop_rect)
        painter.setPen(QPen(QColor("#FFFFFF"), 2.0))
        painter.drawRect(crop_rect)

        # Handles.
        active_handle = None
        if self._drag is not None and self._drag.get("mode") == "resize":
            active_handle = self._drag.get("handle")
        handle_points = {name: (hx, hy) for name, hx, hy in self._handle_points()}
        for name in _HANDLE_PAINT_ORDER:
            hx, hy = handle_points[name]
            point = self.img_to_widget(hx, hy)
            half = 5.0 if len(name) == 2 else 4.0
            hot = name == self._hover_handle or name == active_handle
            if hot:
                half += 1.0
                fill = QColor("#E6E6E6")
                edge = QColor("#FFFFFF")
            else:
                fill = QColor("#FFFFFF")
                edge = QColor("#9A9A9A")
            halo = QRectF(
                point.x() - half - 1.0,
                point.y() - half - 1.0,
                2 * half + 2.0,
                2 * half + 2.0,
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(2, 9, 11, 120))
            painter.drawRoundedRect(halo, 4.0, 4.0)
            body = QRectF(
                point.x() - half, point.y() - half, 2 * half, 2 * half
            )
            painter.setPen(QPen(edge, 1.6))
            painter.setBrush(fill)
            painter.drawRoundedRect(body, 2.4, 2.4)

        # Live size pill in the top-left corner of the selection (when room).
        crop_w, crop_h = crop_dimensions(self._crop)
        badge = f"{crop_w} × {crop_h}"
        font = theme.make_font(11, 600)
        metrics = QFontMetricsF(font)
        text_w = metrics.horizontalAdvance(badge) + 16.0
        text_h = metrics.height() + 7.0
        if (
            crop_rect.width() >= text_w + 18.0
            and crop_rect.height() >= text_h + 18.0
        ):
            pill = QRectF(
                crop_rect.left() + 9.0, crop_rect.top() + 9.0, text_w, text_h
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(6, 18, 20, 196))
            painter.drawRoundedRect(pill, text_h / 2.0, text_h / 2.0)
            painter.setPen(QColor("#F5F5F5"))
            painter.setFont(font)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, badge)

    # -- interaction ---------------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if (
            event.button() != Qt.MouseButton.LeftButton
            or self._loading
            or self._image_size[0] <= 0
        ):
            super().mousePressEvent(event)
            return
        pos = event.position()
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        handle = self._hit_handle(pos)
        current_img = self.widget_to_img(pos.x(), pos.y())
        if handle is not None:
            self._drag = {
                "mode": "resize",
                "handle": handle,
                "start_crop": self._crop,
                "start_widget": QPointF(pos),
                "start_img": current_img,
            }
            self._hover_handle = handle
            self.setCursor(_HANDLE_CURSORS[handle])
        elif self._crop_widget_rect().contains(pos):
            self._drag = {
                "mode": "move",
                "handle": None,
                "start_crop": self._crop,
                "start_widget": QPointF(pos),
                "start_img": current_img,
            }
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        else:
            self._drag = {
                "mode": "new",
                "handle": None,
                "start_crop": self._crop,
                "start_widget": QPointF(pos),
                "anchor": self._clamp_img_point(current_img),
            }
            self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        if self._drag is not None:
            width, height = self._image_size
            current_img = self.widget_to_img(pos.x(), pos.y())
            mode = self._drag["mode"]
            if mode == "move":
                start = self._drag["start_img"]
                box = move_crop_box(
                    self._drag["start_crop"],
                    round(current_img[0] - start[0]),
                    round(current_img[1] - start[1]),
                    (width, height),
                )
            elif mode == "resize":
                box = resize_crop_box(
                    self._drag["start_crop"],
                    self._drag["handle"],
                    current_img,
                    (width, height),
                    ratio=self._ratio,
                    min_size=self.min_crop_pixels(),
                )
            else:
                box = new_crop_box(
                    self._drag["anchor"],
                    current_img,
                    (width, height),
                    ratio=self._ratio,
                    min_size=self.min_crop_pixels(),
                )
            self._apply_crop(box)
            event.accept()
            return

        handle = self._hit_handle(pos)
        inside = self._crop_widget_rect().contains(pos)
        if handle != self._hover_handle or inside != self._hover_inside:
            self._hover_handle = handle
            self._hover_inside = inside
            self._update_cursor()
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._drag is None:
            super().mouseReleaseEvent(event)
            return
        drag = self._drag
        self._drag = None
        if drag["mode"] == "new":
            delta = event.position() - drag["start_widget"]
            moved = abs(delta.x()) + abs(delta.y())
            if moved < 4.0:
                # A click on the backdrop: keep the previous selection.
                self._apply_crop(drag["start_crop"])
        pos = event.position()
        self._hover_handle = self._hit_handle(pos)
        self._hover_inside = self._crop_widget_rect().contains(pos)
        self._update_cursor()
        self.update()
        event.accept()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._drag is None and (
            self._hover_handle is not None or self._hover_inside
        ):
            self._hover_handle = None
            self._hover_inside = False
            self._update_cursor()
            self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        width, height = self._image_size
        arrows = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }
        if width > 0 and height > 0 and event.key() in arrows:
            step = (
                10
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                else 1
            )
            dx, dy = arrows[event.key()]
            self._apply_crop(
                move_crop_box(self._crop, dx * step, dy * step, (width, height))
            )
            event.accept()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# Shared editor dialog base
# ---------------------------------------------------------------------------


class _EditorDialog(QDialog):
    """Common chrome + load/save plumbing for :class:`CropDialog` and ``AdjustDialog``.

    Subclasses provide ``_make_stage`` / ``_make_sidebar`` and react to
    ``_on_load_started`` / ``_on_loaded`` / ``_on_load_failed``.
    """

    _TITLE = "编辑图片"
    _SUBTITLE = "另存为副本，不覆盖原图"
    _ICON = "image"
    _SAVE_TEXT = "保存副本"
    _FOOTER_HINT = "保存为副本，不会覆盖原图"
    _SIDEBAR_WIDTH = 308
    _WINDOW_TITLE = "编辑图片 · 星图"

    def __init__(self, source_path, rotation: int = 0, parent: QWidget | None = None):
        super().__init__(parent)
        self._source = Path(source_path)
        try:
            self._rotation = int(rotation)
        except (TypeError, ValueError):
            self._rotation = 0
        self._quarter_turns = int(round(self._rotation / 90.0))

        self._image: PILImage.Image | None = None
        self._is_loaded = False
        self._loading = False
        self._saving = False
        self._load_error = ""
        self.saved_path: Path | None = None
        self.saved_note = ""

        self.setWindowTitle(self._WINDOW_TITLE)
        self.setWindowIcon(icons.app_icon())
        self.resize(1040, 740)
        self.setMinimumSize(920, 640)

        self._build_ui()
        QTimer.singleShot(0, self._begin_load)

    # -- construction helpers -----------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addLayout(self._build_header())

        self._banner_frame = make_notice("", "error", self)
        self._banner_frame.setVisible(False)
        banner_labels = self._banner_frame.findChildren(QLabel)
        self._banner_label = banner_labels[-1] if banner_labels else QLabel(self)
        self._banner_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        root.addWidget(self._banner_frame)

        body = QHBoxLayout()
        body.setSpacing(16)
        self.stage = self._make_stage()
        body.addWidget(self.stage, 1)
        self.sidebar = self._make_sidebar()
        self.sidebar.setFixedWidth(self._SIDEBAR_WIDTH)
        body.addWidget(self.sidebar, 0)
        root.addLayout(body, 1)

        self._save_error_label = QLabel("", self)
        self._save_error_label.setWordWrap(True)
        self._save_error_label.setProperty("role", "error")
        self._save_error_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._save_error_label.setVisible(False)
        root.addWidget(self._save_error_label)

        root.addLayout(self._build_footer())

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        tile = QLabel(self)
        tile.setFixedSize(44, 44)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setStyleSheet(
            f"background-color: {theme.ACCENT_SOFT}; border-radius: 13px;"
        )
        tile.setPixmap(icons.pixmap(self._ICON, theme.ACCENT, 24))
        row.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        title = QLabel(self._TITLE, self)
        title.setStyleSheet(
            f"font-size: 21px; font-weight: 700; color: {theme.TEXT};"
            " background: transparent;"
        )
        subtitle = QLabel(self)
        subtitle.setStyleSheet(
            f"font-size: 12px; color: {theme.TEXT_2}; background: transparent;"
        )
        subtitle_text = (
            f"{self._SUBTITLE} · {self._source.name}"
            if self._SUBTITLE
            else self._source.name
        )
        subtitle.setText(subtitle_text)
        self._subtitle_label = subtitle
        column.addWidget(title)
        column.addWidget(subtitle)
        row.addLayout(column, 1)

        close_button = make_tool_button(
            "close", "关闭", parent=self, size=36, icon_size=18
        )
        close_button.clicked.connect(self.reject)
        row.addWidget(close_button, 0, Qt.AlignmentFlag.AlignTop)
        return row

    def _build_footer(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        if self._FOOTER_HINT:
            hint = QLabel(self._FOOTER_HINT, self)
            hint.setProperty("role", "hint")
            hint.setWordWrap(True)
            hint.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
            )
            row.addWidget(hint, 1)
        else:
            row.addStretch(1)
        self.cancel_button = make_button(
            "取消", "secondary", parent=self, height=38, min_width=82
        )
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = make_button(
            self._SAVE_TEXT,
            "primary",
            icon_name="save",
            parent=self,
            height=38,
            min_width=126,
        )
        self.save_button.clicked.connect(self._on_save_clicked)
        self.save_button.setEnabled(False)
        row.addWidget(self.cancel_button, 0, Qt.AlignmentFlag.AlignBottom)
        row.addWidget(self.save_button, 0, Qt.AlignmentFlag.AlignBottom)
        return row

    # -- subclass hooks ------------------------------------------------
    def _make_stage(self) -> QWidget:  # pragma: no cover - abstract
        raise NotImplementedError

    def _make_sidebar(self) -> QWidget:  # pragma: no cover - abstract
        raise NotImplementedError

    def _on_load_started(self) -> None:
        pass

    def _on_loaded(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def _on_load_failed(self, message: str) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def _on_save_clicked(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    # -- loading -------------------------------------------------------
    def _friendly_load_error(self, exc: Exception) -> str:
        if isinstance(exc, rendering.MediaRenderError):
            message = str(exc).strip()
            return message or "无法打开这张图片。"
        if isinstance(exc, FileNotFoundError):
            return f"找不到这张图片：\n{self._source}"
        if isinstance(exc, PermissionError):
            return f"没有权限读取这张图片：\n{self._source}\n\n{exc}"
        message = str(exc).strip()
        if not message:
            message = "读取图片时发生未知错误"
        return f"无法打开这张图片：{message}"

    def _begin_load(self) -> None:
        if self._loading or self._is_loaded:
            return
        self._loading = True
        self._hide_banner()
        self._save_error_label.setVisible(False)
        self._on_load_started()
        with_busy_cursor()
        try:
            if not self._source.is_file():
                raise FileNotFoundError(str(self._source))
            image = rendering.load_media(self._source)
            image.load()
            image = imaging.rotate_image(image, self._quarter_turns)
        except Exception as exc:  # noqa: BLE001 - show every failure to the user
            restore_cursor()
            self._loading = False
            self._load_error = self._friendly_load_error(exc)
            self.save_button.setEnabled(False)
            self._on_load_failed(self._load_error)
            return
        restore_cursor()
        self._loading = False
        self._image = image
        self._is_loaded = True
        self._on_loaded()

    # -- banner / error helpers ---------------------------------------
    def _show_banner(self, message: str) -> None:
        self._banner_label.setText(message)
        self._banner_frame.setVisible(True)

    def _hide_banner(self) -> None:
        self._banner_frame.setVisible(False)

    def _clear_save_error(self) -> None:
        self._save_error_label.setText("")
        self._save_error_label.setVisible(False)

    def _report_save_failure(self, exc: Exception, target: Path) -> None:
        if isinstance(exc, PermissionError):
            message = (
                f"无法写入「{target.name}」：文件可能正被其他程序占用，或没有写入权限。\n"
                "请关闭占用它的程序，或换一个保存位置后重试。\n\n"
                f"{exc}"
            )
        elif isinstance(exc, FileNotFoundError):
            message = f"找不到目标文件夹或文件：\n{exc}"
        else:
            message = f"保存失败：{exc}"
        self._save_error_label.setText(message)
        self._save_error_label.setVisible(True)
        QMessageBox.critical(self, "保存失败", message)

    # -- save helpers --------------------------------------------------
    def _ask_save_path(
        self, default_path: Path, caption: str, filters: str, selected_filter: str
    ) -> tuple[Path | None, str]:
        try:
            result = QFileDialog.getSaveFileName(
                self, caption, str(default_path), filters, selected_filter
            )
        except TypeError:  # a mocked/older dialog without selectedFilter
            result = QFileDialog.getSaveFileName(
                self, caption, str(default_path), filters
            )
        if isinstance(result, (tuple, list)):
            path_text = result[0] if result else ""
            selected = result[1] if len(result) > 1 else ""
        else:
            path_text, selected = result, ""
        if not path_text:
            return None, str(selected or "")
        return Path(str(path_text)), str(selected or "")

    def _confirm_replace_source(self, target: Path) -> bool:
        if not _same_path(target, self._source):
            return True
        answer = QMessageBox.question(
            self,
            "覆盖原图？",
            "你选择的位置就是原图：\n"
            f"{self._source}\n\n"
            "继续保存会覆盖原图，且无法恢复。\n"
            "确定要覆盖原图吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _execute_save(self, chosen: Path, selected_filter: str, resolve_format, save_callback) -> bool:
        """Shared save flow: normalise the suffix, confirm overwrite, save, accept."""

        chosen = Path(chosen)
        fmt = resolve_format(chosen, selected_filter)
        target = imaging.ensure_extension(chosen, fmt)
        corrected = target != chosen
        if not self._confirm_replace_source(target):
            return False
        self._saving = True
        self._save_error_label.setVisible(False)
        self.save_button.setEnabled(False)
        with_busy_cursor()
        error: Exception | None = None
        actual: Path | None = None
        try:
            actual = save_callback(target, fmt)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user below
            error = exc
        finally:
            restore_cursor()
        if error is not None:
            self._saving = False
            self.save_button.setEnabled(True)
            self._report_save_failure(error, target)
            return False
        self._saving = False
        self.save_button.setEnabled(True)
        final_path = Path(actual) if actual else target
        self.saved_path = final_path
        self.saved_note = f"已保存为 {final_path.name}"
        if corrected or final_path != target:
            QMessageBox.information(
                self,
                "已保存副本",
                f"已按所选格式修正扩展名，保存为：\n{final_path}",
            )
        self.accept()
        return True


# ---------------------------------------------------------------------------
# CropDialog
# ---------------------------------------------------------------------------


class CropDialog(_EditorDialog):
    """Crop a picture with a draggable selection and save it as a copy.

    ``rotation`` (0/90/180/270 clockwise) is applied to the loaded image
    before cropping, so the saved result — and every size shown — is in the
    edited view.  ``saved_path`` is set only after a successful save.
    """

    _TITLE = "裁剪图片"
    _SUBTITLE = "拖动选区，把画面裁成刚好的样子"
    _ICON = "crop"
    _SAVE_TEXT = "保存副本"
    _FOOTER_HINT = "拖动选区移动 · 拖动 8 个把手缩放 · 在选区外拖动可重新框选"
    _SIDEBAR_WIDTH = 304
    _WINDOW_TITLE = "裁剪图片 · 星图"

    _RATIO_LABELS = (
        ("free", "自由"),
        ("original", "原比例"),
        ("1:1", "1:1"),
        ("4:3", "4:3"),
        ("16:9", "16:9"),
    )

    def __init__(self, source_path, rotation: int = 0, parent: QWidget | None = None):
        self._active_ratio_key = "free"
        self._ratio_buttons: dict[str, object] = {}
        self.canvas: CropCanvas | None = None
        super().__init__(source_path, rotation, parent)

    # -- construction --------------------------------------------------
    def _make_stage(self) -> QWidget:
        canvas = CropCanvas(self)
        canvas.cropChanged.connect(self._on_crop_changed)
        self.canvas = canvas
        return canvas

    def _make_sidebar(self) -> QWidget:
        panel = QWidget(self)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # -- ratio card ------------------------------------------------
        ratio_card = make_card(panel)
        ratio_layout = QVBoxLayout(ratio_card)
        ratio_layout.setContentsMargins(16, 14, 16, 14)
        ratio_layout.setSpacing(9)

        head = QHBoxLayout()
        head.setSpacing(8)
        heading = QLabel("裁剪比例", ratio_card)
        heading.setProperty("role", "subtitle")
        head.addWidget(heading)
        head.addStretch(1)
        self.reset_button = make_button(
            "重置",
            "ghost",
            icon_name="undo",
            parent=ratio_card,
            height=28,
            icon_size=14,
            min_width=58,
            tooltip="重置为整张图片并切回自由比例",
        )
        self.reset_button.clicked.connect(self._reset_crop)
        self.reset_button.setEnabled(False)
        head.addWidget(self.reset_button)
        ratio_layout.addLayout(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        for index, (key, label) in enumerate(self._RATIO_LABELS):
            button = make_button(
                label,
                "chip",
                parent=ratio_card,
                height=30,
                checkable=True,
                tooltip={
                    "free": "自由比例：选区可任意拉伸",
                    "original": "锁定为原图的宽高比",
                    "1:1": "锁定为正方形 1:1",
                    "4:3": "锁定为 4:3",
                    "16:9": "锁定为 16:9",
                }[key],
            )
            button.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            button.clicked.connect(
                lambda _checked=False, ratio_key=key: self._on_ratio_clicked(ratio_key)
            )
            button.setEnabled(False)
            grid.addWidget(button, index // 3, index % 3)
            self._ratio_buttons[key] = button
        for column in range(3):
            grid.setColumnStretch(column, 1)
        self._ratio_buttons["free"].setChecked(True)
        ratio_layout.addLayout(grid)

        self._ratio_hint = QLabel("自由裁切：选区可以任意缩放。", ratio_card)
        self._ratio_hint.setProperty("role", "hint")
        self._ratio_hint.setWordWrap(True)
        ratio_layout.addWidget(self._ratio_hint)
        layout.addWidget(ratio_card)

        # -- result card ------------------------------------------------
        result_card = make_card(panel)
        result_layout = QVBoxLayout(result_card)
        result_layout.setContentsMargins(16, 14, 16, 14)
        result_layout.setSpacing(8)
        result_heading = QLabel("裁剪结果", result_card)
        result_heading.setProperty("role", "subtitle")
        result_layout.addWidget(result_heading)

        self._orig_size_value = self._add_info_row(
            result_layout, result_card, "原图尺寸", "—"
        )
        self._crop_size_value = self._add_info_row(
            result_layout, result_card, "裁剪后", "—", accent=True
        )
        self._ratio_value = self._add_info_row(
            result_layout, result_card, "宽高比", "—"
        )
        layout.addWidget(result_card)

        # -- info notice ------------------------------------------------
        notice = make_notice(
            "保存为副本，不会覆盖原图；保存时可修改文件名、位置与格式。", "info", panel
        )
        layout.addWidget(notice)
        layout.addStretch(1)

        self._update_controls_enabled(False)
        return panel

    @staticmethod
    def _add_info_row(layout, parent, label: str, value: str, *, accent=False) -> QLabel:
        row = QHBoxLayout()
        row.setSpacing(8)
        caption = QLabel(label, parent)
        caption.setProperty("role", "caption")
        row.addWidget(caption)
        row.addStretch(1)
        value_label = QLabel(value, parent)
        if accent:
            value_label.setStyleSheet(
                f"font-size: 17px; font-weight: 700; color: {theme.ACCENT_TEXT};"
                " background: transparent;"
            )
        else:
            value_label.setStyleSheet(
                f"font-size: 13px; font-weight: 600; color: {theme.TEXT};"
                " background: transparent;"
            )
        value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        row.addWidget(value_label)
        layout.addLayout(row)
        return value_label

    # -- state helpers -------------------------------------------------
    def _update_controls_enabled(self, enabled: bool) -> None:
        for button in self._ratio_buttons.values():
            button.setEnabled(enabled)
        self.reset_button.setEnabled(enabled)
        if self.canvas is not None:
            self.canvas.setEnabled(enabled)

    def _set_info_placeholders(self) -> None:
        self._orig_size_value.setText("—")
        self._crop_size_value.setText("—")
        self._ratio_value.setText("—")

    def _update_crop_info(self) -> None:
        if not self._is_loaded or self._image is None or self.canvas is None:
            return
        width, height = self._image.size
        crop_w, crop_h = crop_dimensions(self.canvas.crop_box())
        self._orig_size_value.setText(f"{width} × {height} px")
        self._crop_size_value.setText(f"{crop_w} × {crop_h} px")
        ratio = (crop_w / crop_h) if crop_h else 0.0
        self._ratio_value.setText(f"{ratio:.2f} : 1")
        self._subtitle_label.setText(
            f"{self._SUBTITLE} · {self._source.name}（{width} × {height}）"
        )

    def _ratio_for_key(self, key: str) -> float | None:
        if key == "free" or self._image is None:
            return None
        width, height = self._image.size
        if key == "original":
            return width / float(height)
        return {"1:1": 1.0, "4:3": 4.0 / 3.0, "16:9": 16.0 / 9.0}[key]

    def _ratio_hint_text(self, key: str) -> str:
        if key == "free":
            return "自由裁切：选区可以任意缩放。"
        if self._image is None:
            return ""
        width, height = self._image.size
        if key == "original":
            return f"锁定原图宽高比（约 {width / float(height):.2f} : 1）。"
        if key == "1:1":
            return "锁定为正方形（1:1），拖动把手时自动保持比例。"
        if key == "4:3":
            return "锁定为 4:3，拖动把手时自动保持比例。"
        return "锁定为 16:9，拖动把手时自动保持比例。"

    def _select_ratio_button(self, key: str) -> None:
        self._active_ratio_key = key
        for ratio_key, button in self._ratio_buttons.items():
            button.setChecked(ratio_key == key)

    # -- load hooks ----------------------------------------------------
    def _on_load_started(self) -> None:
        if self.canvas is not None:
            self.canvas.set_loading(True)
        self._update_controls_enabled(False)
        self._set_info_placeholders()
        self._ratio_hint.setText("正在读取图片…")

    def _on_loaded(self) -> None:
        assert self._image is not None
        assert self.canvas is not None
        self._hide_banner()
        self.canvas.setEnabled(True)
        self.canvas.set_image(self._image)
        self.canvas.set_ratio(None)
        self._select_ratio_button("free")
        self._ratio_hint.setText(self._ratio_hint_text("free"))
        self._update_controls_enabled(True)
        self.save_button.setEnabled(True)
        self._update_crop_info()
        self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)

    def _on_load_failed(self, message: str) -> None:
        if self.canvas is not None:
            self.canvas.set_error(message)
        self._show_banner(message)
        self._update_controls_enabled(False)
        self._set_info_placeholders()
        self._ratio_hint.setText("图片未能载入，无法裁剪。")
        self.save_button.setEnabled(False)

    # -- crop interactions ---------------------------------------------
    def _on_crop_changed(self) -> None:
        self._update_crop_info()

    def _on_ratio_clicked(self, key: str) -> None:
        if not self._is_loaded or self._image is None or self.canvas is None:
            return
        self._select_ratio_button(key)
        ratio = self._ratio_for_key(key)
        self.canvas.set_ratio(ratio)
        if ratio is not None:
            box = apply_ratio_to_crop(
                self.canvas.crop_box(),
                self._image.size,
                ratio,
                self.canvas.min_crop_pixels(),
            )
            self.canvas.set_crop_box(box)
        self._ratio_hint.setText(self._ratio_hint_text(key))
        self._update_crop_info()

    def _reset_crop(self) -> None:
        if not self._is_loaded or self.canvas is None:
            return
        self._select_ratio_button("free")
        self.canvas.set_ratio(None)
        self.canvas.reset_crop()
        self._ratio_hint.setText(self._ratio_hint_text("free"))
        self._update_crop_info()

    # -- saving --------------------------------------------------------
    def _crop_default_extension(self) -> str:
        suffix = self._source.suffix.lower()
        if imaging.format_from_suffix(suffix) in imaging.SUPPORTED_FORMATS:
            return suffix
        return ".png"

    def _crop_save_filters(self) -> tuple[str, str]:
        default_fmt = imaging.format_from_suffix(self._crop_default_extension()) or "png"
        order = [default_fmt] + [
            fmt
            for fmt in ("png", "jpg", "webp", "bmp", "tiff", "gif")
            if fmt != default_fmt
        ]
        filters = [_format_filter(fmt) for fmt in order]
        return ";;".join(filters), filters[0]

    def _on_save_clicked(self) -> None:
        if self._saving or not self._is_loaded or self._image is None or self.canvas is None:
            return
        default_ext = self._crop_default_extension()
        default_path = imaging.suggested_copy_path(self._source, "裁剪", default_ext)
        filters, selected_default = self._crop_save_filters()
        chosen, selected = self._ask_save_path(
            default_path, "保存裁剪副本", filters, selected_default
        )
        if chosen is None:
            return

        default_fmt = imaging.format_from_suffix(default_ext) or "png"

        def resolve_format(path: Path, selected_filter: str) -> str:
            fmt = imaging.format_from_suffix(path.suffix)
            if fmt is not None:
                return fmt
            return _format_from_filter(selected_filter) or default_fmt

        def save_callback(target: Path, fmt: str) -> Path:
            assert self._image is not None and self.canvas is not None
            cropped = imaging.crop_image(self._image, self.canvas.crop_box())
            return imaging.save_image(cropped, target, fmt=fmt, quality=95)

        self._execute_save(chosen, selected, resolve_format, save_callback)
