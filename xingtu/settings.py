"""Small, forgiving JSON-backed user settings."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from . import config


@dataclass
class AppSettings:
    recent_folders: list[str] = field(default_factory=list)
    last_folder: str = ""
    sort_key: str = "name"
    sort_desc: bool = False
    tile_size: int = 196
    window_geometry: str = ""
    window_state: str = ""
    sidebar_visible: bool = True
    confirm_before_quit: bool = False
    theme_mode: str = "light"
    show_filmstrip: bool = True
    autoplay_animations: bool = True
    default_extensions: list[str] = field(default_factory=lambda: list(config.ALL_EXTENSIONS))

    def add_recent(self, path: str | os.PathLike[str], limit: int = 8) -> None:
        candidate = str(Path(path))
        folded = os.path.normcase(os.path.normpath(candidate))
        kept = [
            entry
            for entry in self.recent_folders
            if os.path.normcase(os.path.normpath(entry)) != folded
        ]
        self.recent_folders = [candidate, *kept][:limit]
        self.last_folder = candidate

    def remove_recent(self, path: str) -> None:
        folded = os.path.normcase(os.path.normpath(path))
        self.recent_folders = [
            entry
            for entry in self.recent_folders
            if os.path.normcase(os.path.normpath(entry)) != folded
        ]
        if os.path.normcase(os.path.normpath(self.last_folder)) == folded:
            self.last_folder = ""


class SettingsStore:
    def __init__(self, path: str | os.PathLike[str] | None = None):
        self.path = Path(path) if path is not None else config.settings_path()

    def load(self) -> AppSettings:
        raw = None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # The app was renamed from 清眸 (QingMou) to 星图 (XingTu).  On the
            # first run after the rename, carry over the old recent folders so
            # the user can continue where they left off.
            try:
                if (
                    self.path == config.settings_path()
                    and not os.environ.get("XINGTU_DATA_DIR")
                ):
                    legacy = config.app_data_dir().parent / "QingMou" / "settings.json"
                    if legacy.is_file():
                        raw = json.loads(legacy.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = None
        if raw is None:
            return AppSettings()
        if not isinstance(raw, dict):
            return AppSettings()
        known = {f.name for f in fields(AppSettings)}
        clean: dict[str, Any] = {}
        for key, value in raw.items():
            if key not in known:
                continue
            clean[key] = value
        settings = AppSettings()
        for key, value in clean.items():
            current = getattr(settings, key)
            if isinstance(current, bool):
                if isinstance(value, bool):
                    setattr(settings, key, value)
            elif isinstance(current, int):
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    setattr(settings, key, int(value))
            elif isinstance(current, str):
                if isinstance(value, str):
                    setattr(settings, key, value)
            elif isinstance(current, list):
                if isinstance(value, list):
                    setattr(settings, key, [str(v) for v in value if isinstance(v, str)])
        settings.tile_size = max(132, min(300, settings.tile_size))
        if settings.sort_key not in ("name", "date", "size", "kind"):
            settings.sort_key = "name"
        if settings.theme_mode not in ("light", "dark"):
            settings.theme_mode = "light"
        allowed = set(config.ALL_EXTENSIONS)
        selected = {str(ext).lower() for ext in settings.default_extensions}
        settings.default_extensions = [ext for ext in config.ALL_EXTENSIONS if ext in selected]
        settings.recent_folders = settings.recent_folders[:8]
        return settings

    def save(self, settings: AppSettings) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(self.path.name + ".tmp")
            temp.write_text(
                json.dumps(asdict(settings), ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(temp, self.path)
            return True
        except OSError:
            return False
