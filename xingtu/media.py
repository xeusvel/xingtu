"""Folder scanning, supported file types, sorting and filtering.

This module is deliberately free of Qt imports so it can be unit-tested with
plain Python.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from . import config


class FolderScanError(Exception):
    """A folder could not be read in a way we can explain to the user."""


def kind_for_suffix(suffix: str) -> str | None:
    ext = suffix.lower()
    if not ext.startswith("."):
        ext = "." + ext
    if ext in config.IMAGE_EXTENSIONS:
        return config.KIND_IMAGE
    if ext in config.PSD_EXTENSIONS:
        return config.KIND_PSD
    if ext in config.PDF_EXTENSIONS:
        return config.KIND_PDF
    if ext in config.AI_EXTENSIONS:
        return config.KIND_AI
    return None


def kind_for_path(path: str | os.PathLike[str]) -> str | None:
    return kind_for_suffix(Path(path).suffix)


@dataclass(frozen=True, slots=True)
class MediaItem:
    """One viewable file in a folder."""

    path: Path
    name: str
    ext: str
    kind: str
    size: int
    mtime: float

    @property
    def format_label(self) -> str:
        return config.EXT_BADGES.get(self.ext, self.ext.lstrip(".").upper())

    @property
    def kind_label(self) -> str:
        return config.KIND_LABELS.get(self.kind, self.kind)

    @property
    def size_label(self) -> str:
        return format_size(self.size)

    @property
    def editable(self) -> bool:
        return self.kind in config.EDITABLE_KINDS and not self.is_hdr

    @property
    def is_hdr(self) -> bool:
        """HDR/EXR are scene-linear float sources; view/convert only for now."""

        return self.ext in config.HDR_EXTENSIONS


def media_item_for_path(path: str | os.PathLike[str]) -> MediaItem | None:
    """Build a MediaItem for a supported existing file, or return None."""

    p = Path(path).expanduser().resolve()
    kind = kind_for_suffix(p.suffix)
    if kind is None:
        return None
    try:
        st = p.stat()
    except OSError:
        return None
    if not p.is_file():
        return None
    return MediaItem(
        path=p,
        name=p.name,
        ext=p.suffix.lower(),
        kind=kind,
        size=st.st_size,
        mtime=st.st_mtime,
    )


def scan_folder(folder: str | os.PathLike[str]) -> list[MediaItem]:
    """Return supported files directly inside *folder* (not recursive).

    Raises:
        FolderScanError: if the folder does not exist / cannot be read.
    """

    folder_path = Path(folder).expanduser()
    if not folder_path.exists():
        raise FolderScanError("找不到这个文件夹，它可能已被移动或删除。")
    if not folder_path.is_dir():
        raise FolderScanError("这不是一个文件夹。")
    try:
        entries = list(folder_path.iterdir())
    except PermissionError:
        raise FolderScanError("没有权限读取这个文件夹，请换一个文件夹试试。") from None
    except OSError as exc:
        raise FolderScanError(f"读取文件夹失败：{exc}") from exc

    items: list[MediaItem] = []
    for entry in entries:
        if entry.name.startswith("."):
            continue
        kind = kind_for_suffix(entry.suffix)
        if kind is None:
            continue
        try:
            if not entry.is_file():
                continue
            st = entry.stat()
        except OSError:
            # A single unreadable or vanished file should never break the view.
            continue
        items.append(
            MediaItem(
                path=entry.resolve(),
                name=entry.name,
                ext=entry.suffix.lower(),
                kind=kind,
                size=st.st_size,
                mtime=st.st_mtime,
            )
        )
    return items


def _natural_key(value: str) -> tuple[tuple[int, object], ...]:
    parts = re.split(r"(\d+)", value.casefold())
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part) for part in parts if part != ""
    )


SORT_LABELS = {
    "name": "名称",
    "date": "修改时间",
    "size": "文件大小",
    "kind": "文件类型",
}


def sort_items(
    items: Sequence[MediaItem], sort_key: str = "name", descending: bool = False
) -> list[MediaItem]:
    """Return a naturally sorted copy of *items*."""

    if sort_key not in SORT_LABELS:
        sort_key = "name"
    if sort_key == "date":
        key = lambda item: (item.mtime, _natural_key(item.name))  # noqa: E731
    elif sort_key == "size":
        key = lambda item: (item.size, _natural_key(item.name))  # noqa: E731
    elif sort_key == "kind":
        key = lambda item: (item.format_label, _natural_key(item.name))  # noqa: E731
    else:
        key = lambda item: _natural_key(item.name)  # noqa: E731
    return sorted(items, key=key, reverse=descending)


def filter_items(items: Sequence[MediaItem], query: str) -> list[MediaItem]:
    """Keep items whose filename contains every whitespace-separated token."""

    tokens = [token.casefold() for token in query.split() if token.strip()]
    if not tokens:
        return list(items)
    return [
        item
        for item in items
        if all(token in item.name.casefold() or token in item.format_label.casefold() for token in tokens)
    ]


def format_size(num_bytes: int | float) -> str:
    value = float(max(0, num_bytes))
    if value < 1024:
        return f"{int(value)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024.0
        if value < 1024 or unit == "TB":
            if value >= 100:
                return f"{value:.0f} {unit}"
            if value >= 10:
                return f"{value:.1f} {unit}".replace(".0 ", " ")
            return f"{value:.1f} {unit}"
    return f"{value:.1f} TB"


def summary_text(items: Sequence[MediaItem]) -> str:
    """Human summary such as ``共 42 项 · 38 张图片 · 2 个 PDF``."""

    if not items:
        return "这里还没有可查看的文件"
    counts: dict[str, int] = {}
    for item in items:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    parts = [f"共 {len(items)} 项"]
    if counts.get(config.KIND_IMAGE):
        parts.append(f"{counts[config.KIND_IMAGE]} 张图片")
    for kind, unit in (
        (config.KIND_PSD, "个 PSD"),
        (config.KIND_AI, "个 AI"),
        (config.KIND_PDF, "个 PDF"),
    ):
        if counts.get(kind):
            parts.append(f"{counts[kind]} {unit}")
    return " · ".join(parts)


def format_count(items: Iterable[MediaItem]) -> int:
    return sum(1 for _ in items)
