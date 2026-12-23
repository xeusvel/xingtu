"""Reusable small Qt widgets shared by the main window and dialogs."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons, theme


def set_variant(widget: QWidget, variant: str) -> None:
    widget.setProperty("variant", variant)
    theme.repolish(widget)


def _button_icon_colors(variant: str) -> tuple[str, str]:
    if variant in ("primary", "dark-accent"):
        return theme.ACCENT_FG, theme.ACCENT_FG
    if variant == "subtle":
        return theme.ACCENT_TEXT, theme.ACCENT
    if variant == "danger":
        return theme.DANGER, theme.DANGER
    if variant in ("dark", "dark-soft"):
        return theme.CANVAS_TEXT, "#FFFFFF"
    if variant == "ghost":
        return theme.TEXT_2, theme.TEXT
    if variant == "nav":
        return theme.TEXT_2, theme.TEXT
    return theme.TEXT_2, theme.TEXT


def make_button(
    text: str = "",
    variant: str = "secondary",
    icon_name: str | None = None,
    parent: QWidget | None = None,
    *,
    height: int = 36,
    icon_size: int = 17,
    min_width: int | None = None,
    checkable: bool = False,
    tooltip: str | None = None,
    object_name: str | None = None,
    icon_color: str | None = None,
    active_icon_color: str | None = None,
    radius: int | None = None,
) -> QPushButton:
    """Create a styled text button.

    Variants: primary, secondary, ghost, subtle, danger, chip, dark, dark-soft,
    dark-accent. Pass an empty text and ``icon_name`` for an icon-sized pill.
    """

    button = QPushButton(text, parent)
    button.setProperty("variant", variant)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFixedHeight(height)
    if min_width is not None:
        button.setMinimumWidth(min_width)
    if object_name:
        button.setObjectName(object_name)
    if checkable:
        button.setCheckable(True)
    if tooltip:
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
    if icon_name:
        default_color, default_active = _button_icon_colors(variant)
        color = icon_color or default_color
        active = active_icon_color or default_active
        button.setIcon(icons.icon(icon_name, color, icon_size, active_color=active))
        button.setIconSize(QSize(icon_size, icon_size))
        if not text and min_width is None:
            button.setFixedWidth(height)
            button.setStyleSheet("padding: 0px;")
    if radius is not None:
        button.setStyleSheet(f"border-radius: {radius}px;")
    button.setAutoDefault(False)
    button.setDefault(False)
    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    return button


def make_tool_button(
    icon_name: str,
    tooltip: str = "",
    *,
    variant: str = "ghost",
    size: int = 36,
    icon_size: int = 20,
    parent: QWidget | None = None,
    checkable: bool = False,
    object_name: str | None = None,
    icon_color: str | None = None,
    active_icon_color: str | None = None,
    icon_disabled_color: str | None = None,
) -> QToolButton:
    """Compact square icon button with a tooltip and accessible name."""

    button = QToolButton(parent)
    button.setProperty("variant", variant)
    button.setFixedSize(size, size)
    button.setIconSize(QSize(icon_size, icon_size))
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    if object_name:
        button.setObjectName(object_name)
    if checkable:
        button.setCheckable(True)
    if variant == "dark":
        color = icon_color or theme.CANVAS_MUTED
        active = active_icon_color or theme.CANVAS_TEXT
        disabled = icon_disabled_color or theme.CANVAS_DISABLED
    else:
        color = icon_color or theme.TEXT_2
        active = active_icon_color or theme.TEXT
        disabled = icon_disabled_color or theme.TEXT_DISABLED
    button.setIcon(
        icons.icon(icon_name, color, icon_size, active_color=active, disabled_color=disabled)
    )
    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    return button


def set_tool_icon(
    button: QToolButton,
    icon_name: str,
    *,
    variant: str | None = None,
    icon_size: int | None = None,
    tooltip: str | None = None,
) -> None:
    """Swap the icon of an existing tool button, preserving tint conventions."""

    variant = variant or str(button.property("variant") or "ghost")
    if variant == "dark":
        color, active, disabled = theme.CANVAS_MUTED, theme.CANVAS_TEXT, theme.CANVAS_DISABLED
    else:
        color, active, disabled = theme.TEXT_2, theme.TEXT, theme.TEXT_DISABLED
    size = icon_size or button.iconSize().width() or 20
    button.setIcon(icons.icon(icon_name, color, size, active_color=active, disabled_color=disabled))
    button.setIconSize(QSize(size, size))
    if tooltip is not None:
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)


class SearchField(QLineEdit):
    """Rounded folder search field with a leading icon and clear button."""

    def __init__(self, parent: QWidget | None = None, placeholder: str = "搜索当前文件夹"):
        super().__init__(parent)
        self.setProperty("role", "search")
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        self.setFixedHeight(36)
        self.setMinimumWidth(190)
        self.setMaximumWidth(300)
        self.addAction(
            icons.icon("search", theme.TEXT_3, 18),
            QLineEdit.ActionPosition.LeadingPosition,
        )

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self.text():
            self.clear()
            event.accept()
            return
        super().keyPressEvent(event)


class ElidedLabel(QLabel):
    """A single-line label that elides instead of forcing the layout wider.

    Set the text with :meth:`set_full_text`; ordinary ``setText`` is still
    available for callers that do not need elision.
    """

    def __init__(
        self,
        text: str = "",
        parent: QWidget | None = None,
        *,
        mode: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle,
        alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft,
    ):
        super().__init__(parent)
        self._full_text = text
        self._elide_mode = mode
        self._alignment = alignment
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(24)
        super().setText("")

    def set_full_text(self, text: str) -> None:
        if text != self._full_text:
            self._full_text = text
            self.updateGeometry()
            self.update()

    def full_text(self) -> str:
        return self._full_text

    def sizeHint(self) -> QSize:  # noqa: N802
        base = super().sizeHint()
        metrics = QFontMetrics(self.font())
        width = min(720, metrics.horizontalAdvance(self._full_text) + 6)
        return QSize(width, base.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        base = super().minimumSizeHint()
        return QSize(24, base.height())

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.setFont(self.font())
        metrics = QFontMetrics(self.font())
        text = metrics.elidedText(
            self._full_text, self._elide_mode, max(8, self.width() - 2)
        )
        painter.drawText(self.rect(), int(self._alignment) | int(Qt.AlignmentFlag.AlignVCenter), text)
        painter.end()


def make_card(parent: QWidget | None = None, kind: str = "true") -> QFrame:
    frame = QFrame(parent)
    frame.setProperty("card", kind)
    return frame


def make_divider(vertical: bool = False, dark: bool = False) -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.NoFrame)
    line.setProperty("role", "dark-divider" if (vertical and dark) else "divider")
    if vertical:
        line.setFixedWidth(1)
        line.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
    else:
        line.setFixedHeight(1)
        line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return line


def make_notice(text: str, kind: str = "info", parent: QWidget | None = None) -> QFrame:
    """Small inline banner: info / warning / error / success."""

    role = {
        "info": "notice",
        "warning": "notice",
        "error": "error-notice",
        "success": "success-notice",
    }.get(kind, "notice")
    frame = QFrame(parent)
    frame.setProperty("role", role)
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(12, 9, 12, 9)
    layout.setSpacing(8)
    icon_name = {
        "info": "info",
        "warning": "warning",
        "error": "warning",
        "success": "check",
    }.get(kind, "info")
    icon_color = {
        "info": theme.ACCENT_TEXT,
        "warning": theme.WARN,
        "error": theme.DANGER,
        "success": theme.ACCENT_TEXT,
    }.get(kind, theme.ACCENT_TEXT)
    icon_label = QLabel()
    icon_label.setPixmap(icons.pixmap(icon_name, icon_color, 17))
    icon_label.setFixedSize(18, 18)
    icon_label.setAlignment(Qt.AlignmentFlag.AlignTop)
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "error" if kind == "error" else ("accent" if kind == "success" else "caption"))
    layout.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignTop)
    layout.addWidget(label, 1)
    return frame


def apply_shadow(
    widget: QWidget, blur: int = 28, y_offset: int = 10, alpha: int = 36, color: str = "#000000"
) -> QGraphicsDropShadowEffect:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, y_offset)
    tint = QColor(color)
    tint.setAlpha(alpha)
    effect.setColor(tint)
    widget.setGraphicsEffect(effect)
    return effect


def elide(text: str, font: QFont, width: int) -> str:
    metrics = QFontMetrics(font)
    return metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, max(10, width))


class Toast(QFrame):
    """Non-blocking floating message pill, centred near the bottom of a parent."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("appToast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setProperty("kind", "info")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 17, 8)
        layout.setSpacing(8)
        self._icon = QLabel()
        self._icon.setFixedSize(18, 18)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label = QLabel()
        self._label.setMaximumWidth(620)
        layout.addWidget(self._icon)
        layout.addWidget(self._label)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()
        parent.installEventFilter(self)

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize and self.isVisible():
            self.reposition()
        return super().eventFilter(watched, event)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        x = max(12, (parent.width() - self.width()) // 2)
        y = max(12, parent.height() - self.height() - 24)
        self.move(x, y)

    def show_message(
        self,
        text: str,
        *,
        kind: str = "info",
        duration: int = 2800,
        icon_name: str | None = None,
    ) -> None:
        self.setProperty("kind", kind)
        self._label.setText(text)
        if icon_name is None:
            icon_name = "check" if kind == "success" else ("warning" if kind == "error" else "info")
        color = "#F2F2F2"
        self._icon.setPixmap(icons.pixmap(icon_name, color, 17))
        theme.repolish(self)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(max(800, duration))


class Spinner(QWidget):
    """A small, dependency-free loading spinner."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        size: int = 24,
        color: str | None = None,
        line_width: float = 2.4,
    ):
        super().__init__(parent)
        self._angle = 0.0
        self._color = QColor(color or theme.ACCENT)
        self._line_width = line_width
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._advance)

    def _advance(self) -> None:
        self._angle = (self._angle + 7.0) % 360.0
        self.update()

    def showEvent(self, event):  # noqa: N802
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event):  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event):  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(self._color, self._line_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        inset = self._line_width / 2 + 1
        rect = QRectF(inset, inset, self.width() - 2 * inset, self.height() - 2 * inset)
        painter.drawArc(rect, int((90 - self._angle) * 16), int(250 * 16))
        painter.end()


def with_busy_cursor(widget: QWidget | None = None) -> None:
    """Set the application's wait cursor; caller resets with restore_cursor()."""

    from PySide6.QtWidgets import QApplication

    QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)


def restore_cursor() -> None:
    from PySide6.QtWidgets import QApplication

    if QApplication.overrideCursor() is not None:
        QApplication.restoreOverrideCursor()
