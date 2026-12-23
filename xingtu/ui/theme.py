"""Visual language for 星图: palette, fonts and the global stylesheet."""

from __future__ import annotations

import os

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from .. import config

# ---------------------------------------------------------------------------
# Palettes — two modes: warm paper (light) and warm midnight (dark), both with
# a star-map orange accent.  The module-level names below stay available for
# all existing `theme.TEXT` / `theme.ACCENT` style call sites; `set_mode()`
# switches them in place.
# ---------------------------------------------------------------------------

LIGHT_PALETTE = {
    "BG": "#F4F4F4",
    "SIDEBAR": "#EDEDED",
    "SIDEBAR_HOVER": "#E5E5E5",
    "SIDEBAR_ACTIVE": "#DDDDDD",
    "CARD": "#FFFFFF",
    "CARD_HOVER": "#FAFAFA",
    "CARD_SOFT": "#F7F7F7",
    "TEXT": "#1B1B1B",
    "TEXT_2": "#5B5B5B",
    "TEXT_3": "#8A8A8A",
    "TEXT_DISABLED": "#B5B5B5",
    "BORDER": "#DEDEDE",
    "BORDER_SOFT": "#ECECEC",
    "BORDER_STRONG": "#C6C6C6",
    "ACCENT": "#1C1C1C",
    "ACCENT_HOVER": "#333333",
    "ACCENT_PRESSED": "#000000",
    "ACCENT_SOFT": "#EDEDED",
    "ACCENT_SOFT_HOVER": "#E3E3E3",
    "ACCENT_TEXT": "#1C1C1C",
    "ACCENT_FG": "#FFFFFF",
    "ACCENT_DISABLED_BG": "#CFCFCF",
    "ACCENT_DISABLED_FG": "#FFFFFF",
    "DANGER": "#1C1C1C",
    "DANGER_SOFT": "#F2F2F2",
    "DANGER_BORDER": "#D2D2D2",
    "DANGER_HOVER": "#E7E7E7",
    "WARN": "#3D3D3D",
    "WARN_SOFT": "#F2F2F2",
    "WARN_BORDER": "#D6D6D6",
    "SUCCESS": "#2F2F2F",
    "SUCCESS_BORDER": "#D6D6D6",
    "SUBTLE_PRESSED": "#D8D8D8",
    "GHOST_HOVER": "#ECECEC",
    "GHOST_PRESSED": "#E2E2E2",
    "BTN_PRESSED": "#EFEFEF",
    "FIELD_BG_DISABLED": "#F4F4F4",
    "SEARCH_BG": "#F0F0F0",
    "SEARCH_BG_HOVER": "#E8E8E8",
    "SCROLL_HANDLE": "#CFCFCF",
    "SCROLL_HANDLE_HOVER": "#B4B4B4",
    "SCROLL_HANDLE_DARK": "#C8C8C8",
    "SCROLL_HANDLE_DARK_HOVER": "#B0B0B0",
    "SLIDER_TRACK": "#E2E2E2",
    "SLIDER_TRACK_DISABLED": "#EBEBEB",
    "PROGRESS_BG": "#E6E6E6",
    "TOOLTIP_BG": "#2B2B2B",
    "TOOLTIP_FG": "#FAFAFA",
    "TOOLTIP_BORDER": "#4A4A4A",
    "HEADER_BG": "#FAFAFA",
    "TOAST_BG": "#2B2B2B",
    "TOAST_BORDER": "#484848",
    "TOAST_TEXT": "#FAFAFA",
    "TOAST_ERROR_BG": "#303030",
    "TOAST_ERROR_BORDER": "#565656",
    "SIDEBAR_BORDER": "#E2E2E2",
    "PATHBAR_BG": "#F1F1F1",
    "PATHBAR_BORDER": "#E8E8E8",
    "DIRTY_BG": "#ECECEC",
    "DIRTY_BORDER": "#D4D4D4",
    "DIRTY_TEXT": "#2A2A2A",
    "VIEWER_BAR_BG": "#FFFFFF",
    "VIEWER_BAR_BORDER": "#DEDEDE",
    "VIEW_ACCENT_DISABLED_BG": "#CCCCCC",
    "VIEW_ACCENT_DISABLED_FG": "#FFFFFF",
    "CANVAS": "#F4F4F4",
    "CANVAS_BAR": "#FFFFFF",
    "CANVAS_ELEVATED": "#FFFFFF",
    "CANVAS_HOVER": "#ECECEC",
    "CANVAS_BORDER": "#DEDEDE",
    "CANVAS_TEXT": "#1C1C1C",
    "CANVAS_MUTED": "#5E5E5E",
    "CANVAS_DIM": "#8A8A8A",
    "CANVAS_DISABLED": "#B6B6B6",
    "THUMB_BG": "#F5F5F5",
    "THUMB_BG_ALT": "#ECECEC",
    "THUMB_BORDER": "#EBEBEB",
    "THUMB_BORDER_HOVER": "#BEBEBE",
    "THUMB_ICON_MUTED": "#A2A2A2",
    "THUMB_ICON_FAINT": "#C1C1C1",
    "BADGE_PDF_BG": "#EFEFEF",
    "BADGE_PDF_FG": "#4B4B4B",
    "BADGE_PSD_BG": "#EFEFEF",
    "BADGE_PSD_FG": "#4B4B4B",
    "BADGE_AI_BG": "#EFEFEF",
    "BADGE_AI_FG": "#4B4B4B",
}

DARK_PALETTE = {
    "BG": "#141414",
    "SIDEBAR": "#1A1A1A",
    "SIDEBAR_HOVER": "#252525",
    "SIDEBAR_ACTIVE": "#303030",
    "CARD": "#202020",
    "CARD_HOVER": "#272727",
    "CARD_SOFT": "#1C1C1C",
    "TEXT": "#F2F2F2",
    "TEXT_2": "#C4C4C4",
    "TEXT_3": "#979797",
    "TEXT_DISABLED": "#696969",
    "BORDER": "#333333",
    "BORDER_SOFT": "#282828",
    "BORDER_STRONG": "#494949",
    "ACCENT": "#F2F2F2",
    "ACCENT_HOVER": "#FFFFFF",
    "ACCENT_PRESSED": "#D6D6D6",
    "ACCENT_SOFT": "#2E2E2E",
    "ACCENT_SOFT_HOVER": "#393939",
    "ACCENT_TEXT": "#F2F2F2",
    "ACCENT_FG": "#111111",
    "ACCENT_DISABLED_BG": "#565656",
    "ACCENT_DISABLED_FG": "#BEBEBE",
    "DANGER": "#F2F2F2",
    "DANGER_SOFT": "#2C2C2C",
    "DANGER_BORDER": "#555555",
    "DANGER_HOVER": "#373737",
    "WARN": "#D8D8D8",
    "WARN_SOFT": "#2C2C2C",
    "WARN_BORDER": "#555555",
    "SUCCESS": "#DADADA",
    "SUCCESS_BORDER": "#4D4D4D",
    "SUBTLE_PRESSED": "#444444",
    "GHOST_HOVER": "#282828",
    "GHOST_PRESSED": "#323232",
    "BTN_PRESSED": "#2A2A2A",
    "FIELD_BG_DISABLED": "#1D1D1D",
    "SEARCH_BG": "#222222",
    "SEARCH_BG_HOVER": "#2C2C2C",
    "SCROLL_HANDLE": "#424242",
    "SCROLL_HANDLE_HOVER": "#606060",
    "SCROLL_HANDLE_DARK": "#4A4A4A",
    "SCROLL_HANDLE_DARK_HOVER": "#666666",
    "SLIDER_TRACK": "#393939",
    "SLIDER_TRACK_DISABLED": "#2A2A2A",
    "PROGRESS_BG": "#303030",
    "TOOLTIP_BG": "#2E2E2E",
    "TOOLTIP_FG": "#F5F5F5",
    "TOOLTIP_BORDER": "#565656",
    "HEADER_BG": "#1C1C1C",
    "TOAST_BG": "#2E2E2E",
    "TOAST_BORDER": "#4B4B4B",
    "TOAST_TEXT": "#F5F5F5",
    "TOAST_ERROR_BG": "#343434",
    "TOAST_ERROR_BORDER": "#5A5A5A",
    "SIDEBAR_BORDER": "#292929",
    "PATHBAR_BG": "#1D1D1D",
    "PATHBAR_BORDER": "#323232",
    "DIRTY_BG": "#2E2E2E",
    "DIRTY_BORDER": "#585858",
    "DIRTY_TEXT": "#F2F2F2",
    "VIEWER_BAR_BG": "#1B1B1B",
    "VIEWER_BAR_BORDER": "#3A3A3A",
    "VIEW_ACCENT_DISABLED_BG": "#555555",
    "VIEW_ACCENT_DISABLED_FG": "#BDBDBD",
    "CANVAS": "#111111",
    "CANVAS_BAR": "#1A1A1A",
    "CANVAS_ELEVATED": "#232323",
    "CANVAS_HOVER": "#2C2C2C",
    "CANVAS_BORDER": "#3A3A3A",
    "CANVAS_TEXT": "#F6F6F6",
    "CANVAS_MUTED": "#B5B5B5",
    "CANVAS_DIM": "#7C7C7C",
    "CANVAS_DISABLED": "#5A5A5A",
    "THUMB_BG": "#242424",
    "THUMB_BG_ALT": "#1D1D1D",
    "THUMB_BORDER": "#333333",
    "THUMB_BORDER_HOVER": "#666666",
    "THUMB_ICON_MUTED": "#7C7C7C",
    "THUMB_ICON_FAINT": "#666666",
    "BADGE_PDF_BG": "#303030",
    "BADGE_PDF_FG": "#D8D8D8",
    "BADGE_PSD_BG": "#303030",
    "BADGE_PSD_FG": "#D8D8D8",
    "BADGE_AI_BG": "#303030",
    "BADGE_AI_FG": "#D8D8D8",
}

PALETTES = {"light": LIGHT_PALETTE, "dark": DARK_PALETTE}
_current_mode = "light"


def set_mode(mode: str) -> str:
    """Switch the active palette in place (used before rebuilding the UI)."""

    global _current_mode
    if mode not in PALETTES:
        mode = "light"
    _current_mode = mode
    globals().update(PALETTES[mode])
    return _current_mode


def current_mode() -> str:
    return _current_mode


def is_dark() -> bool:
    return _current_mode == "dark"


# Populate the module-level token names for the default palette at import time.
set_mode("light")

FONT_FAMILIES = ["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Arial"]


def _font_families() -> list[str]:
    """Allow a dev-only override so offscreen screenshots can use a Chinese TTF."""

    override = os.environ.get("XINGTU_UI_FONT")
    if override:
        return [override, *FONT_FAMILIES]
    return list(FONT_FAMILIES)


def _font_stack_css() -> str:
    return ", ".join(f'"{family}"' for family in _font_families())


def make_font(size: int = 13, weight: int = 400) -> QFont:
    font = QFont()
    font.setFamilies(_font_families())
    font.setPixelSize(size)
    try:
        font.setWeight(QFont.Weight(weight))
    except ValueError:
        font.setBold(weight >= 600)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def _asset(name: str) -> str:
    return (config.asset_dir() / name).as_posix()


def build_stylesheet() -> str:
    """Return the app-wide QSS. Tokens keep the colours in one place."""

    tokens = {
        "FONT_STACK": _font_stack_css(),
        "BG": BG,
        "SIDEBAR": SIDEBAR,
        "SIDEBAR_HOVER": SIDEBAR_HOVER,
        "SIDEBAR_ACTIVE": SIDEBAR_ACTIVE,
        "CARD": CARD,
        "CARD_HOVER": CARD_HOVER,
        "CARD_SOFT": CARD_SOFT,
        "TEXT": TEXT,
        "TEXT_2": TEXT_2,
        "TEXT_3": TEXT_3,
        "TEXT_DISABLED": TEXT_DISABLED,
        "BORDER": BORDER,
        "BORDER_SOFT": BORDER_SOFT,
        "BORDER_STRONG": BORDER_STRONG,
        "ACCENT": ACCENT,
        "ACCENT_HOVER": ACCENT_HOVER,
        "ACCENT_PRESSED": ACCENT_PRESSED,
        "ACCENT_SOFT": ACCENT_SOFT,
        "ACCENT_SOFT_HOVER": ACCENT_SOFT_HOVER,
        "ACCENT_TEXT": ACCENT_TEXT,
        "ACCENT_FG": ACCENT_FG,
        "ACCENT_DISABLED_BG": ACCENT_DISABLED_BG,
        "ACCENT_DISABLED_FG": ACCENT_DISABLED_FG,
        "DANGER": DANGER,
        "DANGER_SOFT": DANGER_SOFT,
        "DANGER_BORDER": DANGER_BORDER,
        "DANGER_HOVER": DANGER_HOVER,
        "WARN": WARN,
        "WARN_SOFT": WARN_SOFT,
        "WARN_BORDER": WARN_BORDER,
        "SUCCESS": SUCCESS,
        "SUCCESS_BORDER": SUCCESS_BORDER,
        "SUBTLE_PRESSED": SUBTLE_PRESSED,
        "GHOST_HOVER": GHOST_HOVER,
        "GHOST_PRESSED": GHOST_PRESSED,
        "BTN_PRESSED": BTN_PRESSED,
        "FIELD_BG_DISABLED": FIELD_BG_DISABLED,
        "SEARCH_BG": SEARCH_BG,
        "SEARCH_BG_HOVER": SEARCH_BG_HOVER,
        "SCROLL_HANDLE": SCROLL_HANDLE,
        "SCROLL_HANDLE_HOVER": SCROLL_HANDLE_HOVER,
        "SCROLL_HANDLE_DARK": SCROLL_HANDLE_DARK,
        "SCROLL_HANDLE_DARK_HOVER": SCROLL_HANDLE_DARK_HOVER,
        "SLIDER_TRACK": SLIDER_TRACK,
        "SLIDER_TRACK_DISABLED": SLIDER_TRACK_DISABLED,
        "PROGRESS_BG": PROGRESS_BG,
        "TOOLTIP_BG": TOOLTIP_BG,
        "TOOLTIP_FG": TOOLTIP_FG,
        "TOOLTIP_BORDER": TOOLTIP_BORDER,
        "HEADER_BG": HEADER_BG,
        "TOAST_BG": TOAST_BG,
        "TOAST_BORDER": TOAST_BORDER,
        "TOAST_TEXT": TOAST_TEXT,
        "TOAST_ERROR_BG": TOAST_ERROR_BG,
        "TOAST_ERROR_BORDER": TOAST_ERROR_BORDER,
        "SIDEBAR_BORDER": SIDEBAR_BORDER,
        "PATHBAR_BG": PATHBAR_BG,
        "PATHBAR_BORDER": PATHBAR_BORDER,
        "DIRTY_BG": DIRTY_BG,
        "DIRTY_BORDER": DIRTY_BORDER,
        "DIRTY_TEXT": DIRTY_TEXT,
        "VIEWER_BAR_BG": VIEWER_BAR_BG,
        "VIEWER_BAR_BORDER": VIEWER_BAR_BORDER,
        "VIEW_ACCENT_DISABLED_BG": VIEW_ACCENT_DISABLED_BG,
        "VIEW_ACCENT_DISABLED_FG": VIEW_ACCENT_DISABLED_FG,
        "CANVAS": CANVAS,
        "CANVAS_BAR": CANVAS_BAR,
        "CANVAS_ELEVATED": CANVAS_ELEVATED,
        "CANVAS_HOVER": CANVAS_HOVER,
        "CANVAS_BORDER": CANVAS_BORDER,
        "CANVAS_TEXT": CANVAS_TEXT,
        "CANVAS_MUTED": CANVAS_MUTED,
        "CANVAS_DIM": CANVAS_DIM,
        "CANVAS_DISABLED": CANVAS_DISABLED,
        "CHEVRON_DOWN": _asset("chevron_down_dark.png" if is_dark() else "chevron_down.png"),
        "CHECK_OFF": _asset("check_off_dark.png" if is_dark() else "check_off.png"),
        "CHECK_ON": _asset("check_on_dark.png" if is_dark() else "check_on.png"),
    }
    template = r"""
    * {
        font-family: $FONT_STACK;
    }
    QWidget {
        color: $TEXT;
        font-size: 13px;
    }
    QMainWindow, QDialog {
        background-color: $BG;
    }
    QLabel {
        background: transparent;
        color: $TEXT;
    }
    QLabel[role="secondary"] { color: $TEXT_2; }
    QLabel[role="muted"] { color: $TEXT_3; }
    QLabel[role="title"] { font-size: 27px; font-weight: 700; color: $TEXT; }
    QLabel[role="subtitle"] { font-size: 15px; font-weight: 600; color: $TEXT; }
    QLabel[role="caption"] { font-size: 12px; color: $TEXT_2; }
    QLabel[role="hint"] { font-size: 12px; color: $TEXT_3; }
    QLabel[role="eyebrow"] { font-size: 11px; font-weight: 600; color: $TEXT_3; }
    QLabel[role="error"] { font-size: 12px; color: $DANGER; }
    QLabel[role="success"] { font-size: 12px; color: $SUCCESS; }
    QLabel[role="warning"] { font-size: 12px; color: $WARN; }
    QLabel[role="accent"] { color: $ACCENT_TEXT; font-weight: 600; }
    QLabel[role="dark-title"] { color: $CANVAS_TEXT; font-size: 15px; font-weight: 600; }
    QLabel[role="dark-caption"] { color: $CANVAS_MUTED; font-size: 12px; }
    QLabel[role="dark-muted"] { color: $CANVAS_DIM; font-size: 12px; }
    QLabel[role="dark-heading"] { color: $CANVAS_TEXT; font-size: 19px; font-weight: 600; }
    QLabel[role="dark-body"] { color: $CANVAS_MUTED; font-size: 13px; }

    /* ---------- Inputs ---------- */
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
        background-color: $CARD;
        color: $TEXT;
        border: 1px solid $BORDER;
        border-radius: 10px;
        padding: 0 11px;
        min-height: 36px;
        selection-background-color: $ACCENT;
        selection-color: $ACCENT_FG;
        font-size: 13px;
    }
    QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
        border-color: $BORDER_STRONG;
    }
    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
        border: 1px solid $ACCENT;
    }
    QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
        color: $TEXT_DISABLED;
        background-color: $FIELD_BG_DISABLED;
    }
    QLineEdit[role="search"] {
        padding-left: 36px;
        background-color: $SEARCH_BG;
        border-color: transparent;
        border-radius: 17px;
    }
    QLineEdit[role="search"]:hover { background-color: $SEARCH_BG_HOVER; }
    QLineEdit[role="search"]:focus {
        background-color: $CARD;
        border: 1px solid $ACCENT;
    }
    QLineEdit[role="dark"] {
        background-color: $CANVAS_BAR;
        color: $CANVAS_TEXT;
        border-color: $CANVAS_BORDER;
    }
    QComboBox {
        padding-right: 28px;
    }
    QComboBox::drop-down {
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 28px;
        border: none;
        background: transparent;
    }
    QComboBox::down-arrow {
        image: url($CHEVRON_DOWN);
        width: 12px;
        height: 12px;
    }
    QComboBox QAbstractItemView {
        background-color: $CARD;
        color: $TEXT;
        border: 1px solid $BORDER;
        outline: 0;
        padding: 4px;
        selection-background-color: $ACCENT_SOFT;
        selection-color: $ACCENT_TEXT;
    }
    QSpinBox::up-button, QDoubleSpinBox::up-button,
    QSpinBox::down-button, QDoubleSpinBox::down-button {
        width: 22px;
        border: none;
        background: transparent;
    }
    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
    QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
        background-color: $ACCENT_SOFT;
        border-radius: 4px;
    }

    /* ---------- Buttons ---------- */
    QPushButton {
        background-color: $CARD;
        color: $TEXT;
        border: 1px solid $BORDER;
        border-radius: 10px;
        padding: 0 14px;
        min-height: 34px;
        font-size: 13px;
        font-weight: 600;
        outline: none;
    }
    QPushButton:hover {
        background-color: $CARD_HOVER;
        border-color: $BORDER_STRONG;
    }
    QPushButton:pressed {
        background-color: $BTN_PRESSED;
    }
    QPushButton:disabled {
        color: $TEXT_DISABLED;
        background-color: $FIELD_BG_DISABLED;
        border-color: $BORDER_SOFT;
    }
    QPushButton[variant="primary"] {
        background-color: $ACCENT;
        color: $ACCENT_FG;
        border: 1px solid $ACCENT;
    }
    QPushButton[variant="primary"]:hover { background-color: $ACCENT_HOVER; border-color: $ACCENT_HOVER; }
    QPushButton[variant="primary"]:pressed { background-color: $ACCENT_PRESSED; border-color: $ACCENT_PRESSED; }
    QPushButton[variant="primary"]:disabled {
        background-color: $ACCENT_DISABLED_BG;
        border-color: $ACCENT_DISABLED_BG;
        color: $ACCENT_DISABLED_FG;
    }
    QPushButton[variant="subtle"] {
        background-color: $ACCENT_SOFT;
        color: $ACCENT_TEXT;
        border: 1px solid transparent;
    }
    QPushButton[variant="subtle"]:hover { background-color: $ACCENT_SOFT_HOVER; }
    QPushButton[variant="subtle"]:pressed { background-color: $SUBTLE_PRESSED; }
    QPushButton[variant="ghost"] {
        background-color: transparent;
        border-color: transparent;
        color: $TEXT_2;
    }
    QPushButton[variant="ghost"]:hover {
        background-color: $GHOST_HOVER;
        border-color: transparent;
        color: $TEXT;
    }
    QPushButton[variant="ghost"]:pressed { background-color: $GHOST_PRESSED; }
    QPushButton[variant="ghost"]:disabled {
        background-color: transparent;
        border-color: transparent;
        color: $TEXT_DISABLED;
    }
    QPushButton[variant="nav"] {
        background-color: transparent;
        color: $TEXT_2;
        border: 1px solid transparent;
        border-radius: 10px;
        padding: 0 10px;
        min-height: 38px;
        text-align: left;
        font-weight: 500;
    }
    QPushButton[variant="nav"]:hover {
        background-color: $SIDEBAR_HOVER;
        color: $TEXT;
        border-color: transparent;
    }
    QPushButton[variant="nav"]:pressed { background-color: $SIDEBAR_ACTIVE; }
    QPushButton[variant="nav"]:disabled {
        background-color: transparent;
        color: $TEXT_DISABLED;
        border-color: transparent;
    }
    QPushButton[variant="danger"] {
        background-color: $DANGER_SOFT;
        color: $DANGER;
        border: 1px solid $DANGER_BORDER;
    }
    QPushButton[variant="danger"]:hover { background-color: $DANGER_HOVER; }
    QPushButton[variant="chip"] {
        background-color: $CARD;
        color: $TEXT_2;
        border: 1px solid $BORDER;
        border-radius: 15px;
        padding: 0 12px;
        min-height: 29px;
        font-size: 12px;
        font-weight: 500;
    }
    QPushButton[variant="chip"]:hover { background-color: $CARD_HOVER; border-color: $BORDER_STRONG; }
    QPushButton[variant="chip"]:checked {
        background-color: $ACCENT_SOFT;
        color: $ACCENT_TEXT;
        border: 1px solid $ACCENT;
        font-weight: 600;
    }
    QPushButton[variant="chip"]:disabled {
        background-color: $FIELD_BG_DISABLED;
        color: $TEXT_DISABLED;
        border-color: $BORDER_SOFT;
    }
    QPushButton[variant="select-chip"] {
        background-color: transparent;
        color: $TEXT_2;
        border: 1px solid $BORDER;
        border-radius: 9px;
        padding: 0 12px;
        min-height: 32px;
        font-size: 12px;
        font-weight: 600;
    }
    QPushButton[variant="select-chip"]:hover {
        color: $TEXT;
        border-color: $BORDER_STRONG;
        background-color: $CARD_HOVER;
    }
    QPushButton[variant="select-chip"]:checked {
        background-color: $ACCENT;
        color: $ACCENT_FG;
        border-color: $ACCENT;
    }
    QPushButton[variant="select-chip"]:disabled {
        color: $TEXT_DISABLED;
        border-color: $BORDER_SOFT;
    }
    QPushButton[variant="dark"] {
        background-color: transparent;
        color: $CANVAS_MUTED;
        border: 1px solid transparent;
        padding: 0 10px;
    }
    QPushButton[variant="dark"]:hover {
        background-color: $CANVAS_HOVER;
        color: $CANVAS_TEXT;
    }
    QPushButton[variant="dark"]:pressed { background-color: $CANVAS_BORDER; }
    QPushButton[variant="dark"]:disabled {
        background-color: transparent;
        color: $CANVAS_DISABLED;
        border-color: transparent;
    }
    QPushButton[variant="dark-accent"] {
        background-color: $ACCENT;
        color: $ACCENT_FG;
        border: 1px solid $ACCENT;
    }
    QPushButton[variant="dark-accent"]:hover { background-color: $ACCENT_HOVER; border-color: $ACCENT_HOVER; }
    QPushButton[variant="dark-accent"]:disabled { background-color: $VIEW_ACCENT_DISABLED_BG; border-color: $VIEW_ACCENT_DISABLED_BG; color: $VIEW_ACCENT_DISABLED_FG; }
    QPushButton[variant="dark-soft"] {
        background-color: $CANVAS_BAR;
        color: $CANVAS_TEXT;
        border: 1px solid $CANVAS_BORDER;
    }
    QPushButton[variant="dark-soft"]:hover { background-color: $CANVAS_HOVER; }
    QPushButton[hasMenu="true"] { padding-right: 30px; }
    QPushButton::menu-indicator {
        image: url($CHEVRON_DOWN);
        width: 11px;
        height: 11px;
        subcontrol-origin: padding;
        subcontrol-position: right center;
        right: 10px;
    }

    QToolButton {
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 10px;
        padding: 6px;
        color: $TEXT_2;
        outline: none;
    }
    QToolButton:hover { background-color: $GHOST_HOVER; color: $TEXT; }
    QToolButton:pressed { background-color: $GHOST_PRESSED; }
    QToolButton:disabled { color: $TEXT_DISABLED; }
    QToolButton[variant="dark"] { color: $CANVAS_MUTED; }
    QToolButton[variant="dark"]:hover { background-color: $CANVAS_HOVER; color: $CANVAS_TEXT; }
    QToolButton[variant="dark"]:pressed { background-color: $CANVAS_BORDER; }
    QToolButton[variant="dark"]:disabled { color: $CANVAS_DISABLED; }
    QToolButton[variant="plain"] { border-radius: 8px; }
    QToolButton[variant="plain"]:hover { background-color: $GHOST_HOVER; }
    QToolButton::menu-indicator { image: none; width: 0px; }

    /* ---------- Frames / cards / menus ---------- */
    QFrame[card="true"] {
        background-color: $CARD;
        border: 1px solid $BORDER_SOFT;
        border-radius: 16px;
    }
    QFrame[card="soft"] {
        background-color: $CARD_SOFT;
        border: 1px solid $BORDER_SOFT;
        border-radius: 14px;
    }
    QFrame[role="divider"] {
        background-color: $BORDER_SOFT;
        border: none;
        max-height: 1px;
        min-height: 1px;
    }
    QFrame[role="dark-divider"] {
        background-color: $CANVAS_BORDER;
        border: none;
        max-width: 1px;
        min-width: 1px;
        margin: 9px 4px;
    }
    QFrame[role="pill"] {
        background-color: $ACCENT_SOFT;
        border: none;
        border-radius: 12px;
    }
    QFrame[role="notice"] {
        background-color: $WARN_SOFT;
        border: 1px solid $WARN_BORDER;
        border-radius: 12px;
    }
    QFrame[role="error-notice"] {
        background-color: $DANGER_SOFT;
        border: 1px solid $DANGER_BORDER;
        border-radius: 12px;
    }
    QFrame[role="success-notice"] {
        background-color: $ACCENT_SOFT;
        border: 1px solid $SUCCESS_BORDER;
        border-radius: 12px;
    }
    QMenu {
        background-color: $CARD;
        color: $TEXT;
        border: 1px solid $BORDER;
        border-radius: 12px;
        padding: 6px;
    }
    QMenu::item {
        padding: 8px 28px 8px 12px;
        border-radius: 8px;
        font-size: 13px;
    }
    QMenu::item:selected {
        background-color: $ACCENT_SOFT;
        color: $ACCENT_TEXT;
    }
    QMenu::item:disabled { color: $TEXT_DISABLED; }
    QMenu::separator {
        height: 1px;
        background: $BORDER_SOFT;
        margin: 5px 8px;
    }
    QMenu::indicator { width: 16px; height: 16px; }

    /* ---------- Scrolling / sliders / progress ---------- */
    QScrollArea { background: transparent; border: none; }
    QScrollBar:vertical {
        background: transparent;
        width: 12px;
        margin: 4px 3px 4px 2px;
    }
    QScrollBar::handle:vertical {
        background: $SCROLL_HANDLE;
        border-radius: 4px;
        min-height: 38px;
    }
    QScrollBar::handle:vertical:hover { background: $SCROLL_HANDLE_HOVER; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
    QScrollBar:horizontal {
        background: transparent;
        height: 12px;
        margin: 2px 4px 3px 4px;
    }
    QScrollBar::handle:horizontal {
        background: $SCROLL_HANDLE;
        border-radius: 4px;
        min-width: 38px;
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
    QScrollBar[variant="dark"]:vertical { width: 12px; }
    QScrollBar[variant="dark"]::handle:vertical { background: $SCROLL_HANDLE_DARK; }
    QScrollBar[variant="dark"]::handle:vertical:hover { background: $SCROLL_HANDLE_DARK_HOVER; }

    QSlider:horizontal { min-height: 24px; }
    QSlider::groove:horizontal {
        height: 4px;
        background: $SLIDER_TRACK;
        border-radius: 2px;
    }
    QSlider::sub-page:horizontal {
        background: $ACCENT;
        border-radius: 2px;
    }
    QSlider::handle:horizontal {
        background: $CARD;
        border: 2px solid $ACCENT;
        width: 14px;
        height: 14px;
        margin: -7px 0;
        border-radius: 9px;
    }
    QSlider::handle:horizontal:hover { background: $ACCENT_SOFT; }
    QSlider::handle:horizontal:disabled { border-color: $TEXT_DISABLED; background: $FIELD_BG_DISABLED; }
    QSlider::sub-page:horizontal:disabled { background: $SLIDER_TRACK_DISABLED; }

    QProgressBar {
        border: none;
        border-radius: 4px;
        background-color: $PROGRESS_BG;
        color: transparent;
        text-align: center;
        min-height: 8px;
        max-height: 8px;
    }
    QProgressBar::chunk {
        background-color: $ACCENT;
        border-radius: 4px;
    }
    QProgressBar[variant="dark"] { background-color: $CANVAS_HOVER; }
    QProgressBar[variant="dark"]::chunk { background-color: $ACCENT; }

    QToolTip {
        background-color: $TOOLTIP_BG;
        color: $TOOLTIP_FG;
        border: 1px solid $TOOLTIP_BORDER;
        border-radius: 6px;
        padding: 5px 8px;
        font-size: 12px;
    }
    QMessageBox { background-color: $BG; }
    QMessageBox QLabel { color: $TEXT; font-size: 13px; }
    QCheckBox, QRadioButton { spacing: 8px; background: transparent; color: $TEXT; }
    QCheckBox:disabled, QRadioButton:disabled { color: $TEXT_DISABLED; }
    QCheckBox::indicator { width: 18px; height: 18px; }
    QCheckBox::indicator:unchecked { image: url($CHECK_OFF); }
    QCheckBox::indicator:checked { image: url($CHECK_ON); }
    QCheckBox::indicator:unchecked:disabled { image: url($CHECK_OFF); }
    QCheckBox::indicator:checked:disabled { image: url($CHECK_ON); }
    QListWidget, QTreeWidget, QTableWidget {
        background-color: $CARD;
        border: 1px solid $BORDER_SOFT;
        border-radius: 12px;
        outline: 0;
        padding: 4px;
        selection-background-color: $ACCENT_SOFT;
        selection-color: $ACCENT_TEXT;
    }
    QHeaderView::section {
        background-color: $HEADER_BG;
        color: $TEXT_2;
        border: none;
        border-bottom: 1px solid $BORDER_SOFT;
        padding: 7px 10px;
        font-size: 12px;
        font-weight: 600;
    }
    QFrame#appToast {
        background-color: $TOAST_BG;
        border: 1px solid $TOAST_BORDER;
        border-radius: 18px;
    }
    QFrame#appToast QLabel {
        background: transparent;
        color: $TOAST_TEXT;
        font-size: 13px;
    }
    QFrame#appToast[kind="error"] {
        background-color: $TOAST_ERROR_BG;
        border-color: $TOAST_ERROR_BORDER;
    }
    QWidget#shellRoot, QWidget#contentRoot, QWidget#welcomePage, QWidget#folderPage {
        background-color: $BG;
    }
    QFrame#sidebar {
        background-color: $SIDEBAR;
        border: none;
        border-right: 1px solid $SIDEBAR_BORDER;
    }
    QFrame#pathBar {
        background-color: $PATHBAR_BG;
        border: 1px solid $PATHBAR_BORDER;
        border-radius: 12px;
    }
    QFrame#emptyIconWrap {
        background-color: $ACCENT_SOFT;
        border-radius: 34px;
    }
    QLabel#welcomeTitle {
        color: $TEXT;
        font-size: 31px;
        font-weight: 700;
        background: transparent;
    }
    QLabel#welcomeSubtitle {
        color: $TEXT_2;
        font-size: 14px;
        background: transparent;
    }
    QLabel#welcomeMeta {
        color: $TEXT_3;
        font-size: 12px;
        background: transparent;
    }
    ElidedLabel#folderTitle {
        color: $TEXT;
        font-size: 27px;
        font-weight: 700;
        background: transparent;
    }
    ElidedLabel#pathLabel {
        color: $TEXT_2;
        font-size: 12px;
        background: transparent;
    }
    QWidget#viewerRoot, QWidget#stageOverlay { background-color: $CANVAS; }
    QFrame#viewerTopBar { background-color: $CANVAS; border: none; }
    QFrame#dirtyBanner {
        background-color: $DIRTY_BG;
        border: 1px solid $DIRTY_BORDER;
        border-radius: 14px;
    }
    QFrame#dirtyBanner QLabel { color: $DIRTY_TEXT; font-size: 12px; background: transparent; }
    QFrame#viewerBar {
        background-color: $VIEWER_BAR_BG;
        border: 1px solid $VIEWER_BAR_BORDER;
        border-radius: 23px;
    }
    QToolButton#viewerNavButton {
        background-color: $CANVAS_BAR;
        border: 1px solid $CANVAS_BORDER;
        border-radius: 23px;
    }
    QToolButton#viewerNavButton:hover {
        background-color: $CANVAS_HOVER;
        border-color: $CANVAS_BORDER;
    }
    QToolButton#viewerNavButton:pressed { background-color: $CANVAS_ELEVATED; }
    QToolButton#viewerNavButton:disabled {
        background-color: $CANVAS_BAR;
        border-color: $CANVAS_BORDER;
    }
    ElidedLabel#viewerTitle {
        color: $CANVAS_TEXT;
        font-size: 15px;
        font-weight: 600;
        background: transparent;
    }
    """
    # Template substitution is avoided because QSS rules themselves use
    # braces; plain token replacement is simple and predictable.
    qss = template
    # Longest keys first so $TEXT_2 is not mangled by replacing $TEXT first.
    for key, value in sorted(tokens.items(), key=lambda pair: len(pair[0]), reverse=True):
        qss = qss.replace("$" + key, value)
    return qss


def apply_theme(app: QApplication) -> None:
    """Apply Fusion base style, the active palette, font and stylesheet."""

    app.setStyle("Fusion")
    app.setFont(make_font(13))
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(CARD))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(CARD_SOFT))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(TOOLTIP_BG))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TOOLTIP_FG))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(CARD))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#FFFFFF"))
    palette.setColor(QPalette.ColorRole.Link, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(ACCENT_FG))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(TEXT_3))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, QColor(FIELD_BG_DISABLED))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, QColor(FIELD_BG_DISABLED))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(TEXT_DISABLED))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(TEXT_DISABLED))
    app.setPalette(palette)
    app.setStyleSheet(build_stylesheet())


def repolish(widget: QWidget) -> None:
    """Re-apply stylesheet rules after changing a dynamic property."""

    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()
