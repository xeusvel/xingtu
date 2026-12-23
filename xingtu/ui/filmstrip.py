"""Bottom filmstrip: the current folder as a horizontal row of thumbnails.

The strip is a compact custom-painted widget (about 88 px tall):

* thumbnails load asynchronously on a small QThreadPool through the same disk
  cache the gallery uses (``gallery._disk_cache_path`` and friends), so a
  thumbnail already rendered for the grid is shown instantly and PDF / PSD
  thumbnails never block the UI thread;
* the current item is outlined with ``theme.ACCENT``; hover uses the dark
  viewer tokens;
* clicking an item emits both :attr:`FilmstripWidget.activated` (index) and
  :attr:`FilmstripWidget.item_activated` (``MediaItem``).  The strip itself
  never changes the current index on click — the viewer owns that state and
  calls :meth:`set_current` so unsaved-rotation confirmation can veto a switch;
* the mouse wheel scrolls horizontally and the current item is kept visible
  automatically.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import (
    QObject,
    QPoint,
    QRect,
    QRectF,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QScrollBar, QSizePolicy, QWidget

from .. import animation, config, rendering
from ..media import MediaItem
from . import icons, theme
from .gallery import (
    THUMB_MAX_SIDE,
    _disk_cache_path,
    _path_key,
    _read_cached_thumbnail,
    _write_cached_thumbnail,
    pil_to_qimage,
)

try:  # Keep badge colours identical to the gallery's document badges.
    from .gallery import _doc_badge as _gallery_doc_badge
except Exception:  # pragma: no cover - gallery is allowed to rename its private helper
    _gallery_doc_badge = None

_DOC_KINDS = {
    "PDF": config.KIND_PDF,
    "PSD": config.KIND_PSD,
    "AI": config.KIND_AI,
}

#: Height of the whole strip, including the slim horizontal scrollbar.
STRIP_HEIGHT = 88
THUMB_SIZE = 60
GAP = 6
MARGIN = 14
TOP = 8
SCROLLBAR_HEIGHT = 8
SCROLLBAR_BOTTOM = 5

_ANIMATION_BADGES = {
    "GIF": "GIF",
    "APNG": "APNG",
    "WEBP": "动图",
}


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def badge_label_for(item: MediaItem) -> str:
    """Short badge text for *item* ("" means no badge).

    Documents always get their format label.  Images only get a badge when
    they are animated (GIF / APNG / animated WebP); the format is sniffed from
    the file header so this is cheap and can run in a worker thread.
    """

    if item.kind == config.KIND_PDF:
        return item.format_label or "PDF"
    if item.kind == config.KIND_PSD:
        return "PSD"
    if item.kind == config.KIND_AI:
        return "AI"
    if item.kind != config.KIND_IMAGE:
        return ""
    fmt = animation.sniff_animation_format(item.path)
    if not fmt:
        return ""
    return _ANIMATION_BADGES.get(fmt, "动图")


def _badge_palette(label: str) -> tuple[str, str]:
    kind = _DOC_KINDS.get(label)
    if kind is not None:
        if _gallery_doc_badge is not None:
            return _gallery_doc_badge(kind)
        return theme.ACCENT_SOFT, theme.ACCENT_TEXT
    return theme.ACCENT, theme.ACCENT_FG


def _scrollbar_qss() -> str:
    radius = SCROLLBAR_HEIGHT // 2
    return (
        "QScrollBar:horizontal { background: transparent; border: none; "
        f"height: {SCROLLBAR_HEIGHT}px; margin: 0px; padding: 0px; }}"
        "QScrollBar::handle:horizontal { "
        f"background: {theme.CANVAS_BORDER}; border-radius: {radius}px; "
        "min-width: 32px; }"
        "QScrollBar::handle:horizontal:hover { "
        f"background: {theme.CANVAS_MUTED}; }}"
        "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { "
        "width: 0px; height: 0px; border: none; background: transparent; }"
        "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { "
        "background: transparent; }"
    )


# ---------------------------------------------------------------------------
# Background thumbnail loading
# ---------------------------------------------------------------------------


class _FilmstripSignals(QObject):
    # generation, path key, QImage | None, error, badge label
    ready = Signal(int, str, object, str, str)


class _FilmstripThumbTask(QRunnable):
    """Decode / cache one thumbnail.  Owns no widgets; emits QImages only."""

    def __init__(
        self, generation: int, item: MediaItem, signals: _FilmstripSignals
    ) -> None:
        super().__init__()
        self.generation = generation
        self.item = item
        self.signals = signals
        self.key = _path_key(item.path)
        self.setAutoDelete(True)

    def run(self) -> None:
        badge = ""
        qimage: QImage | None = None
        error = ""
        try:
            badge = badge_label_for(self.item)
        except Exception:  # noqa: BLE001 - a badge must never break a thumbnail
            badge = ""
        try:
            cache_path = _disk_cache_path(self.item)
            image = _read_cached_thumbnail(cache_path)
            if image is None:
                image = rendering.render_thumbnail(
                    self.item.path, self.item.kind, max_side=THUMB_MAX_SIDE
                )
                _write_cached_thumbnail(cache_path, image)
            qimage = pil_to_qimage(image)
            if qimage.isNull():
                raise rendering.MediaRenderError("无法生成这个文件的预览。")
        except Exception as exc:  # noqa: BLE001 - one bad file must not break the strip
            qimage = None
            error = str(exc).strip() or "无法生成预览。"
        try:
            self.signals.ready.emit(
                self.generation, self.key, qimage, error, badge
            )
        except RuntimeError:
            # The strip was destroyed while this job was still running.
            pass


# ---------------------------------------------------------------------------
# Widget
# ---------------------------------------------------------------------------


class FilmstripWidget(QWidget):
    """Horizontal strip of async thumbnails for the current folder."""

    activated = Signal(int)  # index of the clicked item
    item_activated = Signal(object)  # clicked MediaItem

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("filmstrip")
        self.setFixedHeight(STRIP_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName("当前文件夹缩略图条")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        self._items: list[MediaItem] = []
        self._current = -1
        self._hover = -1
        self._pressed = -1
        self._thumbs: dict[str, QPixmap] = {}
        self._errors: dict[str, str] = {}
        self._badges: dict[str, str] = {}
        self._in_flight: set[str] = set()
        self._generation = 0
        self._scroll = 0

        self._signals = _FilmstripSignals(self)
        self._signals.ready.connect(
            self._on_ready, Qt.ConnectionType.QueuedConnection
        )
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)

        self._hscroll = QScrollBar(Qt.Orientation.Horizontal, self)
        self._hscroll.setObjectName("filmstripScroll")
        self._hscroll.setSingleStep(THUMB_SIZE + GAP)
        self._hscroll.setFixedHeight(SCROLLBAR_HEIGHT)
        self._hscroll.setStyleSheet(_scrollbar_qss())
        self._hscroll.setCursor(Qt.CursorShape.ArrowCursor)
        self._hscroll.valueChanged.connect(self._on_scroll_value)
        self._hscroll.hide()

        self._visible_timer = QTimer(self)
        self._visible_timer.setSingleShot(True)
        self._visible_timer.setInterval(0)
        self._visible_timer.timeout.connect(self._request_visible)

    # -- public API ---------------------------------------------------------
    def set_items(self, items: list[MediaItem], current_index: int = 0) -> None:
        """Replace the strip contents (no I/O happens on the UI thread)."""

        self._generation += 1
        self._pool.clear()
        self._in_flight.clear()
        self._visible_timer.stop()
        self._items = list(items)
        self._thumbs.clear()
        self._errors.clear()
        self._badges.clear()
        self._hover = -1
        self._pressed = -1
        count = len(self._items)
        if count:
            try:
                index = int(current_index)
            except (TypeError, ValueError):
                index = 0
            self._current = max(0, min(index, count - 1))
        else:
            self._current = -1
        self._scroll = 0
        self._refresh_scroll_geometry()
        if self._current >= 0:
            self.ensure_visible(self._current, center=True)
        self._schedule_visible()
        self.update()

    def set_current(self, index: int) -> None:
        """Highlight *index* and scroll it into view (does not emit signals)."""

        count = len(self._items)
        if count == 0:
            changed = self._current != -1
            self._current = -1
            if changed:
                self.update()
            return
        try:
            index = int(index)
        except (TypeError, ValueError):
            return
        index = max(0, min(index, count - 1))
        changed = index != self._current
        self._current = index
        self.ensure_visible(index, center=False)
        self._schedule_visible()
        if changed:
            self.update()

    def current_index(self) -> int:
        return self._current

    def items(self) -> list[MediaItem]:
        return list(self._items)

    def count(self) -> int:
        return len(self._items)

    def is_empty(self) -> bool:
        return not self._items

    def shutdown(self) -> None:
        """Stop background work and drop pixmaps (called when the viewer dies)."""

        self._generation += 1
        self._pool.clear()
        self._visible_timer.stop()
        self._in_flight.clear()
        self._thumbs.clear()
        self._errors.clear()
        self._badges.clear()
        self._items = []
        self._current = -1
        self._hover = -1
        self._pressed = -1
        self._scroll = 0
        self._hscroll.blockSignals(True)
        self._hscroll.setRange(0, 0)
        self._hscroll.setValue(0)
        self._hscroll.blockSignals(False)
        self._hscroll.hide()
        self.update()

    def wait_for_idle(self, timeout_ms: int = 3000) -> bool:
        """Block until queued/running thumbnail jobs finish (tests / teardown)."""

        return bool(self._pool.waitForDone(int(timeout_ms)))

    def ensure_visible(self, index: int, center: bool = False) -> None:
        """Scroll so item *index* is fully inside the viewport."""

        if not (0 <= index < len(self._items)):
            return
        content = self._content_width()
        view_w = max(1, self.width())
        max_scroll = max(0, content - view_w)
        x = self._content_x(index)
        if center:
            target = x + THUMB_SIZE / 2.0 - view_w / 2.0
        else:
            left = self._scroll
            right = left + view_w
            if x < left:
                target = x - MARGIN
            elif x + THUMB_SIZE > right:
                target = x + THUMB_SIZE - view_w + MARGIN
            else:
                target = self._scroll
        target = int(round(max(0.0, min(float(max_scroll), target))))
        self._set_scroll(target, update=True)

    def item_rect(self, index: int) -> QRect:
        """Visual rectangle of item *index* in widget coordinates."""

        x = int(round(self._content_x(index) - self._scroll))
        return QRect(x, TOP, THUMB_SIZE, THUMB_SIZE)

    def index_at(self, position: QPoint) -> int:
        for index in range(len(self._items)):
            if self.item_rect(index).contains(position):
                return index
        return -1

    def scroll_value(self) -> int:
        return int(self._scroll)

    def scroll_maximum(self) -> int:
        return int(self._hscroll.maximum())

    # -- geometry helpers ---------------------------------------------------
    def _pitch(self) -> int:
        return THUMB_SIZE + GAP

    def _content_width(self) -> int:
        count = len(self._items)
        if count <= 0:
            return MARGIN * 2
        return MARGIN * 2 + count * THUMB_SIZE + (count - 1) * GAP

    def _content_x(self, index: int) -> int:
        return MARGIN + index * self._pitch()

    def _key(self, index: int) -> str:
        return _path_key(self._items[index].path)

    def _set_scroll(self, value: int, *, update: bool = False) -> None:
        max_scroll = max(0, self._content_width() - max(1, self.width()))
        value = max(0, min(int(value), max_scroll))
        self._scroll = value
        if self._hscroll.value() != value:
            self._hscroll.blockSignals(True)
            self._hscroll.setValue(value)
            self._hscroll.blockSignals(False)
        if update:
            self._schedule_visible()
            self.update()

    def _refresh_scroll_geometry(self) -> None:
        max_scroll = max(0, self._content_width() - max(1, self.width()))
        self._hscroll.blockSignals(True)
        self._hscroll.setRange(0, max_scroll)
        self._hscroll.setPageStep(max(1, self.width()))
        self._hscroll.setSingleStep(self._pitch())
        self._hscroll.setGeometry(
            MARGIN,
            STRIP_HEIGHT - SCROLLBAR_HEIGHT - SCROLLBAR_BOTTOM,
            max(1, self.width() - 2 * MARGIN),
            SCROLLBAR_HEIGHT,
        )
        self._scroll = max(0, min(self._scroll, max_scroll))
        self._hscroll.setValue(self._scroll)
        self._hscroll.setVisible(max_scroll > 0)
        self._hscroll.blockSignals(False)

    def _on_scroll_value(self, value: int) -> None:
        self._scroll = int(value)
        self._schedule_visible()
        self.update()

    # -- async loading ------------------------------------------------------
    def _schedule_visible(self) -> None:
        if self._items and not self._visible_timer.isActive():
            self._visible_timer.start()

    def _request_visible(self) -> None:
        if not self._items:
            return
        width = max(1, self.width())
        left = self._scroll - self._pitch()
        right = self._scroll + width + self._pitch()
        for index in range(len(self._items)):
            x = self._content_x(index)
            if x + THUMB_SIZE < left:
                continue
            if x > right:
                break
            self._request_item(index)

    def _request_item(self, index: int) -> None:
        if not (0 <= index < len(self._items)):
            return
        key = self._key(index)
        if (
            key in self._thumbs
            or key in self._errors
            or key in self._in_flight
        ):
            return
        self._in_flight.add(key)
        self._pool.start(
            _FilmstripThumbTask(self._generation, self._items[index], self._signals)
        )

    def _on_ready(
        self, generation: int, key: str, qimage: object, error: str, badge: str
    ) -> None:
        if generation != self._generation:
            return
        self._in_flight.discard(key)
        if badge:
            self._badges[key] = badge
        if isinstance(qimage, QImage) and not qimage.isNull():
            self._thumbs[key] = QPixmap.fromImage(qimage)
            self._errors.pop(key, None)
        else:
            self._thumbs.pop(key, None)
            self._errors[key] = error or "无法生成预览。"
        self.update()

    # -- painting -----------------------------------------------------------
    def _paint_badge(
        self, painter: QPainter, label: str, rect: QRect
    ) -> None:
        font = theme.make_font(9, 700)
        metrics = QFontMetrics(font)
        text_w = metrics.horizontalAdvance(label)
        badge_w = text_w + 10
        badge_h = 16
        badge = QRectF(rect.left() + 4, rect.top() + 4, badge_w, badge_h)
        background, foreground = _badge_palette(label)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(background))
        painter.drawRoundedRect(badge, 5, 5)
        painter.setPen(QColor(foreground))
        painter.setFont(font)
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)
        painter.restore()

    def _paint_item(self, painter: QPainter, index: int, rect: QRect) -> None:
        is_current = index == self._current
        is_hovered = index == self._hover and not is_current
        slot = QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if is_current:
            painter.setPen(QPen(QColor(theme.ACCENT), 2.0))
            painter.setBrush(QColor(theme.CANVAS_ELEVATED))
            painter.drawRoundedRect(slot, 10, 10)
        elif is_hovered:
            painter.setPen(QPen(QColor(theme.CANVAS_BORDER), 1.0))
            painter.setBrush(QColor(theme.CANVAS_HOVER))
            painter.drawRoundedRect(slot, 10, 10)
        else:
            painter.setPen(QPen(QColor(theme.CANVAS_BORDER), 1.0))
            painter.setBrush(QColor(theme.CANVAS_BAR))
            painter.drawRoundedRect(slot, 10, 10)

        inset = 5.0 if is_current else 4.0
        inner = slot.adjusted(inset, inset, -inset, -inset)
        clip = QPainterPath()
        clip.addRoundedRect(inner, 6, 6)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(inner, QColor(theme.CANVAS))

        key = self._key(index)
        pixmap = self._thumbs.get(key)
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            scaled = pixmap.size().scaled(
                inner.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio
            )
            target = QRectF(
                inner.center().x() - scaled.width() / 2.0,
                inner.center().y() - scaled.height() / 2.0,
                float(scaled.width()),
                float(scaled.height()),
            )
            painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
        elif key in self._errors:
            glyph = icons.pixmap("warning", theme.CANVAS_DIM, 20)
            painter.drawPixmap(
                QPoint(
                    int(inner.center().x() - glyph.width() / 2),
                    int(inner.center().y() - glyph.height() / 2),
                ),
                glyph,
            )
        else:
            glyph = icons.pixmap("image", theme.CANVAS_DIM, 22)
            painter.drawPixmap(
                QPoint(
                    int(inner.center().x() - glyph.width() / 2),
                    int(inner.center().y() - glyph.height() / 2),
                ),
                glyph,
            )
        painter.restore()

        badge = self._badges.get(key, "")
        if badge:
            self._paint_badge(painter, badge, rect)
        painter.restore()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.CANVAS))
        # A hairline separates the strip from the image canvas above it.
        divider = QColor(theme.CANVAS_BORDER)
        divider.setAlpha(120)
        painter.setPen(QPen(divider, 1))
        painter.drawLine(0, 0, self.width(), 0)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        for index in range(len(self._items)):
            rect = self.item_rect(index)
            if rect.right() < 0 or rect.left() > self.width():
                continue
            self._paint_item(painter, index, rect)
        painter.end()

    # -- events -------------------------------------------------------------
    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._refresh_scroll_geometry()
        if 0 <= self._current < len(self._items):
            self.ensure_visible(self._current, center=False)
        self._schedule_visible()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._refresh_scroll_geometry()
        if 0 <= self._current < len(self._items):
            self.ensure_visible(self._current, center=False)
        self._schedule_visible()

    def wheelEvent(self, event):  # noqa: N802
        max_scroll = self._hscroll.maximum()
        if max_scroll <= 0:
            event.accept()
            return
        angle = event.angleDelta()
        delta_x, delta_y = angle.x(), angle.y()
        if delta_x == 0 and delta_y == 0:
            pixel = event.pixelDelta()
            target = self._scroll - pixel.y()
        else:
            primary = delta_x if delta_x != 0 else delta_y
            steps = primary / 120.0
            target = self._scroll - int(round(steps * self._pitch() * 2))
        self._hscroll.setValue(max(0, min(max_scroll, int(target))))
        event.accept()

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            index = self.index_at(event.position().toPoint())
            self._pressed = index
            if index >= 0:
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._pressed >= 0:
            index = self.index_at(event.position().toPoint())
            pressed = self._pressed
            self._pressed = -1
            if index == pressed and 0 <= index < len(self._items):
                self.activated.emit(index)
                self.item_activated.emit(self._items[index])
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        index = self.index_at(event.position().toPoint())
        if index != self._hover:
            self._hover = index
            if index >= 0:
                item = self._items[index]
                self.setToolTip(f"{item.name} · {item.format_label}")
            else:
                self.setToolTip("")
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        if self._hover != -1:
            self._hover = -1
            self.setToolTip("")
            self.update()
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(640, STRIP_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, STRIP_HEIGHT)
