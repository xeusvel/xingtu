"""Thumbnail gallery: list model, painted cards, async loader and disk cache."""

from __future__ import annotations

import hashlib
import os
import threading
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

from PIL import Image
from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPoint,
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
    QFont,
    QFontMetrics,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QListView,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from .. import config, rendering
from ..media import MediaItem
from . import icons, theme

CACHE_VERSION = "qm-thumb-v3"
THUMB_MAX_SIDE = 480
TARGET_TILE = 204
GRID_GAP = 14
MIN_TILE = 150
MIN_COLUMNS_WIDTH = 300
MEMORY_LIMIT = 320


def _path_key(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _cache_key(item: MediaItem) -> str:
    return (
        f"{str(item.path).casefold()}|{item.size}|{int(item.mtime * 1000)}"
        f"|{THUMB_MAX_SIDE}|{CACHE_VERSION}"
    )


def _disk_cache_path(item: MediaItem) -> Path:
    digest = hashlib.sha1(_cache_key(item).encode("utf-8")).hexdigest()
    return config.thumbnail_cache_dir() / digest[:2] / f"{digest}.webp"


def pil_to_qimage(image: Image.Image) -> QImage:
    """Convert a Pillow image into a deep-owned QImage safe to move across threads."""

    if image.mode not in ("RGB", "RGBA"):
        alpha = image.mode in ("LA", "PA") or "transparency" in image.info
        image = image.convert("RGBA" if alpha else "RGB")
    if image.mode == "RGBA":
        raw = image.tobytes("raw", "RGBA")
        fmt = QImage.Format.Format_RGBA8888
        bpp = 4
    else:
        raw = image.tobytes("raw", "RGB")
        fmt = QImage.Format.Format_RGB888
        bpp = 3
    result = QImage(raw, image.width, image.height, image.width * bpp, fmt)
    return result.copy()


def _read_cached_thumbnail(path: Path) -> Image.Image | None:
    try:
        with Image.open(path) as image:
            image.load()
            return image.copy()
    except Exception:  # noqa: BLE001 - a broken cache entry is simply ignored
        return None


def _write_cached_thumbnail(path: Path, image: Image.Image) -> None:
    temp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        image.save(temp, format="WEBP", quality=88, method=3)
        os.replace(temp, path)
    except Exception:  # noqa: BLE001 - cache failure must never hide the image
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


class _ThumbSignals(QObject):
    ready = Signal(int, str, object, str)  # generation, path key, QImage | None, error


class _ThumbTask(QRunnable):
    """Background thumbnail job. It owns no widgets and only emits QImages."""

    def __init__(
        self, generation: int, item: MediaItem, signals: _ThumbSignals
    ) -> None:
        super().__init__()
        self.generation = generation
        self.item = item
        self.signals = signals
        self.key = _path_key(item.path)

    def run(self) -> None:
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
            self.signals.ready.emit(self.generation, self.key, qimage, "")
        except Exception as exc:  # noqa: BLE001 - one bad file must not break the grid
            message = str(exc).strip() or "无法生成预览。"
            self.signals.ready.emit(self.generation, self.key, None, message)


class MediaListModel(QAbstractListModel):
    ItemRole = int(Qt.ItemDataRole.UserRole) + 1
    ThumbRole = int(Qt.ItemDataRole.UserRole) + 2
    StateRole = int(Qt.ItemDataRole.UserRole) + 3
    ErrorRole = int(Qt.ItemDataRole.UserRole) + 4

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._items: list[MediaItem] = []
        self._thumbs: dict[str, QPixmap] = {}
        self._states: dict[str, str] = {}
        self._errors: dict[str, str] = {}

    # -- Qt model interface -------------------------------------------------
    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        item = self._items[index.row()]
        key = _path_key(item.path)
        if role == Qt.ItemDataRole.DisplayRole:
            return item.name
        if role == self.ItemRole:
            return item
        if role == self.ThumbRole:
            return self._thumbs.get(key)
        if role == self.StateRole:
            return self._states.get(key, "none")
        if role == self.ErrorRole:
            return self._errors.get(key, "")
        if role == Qt.ItemDataRole.ToolTipRole:
            lines = [item.name, f"{item.kind_label} · {item.size_label}", str(item.path)]
            error = self._errors.get(key, "")
            if error:
                lines.append(error)
            return "\n".join(lines)
        if role == Qt.ItemDataRole.AccessibleTextRole:
            return f"{item.name}，{item.kind_label}，{item.size_label}"
        return None

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    # -- convenience --------------------------------------------------------
    def reset_items(self, items: list[MediaItem]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self._thumbs.clear()
        self._states.clear()
        self._errors.clear()
        self.endResetModel()

    def items(self) -> list[MediaItem]:
        return list(self._items)

    def item(self, row: int) -> MediaItem | None:
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def find_row(self, path: str | os.PathLike[str]) -> int:
        wanted = _path_key(path)
        for row, item in enumerate(self._items):
            if _path_key(item.path) == wanted:
                return row
        return -1

    def state_for_path(self, key: str) -> str:
        return self._states.get(key, "none")

    def set_state(self, key: str, state: str) -> None:
        if self._states.get(key) == state:
            return
        row = self.find_row(key)
        if row < 0:
            return
        self._states[key] = state
        index = self.index(row)
        self.dataChanged.emit(
            index, index, [self.StateRole, Qt.ItemDataRole.ToolTipRole]
        )

    def set_thumbnail(
        self, key: str, pixmap: QPixmap | None, state: str, error: str = ""
    ) -> None:
        row = self.find_row(key)
        if row < 0:
            return
        if pixmap is not None:
            self._thumbs[key] = pixmap
            self._errors.pop(key, None)
        else:
            self._thumbs.pop(key, None)
        self._states[key] = state
        if error:
            self._errors[key] = error
        index = self.index(row)
        self.dataChanged.emit(
            index,
            index,
            [
                self.ThumbRole,
                self.StateRole,
                self.ErrorRole,
                Qt.ItemDataRole.ToolTipRole,
            ],
        )


class ThumbnailController(QObject):
    """Runs thumbnail rendering off the UI thread; results land on the GUI thread."""

    def __init__(self, model: MediaListModel, parent: QObject | None = None):
        super().__init__(parent)
        self.model = model
        self.signals = _ThumbSignals(self)
        self.signals.ready.connect(
            self._on_ready, Qt.ConnectionType.QueuedConnection
        )
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)
        self.generation = 0
        self._in_flight: set[str] = set()

    def reset(self) -> None:
        self.generation += 1
        self.pool.clear()
        self._in_flight.clear()

    def request(self, item: MediaItem | None) -> None:
        if item is None:
            return
        key = _path_key(item.path)
        state = self.model.state_for_path(key)
        if state in ("loading", "ready", "error") or key in self._in_flight:
            return
        self._in_flight.add(key)
        self.model.set_state(key, "loading")
        self.pool.start(_ThumbTask(self.generation, item, self.signals))

    def _on_ready(
        self, generation: int, key: str, qimage: object, error: str
    ) -> None:
        if generation != self.generation:
            return
        self._in_flight.discard(key)
        if isinstance(qimage, QImage) and not qimage.isNull():
            pixmap = QPixmap.fromImage(qimage)
            self.model.set_thumbnail(key, pixmap, "ready")
        else:
            self.model.set_thumbnail(key, None, "error", error or "无法生成预览。")


@lru_cache(maxsize=2)
def _checker_brush(dark: bool = False) -> QPixmap:
    square = 15
    pixmap = QPixmap(square * 2, square * 2)
    pixmap.fill(QColor(theme.THUMB_BG_ALT if dark else theme.THUMB_BG))
    painter = QPainter(pixmap)
    painter.fillRect(
        0, 0, square, square, QColor(theme.THUMB_BG if dark else theme.THUMB_BG_ALT)
    )
    painter.fillRect(
        square,
        square,
        square,
        square,
        QColor(theme.THUMB_BG if dark else theme.THUMB_BG_ALT),
    )
    painter.end()
    return pixmap


def _doc_badge(kind: str) -> tuple[str, str]:
    if kind == config.KIND_PDF:
        return theme.BADGE_PDF_BG, theme.BADGE_PDF_FG
    if kind == config.KIND_PSD:
        return theme.BADGE_PSD_BG, theme.BADGE_PSD_FG
    if kind == config.KIND_AI:
        return theme.BADGE_AI_BG, theme.BADGE_AI_FG
    return theme.ACCENT_SOFT, theme.ACCENT_TEXT


class GalleryDelegate(QStyledItemDelegate):
    """Paints a soft white card with a full (un-cropped) thumbnail and metadata."""

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:  # noqa: N802
        del index
        view = option.widget
        if view is not None:
            grid = view.gridSize()
            if grid.isValid() and grid.width() > 0 and grid.height() > 0:
                return grid
        return QSize(TARGET_TILE + GRID_GAP, TARGET_TILE + 47 + GRID_GAP)

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex
    ) -> None:
        item = index.data(MediaListModel.ItemRole)
        if not isinstance(item, MediaItem):
            return
        view = option.widget
        if hasattr(view, "note_row_painted"):
            view.note_row_painted(index.row())
        hovered = int(getattr(view, "hovered_row", -1)) == index.row()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(option.rect).adjusted(
            GRID_GAP / 2, GRID_GAP / 2, -GRID_GAP / 2, -GRID_GAP / 2
        )

        # A barely-there drop shadow keeps the cards from feeling pasted flat.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 38 if theme.is_dark() else 12))
        painter.drawRoundedRect(rect.translated(0, 1.5), 17, 17)

        if selected:
            background = QColor(theme.CARD)
            border = QColor(theme.ACCENT)
            border_width = 2.0
        elif hovered:
            background = QColor(theme.CARD)
            border = QColor(theme.THUMB_BORDER_HOVER)
            border_width = 1.5
        else:
            background = QColor(theme.CARD)
            border = QColor(theme.THUMB_BORDER)
            border_width = 1.0
        painter.setBrush(background)
        painter.setPen(QPen(border, border_width))
        painter.drawRoundedRect(rect.adjusted(0.8, 0.8, -0.8, -0.8), 16, 16)

        pad = 8.0
        thumb_w = rect.width() - pad * 2
        thumb = QRectF(rect.left() + pad, rect.top() + pad, thumb_w, thumb_w)

        state = index.data(MediaListModel.StateRole) or "none"
        pixmap = index.data(MediaListModel.ThumbRole)
        is_ready = isinstance(pixmap, QPixmap) and not pixmap.isNull() and state == "ready"

        clip = QPainterPath()
        clip.addRoundedRect(thumb, 11, 11)
        painter.save()
        painter.setClipPath(clip)
        if is_ready and pixmap.hasAlphaChannel():
            painter.fillRect(thumb, _checker_brush(theme.is_dark()))
        elif item.kind == config.KIND_IMAGE:
            painter.fillRect(thumb, QColor(theme.THUMB_BG))
        else:
            painter.fillRect(thumb, QColor(theme.THUMB_BG_ALT))

        if is_ready:
            target = thumb.adjusted(7, 7, -7, -7)
            scaled = pixmap.size().scaled(
                target.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio
            )
            x = target.center().x() - scaled.width() / 2.0
            y = target.center().y() - scaled.height() / 2.0
            painter.drawPixmap(
                QRectF(x, y, scaled.width(), scaled.height()),
                pixmap,
                QRectF(pixmap.rect()),
            )
        else:
            # Loading placeholder or a restrained error glyph.
            if state == "error":
                glyph = icons.pixmap("warning", theme.THUMB_ICON_MUTED, 26)
                glyph_rect = QRectF(
                    thumb.center().x() - 13, thumb.center().y() - 25, 26, 26
                )
                painter.drawPixmap(glyph_rect.topLeft(), glyph)
                painter.setPen(QColor(theme.TEXT_3))
                painter.setFont(theme.make_font(11, 400))
                painter.drawText(
                    QRectF(thumb.left(), thumb.center().y() + 3, thumb.width(), 20),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    "无法预览",
                )
            else:
                glyph = icons.pixmap("image", theme.THUMB_ICON_FAINT, 32)
                painter.drawPixmap(
                    QPoint(
                        int(thumb.center().x() - 16), int(thumb.center().y() - 16)
                    ),
                    glyph,
                )
        painter.restore()

        # Format badge for documents (images stay clean; the meta line names the format).
        if item.kind in (config.KIND_PDF, config.KIND_PSD, config.KIND_AI):
            badge_bg, badge_fg = _doc_badge(item.kind)
            badge_font = theme.make_font(10, 700)
            metrics = QFontMetrics(badge_font)
            label = item.format_label
            badge_w = metrics.horizontalAdvance(label) + 14
            badge = QRectF(thumb.left() + 8, thumb.top() + 8, badge_w, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(badge_bg))
            painter.drawRoundedRect(badge, 7, 7)
            painter.setPen(QColor(badge_fg))
            painter.setFont(badge_font)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)

        # Selection / hover affordance.
        if selected or hovered:
            center = QPoint(int(thumb.right() - 19), int(thumb.top() + 19))
            if selected:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(theme.ACCENT))
                painter.drawEllipse(center, 10, 10)
                check = icons.pixmap("check", theme.ACCENT_FG, 12)
                painter.drawPixmap(center.x() - 6, center.y() - 6, check)
            else:
                painter.setPen(QPen(QColor(theme.BORDER_STRONG), 1.2))
                hover_disc = QColor(theme.CARD)
                hover_disc.setAlpha(225)
                painter.setBrush(hover_disc)
                painter.drawEllipse(center, 9.5, 9.5)

        # Name + meta.
        text_left = rect.left() + 9
        text_width = rect.width() - 18
        name_font = theme.make_font(13, 600 if selected else 500)
        name_metrics = QFontMetrics(name_font)
        name = name_metrics.elidedText(
            item.name, Qt.TextElideMode.ElideMiddle, max(20, int(text_width))
        )
        name_rect = QRectF(text_left, thumb.bottom() + 10, text_width, 19)
        painter.setFont(name_font)
        painter.setPen(QColor(theme.ACCENT_TEXT if selected else theme.TEXT))
        painter.drawText(
            name_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            name,
        )

        meta_font = theme.make_font(12, 400)
        meta = (
            f"{item.format_label} · {item.size_label}"
            if item.kind == config.KIND_IMAGE
            else item.size_label
        )
        meta_rect = QRectF(text_left, name_rect.bottom() + 1, text_width, 17)
        painter.setFont(meta_font)
        painter.setPen(
            QColor(theme.ACCENT_TEXT if selected else theme.TEXT_3)
        )
        painter.drawText(
            meta_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            meta,
        )
        painter.restore()


class GalleryView(QListView):
    """Folder contents as a responsive, keyboard-friendly card grid."""

    item_activated = Signal(object)  # MediaItem
    selection_changed = Signal()
    batch_requested = Signal(list)  # list[MediaItem]
    reveal_requested = Signal(object)  # MediaItem
    toast_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = MediaListModel(self)
        self.setModel(self._model)
        self._delegate = GalleryDelegate(self)
        self.setItemDelegate(self._delegate)
        self._controller = ThumbnailController(self._model, self)
        self.hovered_row = -1
        self._pending_rows: set[int] = set()
        self._pending_timer = QTimer(self)
        self._pending_timer.setSingleShot(True)
        self._pending_timer.setInterval(0)
        self._pending_timer.timeout.connect(self._flush_pending)
        self._visible_timer = QTimer(self)
        self._visible_timer.setSingleShot(True)
        self._visible_timer.setInterval(35)
        self._visible_timer.timeout.connect(self._request_visible)

        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setLayoutMode(QListView.LayoutMode.Batched)
        self.setBatchSize(120)
        self.setSpacing(0)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.setAcceptDrops(False)
        self.setStyleSheet(
            "QListView { background: transparent; border: none; outline: 0; }"
        )
        self.setViewportMargins(24, 8, 24, 24)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.verticalScrollBar().valueChanged.connect(self._schedule_visible)
        self.doubleClicked.connect(self._on_double_clicked)

    # -- public API ---------------------------------------------------------
    def set_items(self, items: list[MediaItem]) -> None:
        self._pending_rows.clear()
        self.hovered_row = -1
        self._controller.reset()
        self._model.reset_items(items)
        self._pending_timer.stop()
        self._visible_timer.stop()
        self.verticalScrollBar().setValue(0)
        self._schedule_visible()
        self.selection_changed.emit()

    def items(self) -> list[MediaItem]:
        return self._model.items()

    def selected_items(self) -> list[MediaItem]:
        rows = sorted({index.row() for index in self.selectionModel().selectedIndexes()})
        return [item for row in rows if (item := self._model.item(row)) is not None]

    def current_item(self) -> MediaItem | None:
        index = self.currentIndex()
        if index.isValid():
            return self._model.item(index.row())
        return None

    def select_path(self, path: str | os.PathLike[str]) -> bool:
        row = self._model.find_row(path)
        if row < 0:
            return False
        index = self._model.index(row)
        self.clearSelection()
        self.setCurrentIndex(index)
        self.selectionModel().select(
            index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        return True

    def select_all(self) -> None:
        self.selectAll()

    # -- painting / geometry helpers ---------------------------------------
    def note_row_painted(self, row: int) -> None:
        if row < 0:
            return
        self._pending_rows.add(row)
        if not self._pending_timer.isActive():
            self._pending_timer.start()

    def _flush_pending(self) -> None:
        rows = sorted(self._pending_rows)
        self._pending_rows.clear()
        for row in rows:
            self._controller.request(self._model.item(row))

    def _schedule_visible(self) -> None:
        if not self._visible_timer.isActive():
            self._visible_timer.start()

    def _request_visible(self) -> None:
        viewport_rect = self.viewport().rect().adjusted(0, -120, 0, 120)
        for row in range(self._model.rowCount()):
            index = self._model.index(row)
            rect = self.visualRect(index)
            if rect.isValid() and rect.intersects(viewport_rect):
                self._controller.request(self._model.item(row))

    def _update_grid(self) -> None:
        # QListView reserves room for a classic scrollbar when deciding where
        # rows wrap, even if the scrollbar is currently hidden. Match that so a
        # four-column row does not unexpectedly turn into three columns.
        scrollbar_reserve = max(0, self.verticalScrollBar().sizeHint().width()) + 2
        avail = max(MIN_COLUMNS_WIDTH, self.viewport().width() - scrollbar_reserve)
        columns = max(1, (avail + GRID_GAP) // (TARGET_TILE + GRID_GAP))
        cell_w = max(MIN_TILE, (avail - columns * GRID_GAP) // columns)
        cell_h = cell_w + 47
        grid = QSize(cell_w + GRID_GAP, cell_h + GRID_GAP)
        if grid != self.gridSize():
            self.setGridSize(grid)
            self.scheduleDelayedItemsLayout()
            self._schedule_visible()

    # -- events -------------------------------------------------------------
    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._update_grid()

    def viewportEvent(self, event):  # noqa: N802
        result = super().viewportEvent(event)
        if event.type() == QEvent.Type.Resize:
            self._update_grid()
        return result

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._update_grid()
        self._schedule_visible()

    def scrollContentsBy(self, dx: int, dy: int):  # noqa: N802
        super().scrollContentsBy(dx, dy)
        self._schedule_visible()

    def mouseMoveEvent(self, event):  # noqa: N802
        index = self.indexAt(event.position().toPoint())
        row = index.row() if index.isValid() else -1
        if row != self.hovered_row:
            self.hovered_row = row
            self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        if self.hovered_row != -1:
            self.hovered_row = -1
            self.viewport().update()
        super().leaveEvent(event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            item = self.current_item()
            if item is not None:
                self.item_activated.emit(item)
                event.accept()
                return
        super().keyPressEvent(event)

    def _on_double_clicked(self, index: QModelIndex) -> None:
        item = self._model.item(index.row())
        if item is not None:
            self.item_activated.emit(item)

    def _on_selection_changed(self, *args) -> None:  # noqa: ANN002
        self.selection_changed.emit()
        self.viewport().update()

    # -- context menu -------------------------------------------------------
    def _show_context_menu(self, pos: QPoint) -> None:
        index = self.indexAt(pos)
        if not index.isValid():
            return
        if not self.selectionModel().isSelected(index):
            self.clearSelection()
            self.setCurrentIndex(index)
            self.selectionModel().select(
                index,
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )
        item = self._model.item(index.row())
        if item is None:
            return

        menu = QMenu(self)
        open_action = menu.addAction(icons.icon("image", theme.TEXT_2, 17), "打开")
        reveal_action = menu.addAction(
            icons.icon("folder-open", theme.TEXT_2, 17), "在资源管理器中显示"
        )
        copy_action = menu.addAction(
            icons.icon("page", theme.TEXT_2, 17), "复制文件路径"
        )
        external_action = menu.addAction(
            icons.icon("external", theme.TEXT_2, 17), "用默认程序打开"
        )
        menu.addSeparator()
        selected = self.selected_items()
        count = len(selected)
        batch_label = (
            f"批量处理所选的 {count} 项…" if count > 1 else "批量处理…"
        )
        batch_action = menu.addAction(
            icons.icon("sliders", theme.TEXT_2, 17), batch_label
        )
        chosen = menu.exec(self.viewport().mapToGlobal(pos))
        if chosen is open_action:
            self.item_activated.emit(item)
        elif chosen is reveal_action:
            self.reveal_requested.emit(item)
        elif chosen is copy_action:
            QGuiApplication.clipboard().setText(str(item.path))
            self.toast_requested.emit("已复制文件路径")
        elif chosen is external_action:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(item.path))):
                self.toast_requested.emit("无法用默认程序打开这个文件")
        elif chosen is batch_action:
            self.batch_requested.emit(self.selected_items())
