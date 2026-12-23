"""Application-wide constants and small path helpers."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "星图"
APP_NAME_EN = "XingTu"
APP_VERSION = "0.5.0"
APP_TAGLINE = "把每一帧，收进星河"
APP_ID = "XingTu"

KIND_IMAGE = "image"
KIND_PSD = "psd"
KIND_PDF = "pdf"
KIND_AI = "ai"

IMAGE_EXTENSIONS = (
    ".jpg",
    ".jpeg",
    ".jpe",
    ".jfif",
    ".png",
    ".webp",
    ".gif",
    ".bmp",
    ".tif",
    ".tiff",
    ".ico",
    ".tga",
    ".dds",
    ".heic",
    ".heif",
    ".avif",
    ".jp2",
    ".hdr",
    ".exr",
    ".svg",
    ".svgz",
    ".cr2",
    ".cr3",
    ".nef",
    ".arw",
    ".dng",
    ".orf",
    ".rw2",
    ".raf",
    ".dwg",
    ".dxf",
)
PSD_EXTENSIONS = (".psd", ".psb")
PDF_EXTENSIONS = (".pdf",)
AI_EXTENSIONS = (".ai",)
EXTRA_IMAGE_EXTENSIONS = (".tga", ".dds", ".heic", ".heif", ".avif", ".jp2", ".svg", ".svgz")
RAW_EXTENSIONS = (".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf", ".rw2", ".raf")
HDR_EXTENSIONS = (".hdr", ".exr")
CAD_EXTENSIONS = (".dwg", ".dxf")
ANIMATED_IMAGE_EXTENSIONS = (".gif", ".png", ".apng", ".webp")
ALL_EXTENSIONS = (*IMAGE_EXTENSIONS, *PSD_EXTENSIONS, *AI_EXTENSIONS, *PDF_EXTENSIONS)

IMAGE_KINDS = (KIND_IMAGE,)
DOCUMENT_KINDS = (KIND_PDF, KIND_AI)
EDITABLE_KINDS = (KIND_IMAGE,)

KIND_LABELS = {
    KIND_IMAGE: "图片",
    KIND_PSD: "PSD",
    KIND_PDF: "PDF",
    KIND_AI: "AI",
}

# Short labels used for little format badges on gallery cards.
EXT_BADGES = {
    ".jpg": "JPG",
    ".jpeg": "JPG",
    ".jpe": "JPG",
    ".jfif": "JPG",
    ".png": "PNG",
    ".webp": "WEBP",
    ".gif": "GIF",
    ".bmp": "BMP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
    ".ico": "ICO",
    ".tga": "TGA",
    ".dds": "DDS",
    ".heic": "HEIC",
    ".heif": "HEIF",
    ".avif": "AVIF",
    ".jp2": "JP2",
    ".hdr": "HDR",
    ".exr": "EXR",
    ".svg": "SVG",
    ".svgz": "SVGZ",
    ".cr2": "CR2",
    ".cr3": "CR3",
    ".nef": "NEF",
    ".arw": "ARW",
    ".dng": "DNG",
    ".orf": "ORF",
    ".rw2": "RW2",
    ".raf": "RAF",
    ".dwg": "DWG",
    ".dxf": "DXF",
    ".psd": "PSD",
    ".psb": "PSB",
    ".pdf": "PDF",
    ".ai": "AI",
}

# A friendly filter list for "open a single file" dialogs.
OPEN_FILE_FILTER = (
    "可查看的文件 (*.jpg *.jpeg *.jpe *.jfif *.png *.webp *.gif *.bmp *.tif *.tiff *.ico *.tga *.dds *.heic *.heif *.avif *.jp2 *.hdr *.exr *.svg *.svgz *.cr2 *.cr3 *.nef *.arw *.dng *.orf *.rw2 *.raf *.psd *.psb *.pdf *.ai *.dwg *.dxf);;"
    "图片 (*.jpg *.jpeg *.jpe *.jfif *.png *.webp *.gif *.bmp *.tif *.tiff *.ico *.tga *.dds *.heic *.heif *.avif *.jp2 *.hdr *.exr *.svg *.svgz);;"
    "HDR / EXR (*.hdr *.exr);;"
    "相机 RAW (*.cr2 *.cr3 *.nef *.arw *.dng *.orf *.rw2 *.raf);;"
    "CAD 图纸 (*.dwg *.dxf);;"
    "PDF 文件 (*.pdf);;"
    "PSD / PSB / AI 文件 (*.psd *.psb *.ai);;"
    "所有文件 (*.*)"
)


def app_data_dir() -> Path:
    """Per-user writable folder for settings, caches and logs."""

    override = os.environ.get("XINGTU_DATA_DIR")
    if override:
        return Path(override).expanduser()
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / APP_ID


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def cache_dir() -> Path:
    return app_data_dir() / "cache"


def thumbnail_cache_dir() -> Path:
    return cache_dir() / "thumbnails"


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def asset_dir() -> Path:
    """Folder with application icons and other bundled visual assets."""

    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        return base / "assets"
    return Path(__file__).resolve().parent.parent / "assets"
