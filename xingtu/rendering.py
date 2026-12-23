"""Decoding, metadata probing and thumbnail rendering for XingTu.

This module deliberately has **no Qt imports** and keeps no mutable global
state.  Every public function creates (and closes) its own Pillow, pdfium or
psd-tools handles, so it is safe to call from worker threads.  PDFium itself
forbids concurrent native calls even on separate documents, so the PDF/AI
path is serialised with a process-wide lock; image and PSD decoding remains
parallel.

The public contract is documented in ``docs/architecture.md``:

``MediaRenderError`` / ``MediaInfo`` / ``probe_media`` / ``load_media`` /
``render_thumbnail``.
"""

from __future__ import annotations

import math
import operator
import gzip
import io
import re
import struct
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from . import config, hdr_formats

try:  # HEIC/HEIF decoding through Pillow's registered opener.
    from pillow_heif import register_heif_opener as _register_heif_opener

    _register_heif_opener()
except Exception:  # noqa: BLE001 - optional; ordinary images still work
    _register_heif_opener = None

__all__ = [
    "MediaRenderError",
    "MediaInfo",
    "probe_media",
    "load_media",
    "render_thumbnail",
    "render_quality_thumbnail",
]

# PDF/AI pages are vector; without an explicit max_side render at 2x page
# points (144 DPI), but never beyond ~2400 px on the longest side.
DEFAULT_DOCUMENT_SCALE = 2.0
DEFAULT_DOCUMENT_MAX_SIDE = 2400

_EXIF_ORIENTATION_TAG = 0x0112
_SWAP_ORIENTATIONS = frozenset({5, 6, 7, 8})
_KINDS = frozenset(
    {config.KIND_IMAGE, config.KIND_PSD, config.KIND_PDF, config.KIND_AI}
)

# PSD colour modes (psd-tools ``ColorMode`` values) and their colour channels.
# A PSD with more channels than these carries extra/alpha channels.
_PSD_BASE_CHANNELS = {0: 1, 1: 1, 2: 1, 3: 3, 4: 4, 7: 1, 8: 1, 9: 3}
_PSD_RESOURCE_VERSION_INFO = 1057

_SVG_EXTS = frozenset({".svg", ".svgz"})
_HDR_EXTS = frozenset(config.HDR_EXTENSIONS)
_RAW_EXTS = frozenset(config.RAW_EXTENSIONS)
_CAD_EXTS = frozenset(config.CAD_EXTENSIONS)

# User-facing messages.  ``str(MediaRenderError)`` must be safe to display.
_MSG_MISSING = "找不到文件：{name}。它可能已被移动或删除。"
_MSG_NOT_FILE = "无法打开「{name}」：它不是一个文件。"
_MSG_EMPTY = "文件「{name}」是空的（0 字节），无法显示。"
_MSG_UNREADABLE = "无法读取文件「{name}」。请检查文件权限，或确认它没有被其他程序占用。"
_MSG_BAD_IMAGE = "无法打开这张图片，文件可能已损坏或格式不受支持。"
_MSG_BAD_PSD = "无法打开这个 PSD 文件，文件可能已损坏或版本不受支持。"
_MSG_BAD_PDF = "无法打开这个 PDF 文件，它可能已损坏或受密码保护。"
_MSG_BAD_AI = "无法打开这个 AI 文件，它可能已损坏或不是有效的 PDF 兼容文件。"
_MSG_AI_NOT_PDF = (
    "这个 AI 文件不是 PDF 兼容格式，无法预览。"
    "请在 Illustrator 中保存时勾选「创建 PDF 兼容文件」，或先导出为 PDF 再查看。"
)
_MSG_BAD_PAGE = "页码超出范围：这份文档共有 {count} 页。"
_MSG_INVALID_PAGE = "页码参数无效。"
_MSG_NO_PAGES = "这份文档没有可显示的页面。"
_MSG_BAD_PAGE_SIZE = "这个页面的尺寸异常，无法显示。"
_MSG_BAD_HIGHDEPTH = "无法显示这张高色深（16/32 位）图片。"
_MSG_BAD_COLOR = "无法转换这张图片的颜色格式。"
_MSG_SIZE_ARG = "尺寸参数无效，必须是不小于 1 的整数。"
_MSG_BAD_BACKGROUND = "背景颜色无效，需要提供三个 0～255 之间的整数。"
_MSG_BAD_PATH = "文件路径无效。"
_MSG_UNSUPPORTED = "不支持的文件类型：{suffix}。"
_MSG_NO_PDFIUM = "缺少 PDF 渲染组件，暂时无法查看 PDF / AI 文件。"
_MSG_NO_PSD_TOOLS = "缺少 PSD 解码组件，暂时无法查看 PSD 文件。"
_MSG_NO_SVG = "缺少 SVG 渲染组件，暂时无法查看 SVG 文件。"
_MSG_NO_RAW = "缺少 RAW 解码组件，暂时无法查看相机 RAW 文件。"
_MSG_NO_CAD = "缺少 CAD 读取组件，暂时无法查看 CAD 图纸。"
_MSG_BAD_SVG = "无法打开这个 SVG 文件，它可能已损坏或包含不受支持的资源。"
_MSG_BAD_RAW = "无法打开这个 RAW 文件，它可能已损坏或相机型号暂不受支持。"
_MSG_BAD_CAD = "无法打开这个 CAD 图纸，它可能已损坏或版本不受支持。"


class MediaRenderError(Exception):
    """带面向用户的中文消息（str(exc) 可直接显示）。"""


@dataclass(frozen=True)
class MediaInfo:
    kind: str  # image | psd | pdf | ai
    width: int  # 显示方向上的宽；PDF/AI 的单位是点（pt）
    height: int
    page_count: int = 1  # 图片/PSD=1；PDF/AI 为页数
    has_alpha: bool = False
    is_hdr: bool = False  # HDR/EXR: scene-linear float source, preview is tone-mapped SDR


# ---------------------------------------------------------------------------
# Small validation / path helpers
# ---------------------------------------------------------------------------


def _require_file(path: Any) -> Path:
    """Return *path* as a Path, or raise a friendly error for bad inputs."""

    try:
        p = Path(path)
    except (TypeError, ValueError) as exc:
        raise MediaRenderError(_MSG_BAD_PATH) from exc
    name = p.name or str(p)
    try:
        stat = p.stat()
    except (OSError, ValueError) as exc:
        raise MediaRenderError(_MSG_MISSING.format(name=name)) from exc
    try:
        is_file = p.is_file()
    except OSError:
        is_file = False
    if not is_file:
        raise MediaRenderError(_MSG_NOT_FILE.format(name=name))
    if stat.st_size == 0:
        raise MediaRenderError(_MSG_EMPTY.format(name=name))
    return p


def _resolve_kind(path: Path, kind: str | None) -> str:
    if kind in _KINDS:
        return kind  # type: ignore[return-value]
    suffix = path.suffix.lower()
    if suffix in config.IMAGE_EXTENSIONS:
        return config.KIND_IMAGE
    if suffix in config.PSD_EXTENSIONS:
        return config.KIND_PSD
    if suffix in config.PDF_EXTENSIONS:
        return config.KIND_PDF
    if suffix in config.AI_EXTENSIONS:
        return config.KIND_AI
    raise MediaRenderError(_MSG_UNSUPPORTED.format(suffix=suffix or "（无扩展名）"))


def _validate_max_side(max_side: Any) -> int | None:
    if max_side is None:
        return None
    if isinstance(max_side, bool):
        raise MediaRenderError(_MSG_SIZE_ARG)
    try:
        value = operator.index(max_side)
    except TypeError as exc:
        raise MediaRenderError(_MSG_SIZE_ARG) from exc
    if value < 1:
        raise MediaRenderError(_MSG_SIZE_ARG)
    return value


def _validate_page(page: Any) -> int:
    if isinstance(page, bool):
        raise MediaRenderError(_MSG_INVALID_PAGE)
    try:
        return operator.index(page)
    except TypeError as exc:
        raise MediaRenderError(_MSG_INVALID_PAGE) from exc


def _normalize_background(
    background: Any,
) -> tuple[int, int, int] | None:
    if background is None:
        return None
    if isinstance(background, (str, bytes, bytearray)):
        raise MediaRenderError(_MSG_BAD_BACKGROUND)
    try:
        values = tuple(background)
    except TypeError as exc:
        raise MediaRenderError(_MSG_BAD_BACKGROUND) from exc
    if len(values) != 3:
        raise MediaRenderError(_MSG_BAD_BACKGROUND)
    channels: list[int] = []
    for value in values:
        if isinstance(value, bool):
            raise MediaRenderError(_MSG_BAD_BACKGROUND)
        try:
            channel = operator.index(value)
        except TypeError as exc:
            raise MediaRenderError(_MSG_BAD_BACKGROUND) from exc
        if not 0 <= channel <= 255:
            raise MediaRenderError(_MSG_BAD_BACKGROUND)
        channels.append(channel)
    return (channels[0], channels[1], channels[2])


# ---------------------------------------------------------------------------
# Pillow image helpers
# ---------------------------------------------------------------------------


def _exif_orientation(image: Image.Image) -> int:
    # Pillow's PNG reader calls ``load()`` from getexif() when the file has no
    # eXIf chunk; skip that so probe_media does not decode whole PNGs.  PNGs
    # that do carry EXIF expose it as ``info["exif"]`` right after open().
    try:
        if image.format == "PNG" and "exif" not in image.info:
            return 1
        value = image.getexif().get(_EXIF_ORIENTATION_TAG, 1)
        return int(value) if value else 1
    except Exception:
        return 1


def _has_alpha(image: Image.Image) -> bool:
    if image.mode in ("RGBA", "LA", "PA", "RGBa", "La"):
        return True
    return "transparency" in image.info


def _high_depth_to_rgb(image: Image.Image) -> Image.Image:
    """Map 16/32-bit integer and float greyscale to a viewable RGB image.

    Pillow's generic ``convert("RGB")`` clips these modes at 255 (a 16-bit
    value of 1000 becomes white), so scale the measured range to 0..255.
    """

    try:
        if image.mode.startswith("I;16"):
            source = image.convert("I")
            scaled = source.point(lambda value: value / 257.0)
        elif image.mode == "I":
            low, high = image.getextrema()
            if high is None or not math.isfinite(float(high)) or high <= 0:
                return Image.new("RGB", image.size, (0, 0, 0))
            if high <= 255:
                scaled = image
            elif high <= 65535:
                scaled = image.point(lambda value: value / 257.0)
            else:
                factor = 255.0 / float(high)
                scaled = image.point(lambda value, f=factor: value * f)
        else:  # "F": floating point greyscale
            low, high = image.getextrema()
            if high is None or not math.isfinite(float(high)) or high <= 0:
                return Image.new("RGB", image.size, (0, 0, 0))
            factor = 255.0 / float(high)
            scaled = image.point(lambda value, f=factor: value * f)
        return scaled.convert("L").convert("RGB")
    except MediaRenderError:
        raise
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_HIGHDEPTH) from exc


def _to_display(image: Image.Image) -> Image.Image:
    """Return a detached RGB or RGBA copy that is safe to hand to the UI."""

    mode = image.mode
    try:
        if mode == "RGB":
            return image.copy()
        if mode == "RGBA":
            return image.copy()
        if mode == "P":
            if "transparency" in image.info:
                return image.convert("RGBA")
            return image.convert("RGB")
        if mode == "PA":
            return image.convert("RGBA")
        if mode in ("LA", "RGBa", "La"):
            try:
                return image.convert("RGBA")
            except Exception:
                return image.convert("RGB")
        if mode == "1":
            return image.convert("RGB")
        if mode == "L":
            return image.convert("RGB")
        if mode in ("I", "F") or mode.startswith("I;16"):
            return _high_depth_to_rgb(image)
        # CMYK, YCbCr, LAB, HSV, RGBX and any other exotic mode.
        return image.convert("RGB")
    except MediaRenderError:
        raise
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_COLOR) from exc


def _fit_longest(image: Image.Image, max_side: int | None) -> Image.Image:
    """Downscale so the longest side is <= max_side (never upscales)."""

    if max_side is None:
        return image
    width, height = image.size
    longest = max(width, height)
    if longest <= max_side:
        return image
    ratio = max_side / float(longest)
    new_width = min(max_side, max(1, int(round(width * ratio))))
    new_height = min(max_side, max(1, int(round(height * ratio))))
    if (new_width, new_height) == (width, height):
        return image
    return image.resize((new_width, new_height), Image.Resampling.LANCZOS)


def _flatten(image: Image.Image, background: tuple[int, int, int] | None) -> Image.Image:
    """Place an RGBA image on an opaque background when one was requested."""

    if background is None or image.mode != "RGBA":
        return image
    red, green, blue = background
    base = Image.new("RGBA", image.size, (red, green, blue, 255))
    return Image.alpha_composite(base, image).convert("RGB")


def _finish(
    image: Image.Image,
    max_side: int | None,
    background: tuple[int, int, int] | None,
) -> Image.Image:
    result = _to_display(image)
    result = _fit_longest(result, max_side)
    result = _flatten(result, background)
    return result


def _decode_pillow(path: Path, *, draft_side: int | None = None) -> Image.Image:
    """Decode the first frame of *path* with Pillow, upright and displayable.

    The file handle is closed before returning; the result is a detached copy.
    """

    with Image.open(path) as handle:
        # JPEG can be decoded at a reduced DCT scale; this is what keeps
        # thumbnails of very large photos cheap.  ``draft`` only shrinks, and
        # only supports these modes, so silently ignore anything else.
        if (
            draft_side is not None
            and handle.format == "JPEG"
            and handle.mode in ("RGB", "L", "CMYK")
        ):
            try:
                handle.draft(handle.mode, (draft_side, draft_side))
            except Exception:
                pass
        handle.load()  # first frame only (GIF/TIFF); ICO picks its largest size
        try:
            oriented = ImageOps.exif_transpose(handle)
        except Exception:
            # Broken EXIF should not make an otherwise readable image fail.
            oriented = handle.copy()
        return _to_display(oriented)


# ---------------------------------------------------------------------------
# Extra image formats: SVG (resvg), camera RAW (rawpy), CAD (cadkit + resvg)
# ---------------------------------------------------------------------------


def _svg_intrinsic_size(path: Path) -> tuple[int, int] | None:
    """Read width/height/viewBox from an SVG without rasterising it."""

    try:
        if path.suffix.lower() == ".svgz":
            with gzip.open(path, "rb") as handle:
                root = ET.parse(handle).getroot()
        else:
            root = ET.parse(path).getroot()
    except Exception:  # noqa: BLE001 - malformed SVG falls back to rendering
        return None

    def number(value: str | None) -> float | None:
        if not value:
            return None
        match = re.match(r"^\s*([0-9]*\.?[0-9]+)\s*(px|pt|pc|mm|cm|in|%)?\s*$", str(value).lower())
        if not match:
            return None
        amount = float(match.group(1))
        unit = match.group(2) or "px"
        scale = {
            "px": 1.0,
            "pt": 96.0 / 72.0,
            "pc": 16.0,
            "mm": 96.0 / 25.4,
            "cm": 96.0 / 2.54,
            "in": 96.0,
        }.get(unit)
        if scale is None:
            return None
        return amount * scale if amount > 0 else None

    width = number(root.get("width"))
    height = number(root.get("height"))
    view_w = view_h = None
    view_box = root.get("viewBox")
    if view_box:
        parts = re.split(r"[,\s]+", view_box.strip())
        if len(parts) == 4:
            try:
                view_w, view_h = abs(float(parts[2])), abs(float(parts[3]))
            except ValueError:
                view_w = view_h = None
    if width and height:
        return max(1, int(round(width))), max(1, int(round(height)))
    if view_w and view_h:
        if width and not height:
            return max(1, int(round(width))), max(1, int(round(width * view_h / view_w)))
        if height and not width:
            return max(1, int(round(height * view_w / view_h))), max(1, int(round(height)))
        return max(1, int(round(view_w))), max(1, int(round(view_h)))
    return None


def _render_svg(path: Path, target: int) -> Image.Image:
    try:
        import resvg_py
    except Exception as exc:  # pragma: no cover - optional dependency
        raise MediaRenderError(_MSG_NO_SVG) from exc
    intrinsic = _svg_intrinsic_size(path)
    width = max(32, int(target))
    if intrinsic:
        iw, ih = intrinsic
        if ih > iw:  # tall SVG: keep the height around the target
            width = max(32, int(round(width * iw / max(1, ih))))
    try:
        png = resvg_py.svg_to_bytes(svg_path=str(path), width=width)
        image = Image.open(io.BytesIO(png))
        image.load()
        return _to_display(image)
    except MediaRenderError:
        raise
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_SVG) from exc


def _probe_svg(path: Path) -> MediaInfo:
    size = _svg_intrinsic_size(path)
    if size is None:
        image = _render_svg(path, 1024)
        size = image.size
    return MediaInfo(
        kind=config.KIND_IMAGE,
        width=int(size[0]),
        height=int(size[1]),
        page_count=1,
        has_alpha=True,
    )


def _probe_raw(path: Path) -> MediaInfo:
    try:
        import rawpy
    except Exception as exc:  # pragma: no cover - optional dependency
        raise MediaRenderError(_MSG_NO_RAW) from exc
    try:
        with rawpy.imread(str(path)) as raw:
            sizes = raw.sizes
            width, height = int(sizes.width), int(sizes.height)
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_RAW) from exc
    if width <= 0 or height <= 0:
        raise MediaRenderError(_MSG_BAD_RAW)
    return MediaInfo(
        kind=config.KIND_IMAGE,
        width=width,
        height=height,
        page_count=1,
        has_alpha=False,
    )


def _load_raw_image(path: Path, *, thumbnail: bool) -> Image.Image:
    try:
        import rawpy
    except Exception as exc:  # pragma: no cover - optional dependency
        raise MediaRenderError(_MSG_NO_RAW) from exc
    try:
        with rawpy.imread(str(path)) as raw:
            if thumbnail:
                try:
                    thumb = raw.extract_thumb()
                    thumb_format = getattr(thumb, "format", None)
                    if thumb_format in (
                        getattr(rawpy.ThumbFormat, "JPEG", None),
                        getattr(rawpy.ThumbFormat, "PNG", None),
                    ):
                        image = Image.open(io.BytesIO(thumb.data))
                        image.load()
                        return _to_display(image)
                except Exception:
                    pass  # fall back to a half-size demosaic
            sizes = getattr(raw, "sizes", None)
            pixels = int(getattr(sizes, "width", 0)) * int(getattr(sizes, "height", 0))
            half_size = thumbnail or pixels > 24_000_000
            rgb = raw.postprocess(
                half_size=half_size,
                use_camera_wb=True,
                output_bps=8,
                no_auto_bright=False,
            )
            return _to_display(Image.fromarray(rgb))
    except MediaRenderError:
        raise
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_RAW) from exc


def _render_cad(path: Path, target: int) -> Image.Image:
    try:
        import cadkit
        import resvg_py
    except Exception as exc:  # pragma: no cover - optional dependencies
        raise MediaRenderError(_MSG_NO_CAD) from exc
    try:
        document = cadkit.read(str(path))
        width = float(max(160, int(target)))
        svg = document.to_svg(
            width=width,
            stroke=1.0,
            background="#ffffff",
            text=True,
            expand_blocks=True,
            images=True,
            include_hidden_layers=False,
        )
        png = resvg_py.svg_to_bytes(svg_string=svg, background="#ffffff")
        image = Image.open(io.BytesIO(png))
        image.load()
        return _to_display(image)
    except MediaRenderError:
        raise
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_CAD) from exc


def _probe_cad(path: Path) -> MediaInfo:
    image = _render_cad(path, 1200)
    return MediaInfo(
        kind=config.KIND_IMAGE,
        width=int(image.width),
        height=int(image.height),
        page_count=1,
        has_alpha=False,
    )


def _probe_special_image(path: Path) -> MediaInfo | None:
    suffix = path.suffix.lower()
    if suffix in _HDR_EXTS:
        return _probe_hdr_image(path)
    if suffix in _SVG_EXTS:
        return _probe_svg(path)
    if suffix in _RAW_EXTS:
        return _probe_raw(path)
    if suffix in _CAD_EXTS:
        return _probe_cad(path)
    return None


def _probe_hdr_image(path: Path) -> MediaInfo:
    try:
        info = hdr_formats.probe_hdr(path)
    except hdr_formats.HdrError as exc:
        raise MediaRenderError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise MediaRenderError(_MSG_BAD_IMAGE) from exc
    return MediaInfo(
        kind=config.KIND_IMAGE,
        width=int(info.width),
        height=int(info.height),
        page_count=1,
        has_alpha=bool(info.has_alpha),
        is_hdr=True,
    )


def _pillow_fallback(path: Path) -> Image.Image | None:
    """Open the flattened/merged image of a PSD with Pillow, if possible."""

    try:
        with Image.open(path) as handle:
            handle.load()
            return handle.copy()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# PSD (psd-tools + Pillow fallback)
# ---------------------------------------------------------------------------


def _open_psd(path: Path) -> Any:
    try:
        from psd_tools import PSDImage
    except Exception as exc:  # pragma: no cover - depends on installation
        raise MediaRenderError(_MSG_NO_PSD_TOOLS) from exc
    try:
        return PSDImage.open(str(path))
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_PSD) from exc


def _read_psd_meta(path: Path) -> tuple[int, int, int, int, bool | None]:
    """Read PSD size/channels and the VersionInfo ``has_composite`` flag only.

    This avoids psd-tools' comparatively expensive document setup for the
    common case where Pillow can read the merged preview directly.  The last
    item is True/False from image resource 1057, or None when the resource (or
    the resource section) is absent or malformed.
    """

    try:
        with open(path, "rb") as handle:
            head = handle.read(26)
            if len(head) != 26:
                raise ValueError("short PSD header")
            signature, version, _reserved, channels, height, width, _depth, color_mode = (
                struct.unpack(">4sH6sHIIHH", head)
            )
            if signature != b"8BPS" or version not in (1, 2) or width <= 0 or height <= 0:
                raise ValueError("not a PSD header")
            # PSD uses 4-byte section lengths; PSB (version 2) uses 8-byte ones.
            length_size = 8 if version == 2 else 4
            raw = handle.read(length_size)
            if len(raw) != length_size:
                raise ValueError("missing color mode length")
            color_mode_length = int.from_bytes(raw, "big")
            if color_mode_length:
                handle.seek(color_mode_length, 1)
            raw = handle.read(length_size)
            if len(raw) != length_size:
                raise ValueError("missing image resources length")
            resources_length = int.from_bytes(raw, "big")
            resources_end = handle.tell() + resources_length
            has_composite: bool | None = None
            while handle.tell() + 12 <= resources_end:
                block_sig = handle.read(4)
                if block_sig not in (b"8BIM", b"8B64"):
                    break
                id_raw = handle.read(2)
                if len(id_raw) != 2:
                    break
                resource_id = struct.unpack(">H", id_raw)[0]
                name_len_raw = handle.read(1)
                if not name_len_raw:
                    break
                name_len = name_len_raw[0]
                handle.read(name_len)
                if (name_len + 1) % 2:
                    handle.read(1)
                size_raw = handle.read(4)
                if len(size_raw) != 4:
                    break
                size = struct.unpack(">I", size_raw)[0]
                data_start = handle.tell()
                if resource_id == _PSD_RESOURCE_VERSION_INFO and size >= 5:
                    payload = handle.read(5)
                    if len(payload) == 5:
                        _info_version, flag = struct.unpack(">IB", payload)
                        has_composite = bool(flag)
                handle.seek(data_start + size + (size % 2))
            return int(width), int(height), int(channels), int(color_mode), has_composite
    except MediaRenderError:
        raise
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_PSD) from exc


def _psd_has_alpha(psd: Any) -> bool:
    """Best-effort alpha detection from the PSD header (no pixel decoding)."""

    try:
        mode_value = int(getattr(psd, "color_mode", 3))
    except Exception:
        mode_value = 3
    base = _PSD_BASE_CHANNELS.get(mode_value, 3)
    try:
        channels = int(getattr(psd, "channels", base))
    except Exception:
        channels = base
    if channels > base:
        return True
    try:
        # Without a merged preview psd-tools composites onto transparency.
        return not bool(psd.has_preview())
    except Exception:
        return False


def _probe_psd(path: Path) -> MediaInfo:
    width, height, channels, color_mode, has_composite = _read_psd_meta(path)
    base = _PSD_BASE_CHANNELS.get(color_mode, 3)
    has_alpha = channels > base
    if not has_alpha:
        # Without a real merged preview psd-tools composites onto transparency.
        has_alpha = has_composite is False
    return MediaInfo(
        kind=config.KIND_PSD,
        width=width,
        height=height,
        page_count=1,
        has_alpha=has_alpha,
    )


def _composite_psd(psd: Any, path: Path, *, prefer_thumbnail: bool) -> Image.Image:
    """Get the best available raster from a PSD document.

    Order:
      * for thumbnails: the embedded thumbnail resource, when present;
      * the merged preview / full layer composite via ``PSDImage.composite()``;
      * a forced layer composite (``ignore_preview=True``);
      * Pillow's reader for the flattened merged image.
    """

    image: Image.Image | None = None

    if prefer_thumbnail:
        try:
            if psd.has_thumbnail():
                image = psd.thumbnail()
        except Exception:
            image = None

    has_preview = False
    try:
        has_preview = bool(psd.has_preview())
    except Exception:
        has_preview = False

    if image is None and has_preview:
        try:
            # composite() returns the merged preview when the document has one.
            image = psd.composite()
        except Exception:
            image = None

    if image is None:
        try:
            # Composite the visible layers ourselves.  Works for ordinary pixel
            # layers with psd-tools' bundled NumPy/Pillow; vector strokes and
            # some effects may need optional extras, hence the try/except.
            image = psd.composite(ignore_preview=True)
        except Exception:
            image = None

    if image is None:
        try:
            image = psd.topil()  # merged image (may be None when unavailable)
        except Exception:
            image = None

    if image is None:
        # Last resort: let Pillow read the PSD's flattened merged image.
        image = _pillow_fallback(path)

    if image is None:
        raise MediaRenderError(_MSG_BAD_PSD)
    return image


def _load_psd(
    path: Path,
    max_side: int | None,
    background: tuple[int, int, int] | None,
) -> Image.Image:
    # Fast path: PSDs with a real merged preview can be decoded by Pillow's
    # C reader at a fraction of psd-tools' time/memory.  A huge PSD (for
    # example 7040x22028) took ~34 s and ~10.9 GB peak through psd-tools, but
    # ~1.5 s and ~1.4 GB via Pillow with a bounded display size.
    meta = _read_psd_meta(path)
    if meta[4] is not False:
        try:
            with Image.open(path) as handle:
                if handle.format == "PSD":
                    handle.load()
                    if max_side is not None:
                        handle.thumbnail(
                            (max_side, max_side), Image.Resampling.LANCZOS
                        )
                    return _finish(handle, None, background)
        except MediaRenderError:
            raise
        except Exception:
            pass  # fall through to psd-tools for unusual modes/versions
    psd = _open_psd(path)
    try:
        image = _composite_psd(psd, path, prefer_thumbnail=False)
        return _finish(image, max_side, background)
    except MediaRenderError:
        raise
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_PSD) from exc


def _thumbnail_psd(path: Path, max_side: int) -> Image.Image:
    psd = _open_psd(path)
    try:
        image = _composite_psd(psd, path, prefer_thumbnail=True)
        return _fit_longest(_to_display(image), max_side)
    except MediaRenderError:
        raise
    except Exception as exc:
        raise MediaRenderError(_MSG_BAD_PSD) from exc


# ---------------------------------------------------------------------------
# PDF / PDF-compatible AI (pypdfium2)
# ---------------------------------------------------------------------------


def _import_pdfium() -> Any:
    try:
        import pypdfium2

        return pypdfium2
    except Exception as exc:  # pragma: no cover - depends on installation
        raise MediaRenderError(_MSG_NO_PDFIUM) from exc


def _looks_like_pdf(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            head = handle.read(1024)
    except OSError as exc:
        raise MediaRenderError(_MSG_UNREADABLE.format(name=path.name)) from exc
    # PDF readers accept the "%PDF-" header anywhere in the first 1024 bytes.
    return b"%PDF-" in head


def _document_error_message(kind: str) -> str:
    if kind == config.KIND_AI:
        return _MSG_BAD_AI
    return _MSG_BAD_PDF


def _open_document(path: Path, kind: str) -> tuple[Any, Any]:
    """Open a pdfium document; AI files must first pass the PDF header check."""

    pdfium = _import_pdfium()
    if kind == config.KIND_AI and not _looks_like_pdf(path):
        raise MediaRenderError(_MSG_AI_NOT_PDF)
    try:
        document = pdfium.PdfDocument(str(path))
    except Exception as exc:
        raise MediaRenderError(_document_error_message(kind)) from exc
    return pdfium, document


def _close_quietly(obj: Any) -> None:
    if obj is None:
        return
    try:
        obj.close()
    except Exception:
        pass


# PDFium (the native library behind pypdfium2) is explicitly not thread-safe:
# pdfium calls must not run concurrently in different threads, not even on
# different documents.  Every pdfium interaction in this module therefore
# happens while holding this single process-wide lock.  Pillow / psd-tools
# work stays fully parallel because it never touches pdfium.  (The lock is
# only a synchronisation primitive; no image or document state is shared.)
_PDFIUM_LOCK = threading.Lock()


def _probe_document(path: Path, kind: str) -> MediaInfo:
    with _PDFIUM_LOCK:
        return _probe_document_locked(path, kind)


def _probe_document_locked(path: Path, kind: str) -> MediaInfo:
    _pdfium, document = _open_document(path, kind)
    try:
        try:
            count = int(len(document))
            if count <= 0:
                raise MediaRenderError(_MSG_NO_PAGES)
            page = document.get_page(0)
            try:
                width, height = page.get_size()
            finally:
                _close_quietly(page)
        except MediaRenderError:
            raise
        except Exception as exc:
            raise MediaRenderError(_document_error_message(kind)) from exc
        if not (width > 0 and height > 0):
            raise MediaRenderError(_MSG_BAD_PAGE_SIZE)
        return MediaInfo(
            kind=kind,
            width=int(round(width)),
            height=int(round(height)),
            page_count=count,
            has_alpha=False,
        )
    finally:
        _close_quietly(document)


def _load_document(
    path: Path,
    kind: str,
    page: int,
    max_side: int | None,
) -> Image.Image:
    """Render one PDF/AI page to an opaque white RGB image."""

    with _PDFIUM_LOCK:
        return _load_document_locked(path, kind, page, max_side)


def _load_document_locked(
    path: Path,
    kind: str,
    page: int,
    max_side: int | None,
) -> Image.Image:
    error_message = _document_error_message(kind)
    _pdfium, document = _open_document(path, kind)
    page_obj = None
    bitmap = None
    try:
        try:
            count = int(len(document))
        except Exception as exc:
            raise MediaRenderError(error_message) from exc
        if count <= 0:
            raise MediaRenderError(_MSG_NO_PAGES)
        if page < 0 or page >= count:
            raise MediaRenderError(_MSG_BAD_PAGE.format(count=count))
        try:
            page_obj = document.get_page(page)
            width_pt, height_pt = page_obj.get_size()
        except Exception as exc:
            raise MediaRenderError(error_message) from exc
        if not (width_pt > 0 and height_pt > 0):
            raise MediaRenderError(_MSG_BAD_PAGE_SIZE)

        longest = max(width_pt, height_pt)
        if max_side is None:
            scale = min(
                DEFAULT_DOCUMENT_SCALE,
                DEFAULT_DOCUMENT_MAX_SIDE / float(longest),
            )
        else:
            scale = max_side / float(longest)

        try:
            # Opaque white fill: PDF/AI output is always a white-backed RGB image.
            bitmap = page_obj.render(scale=scale, fill_color=(255, 255, 255, 255))
            rendered = bitmap.to_pil().convert("RGB").copy()
        except MediaRenderError:
            raise
        except Exception as exc:
            raise MediaRenderError(error_message) from exc
    finally:
        _close_quietly(bitmap)
        _close_quietly(page_obj)
        _close_quietly(document)

    # Guard against off-by-one pixels from ceil()/rounding in pdfium.
    if max_side is not None and max(rendered.size) > max_side:
        rendered = _fit_longest(rendered, max_side)
    return rendered


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def probe_media(path: Path, kind: str | None = None) -> MediaInfo:
    """快速读取元数据（尽量不解码整张图）。失败抛 MediaRenderError。"""

    p = _require_file(path)
    resolved_kind = _resolve_kind(p, kind)

    if resolved_kind == config.KIND_IMAGE:
        special = _probe_special_image(p)
        if special is not None:
            return special
        try:
            with Image.open(p) as image:
                width, height = image.size
                orientation = _exif_orientation(image)
                has_alpha = _has_alpha(image)
                # ``verify()`` walks the container/checksums without decoding
                # pixels, which catches truncated files such as half a PNG.
                try:
                    image.verify()
                except NotImplementedError:
                    pass
        except MediaRenderError:
            raise
        except Exception as exc:
            raise MediaRenderError(_MSG_BAD_IMAGE) from exc
        if width <= 0 or height <= 0:
            raise MediaRenderError(_MSG_BAD_IMAGE)
        if orientation in _SWAP_ORIENTATIONS:
            width, height = height, width
        return MediaInfo(
            kind=config.KIND_IMAGE,
            width=int(width),
            height=int(height),
            page_count=1,
            has_alpha=has_alpha,
        )

    if resolved_kind == config.KIND_PSD:
        return _probe_psd(p)

    return _probe_document(p, resolved_kind)


def load_media(
    path: Path,
    kind: str | None = None,
    *,
    page: int = 0,
    max_side: int | None = None,
    background: tuple[int, int, int] | None = None,
) -> Image.Image:
    """解码一张可显示的图（已应用 EXIF 方向、旋转到正立）。

    - 普通图片：完整解码；max_side 给定时按比例缩小到最长边不超过该值。
    - PSD：合成图（预存缩略图只用于缩略图，load_media 应尽量给完整合成图）。
    - PDF/AI：渲染第 page 页（0 起）；max_side 控制渲染分辨率（给 2000~2600 左右保证清晰）。
      未给 max_side 时默认按 2 倍点尺寸渲染（不超过 2400 像素）。
    - AI 若不是 PDF 兼容文件：抛 MediaRenderError 中文错误（说明需要 PDF 兼容保存）。
    - 返回值：RGB 或 RGBA；PDF 一律白底 RGB。
    - background 不为 None 时，带透明通道的图片/PSD 会合成到该底色上并返回 RGB。
    """

    p = _require_file(path)
    resolved_kind = _resolve_kind(p, kind)
    side = _validate_max_side(max_side)
    bg = _normalize_background(background)

    if resolved_kind == config.KIND_IMAGE:
        suffix = p.suffix.lower()
        if suffix in _HDR_EXTS:
            target = side or hdr_formats.HDR_DEFAULT_SIDE
            try:
                image = hdr_formats.load_hdr(p, max_side=target)
            except hdr_formats.HdrError as exc:
                raise MediaRenderError(str(exc)) from exc
            except Exception as exc:  # noqa: BLE001
                raise MediaRenderError(_MSG_BAD_IMAGE) from exc
            return _finish(image, side, bg)
        if suffix in _SVG_EXTS:
            return _finish(_render_svg(p, side or 2400), side, bg)
        if suffix in _RAW_EXTS:
            return _finish(_load_raw_image(p, thumbnail=False), side, bg)
        if suffix in _CAD_EXTS:
            return _finish(_render_cad(p, side or 2400), side, bg)
        try:
            image = _decode_pillow(p)
        except MediaRenderError:
            raise
        except Exception as exc:
            raise MediaRenderError(_MSG_BAD_IMAGE) from exc
        return _finish(image, side, bg)

    if resolved_kind == config.KIND_PSD:
        return _load_psd(p, side, bg)

    page_index = _validate_page(page)
    return _load_document(p, resolved_kind, page_index, side)


def render_thumbnail(
    path: Path, kind: str | None = None, *, max_side: int = 360
) -> Image.Image:
    """生成不解码超大图也能显示的缩略图，最长边 <= max_side，保持比例。

    PSD 优先用内嵌缩略图（若无再合成）；PDF/AI 渲染首页；失败抛 MediaRenderError。
    可返回 RGB/RGBA，由 UI 负责摆放。小图与内嵌缩略图不会被放大。
    """

    p = _require_file(path)
    resolved_kind = _resolve_kind(p, kind)
    side = _validate_max_side(max_side)
    if side is None:  # pragma: no cover - max_side always has an int default
        side = 360

    if resolved_kind == config.KIND_IMAGE:
        suffix = p.suffix.lower()
        if suffix in _HDR_EXTS:
            try:
                image = hdr_formats.render_hdr_thumbnail(p, max_side=side)
            except hdr_formats.HdrError as exc:
                raise MediaRenderError(str(exc)) from exc
            except Exception as exc:  # noqa: BLE001
                raise MediaRenderError(_MSG_BAD_IMAGE) from exc
            return _fit_longest(image, side)
        if suffix in _SVG_EXTS:
            return _fit_longest(_render_svg(p, side), side)
        if suffix in _RAW_EXTS:
            return _fit_longest(_load_raw_image(p, thumbnail=True), side)
        if suffix in _CAD_EXTS:
            return _fit_longest(_render_cad(p, side), side)
        try:
            image = _decode_pillow(p, draft_side=side)
        except MediaRenderError:
            raise
        except Exception as exc:
            raise MediaRenderError(_MSG_BAD_IMAGE) from exc
        return _fit_longest(image, side)

    if resolved_kind == config.KIND_PSD:
        return _thumbnail_psd(p, side)

    return _load_document(p, resolved_kind, 0, side)


def render_quality_thumbnail(
    path: Path, kind: str | None = None, *, max_side: int = 512
) -> Image.Image:
    """Like render_thumbnail, but for PSD prefer a crisp merged-preview thumbnail.

    Photoshop's embedded PSD thumbnail is often only 160 px on the long side
    (and can be as small as 51x160 for very tall canvases), which looks blurry
    when a gallery or Explorer scales it up.  This variant decodes the merged
    preview with Pillow's fast reader when one exists, and otherwise falls back
    to the normal renderer.  Existing callers keep the fast embedded-thumbnail
    behavior of ``render_thumbnail``.
    """

    p = _require_file(path)
    resolved_kind = _resolve_kind(p, kind)
    side = _validate_max_side(max_side) or 512
    if resolved_kind == config.KIND_PSD:
        meta = _read_psd_meta(p)
        if meta[4] is not False:
            try:
                with Image.open(p) as handle:
                    if handle.format == "PSD":
                        handle.load()
                        handle.thumbnail(
                            (side, side), Image.Resampling.LANCZOS
                        )
                        return _fit_longest(_to_display(handle), side)
            except Exception:
                pass
    return render_thumbnail(p, resolved_kind, max_side=side)
