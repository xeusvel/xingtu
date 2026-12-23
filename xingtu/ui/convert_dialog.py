"""Small, theme-aware dialog that picks a target format for the current image."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from . import icons, theme
from .widgets import make_button

#: (format key, visible label).  PDF is handled by ``imaging.save_pdf``.
CONVERT_FORMATS: tuple[tuple[str, str], ...] = (
    ("jpg", "JPG"),
    ("png", "PNG"),
    ("webp", "WebP"),
    ("bmp", "BMP"),
    ("tiff", "TIFF"),
    ("gif", "GIF"),
    ("pdf", "PDF"),
)
LOSSY_FORMATS = frozenset({"jpg", "webp"})


class ConvertDialog(QDialog):
    """Let the user pick JPG/PNG/WebP/BMP/TIFF/GIF/PDF + quality."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        file_name: str = "",
        current_format: str = "",
        is_animation: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("转换格式")
        self.setModal(True)
        self.setMinimumWidth(540)
        self.resize(560, 430)
        self.setObjectName("convertDialog")
        self._file_name = file_name
        self._quality = 92
        self._format_buttons: dict[str, QPushButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 22, 26, 20)
        outer.setSpacing(16)

        title = QLabel("转换格式", self)
        title.setStyleSheet(
            f"font-size: 19px; font-weight: 700; color: {theme.TEXT}; background: transparent;"
        )
        outer.addWidget(title)
        if file_name:
            name_label = QLabel(file_name, self)
            name_label.setWordWrap(True)
            name_label.setStyleSheet(
                f"font-size: 12px; color: {theme.TEXT_2}; background: transparent;"
            )
            outer.addWidget(name_label)

        card = QFrame(self)
        card.setProperty("card", True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(22, 18, 22, 20)
        card_layout.setSpacing(12)
        section = QLabel("目标格式", card)
        section.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {theme.TEXT}; background: transparent;"
        )
        card_layout.addWidget(section)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        for index, (key, label) in enumerate(CONVERT_FORMATS):
            button = QPushButton(label, card)
            button.setProperty("variant", "select-chip")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(36)
            button.setMinimumWidth(88)
            button.setToolTip(f"转换为 {label}" + ("（单页 PDF）" if key == "pdf" else ""))
            button.setAccessibleName(f"转换为 {label}")
            button.toggled.connect(
                lambda checked, k=key, b=button: self._on_format_toggled(b, k, checked)
            )
            self._group.addButton(button)
            self._format_buttons[key] = button
            grid.addWidget(button, index // 4, index % 4)
        for column in range(4):
            grid.setColumnStretch(column, 1)
        card_layout.addLayout(grid)

        self._quality_row = QWidget(card)
        quality_layout = QHBoxLayout(self._quality_row)
        quality_layout.setContentsMargins(0, 4, 0, 0)
        quality_layout.setSpacing(12)
        quality_caption = QLabel("质量", self._quality_row)
        quality_caption.setStyleSheet(
            f"font-size: 13px; color: {theme.TEXT}; background: transparent;"
        )
        quality_caption.setToolTip("只影响 JPG / WebP；数值越高，细节越多、文件通常越大。")
        self._slider = QSlider(Qt.Orientation.Horizontal, self._quality_row)
        self._slider.setRange(1, 100)
        self._slider.setValue(self._quality)
        self._slider.setToolTip(
            "数值越高，细节越完整、文件通常越大；92 通常已经足够。"
        )
        self._quality_value = QLabel(str(self._quality), self._quality_row)
        self._quality_value.setFixedWidth(30)
        self._quality_value.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._quality_value.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {theme.TEXT}; background: transparent;"
        )
        self._slider.valueChanged.connect(
            lambda value: self._quality_value.setText(str(int(value)))
        )
        quality_layout.addWidget(quality_caption)
        quality_layout.addWidget(self._slider, 1)
        quality_layout.addWidget(self._quality_value)
        card_layout.addWidget(self._quality_row)

        self._note = QLabel("", card)
        self._note.setWordWrap(True)
        self._note.setStyleSheet(
            f"font-size: 12px; color: {theme.TEXT_2}; background: transparent;"
        )
        card_layout.addWidget(self._note)
        outer.addWidget(card)
        outer.addStretch(1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        cancel = make_button("取消", "ghost", parent=self, height=36, min_width=74)
        cancel.clicked.connect(self.reject)
        self._save_btn = make_button(
            "选择位置并保存…", "primary", parent=self, height=36, min_width=138
        )
        self._save_btn.clicked.connect(self.accept)
        footer.addWidget(cancel)
        footer.addWidget(self._save_btn)
        outer.addLayout(footer)

        current = str(current_format or "").strip().lower().lstrip(".")
        if current == "jpeg":
            current = "jpg"
        elif current == "tif":
            current = "tiff"
        # A PDF source is almost always being converted *to* an image; PDF is
        # offered as a target for images, not as the default for PDF input.
        if current not in self._format_buttons or current == "pdf":
            current = "png"
        self._format_buttons[current].setChecked(True)
        self._on_format_toggled(self._format_buttons[current], current, True)
        self._note.setText(
            "动图会转换当前显示的这一帧；转换结果另存为新文件，不覆盖原图。"
            if is_animation
            else "转换结果另存为新文件，不覆盖原图；当前的旋转方向会保留。"
        )

    def _on_format_toggled(self, button: QPushButton, key: str, checked: bool) -> None:
        button.setIcon(
            icons.icon("check", theme.ACCENT_FG, 12) if checked else QIcon()
        )
        if not checked or key not in self._format_buttons:
            return
        self._quality_row.setVisible(key in LOSSY_FORMATS)
        self._save_btn.setToolTip(
            "转换为 PDF（单页）" if key == "pdf" else f"转换为 {button.text()}"
        )
        self.adjustSize()

    def selected_format(self) -> str:
        for key, button in self._format_buttons.items():
            if button.isChecked():
                return key
        return "png"

    def quality(self) -> int:
        return int(self._slider.value())

    def set_quality(self, value: int) -> None:
        self._slider.setValue(int(value))

    def selected_label(self) -> str:
        for key, label in CONVERT_FORMATS:
            if key == self.selected_format():
                return label
        return "PNG"
