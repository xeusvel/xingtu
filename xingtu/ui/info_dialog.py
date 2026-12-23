"""Read-only image information dialog (file, dimensions, colour, animation/page)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .widgets import make_button


class ImageInfoDialog(QDialog):
    """A compact card-style information sheet that follows the current theme."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        title: str = "图片信息",
        file_name: str = "",
        rows: list[tuple[str, str]] | None = None,
        path_text: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(540)
        self.resize(600, 520)
        self.setObjectName("imageInfoDialog")
        self._rows = list(rows or [])
        self._path_text = path_text

        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 22, 26, 20)
        outer.setSpacing(14)

        heading = QLabel(title, self)
        heading.setStyleSheet(
            f"font-size: 19px; font-weight: 700; color: {theme.TEXT}; background: transparent;"
        )
        outer.addWidget(heading)
        if file_name:
            subtitle = QLabel(file_name, self)
            subtitle.setWordWrap(True)
            subtitle.setStyleSheet(
                f"font-size: 12px; color: {theme.TEXT_2}; background: transparent;"
            )
            outer.addWidget(subtitle)

        card = QFrame(self)
        card.setProperty("card", True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(22, 16, 22, 18)
        card_layout.setSpacing(0)
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(0)
        for index, (key, value) in enumerate(self._rows):
            key_label = QLabel(key, card)
            key_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            key_label.setFixedWidth(84)
            key_label.setStyleSheet(
                f"font-size: 12px; color: {theme.TEXT_2}; background: transparent; padding: 8px 0;"
            )
            value_label = QLabel(value, card)
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            value_label.setStyleSheet(
                f"font-size: 13px; color: {theme.TEXT}; background: transparent; padding: 8px 0;"
            )
            grid.addWidget(key_label, index, 0)
            grid.addWidget(value_label, index, 1)
        grid.setColumnStretch(1, 1)
        card_layout.addLayout(grid)
        outer.addWidget(card)
        outer.addStretch(1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        if path_text:
            self._copy_btn = make_button(
                "复制路径", "ghost", parent=self, height=36, min_width=84
            )
            self._copy_btn.clicked.connect(self._copy_path)
            footer.addWidget(self._copy_btn)
        footer.addStretch(1)
        close_btn = make_button("关闭", "primary", parent=self, height=36, min_width=74)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        outer.addLayout(footer)

    def rows(self) -> list[tuple[str, str]]:
        return list(self._rows)

    def _copy_path(self) -> None:
        if self._path_text:
            QApplication.clipboard().setText(self._path_text)
            self._copy_btn.setText("已复制")
