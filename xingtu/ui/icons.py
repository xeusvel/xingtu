"""Hand-drawn, tintable SVG icons and the 星图 brand mark.

No external icon pack or image assets are used. Icons are rendered from inline
SVG so they stay razor sharp on any Windows display scale.
"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .. import config
from . import theme

_SVG_HEAD = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
)
_SVG_TAIL = "</svg>"


def _stroke(*elements: str) -> str:
    return "".join(elements)


# Each value is the body of a 24x24 outline icon. {color} is substituted when
# rendering (also useful for fills in a couple of glyphs).
_BODIES: dict[str, str] = {
    "folder": _stroke(
        '<path d="M3.5 7.6A2.1 2.1 0 0 1 5.6 5.5h3.2a2 2 0 0 1 1.5.7l1.3 1.6h6.8a2.1 2.1 0 0 1 2.1 2.1v7.5a2.1 2.1 0 0 1-2.1 2.1H5.6a2.1 2.1 0 0 1-2.1-2.1z"/>',
    ),
    "folder-open": _stroke(
        '<path d="M3.5 8V6.4a2 2 0 0 1 2-2h3.2a2 2 0 0 1 1.5.7l1.4 1.7h6.9a2 2 0 0 1 2 2v1.4"/>',
        '<path d="M3.5 10.2h16.8a1.5 1.5 0 0 1 1.45 1.9l-1.6 6.1a2.2 2.2 0 0 1-2.1 1.6H5.3a2 2 0 0 1-2-1.7L2.4 13.9a2 2 0 0 1 1.1-3.7z"/>',
    ),
    "image": _stroke(
        '<rect x="3" y="4" width="18" height="16" rx="3"/>',
        '<circle cx="8.5" cy="9.5" r="1.5"/>',
        '<path d="M20.8 15.8l-4.2-4.2a1.6 1.6 0 0 0-2.3 0L5.2 19.5"/>',
    ),
    "images": _stroke(
        '<rect x="8" y="7.5" width="12.5" height="12.5" rx="2.6"/>',
        '<path d="M16.5 3.5H6A2.5 2.5 0 0 0 3.5 6v10.5"/>',
        '<circle cx="12" cy="11.8" r="1.15"/>',
        '<path d="M20.5 16.3l-2.7-2.7a1.2 1.2 0 0 0-1.7 0l-3.4 3.4"/>',
    ),
    "arrow-left": _stroke('<path d="M19 12H5"/>', '<path d="M11 18l-6-6 6-6"/>'),
    "arrow-right": _stroke('<path d="M5 12h14"/>', '<path d="M13 6l6 6-6 6"/>'),
    "chevron-left": _stroke('<path d="M14.5 6l-6 6 6 6"/>'),
    "chevron-right": _stroke('<path d="M9.5 6l6 6-6 6"/>'),
    "chevron-down": _stroke('<path d="M6 9.5l6 6 6-6"/>'),
    "chevron-up": _stroke('<path d="M6 14.5l6-6 6 6"/>'),
    "search": _stroke('<circle cx="11" cy="11" r="7"/>', '<path d="M20.5 20.5l-4.2-4.2"/>'),
    "close": _stroke('<path d="M6 6l12 12M18 6L6 18"/>'),
    "rotate-ccw": _stroke(
        '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/>',
        '<path d="M3 3v5h5"/>',
    ),
    "rotate-cw": _stroke(
        '<path d="M21 12a9 9 0 1 1-9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/>',
        '<path d="M21 3v5h-5"/>',
    ),
    "crop": _stroke('<path d="M6 2v14a2 2 0 0 0 2 2h14"/>', '<path d="M18 22V8a2 2 0 0 0-2-2H2"/>'),
    "sliders": _stroke(
        '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h8M16 18h4"/>',
        '<circle cx="15" cy="6" r="2"/>',
        '<circle cx="9" cy="12" r="2"/>',
        '<circle cx="14" cy="18" r="2"/>',
    ),
    "maximize": _stroke(
        '<path d="M8 3H5a2 2 0 0 0-2 2v3"/>',
        '<path d="M21 8V5a2 2 0 0 0-2-2h-3"/>',
        '<path d="M3 16v3a2 2 0 0 0 2 2h3"/>',
        '<path d="M16 21h3a2 2 0 0 0 2-2v-3"/>',
    ),
    "minimize": _stroke(
        '<path d="M8 3v3a2 2 0 0 1-2 2H3"/>',
        '<path d="M21 8h-3a2 2 0 0 1-2-2V3"/>',
        '<path d="M3 16h3a2 2 0 0 1 2 2v3"/>',
        '<path d="M16 21v-3a2 2 0 0 1 2-2h3"/>',
    ),
    "zoom-in": _stroke(
        '<circle cx="11" cy="11" r="7"/>',
        '<path d="M20.5 20.5l-4.2-4.2"/>',
        '<path d="M8 11h6M11 8v6"/>',
    ),
    "zoom-out": _stroke(
        '<circle cx="11" cy="11" r="7"/>',
        '<path d="M20.5 20.5l-4.2-4.2"/>',
        '<path d="M8 11h6"/>',
    ),
    "fit": _stroke(
        '<path d="M3 8V5a2 2 0 0 1 2-2h3"/>',
        '<path d="M16 3h3a2 2 0 0 1 2 2v3"/>',
        '<path d="M21 16v3a2 2 0 0 1-2 2h-3"/>',
        '<path d="M8 21H5a2 2 0 0 1-2-2v-3"/>',
        '<rect x="8" y="8" width="8" height="8" rx="1.5"/>',
    ),
    "download": _stroke(
        '<path d="M12 3v12"/>',
        '<path d="M8 11l4 4 4-4"/>',
        '<path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
    ),
    "desktop": _stroke(
        '<rect x="3" y="4" width="18" height="12" rx="2.5"/>',
        '<path d="M8 20h8M12 16v4"/>',
    ),
    "clock": _stroke('<circle cx="12" cy="12" r="9"/>', '<path d="M12 7v5l3 2"/>'),
    "sort": _stroke(
        '<path d="M4 7h10M4 12h7M4 17h4"/>',
        '<path d="M18 5v14m0 0 3-3m-3 3-3-3"/>',
    ),
    "refresh": _stroke(
        '<path d="M20 11a8 8 0 0 0-14.9-3"/>',
        '<path d="M4 4v4h4"/>',
        '<path d="M4 13a8 8 0 0 0 14.9 3"/>',
        '<path d="M20 20v-4h-4"/>',
    ),
    "more": (
        '<circle cx="5" cy="12" r="1.6" fill="{color}" stroke="none"/>'
        '<circle cx="12" cy="12" r="1.6" fill="{color}" stroke="none"/>'
        '<circle cx="19" cy="12" r="1.6" fill="{color}" stroke="none"/>'
    ),
    "check": _stroke('<path d="M5 12.5l4.5 4.5L19 6.5"/>'),
    "warning": _stroke(
        '<path d="M10.3 4.3L2.5 17.8A2 2 0 0 0 4.2 20.8h15.6a2 2 0 0 0 1.7-3l-7.8-13.5a2 2 0 0 0-3.4 0z"/>',
        '<path d="M12 9v4.5"/>',
        '<path d="M12 17h.01"/>',
    ),
    "info": _stroke('<circle cx="12" cy="12" r="9"/>', '<path d="M12 11v5"/>', '<path d="M12 8h.01"/>'),
    "shield": _stroke(
        '<path d="M12 3l7 3v5.3c0 4.4-2.8 7.8-7 9.7-4.2-1.9-7-5.3-7-9.7V6z"/>',
        '<path d="M9 12l2.2 2.2L15.3 10"/>',
    ),
    "external": _stroke(
        '<path d="M14 4h6v6M20 4l-9 9"/>',
        '<path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10"/>',
    ),
    "edit": _stroke(
        '<path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0 0-3L17 5a2.1 2.1 0 0 0-3 0L3.5 15.5V20z"/>',
        '<path d="M13 6l5 5"/>',
    ),
    "save": _stroke(
        '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>',
        '<path d="M17 21v-8H7v8"/>',
        '<path d="M7 3v5h8"/>',
    ),
    "undo": _stroke('<path d="M9 14L4 9l5-5"/>', '<path d="M4 9h10a6 6 0 0 1 0 12h-4"/>'),
    "swap": _stroke(
        '<path d="M17 2.5l4 4-4 4"/>',
        '<path d="M3 11.5V10a4 4 0 0 1 4-4h14"/>',
        '<path d="M7 21.5l-4-4 4-4"/>',
        '<path d="M21 12.5V14a4 4 0 0 1-4 4H3"/>',
    ),
    "rename": _stroke(
        '<path d="M4 7V5h16v2M12 5v14M9 19h6"/>',
    ),
    "grid": _stroke(
        '<rect x="3.5" y="3.5" width="7" height="7" rx="1.7"/>',
        '<rect x="13.5" y="3.5" width="7" height="7" rx="1.7"/>',
        '<rect x="3.5" y="13.5" width="7" height="7" rx="1.7"/>',
        '<rect x="13.5" y="13.5" width="7" height="7" rx="1.7"/>',
    ),
    "page": _stroke(
        '<path d="M14 2.5H6.5a2 2 0 0 0-2 2v15a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V8z"/>',
        '<path d="M14 2.5V8h5.5"/>',
    ),
    "file": _stroke(
        '<path d="M14 2.5H6.5a2 2 0 0 0-2 2v15a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V8z"/>',
        '<path d="M14 2.5V8h5.5"/>',
        '<path d="M8.5 13h7M8.5 16.5h5"/>',
    ),
    "plus": _stroke('<path d="M12 5v14M5 12h14"/>'),
    "minus": _stroke('<path d="M5 12h14"/>'),
    "sparkle": _stroke(
        '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/>',
        '<path d="M19 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>',
    ),
    "settings": _stroke(
        '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>',
        '<circle cx="12" cy="12" r="3"/>',
    ),
    "sun": _stroke(
        '<circle cx="12" cy="12" r="4"/>',
        '<path d="M12 2.5v2M12 19.5v2M4.2 4.2l1.5 1.5M18.3 18.3l1.5 1.5M2.5 12h2M19.5 12h2M4.2 19.8l1.5-1.5M18.3 5.7l1.5-1.5"/>',
    ),
    "moon": _stroke(
        '<path d="M20.2 14.2A8.2 8.2 0 0 1 9.8 3.8a8.4 8.4 0 1 0 10.4 10.4z"/>',
    ),
    "play": _stroke('<path d="M8 5.2v13.6a.8.8 0 0 0 1.2.7l11-6.8a.8.8 0 0 0 0-1.4l-11-6.8A.8.8 0 0 0 8 5.2z" fill="{color}" stroke="none"/>'),
    "pause": _stroke(
        '<rect x="6.2" y="5" width="4" height="14" rx="1.3" fill="{color}" stroke="none"/>',
        '<rect x="13.8" y="5" width="4" height="14" rx="1.3" fill="{color}" stroke="none"/>',
    ),
    "trash": _stroke(
        '<path d="M4 7h16M9 7V4.8h6V7M6.5 7l.8 12.5a1.6 1.6 0 0 0 1.6 1.5h6.2a1.6 1.6 0 0 0 1.6-1.5L17.5 7"/>',
        '<path d="M10 11v6M14 11v6"/>',
    ),
}


LOGO_SVG = r"""
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">
  <defs>
    <linearGradient id="bg" x1="30" y1="20" x2="228" y2="240" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#FFB54F"/>
      <stop offset="0.5" stop-color="#F67C2E"/>
      <stop offset="1" stop-color="#CF4A16"/>
    </linearGradient>
    <radialGradient id="glow" cx="0" cy="0" r="1" gradientTransform="translate(74 54) rotate(48) scale(165)">
      <stop offset="0" stop-color="#FFE7AD" stop-opacity="0.62"/>
      <stop offset="1" stop-color="#FFE7AD" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="eye" x1="58" y1="92" x2="196" y2="176" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#FFFEF9"/>
      <stop offset="1" stop-color="#FFEACB"/>
    </linearGradient>
    <radialGradient id="iris" cx="0" cy="0" r="1" gradientTransform="translate(122 120) rotate(52) scale(45)">
      <stop offset="0" stop-color="#FFB45C"/>
      <stop offset="0.48" stop-color="#B45118"/>
      <stop offset="1" stop-color="#501D08"/>
    </radialGradient>
    <linearGradient id="star" x1="116" y1="108" x2="142" y2="158" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#FFFDF3"/>
      <stop offset="1" stop-color="#FFD98B"/>
    </linearGradient>
  </defs>
  <rect width="256" height="256" fill="url(#bg)"/>
  <rect width="256" height="256" fill="url(#glow)"/>
  <circle cx="214" cy="40" r="74" fill="#FFF2D2" opacity="0.10"/>
  <circle cx="16" cy="244" r="92" fill="#7A2509" opacity="0.30"/>
  <!-- 星座连线：把「星图」画进眼睛上方的夜空 -->
  <path d="M41 65L65 45L94 60L120 43" fill="none" stroke="#FFE8BB" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" opacity="0.72"/>
  <circle cx="41" cy="65" r="3.4" fill="#FFF2D4" opacity="0.92"/>
  <circle cx="65" cy="45" r="4.0" fill="#FFF2D4" opacity="0.96"/>
  <circle cx="94" cy="60" r="3.1" fill="#FFF2D4" opacity="0.88"/>
  <circle cx="120" cy="43" r="3.6" fill="#FFF2D4" opacity="0.94"/>
  <!-- 眼睛 / 镜片：星图的「图」 -->
  <path d="M34 132C72 78 184 78 222 132C184 186 72 186 34 132Z" fill="url(#eye)"/>
  <circle cx="128" cy="132" r="37" fill="#3B1607"/>
  <circle cx="128" cy="132" r="31" fill="url(#iris)"/>
  <!-- 瞳孔是一颗北极星 -->
  <path d="M128 103L137.5 122.5L157 132L137.5 141.5L128 161L118.5 141.5L99 132L118.5 122.5Z" fill="url(#star)"/>
  <circle cx="117" cy="116" r="4.2" fill="#FFFFFF" opacity="0.68"/>
  <!-- 右上角主星，延续旧标志的一颗亮星 -->
  <path d="M198 54l6.2 14.8L219 75l-14.8 6.2L198 96l-6.2-14.8L177 75l14.8-6.2z" fill="#FFEDC0"/>
  <circle cx="168" cy="52" r="2.3" fill="#FFE7B4" opacity="0.9"/>
  <circle cx="221" cy="105" r="2.4" fill="#FFE7B4" opacity="0.75"/>
</svg>
"""


def _svg_body(name: str, color: str) -> str:
    body = _BODIES.get(name)
    if body is None:
        raise KeyError(f"Unknown icon: {name}")
    return _SVG_HEAD + body + _SVG_TAIL


@lru_cache(maxsize=1024)
def _render_svg(svg: str, size: int, scale: int = 2) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("Invalid SVG")
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
    painter.end()
    pixmap.setDevicePixelRatio(float(scale))
    return pixmap


def pixmap(name: str, color: str | None = None, size: int = 20) -> QPixmap:
    """Return a tinted QPixmap at the requested logical size."""

    svg = _svg_body(name, color or theme.TEXT_2).replace("{color}", color or theme.TEXT_2)
    return _render_svg(svg, size)


def icon(
    name: str,
    color: str | None = None,
    size: int = 20,
    *,
    active_color: str | None = None,
    disabled_color: str | None = None,
) -> QIcon:
    """Build a QIcon with Normal / optional Active and Disabled variants."""

    base_color = color or theme.TEXT_2
    result = QIcon()
    normal = pixmap(name, base_color, size)
    result.addPixmap(normal, QIcon.Mode.Normal, QIcon.State.Off)
    result.addPixmap(normal, QIcon.Mode.Normal, QIcon.State.On)
    if active_color:
        active = pixmap(name, active_color, size)
        result.addPixmap(active, QIcon.Mode.Active, QIcon.State.Off)
        result.addPixmap(active, QIcon.Mode.Active, QIcon.State.On)
    if disabled_color:
        disabled = pixmap(name, disabled_color, size)
        result.addPixmap(disabled, QIcon.Mode.Disabled, QIcon.State.Off)
        result.addPixmap(disabled, QIcon.Mode.Disabled, QIcon.State.On)
    return result


def render_logo(size: int = 40, scale: int = 3) -> QPixmap:
    """Render the 星图 mark with a true rounded-square clip.

    Qt's SVG renderer does not reliably apply clipPath here, so the rounded
    tile is clipped with QPainter after rasterising the full-bleed artwork.
    """

    pixel = size * scale
    pixmap = QPixmap(pixel, pixel)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    clip = QPainterPath()
    radius = pixel * (58.0 / 256.0)
    clip.addRoundedRect(QRectF(0, 0, pixel, pixel), radius, radius)
    painter.setClipPath(clip)
    renderer = QSvgRenderer(QByteArray(LOGO_SVG.encode("utf-8")))
    renderer.render(painter, QRectF(0, 0, pixel, pixel))
    painter.end()
    pixmap.setDevicePixelRatio(float(scale))
    return pixmap


@lru_cache(maxsize=32)
def logo_pixmap(size: int = 40) -> QPixmap:
    """The 星图 app mark (warm-orange star-map tile with a starry eye)."""

    return render_logo(size, 3)


@lru_cache(maxsize=1)
def app_icon() -> QIcon:
    ico_path = config.asset_dir() / "xingtu.ico"
    if ico_path.is_file():
        icon_obj = QIcon(str(ico_path))
        if not icon_obj.isNull():
            return icon_obj
    result = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        result.addPixmap(logo_pixmap(size))
    return result


def icon_names() -> list[str]:
    return sorted(_BODIES)
