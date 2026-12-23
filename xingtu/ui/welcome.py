"""The calm first screen: an illustrated welcome, two clear actions and recents."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .widgets import make_button


def _scene_sage(painter: QPainter, rect: QRectF) -> None:
    """Left card: misty jade hills and a soft morning sun."""

    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, QColor("#E9E9E9"))
    grad.setColorAt(0.55, QColor("#BBBBBB"))
    grad.setColorAt(1.0, QColor("#8C8C8C"))
    painter.fillRect(rect, grad)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(253, 244, 218, 235))
    painter.drawEllipse(QPointF(rect.left() + rect.width() * 0.27, rect.top() + rect.height() * 0.28), 21, 21)

    far = QPainterPath()
    far.moveTo(rect.left(), rect.top() + rect.height() * 0.66)
    far.cubicTo(
        rect.left() + rect.width() * 0.20,
        rect.top() + rect.height() * 0.44,
        rect.left() + rect.width() * 0.34,
        rect.top() + rect.height() * 0.72,
        rect.left() + rect.width() * 0.52,
        rect.top() + rect.height() * 0.60,
    )
    far.cubicTo(
        rect.left() + rect.width() * 0.72,
        rect.top() + rect.height() * 0.42,
        rect.left() + rect.width() * 0.86,
        rect.top() + rect.height() * 0.65,
        rect.right(),
        rect.top() + rect.height() * 0.55,
    )
    far.lineTo(rect.right(), rect.bottom())
    far.lineTo(rect.left(), rect.bottom())
    far.closeSubpath()
    painter.setBrush(QColor("#8E8E8E"))
    painter.drawPath(far)

    near = QPainterPath()
    near.moveTo(rect.left(), rect.top() + rect.height() * 0.83)
    near.cubicTo(
        rect.left() + rect.width() * 0.28,
        rect.top() + rect.height() * 0.64,
        rect.left() + rect.width() * 0.46,
        rect.top() + rect.height() * 0.86,
        rect.left() + rect.width() * 0.70,
        rect.top() + rect.height() * 0.75,
    )
    near.cubicTo(
        rect.left() + rect.width() * 0.84,
        rect.top() + rect.height() * 0.67,
        rect.left() + rect.width() * 0.93,
        rect.top() + rect.height() * 0.79,
        rect.right(),
        rect.top() + rect.height() * 0.74,
    )
    near.lineTo(rect.right(), rect.bottom())
    near.lineTo(rect.left(), rect.bottom())
    near.closeSubpath()
    painter.setBrush(QColor("#6A6A6A"))
    painter.drawPath(near)
    painter.setBrush(QColor("#525252"))
    painter.drawRect(QRectF(rect.left(), rect.bottom() - rect.height() * 0.11, rect.width(), rect.height() * 0.12))


def _scene_peach(painter: QPainter, rect: QRectF) -> None:
    """Right card: warm dunes against a peach evening sky."""

    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, QColor("#E2E2E2"))
    grad.setColorAt(0.52, QColor("#C0C0C0"))
    grad.setColorAt(1.0, QColor("#919191"))
    painter.fillRect(rect, grad)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 247, 220, 220))
    painter.drawEllipse(QPointF(rect.left() + rect.width() * 0.68, rect.top() + rect.height() * 0.30), 24, 24)

    def dune(y_ratio: float, wave: float, color: QColor) -> None:
        path = QPainterPath()
        path.moveTo(rect.left(), rect.top() + rect.height() * y_ratio)
        path.cubicTo(
            rect.left() + rect.width() * 0.28,
            rect.top() + rect.height() * (y_ratio - wave),
            rect.left() + rect.width() * 0.46,
            rect.top() + rect.height() * (y_ratio + wave),
            rect.left() + rect.width() * 0.68,
            rect.top() + rect.height() * (y_ratio - wave * 0.3),
        )
        path.cubicTo(
            rect.left() + rect.width() * 0.82,
            rect.top() + rect.height() * (y_ratio - wave * 0.7),
            rect.left() + rect.width() * 0.93,
            rect.top() + rect.height() * (y_ratio + wave * 0.5),
            rect.right(),
            rect.top() + rect.height() * y_ratio,
        )
        path.lineTo(rect.right(), rect.bottom())
        path.lineTo(rect.left(), rect.bottom())
        path.closeSubpath()
        painter.setBrush(color)
        painter.drawPath(path)

    dune(0.62, 0.13, QColor("#8D8D8D"))
    dune(0.76, 0.11, QColor("#6C6C6C"))
    dune(0.90, 0.08, QColor("#4B4B4B"))


def _scene_sunset(painter: QPainter, rect: QRectF) -> None:
    """Front card: a golden hour lake with layered mountains."""

    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0.0, QColor("#E7E7E7"))
    grad.setColorAt(0.42, QColor("#BEBEBE"))
    grad.setColorAt(0.68, QColor("#919191"))
    grad.setColorAt(1.0, QColor("#5A5A5A"))
    painter.fillRect(rect, grad)

    sun_center = QPointF(rect.left() + rect.width() * 0.69, rect.top() + rect.height() * 0.31)
    glow = QRadialGradient(sun_center, rect.width() * 0.28)
    glow.setColorAt(0.0, QColor(255, 242, 203, 210))
    glow.setColorAt(0.45, QColor(255, 225, 174, 75))
    glow.setColorAt(1.0, QColor(255, 225, 174, 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(glow)
    painter.drawEllipse(sun_center, rect.width() * 0.28, rect.width() * 0.28)
    painter.setBrush(QColor(255, 244, 212, 245))
    painter.drawEllipse(sun_center, 27, 27)

    # Distant ridge
    far = QPainterPath()
    far.moveTo(rect.left(), rect.top() + rect.height() * 0.64)
    far.cubicTo(
        rect.left() + rect.width() * 0.14,
        rect.top() + rect.height() * 0.48,
        rect.left() + rect.width() * 0.25,
        rect.top() + rect.height() * 0.56,
        rect.left() + rect.width() * 0.40,
        rect.top() + rect.height() * 0.60,
    )
    far.cubicTo(
        rect.left() + rect.width() * 0.56,
        rect.top() + rect.height() * 0.64,
        rect.left() + rect.width() * 0.64,
        rect.top() + rect.height() * 0.48,
        rect.left() + rect.width() * 0.78,
        rect.top() + rect.height() * 0.54,
    )
    far.cubicTo(
        rect.left() + rect.width() * 0.86,
        rect.top() + rect.height() * 0.58,
        rect.left() + rect.width() * 0.94,
        rect.top() + rect.height() * 0.52,
        rect.right(),
        rect.top() + rect.height() * 0.56,
    )
    far.lineTo(rect.right(), rect.top() + rect.height() * 0.74)
    far.lineTo(rect.left(), rect.top() + rect.height() * 0.74)
    far.closeSubpath()
    painter.setBrush(QColor(124, 101, 108, 205))
    painter.drawPath(far)

    # Near ridge, darker and clipping into the lake
    near = QPainterPath()
    near.moveTo(rect.left(), rect.top() + rect.height() * 0.73)
    near.cubicTo(
        rect.left() + rect.width() * 0.17,
        rect.top() + rect.height() * 0.61,
        rect.left() + rect.width() * 0.26,
        rect.top() + rect.height() * 0.72,
        rect.left() + rect.width() * 0.40,
        rect.top() + rect.height() * 0.75,
    )
    near.cubicTo(
        rect.left() + rect.width() * 0.57,
        rect.top() + rect.height() * 0.79,
        rect.left() + rect.width() * 0.72,
        rect.top() + rect.height() * 0.65,
        rect.left() + rect.width() * 0.86,
        rect.top() + rect.height() * 0.72,
    )
    near.cubicTo(
        rect.left() + rect.width() * 0.92,
        rect.top() + rect.height() * 0.75,
        rect.left() + rect.width() * 0.97,
        rect.top() + rect.height() * 0.74,
        rect.right(),
        rect.top() + rect.height() * 0.72,
    )
    near.lineTo(rect.right(), rect.top() + rect.height() * 0.76)
    near.lineTo(rect.left(), rect.top() + rect.height() * 0.76)
    near.closeSubpath()
    painter.setBrush(QColor("#595959"))
    painter.drawPath(near)

    # Lake
    lake = QRectF(rect.left(), rect.top() + rect.height() * 0.755, rect.width(), rect.height() * 0.245)
    lake_grad = QLinearGradient(lake.topLeft(), lake.bottomLeft())
    lake_grad.setColorAt(0.0, QColor("#5F5F5F"))
    lake_grad.setColorAt(1.0, QColor("#373737"))
    painter.fillRect(lake, lake_grad)
    painter.setPen(QPen(QColor(255, 220, 166, 145), 2.2))
    for i, (x_frac, width_frac, alpha) in enumerate(
        ((0.60, 0.20, 1.0), (0.64, 0.13, 0.75), (0.67, 0.07, 0.6))
    ):
        pen = QPen(QColor(255, 226, 180, int(180 * alpha)), 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        y = lake.top() + 10 + i * 9
        painter.drawLine(
            QPointF(rect.left() + rect.width() * (x_frac - width_frac / 2), y),
            QPointF(rect.left() + rect.width() * (x_frac + width_frac / 2), y),
        )

    # Tiny birds
    painter.setPen(QPen(QColor("#414141"), 1.7))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for bx, by, span in ((0.27, 0.24, 8), (0.33, 0.20, 6), (0.39, 0.26, 5)):
        cx = rect.left() + rect.width() * bx
        cy = rect.top() + rect.height() * by
        bird = QPainterPath()
        bird.moveTo(cx - span, cy)
        bird.quadTo(cx - span * 0.35, cy - span * 0.65, cx, cy)
        bird.quadTo(cx + span * 0.35, cy - span * 0.65, cx + span, cy)
        painter.drawPath(bird)


def _star(painter: QPainter, cx: float, cy: float, r: float, color: QColor) -> None:
    path = QPainterPath()
    path.moveTo(cx, cy - r)
    path.quadTo(cx + r * 0.18, cy - r * 0.18, cx + r, cy)
    path.quadTo(cx + r * 0.18, cy + r * 0.18, cx, cy + r)
    path.quadTo(cx - r * 0.18, cy + r * 0.18, cx - r, cy)
    path.quadTo(cx - r * 0.18, cy - r * 0.18, cx, cy - r)
    path.closeSubpath()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawPath(path)


class HeroIllustration(QWidget):
    """Three overlapping, hand-painted landscape 'photo cards'."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedSize(580, 250)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(580, 250)

    def _card(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        width: float,
        height: float,
        angle: float,
        radius: float,
        scene,
    ) -> None:
        painter.save()
        painter.translate(cx, cy)
        painter.rotate(angle)
        rect = QRectF(-width / 2, -height / 2, width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, alpha, dy in ((13, 8, 12), (7, 12, 9), (2, 16, 6)):
            painter.setBrush(QColor(14, 45, 36, alpha))
            painter.drawRoundedRect(
                rect.adjusted(-spread, -spread + dy, spread, spread + dy),
                radius + spread,
                radius + spread,
            )
        painter.setBrush(QColor("#F2F2F2"))
        painter.drawRoundedRect(rect.adjusted(-7, -7, 7, 7), radius + 6, radius + 6)
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.setClipPath(clip)
        scene(painter, rect)
        painter.restore()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Soft halo behind the photos
        glow = QRadialGradient(QPointF(292, 122), 250)
        glow.setColorAt(0.0, QColor(225, 244, 238, 190))
        glow.setColorAt(0.65, QColor(225, 244, 238, 85))
        glow.setColorAt(1.0, QColor(225, 244, 238, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QPointF(292, 124), 282, 122)

        self._card(painter, 142, 132, 200, 152, -9.0, 18, _scene_sage)
        self._card(painter, 444, 126, 190, 148, 8.5, 18, _scene_peach)
        self._card(painter, 292, 122, 328, 208, -1.8, 21, _scene_sunset)

        _star(painter, 96, 44, 10, QColor("#A6A6A6"))
        _star(painter, 505, 56, 7, QColor("#A6A6A6"))
        _star(painter, 486, 214, 4.5, QColor("#A9A9A9"))
        _star(painter, 72, 204, 4, QColor("#A9A9A9"))
        painter.end()


class WelcomePage(QWidget):
    open_folder_requested = Signal()
    open_file_requested = Signal()
    recent_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("welcomePage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        root = QVBoxLayout(self)
        root.setContentsMargins(40, 20, 40, 18)
        root.setSpacing(0)
        root.addStretch(1)

        self._art = HeroIllustration(self)
        root.addWidget(self._art, 0, Qt.AlignmentFlag.AlignHCenter)
        root.addSpacing(4)

        title = QLabel("打开一个文件夹，开始看图", self)
        title.setObjectName("welcomeTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(title)
        root.addSpacing(8)

        subtitle = QLabel(
            "浏览、整理与小小的修整，都安静地在这台电脑上完成。", self
        )
        subtitle.setObjectName("welcomeSubtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)
        root.addSpacing(22)

        actions = QHBoxLayout()
        actions.setSpacing(12)
        actions.addStretch(1)
        open_folder_btn = make_button(
            "打开文件夹",
            "primary",
            icon_name="folder",
            parent=self,
            height=44,
            icon_size=19,
            min_width=154,
        )
        open_file_btn = make_button(
            "打开一张图片",
            "secondary",
            icon_name="image",
            parent=self,
            height=44,
            icon_size=19,
            min_width=152,
        )
        open_folder_btn.clicked.connect(self.open_folder_requested.emit)
        open_file_btn.clicked.connect(self.open_file_requested.emit)
        actions.addWidget(open_folder_btn)
        actions.addWidget(open_file_btn)
        actions.addStretch(1)
        root.addLayout(actions)
        root.addSpacing(14)

        meta = QLabel(
            "支持 JPG · PNG · WebP · HEIC · AVIF · HDR/EXR · RAW · SVG · CAD · PSD/PSB · PDF · AI", self
        )
        meta.setObjectName("welcomeMeta")
        meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(meta)

        root.addSpacing(18)
        self._recents_wrap = QWidget(self)
        self._recents_wrap.setMaximumWidth(470)
        self._recents_layout = QVBoxLayout(self._recents_wrap)
        self._recents_layout.setContentsMargins(0, 0, 0, 0)
        self._recents_layout.setSpacing(5)
        root.addWidget(self._recents_wrap, 0, Qt.AlignmentFlag.AlignHCenter)

        root.addStretch(1)
        hint = QLabel("小提示：也可以把文件夹直接拖进窗口", self)
        hint.setProperty("role", "muted")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(hint)

    def set_recents(self, folders: list[str]) -> None:
        while self._recents_layout.count():
            item = self._recents_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        if not folders:
            self._recents_wrap.hide()
            return
        label = QLabel("继续上次的浏览", self._recents_wrap)
        label.setProperty("role", "eyebrow")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._recents_layout.addWidget(label)
        self._recents_layout.addSpacing(3)
        metrics = QFontMetrics(theme.make_font(13, 500))
        for entry in folders[:3]:
            path = Path(entry)
            name = path.name or str(path)
            display = metrics.elidedText(
                name, Qt.TextElideMode.ElideMiddle, 340
            )
            button = make_button(
                display,
                "nav",
                icon_name="folder",
                parent=self._recents_wrap,
                height=40,
                icon_size=18,
                tooltip=str(path),
            )
            button.setFixedWidth(440)
            button.setStyleSheet("padding-left: 16px;")
            button.clicked.connect(
                lambda checked=False, value=str(path): self.recent_requested.emit(value)
            )
            self._recents_layout.addWidget(button)
        self._recents_wrap.show()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        glow = QRadialGradient(QPointF(w * 0.85, h * 0.08), max(280.0, w * 0.34))
        if theme.is_dark():
            top_left = QColor(theme.ACCENT)
            top_left.setAlpha(34)
            bottom_left = QColor("#CACACA")
            bottom_left.setAlpha(26)
        else:
            top_left = QColor("#BFBFBF")
            top_left.setAlpha(92)
            bottom_left = QColor("#DDDDDD")
            bottom_left.setAlpha(84)
        glow.setColorAt(0.0, top_left)
        glow.setColorAt(1.0, QColor(top_left.red(), top_left.green(), top_left.blue(), 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QPointF(w * 0.85, h * 0.08), w * 0.42, h * 0.60)
        warm = QRadialGradient(QPointF(w * 0.05, h * 0.96), 300)
        warm.setColorAt(0.0, bottom_left)
        warm.setColorAt(
            1.0, QColor(bottom_left.red(), bottom_left.green(), bottom_left.blue(), 0)
        )
        painter.setBrush(warm)
        painter.drawEllipse(QPointF(w * 0.05, h * 0.96), 330, 230)
        painter.end()
