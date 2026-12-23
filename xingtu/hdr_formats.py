"""HDR (Radiance RGBE) and EXR (OpenEXR) viewing support.

Decoding uses OpenImageIO's Python bindings.  HDR images are scene-linear and
can contain values far above 1.0, so they are automatically exposed, highlight
compressed and gamma-encoded to an SDR preview before they reach the UI.  This
module is deliberately free of Qt and only depends on NumPy, Pillow and OIIO.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

# HDR/EXR previews are normally viewed fitted or at a modest zoom; 2600 px
# keeps the float pipeline fast while giving a sharp fit-to-window image.
HDR_DEFAULT_SIDE = 2600
# OIIO decodes the whole float image into memory.  40 MP covers 8K equirect
# HDRIs (8192x4096 = 33.5 MP) while protecting against runaway 16K files.
HDR_MAX_PIXELS = 40_000_000
TARGET_KEY = 0.18
_MAX_LINEAR = 1.0e4

_MSG_NO_OIIO = "缺少 HDR / EXR 解码组件，暂时无法查看高动态范围图片。"
_MSG_BAD = "无法打开这个 HDR / EXR 图片，文件可能已损坏或格式不受支持。"
_MSG_DEEP = "暂不支持深度（Deep）EXR 文件，请先在其他软件中导出为普通 EXR。"
_MSG_STEP = "暂不支持多图层/多 part 的 EXR 文件，请先导出为普通单图 EXR。"


class HdrError(Exception):
    """面向用户的中文错误，上层会转成 ``MediaRenderError``。"""


@dataclass(frozen=True, slots=True)
class HdrInfo:
    width: int
    height: int
    has_alpha: bool
    pixel_type: str
    channels: int


def _oiio():
    try:
        import OpenImageIO as oiio  # type: ignore
    except Exception as exc:  # pragma: no cover - optional dependency
        raise HdrError(_MSG_NO_OIIO) from exc
    return oiio


def _open(path: Path, *, pixels: bool = False):
    """Open *path*; return (oiio, buffer, spec, width, height, channel names)."""

    oiio = _oiio()
    try:
        buf = oiio.ImageBuf(str(path))
    except Exception as exc:
        raise HdrError(_MSG_BAD) from exc
    try:
        raw_error = getattr(buf, "has_error", False)
        error = raw_error() if callable(raw_error) else bool(raw_error)
    except Exception:
        error = True
    if error:
        raise HdrError(_MSG_BAD)
    try:
        if bool(getattr(buf, "deep", False)):
            raise HdrError(_MSG_DEEP)
        spec = buf.spec()
        width, height = int(spec.width), int(spec.height)
    except HdrError:
        raise
    except Exception as exc:
        raise HdrError(_MSG_BAD) from exc
    if width <= 0 or height <= 0:
        raise HdrError(_MSG_BAD)
    names = tuple(str(name) for name in spec.channelnames)
    if len(names) != int(spec.nchannels):
        names = tuple(f"channel{i}" for i in range(int(spec.nchannels)))
    return oiio, buf, spec, width, height, names


def _find(names: tuple[str, ...], *candidates: str) -> int:
    upper = [name.strip().upper() for name in names]
    for candidate in candidates:
        try:
            return upper.index(candidate)
        except ValueError:
            continue
    return -1


def _alpha_index(names: tuple[str, ...], alpha_channel: int) -> int:
    if 0 <= int(alpha_channel) < len(names):
        return int(alpha_channel)
    return _find(names, "A", "ALPHA")


def _check_size(width: int, height: int) -> None:
    if width * height > HDR_MAX_PIXELS:
        megapixels = width * height / 1_000_000
        raise HdrError(
            f"这张 HDR / EXR 图片太大（{width} × {height}，约 {megapixels:.0f} 百万像素）。"
            f"当前版本为保护内存，单张上限约 4000 万像素；请先在其他软件里缩小后再打开。"
        )


def probe_hdr(path: str | Path) -> HdrInfo:
    """Read dimensions/channels without decoding the float pixels."""

    _, _buf, spec, width, height, names = _open(Path(path))
    _check_size(width, height)
    alpha = _alpha_index(names, getattr(spec, "alpha_channel", -1))
    try:
        pixel_type = str(spec.format)
    except Exception:
        pixel_type = ""
    return HdrInfo(
        width=width,
        height=height,
        has_alpha=alpha >= 0,
        pixel_type=pixel_type,
        channels=len(names),
    )


def _select_rgb_alpha(
    arr: np.ndarray, names: tuple[str, ...], alpha_channel: int
) -> tuple[np.ndarray, np.ndarray | None]:
    if arr.ndim == 2:
        arr = arr[:, :, None]
    if arr.ndim != 3:
        raise HdrError(_MSG_BAD)
    channels = arr.shape[2]
    r_i, g_i, b_i = _find(names, "R", "RED"), _find(names, "G", "GREEN"), _find(names, "B", "BLUE")
    if r_i >= 0 and g_i >= 0 and b_i >= 0:
        rgb_idx = [r_i, g_i, b_i]
    else:
        y_i = _find(names, "Y", "L", "LUMINANCE", "LUMA")
        if y_i >= 0:
            rgb_idx = [y_i, y_i, y_i]
        elif channels >= 3:
            rgb_idx = [0, 1, 2]
        elif channels in (1, 2):
            rgb_idx = [0, 0, 0]
        else:
            raise HdrError(_MSG_BAD)
    alpha_i = _alpha_index(names, alpha_channel)
    if alpha_i in rgb_idx:
        alpha_i = -1
    try:
        rgb = np.stack([arr[:, :, i] for i in rgb_idx], axis=2).astype(
            np.float32, copy=False
        )
        alpha = (
            arr[:, :, alpha_i].astype(np.float32, copy=False) if alpha_i >= 0 else None
        )
    except Exception as exc:
        raise HdrError(_MSG_BAD) from exc
    return rgb, alpha


def _sanitize(rgb: np.ndarray, alpha: np.ndarray | None) -> tuple[np.ndarray, np.ndarray | None]:
    rgb = np.nan_to_num(rgb, nan=0.0, posinf=_MAX_LINEAR, neginf=0.0).astype(
        np.float32, copy=False
    )
    np.clip(rgb, 0.0, _MAX_LINEAR, out=rgb)
    if alpha is not None:
        alpha = np.nan_to_num(alpha, nan=0.0, posinf=1.0, neginf=0.0).astype(
            np.float32, copy=False
        )
        np.clip(alpha, 0.0, 1.0, out=alpha)
    return rgb, alpha


def _downsample(arr: np.ndarray, target: int) -> np.ndarray:
    """Resize a float image/array to *target* on its longest side.

    Resampling in linear light *before* tone mapping keeps highlight ratios
    intact and keeps the tone-map math small even for 8K HDRIs.
    """

    if arr.ndim == 2:
        arr = arr[:, :, None]
    height, width = arr.shape[:2]
    if max(height, width) <= target:
        return arr
    scale = float(target) / float(max(height, width))
    out_w = max(1, int(round(width * scale)))
    out_h = max(1, int(round(height * scale)))
    out = np.empty((out_h, out_w, arr.shape[2]), dtype=np.float32)
    for channel in range(arr.shape[2]):
        plane = np.ascontiguousarray(arr[:, :, channel], dtype=np.float32)
        image = Image.fromarray(plane)
        resized = image.resize((out_w, out_h), Image.Resampling.LANCZOS)
        out[:, :, channel] = np.asarray(resized, dtype=np.float32)
    return out


def luminance(rgb: np.ndarray) -> np.ndarray:
    return (
        rgb[..., 0].astype(np.float32) * np.float32(0.2126)
        + rgb[..., 1].astype(np.float32) * np.float32(0.7152)
        + rgb[..., 2].astype(np.float32) * np.float32(0.0722)
    )


def auto_exposure(rgb: np.ndarray) -> float:
    """Choose an exposure that puts the geometric-mean luminance near 18% grey."""

    lum = luminance(rgb)
    valid = lum[np.isfinite(lum) & (lum > 1e-6)]
    if valid.size == 0:
        return 1.0
    if valid.size > 500_000:
        # Deterministic stride sample is plenty for an exposure estimate.
        valid = valid[:: max(1, valid.size // 500_000)]
    log_average = float(np.exp(np.mean(np.log(valid))))
    exposure = TARGET_KEY / max(log_average, 1e-6)
    return float(min(max(exposure, 1e-4), 1e4))


def tonemap_to_display(rgb: np.ndarray, *, exposure: float | None = None) -> np.ndarray:
    """Return float sRGB preview in 0..1 from a scene-linear float RGB array.

    Auto exposure + luminance-preserving extended Reinhard + sRGB transfer.
    The transform keeps hue while letting very bright highlights roll off to
    white instead of clipping straight to 255.
    """

    rgb = np.asarray(rgb, dtype=np.float32)
    if exposure is None:
        exposure = auto_exposure(rgb)
    exposure = float(min(max(float(exposure), 1e-4), 1e4))
    exposed = rgb * np.float32(exposure)
    lum = luminance(exposed)
    positive = lum[lum > 0]
    white = 1.0
    if positive.size:
        white = max(1.0, float(np.percentile(positive, 99.5)))
    white_sq = np.float32(white * white)
    compressed = lum * (np.float32(1.0) + lum / white_sq) / (np.float32(1.0) + lum)
    scale = np.zeros_like(lum, dtype=np.float32)
    np.divide(compressed, lum, out=scale, where=lum > 1e-7)
    out = exposed * scale[..., None]
    np.clip(out, 0.0, 1.0, out=out)
    # sRGB opto-electronic transfer (linear -> display).
    low = out * np.float32(12.92)
    high = np.float32(1.055) * np.power(out, np.float32(1.0 / 2.4)) - np.float32(0.055)
    out = np.where(out <= 0.0031308, low, high).astype(np.float32, copy=False)
    np.clip(out, 0.0, 1.0, out=out)
    return out


def _to_image(display: np.ndarray, alpha: np.ndarray | None) -> Image.Image:
    rgb8 = np.clip(display * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    if alpha is not None:
        a8 = np.clip(alpha * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
        return Image.fromarray(np.dstack([rgb8, a8]), "RGBA")
    return Image.fromarray(rgb8, "RGB")


def load_hdr(path: str | Path, *, max_side: int | None = None) -> Image.Image:
    """Decode an HDR/EXR and return a tone-mapped SDR PIL image (RGB/RGBA)."""

    p = Path(path)
    oiio, buf, spec, width, height, names = _open(p)
    _check_size(width, height)
    try:
        arr = np.asarray(buf.get_pixels(oiio.FLOAT))
    except HdrError:
        raise
    except Exception as exc:
        raise HdrError(_MSG_BAD) from exc
    if arr.size == 0:
        raise HdrError(_MSG_BAD)
    if arr.ndim == 2:
        arr = arr.reshape(height, width, -1) if arr.shape != (height, width) else arr[:, :, None]
    elif arr.shape[0] != height or arr.shape[1] != width:
        try:
            arr = arr.reshape(height, width, -1)
        except Exception as exc:
            raise HdrError(_MSG_BAD) from exc
    rgb, alpha = _select_rgb_alpha(arr, names, getattr(spec, "alpha_channel", -1))
    _check_size(rgb.shape[1], rgb.shape[0])
    rgb, alpha = _sanitize(rgb, alpha)
    target = int(max_side) if max_side else HDR_DEFAULT_SIDE
    target = max(16, min(target, 8192))
    rgb = _downsample(rgb, target)
    alpha = _downsample(alpha, target) if alpha is not None else None
    rgb, alpha = _sanitize(rgb, alpha)
    display = tonemap_to_display(rgb)
    return _to_image(display, alpha)


def render_hdr_thumbnail(path: str | Path, *, max_side: int = 360) -> Image.Image:
    return load_hdr(path, max_side=max_side)
