"""Animated image probing and frame extraction.

Pure Pillow logic — this module must never import Qt so it can run in a worker
thread and be unit-tested with plain Python.

Supported inputs are whatever Pillow can expose as an animation (GIF, APNG,
animated WebP, ...), i.e. files whose ``n_frames`` is greater than one.  Static
images are reported as "not an animation": :func:`probe_animation` returns
``None``.

Loop semantics (``loop`` on both dataclasses)
---------------------------------------------
``loop`` is the *total number of play cycles*: ``0`` means "loop forever",
``N > 0`` means "play N times, then stop on the last frame".  Containers store
this differently, so the raw value is normalised:

* GIF: the NETSCAPE loop count is the number of *additional* repeats; a value
  of ``L > 0`` means ``L + 1`` total plays and a missing extension means a
  single play.  ``L == 0`` is infinite.
* WebP: the ANIM loop count follows the same "additional repeats" convention
  as GIF.
* APNG: ``num_plays`` already is the total play count (``0`` = infinite).

Durations are normalised to whole milliseconds in ``[MIN_FRAME_MS, MAX_FRAME_MS]``;
a missing or non-positive duration becomes ``DEFAULT_FRAME_MS``.

Safety limits
-------------
Decoding an animation can allocate a lot of memory, so both APIs apply caps:

* ``max_side`` (default 1600, hard cap 4096): frames are downscaled so the
  longest side is at most this value (never upscaled).
* ``max_frames`` (default 600, hard cap 1200): only the first N frames are
  decoded; the rest are skipped and ``AnimationFrames.truncated`` is ``True``.
* a single source frame larger than ``MAX_SOURCE_PIXELS`` is refused.
* decoded frames share a pixel budget of ``MAX_MEMORY_BYTES``; when the frame
  count would exceed it fewer frames are returned (still from the start) and
  ``truncated`` is set.

Every error raised on purpose is an :class:`AnimationError` with a message
that can be shown to the user as-is (Chinese).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, UnidentifiedImageError

DEFAULT_MAX_SIDE = 1600
DEFAULT_MAX_FRAMES = 600
HARD_MAX_SIDE = 4096
HARD_MAX_FRAMES = 1200

#: Single decoded frame (width * height) above which we refuse to animate.
MAX_SOURCE_PIXELS = 80_000_000
#: Budget for the decoded RGBA pixel data kept in memory (frames only).
MAX_MEMORY_BYTES = 256 * 1024 * 1024
#: Metadata reads (durations) stop after this many frames; the rest get the
#: default duration.  Only extremely long animations are affected.
MAX_PROBE_FRAMES = 4000

DEFAULT_FRAME_MS = 100
MIN_FRAME_MS = 20
MAX_FRAME_MS = 60_000

#: Formats whose container loop value counts *additional* repeats.
_REPEAT_COUNT_FORMATS = frozenset({"GIF", "WEBP"})

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class AnimationError(Exception):
    """An animation could not be read; ``str(exc)`` is user-facing Chinese."""


@dataclass(frozen=True)
class AnimationInfo:
    """Cheap metadata for an animated image (no pixel data is retained)."""

    format: str  # Pillow format name, upper-case: "GIF", "PNG", "WEBP" ...
    width: int  # original canvas width in pixels
    height: int  # original canvas height in pixels
    frame_count: int  # number of frames stored in the file
    durations: tuple[int, ...]  # per-frame display time in ms (frame_count items)
    loop: int  # total play cycles; 0 = loop forever
    raw_loop: int | None = None  # loop value as stored in the container

    @property
    def is_infinite(self) -> bool:
        return self.loop == 0

    @property
    def total_duration_ms(self) -> int:
        return int(sum(self.durations))


@dataclass
class AnimationFrames:
    """Decoded frames for playback (all frames have the same size and mode)."""

    frames: list[Image.Image]  # RGBA Pillow images, independent copies
    durations: list[int]  # per-frame display time in ms, same length as frames
    loop: int  # total play cycles; 0 = loop forever
    width: int  # original canvas width in pixels
    height: int  # original canvas height in pixels
    format: str = ""
    frame_count: int = 0  # total frames stored in the file (>= len(frames))
    truncated: bool = False  # True when frames were skipped by the limits
    raw_loop: int | None = None

    @property
    def loaded_count(self) -> int:
        return len(self.frames)

    @property
    def is_infinite(self) -> bool:
        return self.loop == 0

    @property
    def total_duration_ms(self) -> int:
        return int(sum(self.durations))


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _error_for_open(exc: BaseException, path: Path) -> AnimationError:
    name = path.name or str(path)
    if isinstance(exc, FileNotFoundError):
        return AnimationError(f"找不到这个文件：{name}")
    if isinstance(exc, IsADirectoryError):
        return AnimationError(f"这不是一个图片文件：{name}")
    if isinstance(exc, PermissionError):
        return AnimationError(f"没有权限读取这个文件：{name}")
    if isinstance(exc, UnidentifiedImageError):
        return AnimationError(f"无法识别这个文件的图片格式：{name}")
    if isinstance(exc, AnimationError):
        return exc
    detail = str(exc).strip()
    if detail:
        return AnimationError(f"无法读取动图“{name}”：{detail}")
    return AnimationError(f"无法读取动图“{name}”。")


def _normalize_duration(value: Any) -> int:
    """Turn a container duration (seconds/int ms, sometimes float) into ms."""

    try:
        if value is None:
            return DEFAULT_FRAME_MS
        if isinstance(value, bool):
            return DEFAULT_FRAME_MS
        numeric = float(value)
    except (TypeError, ValueError):
        return DEFAULT_FRAME_MS
    if numeric != numeric or numeric in (float("inf"), float("-inf")):
        return DEFAULT_FRAME_MS
    if numeric <= 0:
        return DEFAULT_FRAME_MS
    ms = int(round(numeric))
    if ms <= 0:
        return DEFAULT_FRAME_MS
    return max(MIN_FRAME_MS, min(MAX_FRAME_MS, ms))


def _normalize_loop(raw: int | None, fmt: str) -> int:
    """Convert the container loop field into total play cycles (0 = forever)."""

    if raw is None:
        return 1
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 1
    if value <= 0:
        return 0
    if fmt in _REPEAT_COUNT_FORMATS:
        # "additional repeats" -> total plays.  GIF loop=1 plays twice.
        return value + 1
    return value


def _raw_loop_of(image: Image.Image) -> int | None:
    raw = image.info.get("loop")
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return max(0, value)


def _scaled_size(width: int, height: int, max_side: int | None) -> tuple[int, int]:
    """Match ``rendering._fit_longest`` so the static first frame and the
    animation frames end up with exactly the same pixel size."""

    width = max(1, int(width))
    height = max(1, int(height))
    if max_side is None:
        return width, height
    longest = max(width, height)
    if longest <= max_side:
        return width, height
    ratio = max_side / float(longest)
    return (
        min(max_side, max(1, int(round(width * ratio)))),
        min(max_side, max(1, int(round(height * ratio)))),
    )


def _padded_durations(partial: Sequence[int], frame_count: int) -> list[int]:
    result = [int(value) for value in partial[:frame_count]]
    if len(result) < frame_count:
        result.extend([DEFAULT_FRAME_MS] * (frame_count - len(result)))
    return result


# ---------------------------------------------------------------------------
# Fast, decode-free sniffing (used for badges in the filmstrip)
# ---------------------------------------------------------------------------


def sniff_animation_format(path: str | Path) -> str | None:
    """Cheaply sniff the animation format from the file header, without Pillow.

    Returns ``"GIF"`` for any GIF (animated or not — GIF is always shown with
    a format badge), ``"APNG"`` for PNG files carrying an ``acTL`` chunk,
    ``"WEBP"`` for animated WebP (an ``ANIM`` chunk) and ``None`` otherwise.
    Never raises: unreadable or unrecognised files simply return ``None``.
    """

    try:
        target = Path(path)
    except (TypeError, ValueError):
        return None
    try:
        with open(target, "rb") as handle:
            head = handle.read(16)
            if head[:6] in (b"GIF87a", b"GIF89a"):
                return "GIF"
            if head.startswith(_PNG_SIGNATURE):
                if b"acTL" in head:
                    return "APNG"
                handle.seek(len(_PNG_SIGNATURE))
                for _ in range(64):
                    chunk_head = handle.read(8)
                    if len(chunk_head) < 8:
                        return None
                    # PNG chunk header is length (4, big-endian) then type (4).
                    length = int.from_bytes(chunk_head[:4], "big")
                    fourcc = chunk_head[4:8]
                    if fourcc == b"acTL":
                        return "APNG"
                    if fourcc in (b"IDAT", b"IEND"):
                        return None
                    # PNG chunks are not padded: skip data (length) + CRC (4).
                    handle.seek(length + 4, 1)
                return None
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                # Chunks start at byte 12; ANIM precedes ANMF for animated WebP.
                handle.seek(12)
                for _ in range(32):
                    chunk_head = handle.read(8)
                    if len(chunk_head) < 8:
                        return None
                    fourcc = chunk_head[:4]
                    size = int.from_bytes(chunk_head[4:8], "little")
                    if fourcc == b"ANIM":
                        return "WEBP"
                    if fourcc in (b"VP8 ", b"VP8L", b"ANMF"):
                        return None
                    handle.seek(size + (size & 1), 1)
                return None
    except OSError:
        return None
    return None


# ---------------------------------------------------------------------------
# Duration helpers
# ---------------------------------------------------------------------------


def _webp_anmf_durations(path: Path) -> list[int]:
    """Read frame durations straight from WebP ``ANMF`` chunks.

    Pillow only fills ``info['duration']`` for WebP after a frame is actually
    decoded, which would make probing a large animation expensive.  The ANMF
    header carries the duration as a 24-bit little-endian value right after
    the frame rectangle, so a lightweight walk over the RIFF chunks is enough.
    """

    durations: list[int] = []
    try:
        with open(path, "rb") as handle:
            header = handle.read(12)
            if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WEBP":
                return []
            while True:
                chunk_head = handle.read(8)
                if len(chunk_head) < 8:
                    break
                fourcc = chunk_head[:4]
                size = int.from_bytes(chunk_head[4:8], "little")
                skip = size + (size & 1)
                if fourcc == b"ANMF":
                    payload = handle.read(min(size, 16))
                    if len(payload) >= 15:
                        durations.append(
                            int.from_bytes(payload[12:15], "little")
                        )
                    remaining = skip - len(payload)
                    if remaining > 0:
                        handle.seek(remaining, 1)
                else:
                    handle.seek(skip, 1)
    except OSError:
        return []
    return durations


def _read_durations(
    image: Image.Image, frame_count: int, fmt: str, path: Path
) -> list[int]:
    if fmt == "WEBP":
        fast = _webp_anmf_durations(path)
        if len(fast) == frame_count:
            return [_normalize_duration(value) for value in fast]
        # Unknown layout: fall back to Pillow (needs a decode per frame).
        partial: list[int] = []
        for index in range(min(frame_count, MAX_PROBE_FRAMES)):
            try:
                image.seek(index)
                image.load()
                partial.append(_normalize_duration(image.info.get("duration")))
            except Exception:  # noqa: BLE001 - best effort metadata
                partial.append(DEFAULT_FRAME_MS)
        return _padded_durations(partial, frame_count)

    partial = []
    limit = min(frame_count, MAX_PROBE_FRAMES)
    for index in range(limit):
        try:
            image.seek(index)
            partial.append(_normalize_duration(image.info.get("duration")))
        except Exception:  # noqa: BLE001 - best effort metadata
            partial.append(DEFAULT_FRAME_MS)
    return _padded_durations(partial, frame_count)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def probe_animation(path: str | Path) -> AnimationInfo | None:
    """Read animation metadata from *path* without decoding every pixel.

    Returns ``None`` when the file opens fine but is a static image (a single
    frame), so callers can simply fall back to their normal image path.
    Raises :class:`AnimationError` (Chinese message) when the file is missing,
    unreadable or not something Pillow can open.
    """

    target = Path(path)
    try:
        with Image.open(target) as image:
            frame_count = int(getattr(image, "n_frames", 1) or 1)
            if frame_count <= 1:
                return None
            fmt = str(image.format or target.suffix.lstrip(".")).upper() or "IMAGE"
            width, height = (int(image.size[0]), int(image.size[1]))
            raw_loop = _raw_loop_of(image)
            durations = tuple(_read_durations(image, frame_count, fmt, target))
            loop = _normalize_loop(raw_loop, fmt)
            return AnimationInfo(
                format=fmt,
                width=width,
                height=height,
                frame_count=frame_count,
                durations=durations,
                loop=loop,
                raw_loop=raw_loop,
            )
    except AnimationError:
        raise
    except Exception as exc:  # noqa: BLE001 - normalise all Pillow errors
        raise _error_for_open(exc, target) from exc


def load_animation_frames(
    path: str | Path,
    max_side: int = DEFAULT_MAX_SIDE,
    max_frames: int = DEFAULT_MAX_FRAMES,
) -> AnimationFrames:
    """Decode the animation at *path* into RGBA Pillow frames.

    Parameters
    ----------
    path:
        Animated image (GIF, APNG, animated WebP, ...).
    max_side:
        Longest side of every decoded frame in pixels.  Defaults to 1600; the
        value is clamped to ``[16, HARD_MAX_SIDE]``.  Frames are never
        upscaled and keep their aspect ratio.
    max_frames:
        Maximum number of frames to decode (default 600, hard cap 1200).

    Returns
    -------
    AnimationFrames
        ``frames`` are independent RGBA images with identical size, already
        composited / disposed correctly by Pillow (``seek`` + ``load`` +
        ``convert``), and ``durations`` holds the matching millisecond delays.

    Raises
    ------
    AnimationError
        Chinese, user-facing message when the file is missing, unreadable,
        not animated, too large, or fails while decoding.
    """

    target = Path(path)
    try:
        side_limit = max(16, min(HARD_MAX_SIDE, int(max_side)))
    except (TypeError, ValueError):
        side_limit = DEFAULT_MAX_SIDE
    try:
        frame_limit = max(1, min(HARD_MAX_FRAMES, int(max_frames)))
    except (TypeError, ValueError):
        frame_limit = DEFAULT_MAX_FRAMES

    try:
        image = Image.open(target)
    except Exception as exc:  # noqa: BLE001 - normalise all Pillow errors
        raise _error_for_open(exc, target) from exc

    try:
        with image:
            frame_count = int(getattr(image, "n_frames", 1) or 1)
            if frame_count <= 1:
                raise AnimationError(
                    f"“{target.name}”不是动图，只有 1 帧。"
                )
            fmt = str(image.format or target.suffix.lstrip(".")).upper() or "IMAGE"
            width, height = (int(image.size[0]), int(image.size[1]))
            if width <= 0 or height <= 0:
                raise AnimationError(f"动图“{target.name}”的尺寸无效。")
            if width * height > MAX_SOURCE_PIXELS:
                raise AnimationError(
                    f"动图“{target.name}”尺寸过大（{width} × {height}），"
                    "为避免占用过多内存已停止加载。"
                )
            raw_loop = _raw_loop_of(image)
            loop = _normalize_loop(raw_loop, fmt)
            target_size = _scaled_size(width, height, side_limit)
            bytes_per_frame = max(1, target_size[0] * target_size[1] * 4)
            budget_frames = max(1, MAX_MEMORY_BYTES // bytes_per_frame)
            wanted = min(frame_count, frame_limit, budget_frames)

            frames: list[Image.Image] = []
            durations: list[int] = []
            for index in range(wanted):
                image.seek(index)
                image.load()
                duration = _normalize_duration(image.info.get("duration"))
                # ``convert`` returns an independent copy (even when the source
                # is already RGBA), so later ``seek`` calls cannot touch it.
                rgba = image.convert("RGBA")
                if rgba.size != target_size:
                    rgba = rgba.resize(target_size, Image.Resampling.LANCZOS)
                frames.append(rgba)
                durations.append(duration)

            return AnimationFrames(
                frames=frames,
                durations=durations,
                loop=loop,
                width=width,
                height=height,
                format=fmt,
                frame_count=frame_count,
                truncated=len(frames) < frame_count,
                raw_loop=raw_loop,
            )
    except AnimationError:
        raise
    except Exception as exc:  # noqa: BLE001 - normalise decode errors
        raise _error_for_open(exc, target) from exc


def animation_summary(info: AnimationInfo) -> str:
    """Short Chinese description such as ``GIF 动图 · 12 帧 · 循环播放``."""

    label = {"PNG": "APNG"}.get(info.format, info.format)
    loop_text = "循环播放" if info.loop == 0 else f"播放 {info.loop} 次"
    return f"{label} 动图 · {info.frame_count} 帧 · {loop_text}"
