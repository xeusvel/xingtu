"""Pure image-editing helpers for 星图 (Pillow only — this module never imports Qt).

Everything here is safe to call from a worker thread: functions only read the
Pillow image they are handed and never share mutable module state.  Saving is
done through a temporary file in the destination folder followed by an atomic
``os.replace`` so a failed write never destroys an existing file.

The editor dialogs use :func:`rotate_image`, :func:`crop_image`,
:func:`resize_image`, :func:`save_image`, :func:`estimate_size_bytes` and
:func:`suggested_copy_path`.  A few small helpers for file-extension handling
are public as well so the dialogs can normalise save paths consistently.
"""

from __future__ import annotations

import io
import os
import tempfile
from pathlib import Path

from PIL import Image

try:  # Pillow >= 9.1 exposes the resampling enum
    _LANCZOS = Image.Resampling.LANCZOS
except AttributeError:  # pragma: no cover - older Pillow
    _LANCZOS = Image.LANCZOS

__all__ = [
    "rotate_image",
    "crop_image",
    "resize_image",
    "save_image",
    "export_image",
    "estimate_size_bytes",
    "suggested_copy_path",
    "format_from_suffix",
    "normalize_format",
    "extension_for_format",
    "ensure_extension",
    "SUPPORTED_FORMATS",
]

# ---------------------------------------------------------------------------
# Format tables
# ---------------------------------------------------------------------------

# Canonical format key -> Pillow format name.
_PIL_FORMAT = {
    "jpg": "JPEG",
    "png": "PNG",
    "webp": "WEBP",
    "bmp": "BMP",
    "tiff": "TIFF",
    "gif": "GIF",
}

# Canonical format key -> preferred extension.
_FORMAT_EXT = {
    "jpg": ".jpg",
    "png": ".png",
    "webp": ".webp",
    "bmp": ".bmp",
    "tiff": ".tif",
    "gif": ".gif",
}

# Canonical format key -> every extension that is already "correct" for it.
_FORMAT_EXTENSIONS = {
    "jpg": (".jpg", ".jpeg", ".jpe", ".jfif"),
    "png": (".png",),
    "webp": (".webp",),
    "bmp": (".bmp",),
    "tiff": (".tif", ".tiff"),
    "gif": (".gif",),
}

_EXT_TO_FORMAT = {
    ext: fmt for fmt, exts in _FORMAT_EXTENSIONS.items() for ext in exts
}

#: Formats the editor dialogs expose.  ``jpg`` / ``png`` / ``webp`` are the
#: contract formats; bmp / tiff / gif exist so "keep the original extension"
#: works for the other still images 星图 can open.
SUPPORTED_FORMATS = ("jpg", "png", "webp", "bmp", "tiff", "gif")

_MAX_QUALITY = 100
_MIN_QUALITY = 1


def format_from_suffix(suffix: str | None) -> str | None:
    """Return the canonical format key for an extension or file name.

    ``".PNG"``, ``"png"`` and ``"photo.png"`` all map to ``"png"``; anything
    unknown (or empty) returns ``None``.
    """

    if not suffix:
        return None
    text = str(suffix).strip().lower()
    if not text:
        return None
    if "/" in text or "\\" in text:
        text = Path(text).suffix.lower()
    elif not text.startswith("."):
        if "." in text:
            text = "." + text.rsplit(".", 1)[1]
        else:
            text = "." + text
    return _EXT_TO_FORMAT.get(text)


def normalize_format(fmt: str | None) -> str:
    """Canonicalise a user/API supplied format name (``jpeg`` -> ``jpg``)."""

    key = str(fmt or "").strip().lower().lstrip(".")
    if key in ("jpg", "jpeg", "jpe", "jfif"):
        return "jpg"
    if key in ("tif", "tiff"):
        return "tiff"
    if key in ("png", "webp", "bmp", "gif"):
        return key
    raise ValueError(f"不支持的输出格式：{fmt!r}（支持 JPG、PNG、WebP、BMP、TIFF、GIF）")


def extension_for_format(fmt: str) -> str:
    """Preferred extension (with leading dot) for a format key."""

    return _FORMAT_EXT[normalize_format(fmt)]


def ensure_extension(target: str | os.PathLike[str], fmt: str) -> Path:
    """Return *target* with an extension that matches *fmt*.

    * an extension already valid for the format (``.jpeg`` for JPG) is kept;
    * another image extension (``out.png`` while saving JPG) is replaced;
    * no extension, or an unknown one (``photo.v2``), gets the extension
      appended so the name itself is not damaged.

    No file system access is performed.
    """

    target = Path(target)
    fmt = normalize_format(fmt)
    suffix = target.suffix.lower()
    if suffix in _FORMAT_EXTENSIONS[fmt]:
        return target
    if suffix in _EXT_TO_FORMAT:
        return target.with_suffix(_FORMAT_EXT[fmt])
    text = str(target)
    while text.endswith("."):
        text = text[:-1]
    return Path(text + _FORMAT_EXT[fmt])


# ---------------------------------------------------------------------------
# Mode helpers
# ---------------------------------------------------------------------------


def _has_alpha(image: Image.Image) -> bool:
    if image.mode in ("RGBA", "LA", "PA", "RGBa", "La"):
        return True
    # Palette images carry transparency in ``info`` rather than in the mode.
    return image.mode == "P" and "transparency" in image.info


def _flatten_on_white(image: Image.Image) -> Image.Image:
    """Composite an alpha image onto a white background and return RGB."""

    rgba = image.convert("RGBA")
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    background.alpha_composite(rgba)
    return background.convert("RGB")


def _prepare_for_format(image: Image.Image, fmt: str) -> Image.Image:
    """Return an image in a mode the target format can actually store."""

    if fmt == "jpg":
        if _has_alpha(image) or image.mode in ("CMYK", "YCbCr", "LAB", "HSV"):
            if _has_alpha(image):
                return _flatten_on_white(image)
            return image.convert("RGB")
        if image.mode != "RGB":
            return image.convert("RGB")
        return image
    if fmt == "png":
        if image.mode in ("1", "L", "LA", "P", "RGB", "RGBA"):
            return image
        return image.convert("RGBA" if _has_alpha(image) else "RGB")
    if fmt == "webp":
        if image.mode in ("RGB", "RGBA"):
            return image
        return image.convert("RGBA" if _has_alpha(image) else "RGB")
    if fmt == "bmp":
        if image.mode in ("1", "L", "P", "RGB"):
            return image
        if _has_alpha(image):
            return _flatten_on_white(image)
        return image.convert("RGB")
    if fmt == "tiff":
        if image.mode in ("1", "L", "LA", "P", "RGB", "RGBA", "CMYK", "I;16"):
            return image
        return image.convert("RGBA" if _has_alpha(image) else "RGB")
    if fmt == "gif":
        if image.mode in ("P", "L", "1"):
            return image
        if image.mode in ("RGBA", "LA", "PA"):
            # GIF supports one transparent colour; let Pillow quantise RGBA.
            return image.convert("RGBA").convert(
                "P", palette=Image.Palette.ADAPTIVE, colors=255
            )
        return image.convert("P", palette=Image.Palette.ADAPTIVE, colors=256)
    raise ValueError(f"不支持的输出格式：{fmt!r}")


def _save_kwargs(fmt: str, quality: int, optimize: bool) -> dict:
    quality = max(_MIN_QUALITY, min(_MAX_QUALITY, int(quality)))
    if fmt == "jpg":
        return {"quality": quality, "optimize": bool(optimize)}
    if fmt == "webp":
        # WEBP does not accept the generic ``optimize`` keyword.
        return {"quality": quality, "method": 4}
    if fmt == "png":
        return {"optimize": bool(optimize)}
    if fmt == "gif":
        return {"optimize": bool(optimize), "save_all": False}
    if fmt == "tiff":
        return {"compression": "tiff_deflate"}
    return {}


# ---------------------------------------------------------------------------
# Basic transforms
# ---------------------------------------------------------------------------


def rotate_image(image: Image.Image, quarter_turns: int) -> Image.Image:
    """Rotate clockwise by ``90 * quarter_turns`` degrees; returns a new image.

    Negative values rotate counter-clockwise; any integer is accepted and
    reduced modulo 4.
    """

    turns = int(quarter_turns) % 4
    if turns == 0:
        return image.copy()
    transpose = {
        1: Image.Transpose.ROTATE_270,  # 270° CCW == 90° clockwise
        2: Image.Transpose.ROTATE_180,
        3: Image.Transpose.ROTATE_90,  # 90° CCW == 270° clockwise
    }[turns]
    result = image.transpose(transpose)
    if result is image:  # defensive: Pillow normally returns a new image
        result = result.copy()
    return result


def crop_image(image: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    """Crop to the half-open pixel box ``(left, top, right, bottom)``.

    Coordinates are clamped to the image bounds and rounded to integers.
    Raises ``ValueError`` when the resulting region is empty.
    """

    try:
        left, top, right, bottom = (int(round(float(value))) for value in box)
    except (TypeError, ValueError) as exc:
        raise ValueError("裁剪区域必须是四个像素坐标。") from exc
    width, height = image.size
    left = min(max(left, 0), width)
    right = min(max(right, 0), width)
    top = min(max(top, 0), height)
    bottom = min(max(bottom, 0), height)
    if right - left < 1 or bottom - top < 1:
        raise ValueError("裁剪区域为空或超出图片范围。")
    return image.crop((left, top, right, bottom))


def resize_image(image: Image.Image, width: int, height: int) -> Image.Image:
    """Resize to ``width`` x ``height`` pixels with high-quality LANCZOS."""

    try:
        target_w = int(width)
        target_h = int(height)
    except (TypeError, ValueError) as exc:
        raise ValueError("宽度和高度必须是整数。") from exc
    if target_w < 1 or target_h < 1:
        raise ValueError("宽度和高度必须大于 0。")
    source = image
    # Palette/premultiplied modes do not resample cleanly; promote them first.
    if source.mode == "P":
        source = source.convert("RGBA" if _has_alpha(source) else "RGB")
    elif source.mode in ("1", "PA"):
        source = source.convert("L" if source.mode == "1" else "RGBA")
    return source.resize((target_w, target_h), _LANCZOS)


# ---------------------------------------------------------------------------
# Saving / exporting / estimating
# ---------------------------------------------------------------------------


def save_image(
    image: Image.Image,
    target: str | os.PathLike[str],
    *,
    fmt: str | None = None,
    quality: int = 90,
    optimize: bool = True,
) -> Path:
    """Save *image* to *target*; returns the path actually written.

    ``fmt`` may be ``jpg``/``jpeg``/``png``/``webp`` (plus ``bmp``/``tiff``/
    ``gif``).  When omitted it is inferred from the target extension.  The
    extension of the returned path always matches the format:

    * ``fmt`` given and suffix wrong -> suffix corrected (``out.png`` ->
      ``out.jpg`` for JPG);
    * ``fmt`` omitted -> the suffix decides, unknown suffixes raise
      ``ValueError``.

    Transparent / palette / CMYK images are converted correctly for JPEG
    (alpha is flattened onto white).  Files are written via a temp file in the
    destination folder and atomically moved into place.
    """

    target = Path(target)
    if fmt is None:
        inferred = format_from_suffix(target.suffix)
        if inferred is None:
            raise ValueError(
                f"无法根据扩展名判断输出格式：{target.name or target}"
                "（支持 .jpg / .jpeg / .png / .webp / .bmp / .tif / .gif）"
            )
        fmt = inferred
        final = target
    else:
        fmt = normalize_format(fmt)
        final = ensure_extension(target, fmt)

    final.parent.mkdir(parents=True, exist_ok=True)
    prepared = _prepare_for_format(image, fmt)
    kwargs = _save_kwargs(fmt, quality, optimize)

    fd, temp_name = tempfile.mkstemp(
        prefix=".xingtu-tmp-", suffix=_FORMAT_EXT[fmt], dir=str(final.parent)
    )
    os.close(fd)
    try:
        prepared.save(temp_name, format=_PIL_FORMAT[fmt], **kwargs)
        os.replace(temp_name, final)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return final


def save_pdf(
    image: Image.Image,
    target: str | os.PathLike[str],
    *,
    quality: int = 90,
) -> Path:
    """Save one image/page as a single-page PDF (atomic write)."""

    target = Path(target)
    if target.suffix.lower() != ".pdf":
        target = target.with_suffix(".pdf")
    target.parent.mkdir(parents=True, exist_ok=True)
    if _has_alpha(image) or image.mode not in ("RGB", "L"):
        prepared = _flatten_on_white(image) if _has_alpha(image) else image.convert("RGB")
    else:
        prepared = image
    if prepared.mode == "L":
        prepared = prepared.convert("RGB")
    fd, temp_name = tempfile.mkstemp(
        prefix=".xingtu-tmp-", suffix=".pdf", dir=str(target.parent)
    )
    os.close(fd)
    try:
        # Pillow writes a compact JPEG-backed PDF for RGB pages.
        prepared.save(temp_name, "PDF", resolution=96.0, quality=int(quality))
        os.replace(temp_name, target)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return target


def _scaled_for_long_edge(image: Image.Image, max_long_edge: int | None) -> Image.Image:
    if max_long_edge is None:
        return image
    try:
        limit = int(max_long_edge)
    except (TypeError, ValueError) as exc:
        raise ValueError("最长边必须是正整数。") from exc
    if limit < 1:
        raise ValueError("最长边必须大于 0。")
    width, height = image.size
    longest = max(width, height)
    if longest <= limit:
        return image
    scale = limit / float(longest)
    new_w = max(1, int(round(width * scale)))
    new_h = max(1, int(round(height * scale)))
    return resize_image(image, new_w, new_h)


def export_image(
    image: Image.Image,
    target: str | os.PathLike[str],
    *,
    fmt: str,
    quality: int = 90,
    max_long_edge: int | None = None,
) -> Path:
    """Export an edited image: optional downscale, format conversion, saving.

    Never upscales when ``max_long_edge`` is larger than the source.  The
    destination folder is created when missing and the returned path carries
    the corrected extension for ``fmt``.
    """

    fmt = normalize_format(fmt)
    final = ensure_extension(Path(target), fmt)
    working = _scaled_for_long_edge(image, max_long_edge)
    final.parent.mkdir(parents=True, exist_ok=True)
    return save_image(working, final, fmt=fmt, quality=quality)


def estimate_size_bytes(
    image: Image.Image,
    fmt: str,
    quality: int = 90,
    max_long_edge: int | None = None,
) -> int:
    """Return the encoded size in bytes without writing anything to disk.

    Uses the same resize + mode conversion as :func:`export_image`; PNG is
    encoded without the expensive "optimize" pass so the estimate stays fast
    while remaining close to the real file size.
    """

    fmt = normalize_format(fmt)
    working = _scaled_for_long_edge(image, max_long_edge)
    prepared = _prepare_for_format(working, fmt)
    buffer = io.BytesIO()
    # JPEG/GIF "optimize" is cheap and matches what save_image() writes by
    # default; PNG's optimize pass is slow, so the estimate skips it.
    estimate_optimize = fmt in ("jpg", "gif")
    prepared.save(
        buffer, format=_PIL_FORMAT[fmt], **_save_kwargs(fmt, quality, estimate_optimize)
    )
    return int(buffer.tell())


def suggested_copy_path(
    source: str | os.PathLike[str],
    tag: str,
    ext: str | None = None,
) -> Path:
    """Non-conflicting copy name next to *source*: ``<stem>_<tag>.<ext>``.

    Existing files are skipped by appending ``_2``, ``_3`` …  Nothing is
    created on disk.  ``ext`` defaults to the source extension (``.png`` if the
    source has none); a leading dot is optional.
    """

    source = Path(source)
    if ext is None or str(ext).strip() == "":
        suffix = source.suffix or ".png"
    else:
        suffix = str(ext).strip()
        if not suffix.startswith("."):
            suffix = "." + suffix
    clean_tag = str(tag or "").strip()
    base = f"{source.stem}_{clean_tag}" if clean_tag else source.stem
    candidate = source.with_name(base + suffix)
    number = 2
    while candidate.exists():
        candidate = source.with_name(f"{base}_{number}{suffix}")
        number += 1
    return candidate
