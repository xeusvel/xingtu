"""Windows 文件关联：把「星图」注册为图片 / PSD / AI / PDF 的可选打开方式。

设计要点（详细说明见 ``docs/associations.md``）
------------------------------------------------
* 只写 ``HKEY_CURRENT_USER``（每用户），不需要管理员权限。
* 只碰星图自己的 ProgID、``Applications\\XingTu.exe``、``Software\\XingTu``、
  ``App Paths\\XingTu.exe``、``RegisteredApplications`` 里的 ``XingTu`` 值，
  以及 *星图支持的* 扩展名下的 ``OpenWithProgids`` 值 / 旧式默认值。
* **从不写入、删除或伪造** ``UserChoice`` / ``UserChoiceLatest``（Windows 10/11
  用哈希保护它们；篡改属于不受支持的绕过手段）。Windows 11 上最终是否用星图
  打开由用户在「设置 → 默认应用」里确认，本模块负责注册、备份、写入旧式默认值、
  实测有效 ProgID，并在被系统保护项接管时诚实返回 ``needs_user_confirmation``。
* 所有函数都可以注入 ``backend``（默认 :class:`Registry`，真实 HKCU）；
  单元测试用内存注册表，绝不污染真实系统。
* 不依赖 Qt；只用标准库（``winreg`` 仅在真实后端 / 查询 API 内部使用）。

公开 API
--------
``register_file_types`` / ``unregister_file_types`` / ``set_default_viewer`` /
``get_status`` / ``backup_associations`` / ``restore_associations`` /
``list_backups`` / ``verify_backup`` / ``open_default_apps_settings`` /
``query_effective_progid`` / ``resolve_launch_target`` /
``supported_extensions`` / ``progid_for_extension``。
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import quote

from . import config

try:  # pragma: no cover - 非 Windows 上仅导入模块（测试用内存后端）
    import winreg  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore[assignment]


__all__ = [
    "APP_ID",
    "APP_EXE_NAME",
    "ALL_EXTENSIONS",
    "EXTENSION_PROGIDS",
    "PROGID_IMAGE",
    "PROGID_PSD",
    "PROGID_AI",
    "PROGID_PDF",
    "PROGID_LABELS",
    "FRIENDLY_APP_NAME",
    "APPLICATION_NAME",
    "APPLICATION_DESCRIPTION",
    "CAPABILITIES_KEY",
    "APPLICATIONS_KEY",
    "APP_PATHS_KEY",
    "REGISTERED_APPLICATIONS_KEY",
    "AssociationResult",
    "AssociationStatus",
    "ExtensionStatus",
    "LaunchTarget",
    "Registry",
    "supported_extensions",
    "progid_for_extension",
    "normalize_extension",
    "resolve_launch_target",
    "query_effective_progid",
    "register_file_types",
    "unregister_file_types",
    "set_default_viewer",
    "get_status",
    "backup_associations",
    "restore_associations",
    "list_backups",
    "verify_backup",
    "open_default_apps_settings",
    "notify_shell_associations_changed",
    "association_backup_dir",
]


# ---------------------------------------------------------------------------
# 常量：全部从 xingtu.config 推导，不在这里另抄一份扩展名清单
# ---------------------------------------------------------------------------

APP_ID = config.APP_ID  # "XingTu"
APP_EXE_NAME = f"{APP_ID}.exe"  # "XingTu.exe"

PROGID_IMAGE = f"{APP_ID}.Image"  # "XingTu.Image"
PROGID_PSD = f"{APP_ID}.PSD"  # "XingTu.PSD"
PROGID_AI = f"{APP_ID}.AI"  # "XingTu.AI"
PROGID_PDF = f"{APP_ID}.PDF"  # "XingTu.PDF"

#: Explorer「类型」列 / ProgID 默认值。与安装器保持一致（见 docs/associations.md）。
PROGID_LABELS: dict[str, str] = {
    PROGID_IMAGE: "星图图片",
    PROGID_PSD: "星图 PSD 图像",
    PROGID_AI: "星图 AI 图像",
    PROGID_PDF: "星图 PDF 文档",
}

FRIENDLY_APP_NAME = "星图"
APPLICATION_NAME = "星图"
APPLICATION_DESCRIPTION = "星图 · 把每一帧，收进星河。本地看图工具"

_CLASSES = r"Software\Classes"
CAPABILITIES_KEY = rf"Software\{APP_ID}\Capabilities"
REGISTERED_APPLICATIONS_KEY = r"Software\RegisteredApplications"
APP_PATHS_KEY = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{APP_EXE_NAME}"
APPLICATIONS_KEY = rf"Software\Classes\Applications\{APP_EXE_NAME}"
FILE_EXTS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts"

#: 相对 ``HKEY_CURRENT_USER`` 的注册表路径，供文档 / 测试 / 集成使用。
PROGID_CLASS_KEYS = tuple(f"{_CLASSES}\\{p}" for p in PROGID_LABELS)
CAPABILITIES_PATH_FOR_REGISTERED_APPS = CAPABILITIES_KEY  # 与 Inno 的 "Software\XingTu\Capabilities" 一致


def _build_extension_progids() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for ext in config.IMAGE_EXTENSIONS:
        mapping[ext.lower()] = PROGID_IMAGE
    for ext in config.PSD_EXTENSIONS:
        mapping[ext.lower()] = PROGID_PSD
    for ext in config.AI_EXTENSIONS:
        mapping[ext.lower()] = PROGID_AI
    for ext in config.PDF_EXTENSIONS:
        mapping[ext.lower()] = PROGID_PDF
    return mapping


#: ``.jpg -> XingTu.Image`` 等。顺序：图片 → PSD → AI → PDF。
EXTENSION_PROGIDS: dict[str, str] = _build_extension_progids()
ALL_EXTENSIONS: tuple[str, ...] = tuple(EXTENSION_PROGIDS)

# 注册表值类型（与 winreg 常量数值相同；这里写死以便内存后端不依赖 winreg）。
REG_NONE = 0
REG_SZ = 1
REG_EXPAND_SZ = 2
REG_BINARY = 3
REG_DWORD = 4
REG_DWORD_BIG_ENDIAN = 5
REG_MULTI_SZ = 7
REG_QWORD = 11
_TYPE_NAMES = {
    REG_NONE: "REG_NONE",
    REG_SZ: "REG_SZ",
    REG_EXPAND_SZ: "REG_EXPAND_SZ",
    REG_BINARY: "REG_BINARY",
    REG_DWORD: "REG_DWORD",
    REG_DWORD_BIG_ENDIAN: "REG_DWORD_BIG_ENDIAN",
    REG_MULTI_SZ: "REG_MULTI_SZ",
    REG_QWORD: "REG_QWORD",
}
_TYPE_CODES = {name: code for code, name in _TYPE_NAMES.items()}

BACKUP_FORMAT = "xingtu-association-backup"
BACKUP_VERSION = 1
STATE_VERSION = 1


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def normalize_extension(ext: str) -> str:
    """``"JPG"`` / ``"*.jpg"`` / ``".JPG"`` → ``".jpg"``。"""

    value = str(ext).strip().lower()
    if value.startswith("*"):
        value = value[1:]
    if value and not value.startswith("."):
        value = "." + value
    return value


def supported_extensions(include_pdf: bool = True) -> tuple[str, ...]:
    """本模块本次操作的扩展名（顺序稳定）；``include_pdf=False`` 时排除 ``.pdf``。"""

    if include_pdf:
        return ALL_EXTENSIONS
    return tuple(ext for ext in ALL_EXTENSIONS if ext not in config.PDF_EXTENSIONS)


def _select_extensions(
    include_pdf: bool = True, extensions: Sequence[str] | None = None
) -> tuple[str, ...]:
    """Choose a stable, validated subset of supported extensions for an operation."""

    if extensions is None:
        return supported_extensions(include_pdf)
    wanted: set[str] = set()
    for item in extensions:
        ext = normalize_extension(item)
        if ext not in EXTENSION_PROGIDS:
            raise ValueError(f"星图不支持的文件类型：{item!r}")
        wanted.add(ext)
    if not wanted:
        raise ValueError("至少需要选择一种文件格式。")
    return tuple(ext for ext in ALL_EXTENSIONS if ext in wanted)


def progid_for_extension(ext: str) -> str:
    """返回扩展名对应的星图 ProgID；不支持的扩展名抛 ``KeyError``。"""

    key = normalize_extension(ext)
    if key not in EXTENSION_PROGIDS:
        raise KeyError(f"星图不支持的文件类型：{ext!r}")
    return EXTENSION_PROGIDS[key]


def _type_name(code: int) -> str:
    return _TYPE_NAMES.get(int(code), f"REG_{int(code)}")


def _type_code(name: str) -> int:
    return _TYPE_CODES.get(str(name), REG_SZ)


def _encode_data(data: Any) -> Any:
    """把注册表值数据转成可 JSON 序列化的形式。"""

    if isinstance(data, (bytes, bytearray)):
        return {"$b64": base64.b64encode(bytes(data)).decode("ascii")}
    if isinstance(data, (list, tuple)):
        return {"$list": [str(item) for item in data]}
    return data


def _decode_data(data: Any) -> Any:
    if isinstance(data, dict):
        if "$b64" in data:
            return base64.b64decode(str(data["$b64"]))
        if "$list" in data:
            return list(data.get("$list") or [])
    return data


def _safe(message: str) -> str:
    """给消息里内嵌的异常文本做单行化（避免过长的 WinError 本地化信息）。"""

    text = " ".join(str(message).split())
    return text[:180]


def _is_permission_error(exc: BaseException) -> bool:
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == 5


def _same_text(left: str | None, right: str | None) -> bool:
    """Windows 路径 / ProgID 不区分大小写；用于回读比较。"""

    if left is None or right is None:
        return left is right
    return left.casefold() == right.casefold()


def _format_ext_list(exts: Sequence[str], limit: int = 5) -> str:
    exts = list(exts)
    if len(exts) <= limit:
        return "、".join(exts)
    return "、".join(exts[:limit]) + f" 等 {len(exts)} 种"


def association_backup_dir() -> Path:
    """默认备份/状态目录：``%LOCALAPPDATA%\\XingTu\\associations``（可被 XINGTU_DATA_DIR 覆盖）。"""

    return config.app_data_dir() / "associations"


def _resolve_backup_dir(backup_dir: str | os.PathLike[str] | None) -> Path:
    return Path(backup_dir).expanduser() if backup_dir is not None else association_backup_dir()


def _resolve_state_path(
    state_path: str | os.PathLike[str] | None,
    backup_dir: str | os.PathLike[str] | None = None,
) -> Path:
    if state_path is not None:
        return Path(state_path).expanduser()
    if backup_dir is not None:
        return Path(backup_dir).expanduser() / "state.json"
    return association_backup_dir() / "state.json"


# ---------------------------------------------------------------------------
# 注册表后端：默认真实 HKCU；测试注入内存实现（同样的鸭子类型接口）
# ---------------------------------------------------------------------------


class Registry:
    """真实 HKCU 注册表适配器（64 位视图，每用户，无需管理员）。

    接口（内存后端需实现同样方法）::

        get_value(path, name="") -> (data, type) | None
        set_value(path, name, data, reg_type=REG_SZ) -> None
        delete_value(path, name) -> bool
        key_exists(path) -> bool
        ensure_key(path) -> None
        list_values(path) -> list[(name, data, type)]
        list_subkeys(path) -> list[str]
        delete_tree(path) -> bool
    """

    def __init__(self, root: Any = None) -> None:
        if winreg is None:  # pragma: no cover - Windows only
            raise RuntimeError("当前系统没有 winreg；真实注册表后端仅在 Windows 上可用")
        self._root = winreg.HKEY_CURRENT_USER if root is None else root
        self._wow = getattr(winreg, "KEY_WOW64_64KEY", 0)

    def get_value(self, path: str, name: str = "") -> tuple[Any, int] | None:
        try:
            with winreg.OpenKey(self._root, path, 0, winreg.KEY_READ | self._wow) as key:
                return winreg.QueryValueEx(key, name)
        except FileNotFoundError:
            return None

    def set_value(self, path: str, name: str, data: Any, reg_type: int = REG_SZ) -> None:
        with winreg.CreateKeyEx(self._root, path, 0, winreg.KEY_WRITE | self._wow) as key:
            winreg.SetValueEx(key, name, 0, int(reg_type), data)

    def delete_value(self, path: str, name: str) -> bool:
        try:
            with winreg.OpenKey(self._root, path, 0, winreg.KEY_SET_VALUE | self._wow) as key:
                winreg.DeleteValue(key, name)
            return True
        except FileNotFoundError:
            return False

    def key_exists(self, path: str) -> bool:
        try:
            with winreg.OpenKey(self._root, path, 0, winreg.KEY_READ | self._wow):
                return True
        except FileNotFoundError:
            return False

    def ensure_key(self, path: str) -> None:
        with winreg.CreateKeyEx(self._root, path, 0, winreg.KEY_WRITE | self._wow):
            pass

    def list_values(self, path: str) -> list[tuple[str, Any, int]]:
        try:
            with winreg.OpenKey(self._root, path, 0, winreg.KEY_READ | self._wow) as key:
                values: list[tuple[str, Any, int]] = []
                index = 0
                while True:
                    try:
                        values.append(winreg.EnumValue(key, index))
                    except OSError:
                        break
                    index += 1
                return values
        except FileNotFoundError:
            return []

    def list_subkeys(self, path: str) -> list[str]:
        try:
            with winreg.OpenKey(self._root, path, 0, winreg.KEY_READ | self._wow) as key:
                subkeys: list[str] = []
                index = 0
                while True:
                    try:
                        subkeys.append(winreg.EnumKey(key, index))
                    except OSError:
                        break
                    index += 1
                return subkeys
        except FileNotFoundError:
            return []

    def delete_tree(self, path: str) -> bool:
        """递归删除 ``path`` 及其所有子键（只用于星图自己的键 / 明确记录过的值所在空键）。"""

        if not self.key_exists(path):
            return False
        for sub in self.list_subkeys(path):
            self.delete_tree(path + "\\" + sub)
        try:
            winreg.DeleteKeyEx(self._root, path, self._wow, 0)
            return True
        except FileNotFoundError:
            return False


def _backend(backend: Any | None) -> Any:
    return Registry() if backend is None else backend


def notify_shell_associations_changed() -> None:
    """best-effort：通知 Explorer 文件关联已变化（SHChangeNotify / SHCNE_ASSOCCHANGED）。

    不弹窗、不改任何键；失败静默忽略。``Inno Setup`` 的 ``ChangesAssociations=yes`` 也会在
    安装时广播同样的通知。仅当使用默认真实后端（未注入 ``backend``）时，公开写操作才会调用它。
    """

    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:  # noqa: BLE001 - 通知失败不影响注册结果
        pass


def _safe_get(backend: Any, path: str, name: str = "") -> tuple[Any, int] | None:
    try:
        return backend.get_value(path, name)
    except OSError:
        return None


def _safe_str(backend: Any, path: str, name: str = "") -> str | None:
    item = _safe_get(backend, path, name)
    if item is None:
        return None
    value = item[0]
    return value if isinstance(value, str) else None


def _has_value(backend: Any, path: str, name: str = "") -> bool:
    return _safe_get(backend, path, name) is not None


# ---------------------------------------------------------------------------
# 快照 / 备份 / 恢复
# ---------------------------------------------------------------------------


def _snapshot_tree(backend: Any, path: str) -> dict[str, Any] | None:
    try:
        exists = backend.key_exists(path)
    except OSError:
        return None
    if not exists:
        return None
    values = [
        {"name": name, "type": _type_name(typ), "data": _encode_data(data)}
        for name, data, typ in backend.list_values(path)
    ]
    keys: dict[str, Any] = {}
    for sub in backend.list_subkeys(path):
        keys[sub] = _snapshot_tree(backend, path + "\\" + sub)
    return {"values": values, "keys": keys}


def _write_snapshot(backend: Any, path: str, snapshot: dict[str, Any] | None) -> None:
    backend.delete_tree(path)
    if snapshot is None:
        return
    values = snapshot.get("values") or []
    keys = snapshot.get("keys") or {}
    if not values and not keys:
        backend.ensure_key(path)
    for entry in values:
        backend.set_value(
            path,
            entry["name"],
            _decode_data(entry.get("data")),
            _type_code(entry.get("type", "REG_SZ")),
        )
    for sub, sub_snapshot in keys.items():
        _write_snapshot(backend, path + "\\" + sub, sub_snapshot)


def _backup_tree_paths(exts: Sequence[str]) -> tuple[str, ...]:
    progids: list[str] = []
    for ext in exts:
        progid = EXTENSION_PROGIDS[ext]
        if progid not in progids:
            progids.append(progid)
    paths = [f"{_CLASSES}\\{p}" for p in progids]
    paths += [
        f"{_CLASSES}\\Applications\\{APP_EXE_NAME}",  # APPLICATIONS_KEY
        rf"Software\{APP_ID}",  # 含 Capabilities
        APP_PATHS_KEY,
    ]
    return tuple(paths)


def _backup_value_specs(exts: Sequence[str]) -> list[tuple[str, str]]:
    specs: list[tuple[str, str]] = []
    for ext in exts:
        specs.append((f"{_CLASSES}\\{ext}", ""))
        specs.append((f"{_CLASSES}\\{ext}\\OpenWithProgids", EXTENSION_PROGIDS[ext]))
    specs.append((REGISTERED_APPLICATIONS_KEY, APP_ID))
    return specs


def _observed_associations(backend: Any, exts: Sequence[str]) -> dict[str, dict[str, Any]]:
    """只读记录当前系统关联（UserChoice 不参与恢复，仅作证据）。"""

    observed: dict[str, dict[str, Any]] = {}
    for ext in exts:
        observed[ext] = {
            "legacy_default": _safe_str(backend, f"{_CLASSES}\\{ext}", ""),
            "user_choice_progid": _safe_str(
                backend, f"{FILE_EXTS_KEY}\\{ext}\\UserChoice", "ProgId"
            ),
            "user_choice_latest_progid": _safe_str(
                backend, f"{FILE_EXTS_KEY}\\{ext}\\UserChoiceLatest\\ProgId", "ProgId"
            ),
        }
    return observed


def backup_associations(
    exe_path: str | os.PathLike[str] | None = None,
    include_pdf: bool = True,
    *,
    extensions: Sequence[str] | None = None,
    backend: Any | None = None,
    backup_dir: str | os.PathLike[str] | None = None,
    label: str = "manual",
) -> Path:
    """把本模块可能改动的 HKCU 键/值完整快照写入 JSON 文件，返回备份路径。

    * 星图自己的键（ProgID、Applications、Software\\XingTu、App Paths）整树快照；
    * 别人的键里我们只会写单个值（各扩展默认值、OpenWithProgids 里的星图值、
      RegisteredApplications 的 XingTu 值），所以只快照这些值以及键是否存在；
    * ``UserChoice`` / ``UserChoiceLatest`` 只读记录，**不会被恢复或改动**。

    失败时抛 ``OSError``（调用方据此在修改前中止）。
    """

    backend = _backend(backend)
    exts = _select_extensions(include_pdf, extensions)

    trees = [{"path": path, "snapshot": _snapshot_tree(backend, path)} for path in _backup_tree_paths(exts)]

    values: list[dict[str, Any]] = []
    for path, name in _backup_value_specs(exts):
        try:
            key_existed = backend.key_exists(path)
        except OSError:
            key_existed = False
        item = backend.get_value(path, name)
        entry: dict[str, Any] = {"path": path, "name": name, "key_existed": bool(key_existed)}
        if item is None:
            entry.update({"existed": False})
        else:
            data, typ = item
            entry.update({"existed": True, "type": _type_name(typ), "data": _encode_data(data)})
        values.append(entry)

    payload: dict[str, Any] = {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "label": label,
        "exe_path": os.fspath(exe_path) if exe_path is not None else None,
        "include_pdf": bool(include_pdf),
        "extensions": list(exts),
        "trees": trees,
        "values": values,
        "observed": _observed_associations(backend, exts),
    }

    directory = _resolve_backup_dir(backup_dir)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    safe_label = re.sub(r"[^A-Za-z0-9_-]+", "-", str(label)).strip("-_") or "backup"
    target_file = directory / f"associations-{stamp}-{safe_label}.json"
    counter = 2
    while target_file.exists():
        target_file = directory / f"associations-{stamp}-{safe_label}-{counter}.json"
        counter += 1
    temp_file = target_file.with_suffix(".json.tmp")
    try:
        temp_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temp_file, target_file)
    except OSError:
        try:
            temp_file.unlink()
        except OSError:
            pass
        raise
    return target_file


def list_backups(
    *, backup_dir: str | os.PathLike[str] | None = None
) -> list[Path]:
    """列出备份文件（按文件名时间戳升序 → 最新的在最后）。"""

    directory = _resolve_backup_dir(backup_dir)
    try:
        return sorted(directory.glob("associations-*.json"))
    except OSError:
        return []


def _load_backup(backup_path: str | os.PathLike[str]) -> dict[str, Any]:
    path = Path(backup_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != BACKUP_FORMAT:
        raise ValueError("不是星图的文件关联备份文件")
    if int(data.get("version", 0)) != BACKUP_VERSION:
        raise ValueError(f"不支持的备份版本：{data.get('version')!r}")
    if not isinstance(data.get("trees"), list) or not isinstance(data.get("values"), list):
        raise ValueError("备份文件内容不完整")
    return data


_PRUNE_STOP_PATHS = frozenset({"software", "software\\classes"})


def _prune_empty_ancestors(backend: Any, path: str) -> None:
    """从 ``path`` 向上删除空键，直到遇到非空键或 ``Software`` / ``Software\\Classes``。

    只用于：恢复时删掉“备份里本来不存在、由本次操作顺手创建”的空键（如
    ``App Paths`` 及其空父键、``OpenWithProgids`` 等），让恢复后的注册表与备份逐键一致。
    """

    current = path.strip("\\")
    while current and current.casefold() not in _PRUNE_STOP_PATHS:
        try:
            if backend.key_exists(current):
                if backend.list_values(current) or backend.list_subkeys(current):
                    break
                backend.delete_tree(current)
        except OSError:
            break
        parent = current.rpartition("\\")[0]
        if not parent or parent == current:
            break
        current = parent


def _prune_created_empty_keys(
    backend: Any, values: Sequence[Mapping[str, Any]], trees: Sequence[Mapping[str, Any]] = ()
) -> None:
    """恢复时：删掉备份里本来不存在、由本次操作创建的空键（含父键）。"""

    starts: list[str] = [str(entry["path"]) for entry in values if not entry.get("key_existed", True)]
    starts += [str(item["path"]) for item in trees if item.get("snapshot") is None]
    for path in sorted(set(starts), key=lambda p: p.count("\\"), reverse=True):
        _prune_empty_ancestors(backend, path)


def _verify_backup_data(backend: Any, data: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    for item in data.get("trees", []):
        path = str(item.get("path", ""))
        current = _snapshot_tree(backend, path)
        if current != item.get("snapshot"):
            problems.append(f"键 {path} 与备份不一致")
    for entry in data.get("values", []):
        path, name = str(entry.get("path", "")), str(entry.get("name", ""))
        current = _safe_get(backend, path, name)
        if entry.get("existed"):
            expected_data = _decode_data(entry.get("data"))
            expected_type = _type_code(entry.get("type", "REG_SZ"))
            if current is None or current[0] != expected_data or int(current[1]) != expected_type:
                problems.append(f"值 {path}\\{name or '(默认)'} 与备份不一致")
        elif current is not None:
            problems.append(f"值 {path}\\{name or '(默认)'} 本应不存在，恢复后仍存在")
    return problems


def verify_backup(
    backup_path: str | os.PathLike[str], *, backend: Any | None = None
) -> tuple[bool, list[str]]:
    """对比当前注册表与备份文件；返回 ``(ok, problems)``。只读。"""

    backend = _backend(backend)
    try:
        data = _load_backup(backup_path)
    except (OSError, ValueError) as exc:
        return False, [f"无法读取备份：{_safe(exc)}"]
    try:
        problems = _verify_backup_data(backend, data)
    except OSError as exc:
        return False, [f"读取注册表失败：{_safe(exc)}"]
    return (not problems), problems


def restore_associations(
    backup_path: str | os.PathLike[str], *, backend: Any | None = None
) -> AssociationResult:
    """按备份恢复本模块改动过的键/值（不触碰 UserChoice；不删除备份文件）。

    典型用途：live 测试回滚、用户/支持人员手动恢复。
    """

    real_backend = backend is None
    backend = _backend(backend)
    try:
        data = _load_backup(backup_path)
    except (OSError, ValueError) as exc:
        return AssociationResult(
            False, False, f"无法读取备份文件：{_safe(exc)}", error="backup_invalid"
        )

    applied: list[str] = []
    skipped: list[str] = []
    try:
        for item in data.get("trees", []):
            path = str(item["path"])
            _write_snapshot(backend, path, item.get("snapshot"))
            applied.append(f"tree:{path}")
        for entry in data.get("values", []):
            path, name = str(entry["path"]), str(entry["name"])
            if entry.get("existed"):
                backend.set_value(
                    path,
                    name,
                    _decode_data(entry.get("data")),
                    _type_code(entry.get("type", "REG_SZ")),
                )
            else:
                backend.delete_value(path, name)
        _prune_created_empty_keys(backend, data.get("values", []), data.get("trees", []))
        applied.append("values")
    except OSError as exc:
        message = f"恢复文件关联失败：{_safe(exc)}"
        if _is_permission_error(exc):
            message = (
                "恢复文件关联失败：没有写入当前用户注册表（HKCU）的权限。"
                f"请确认不是在受限沙箱中运行。（{_safe(exc)}）"
            )
        return AssociationResult(
            False,
            False,
            message,
            applied=tuple(applied),
            skipped=tuple(skipped),
            error="permission_denied" if _is_permission_error(exc) else "registry_error",
            backup_path=Path(backup_path),
        )

    problems = _verify_backup_data(backend, data)
    if problems:
        return AssociationResult(
            False,
            False,
            "已尝试恢复，但校验发现以下不一致：" + "；".join(problems[:4]),
            applied=tuple(applied),
            skipped=tuple(skipped),
            error="verification_failed",
            backup_path=Path(backup_path),
        )
    if real_backend:
        notify_shell_associations_changed()
    return AssociationResult(
        True,
        False,
        "已按备份恢复文件关联。",
        applied=tuple(applied),
        skipped=tuple(skipped),
        backup_path=Path(backup_path),
    )


# ---------------------------------------------------------------------------
# 状态文件：记录被我们覆盖的旧式扩展默认值，供 unregister 精确还原
# ---------------------------------------------------------------------------


def _load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        legacy = data.get("legacy_defaults")
        if not isinstance(legacy, dict):
            legacy = {}
        cleaned: dict[str, Any] = {}
        for ext, entry in legacy.items():
            if isinstance(entry, dict) and isinstance(entry.get("progid"), str):
                previous = entry.get("previous")
                cleaned[normalize_extension(str(ext))] = {
                    "previous": previous if isinstance(previous, str) else None,
                    "progid": entry["progid"],
                    "updated_at": entry.get("updated_at"),
                }
        return {"version": STATE_VERSION, "legacy_defaults": cleaned}
    except (OSError, ValueError):
        return {"version": STATE_VERSION, "legacy_defaults": {}}


def _save_state(path: Path, state: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(dict(state), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temp, path)


# ---------------------------------------------------------------------------
# 启动命令 / 目标解析
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LaunchTarget:
    """注册表里要写的启动目标。

    * 打包版：``exe_path`` 是 XingTu.exe，命令为 ``"<exe>" "%1"``，图标 ``<exe>,0``；
    * 源码运行（传入 ``run_xingtu.py`` 或未打包且未传路径）：命令为
      ``"<pythonw>" "<run_xingtu.py>" "%1"``，图标取 ``assets/xingtu.ico``，
      不写 App Paths（那只对真正的 XingTu.exe 有意义）。
    """

    command: str
    icon: str
    exe_path: str | None = None
    script_path: str | None = None
    python_path: str | None = None
    source_mode: bool = False


def _validate_command_path(raw: str) -> None:
    if not raw or not raw.strip():
        raise ValueError("程序路径为空")
    if '"' in raw:
        raise ValueError("程序路径不能包含双引号（会破坏 shell 打开命令）")
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ValueError("程序路径不能包含换行或空字符")
    if re.search(r"%[1-9]", raw):
        raise ValueError("程序路径不能包含 %1~%9（会被 shell 当作参数占位符替换）")


def _python_interpreter() -> str:
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    if os.name == "nt" and pythonw.exists():
        return str(pythonw)
    return str(python)


def _source_icon() -> str:
    icon = config.asset_dir() / "xingtu.ico"
    if icon.is_file():
        return f"{icon},0"
    return f"{_python_interpreter()},0"


def _target_from_exe(exe: Path) -> LaunchTarget:
    raw = str(exe)
    _validate_command_path(raw)
    return LaunchTarget(command=f'"{raw}" "%1"', icon=f"{raw},0", exe_path=raw)


def _target_from_script(script: Path) -> LaunchTarget:
    python = _python_interpreter()
    raw_script = str(script)
    _validate_command_path(python)
    _validate_command_path(raw_script)
    command = f'"{python}" "{raw_script}" "%1"'
    return LaunchTarget(
        command=command,
        icon=_source_icon(),
        script_path=raw_script,
        python_path=python,
        source_mode=True,
    )


def resolve_launch_target(
    exe_path: str | os.PathLike[str] | None = None,
) -> LaunchTarget:
    """确定要注册的启动目标。

    * ``exe_path`` 为 ``.py`` 脚本 → 源码模式（pythonw + 脚本 + ``"%1"``）；
    * ``exe_path`` 为 ``.exe`` → 必须存在，否则 ``FileNotFoundError``；
    * ``None`` → 打包环境用 ``sys.executable``；源码环境用项目根的 ``run_xingtu.py``。

    路径中不允许双引号 / 换行 / ``%1~%9``，否则抛 ``ValueError``。
    """

    if exe_path is None:
        if getattr(sys, "frozen", False):
            return _target_from_exe(Path(sys.executable).resolve())
        script = Path(__file__).resolve().parent.parent / "run_xingtu.py"
        if script.is_file():
            return _target_from_script(script.resolve())
        raise FileNotFoundError("找不到 XingTu.exe 或 run_xingtu.py；请传入 exe_path")

    raw = os.fspath(exe_path)
    expanded = Path(os.path.expandvars(raw)).expanduser()
    if expanded.suffix.lower() == ".py":
        _validate_command_path(str(expanded))
        if not expanded.is_file():
            raise FileNotFoundError(f"找不到启动脚本：{expanded}")
        return _target_from_script(expanded.resolve())

    # 先校验字符串（带引号/换行的路径在 Windows 上根本无法存在，给更明确的错误）。
    _validate_command_path(str(expanded))
    if not expanded.is_file():
        raise FileNotFoundError(f"找不到星图可执行文件：{expanded}")
    return _target_from_exe(expanded.resolve())


# ---------------------------------------------------------------------------
# 有效默认 ProgID 查询（只读）
# ---------------------------------------------------------------------------

ASSOCF_NONE = 0
ASSOCSTR_PROGID = 20
ASSOCSTR_COMMAND = 1
ASSOCSTR_FRIENDLYAPPNAME = 4


def _assoc_query_string(ext: str, what: int) -> str | None:
    """调用 ``shlwapi.AssocQueryStringW``；失败返回 ``None``。只读。"""

    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        shlwapi = ctypes.WinDLL("shlwapi")
        func = shlwapi.AssocQueryStringW
        func.argtypes = [
            wintypes.DWORD,
            ctypes.c_int,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        func.restype = ctypes.c_long
        size = wintypes.DWORD(2048)
        buffer = ctypes.create_unicode_buffer(2048)
        hr = func(ASSOCF_NONE, what, ext, "open", buffer, ctypes.byref(size))
        if hr != 0:
            return None
        value = buffer.value.strip()
        return value or None
    except Exception:  # noqa: BLE001 - 查询失败由调用方走注册表回退
        return None


def query_effective_progid(ext: str) -> str | None:
    """查询 Windows 眼里该扩展名当前**实际生效**的 ProgID（只读）。

    Windows 11 24H2+ 同时存在旧 ``UserChoice`` 与 ``UserChoiceLatest``，
    只有 shell 的解析结果可靠；``AssocQueryStringW(ASSOCSTR_PROGID)`` 是
    文档化 API，和 ``IApplicationAssociationRegistration::QueryCurrentDefault``
    在本机实测一致。查不到 / 解析为 ``Unknown`` 时返回 ``None``。
    """

    key = normalize_extension(ext)
    if not key:
        return None
    value = _assoc_query_string(key, ASSOCSTR_PROGID)
    if not value or value.lower() == "unknown":
        return None
    return value


def _effective_from_registry(backend: Any, ext: str) -> str | None:
    """当 shell 查询失败时的只读回退：UserChoiceLatest → UserChoice → 旧式默认值。"""

    latest = _safe_str(backend, f"{FILE_EXTS_KEY}\\{ext}\\UserChoiceLatest\\ProgId", "ProgId")
    if latest is None:
        latest = _safe_str(backend, f"{FILE_EXTS_KEY}\\{ext}\\UserChoiceLatest\\ProgId", "")
    if latest:
        return latest
    user_choice = _safe_str(backend, f"{FILE_EXTS_KEY}\\{ext}\\UserChoice", "ProgId")
    if user_choice:
        return user_choice
    return _safe_str(backend, f"{_CLASSES}\\{ext}", "") or None


# ---------------------------------------------------------------------------
# 结果 / 状态数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AssociationResult:
    """注册 / 设默认 / 卸载 / 恢复 的结果。

    * ``success``：本次操作目标是否已达成（设默认时 = 所有选定扩展当前确实由星图打开）；
    * ``needs_user_confirmation``：写完了、但 Windows 的 UserChoice 仍接管 → 需用户去
      「默认应用」确认（此时 ``success=False``）；
    * ``message``：可直接展示的中文说明（不含第三方品牌）；
    * ``applied`` / ``skipped``：诊断用的人类可读操作列表（不保证稳定格式）；
    * ``pending_extensions``：设默认时仍不由星图打开的扩展名（如 ``('.jpg', ...)``）；
    * ``backup_path``：本次操作前写入的备份文件（若有）；
    * ``error``：机器可读错误码（``permission_denied`` / ``backup_failed`` /
      ``registry_error`` / ``target_not_found`` / ``verification_failed`` …）。
    """

    success: bool
    needs_user_confirmation: bool = False
    message: str = ""
    applied: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    pending_extensions: tuple[str, ...] = ()
    backup_path: Path | None = None
    error: str | None = None


@dataclass(frozen=True)
class ExtensionStatus:
    """单个扩展名的关联状态。"""

    ext: str
    progid: str
    effective_progid: str | None = None
    user_choice_progid: str | None = None
    user_choice_latest_progid: str | None = None
    legacy_default: str | None = None
    registered: bool = False
    is_default: bool = False


@dataclass(frozen=True)
class AssociationStatus:
    """某次 ``get_status`` 的快照；所有字段只读。"""

    exe_path: str | None = None
    target_command: str | None = None
    registered: bool = False
    exe_matches: bool = False
    extensions: dict[str, ExtensionStatus] = field(default_factory=dict)

    @property
    def all_default(self) -> bool:
        return bool(self.extensions) and all(item.is_default for item in self.extensions.values())

    @property
    def pending_extensions(self) -> tuple[str, ...]:
        return tuple(ext for ext, item in self.extensions.items() if not item.is_default)

    @property
    def default_extensions(self) -> tuple[str, ...]:
        return tuple(ext for ext, item in self.extensions.items() if item.is_default)


# ---------------------------------------------------------------------------
# 注册（只写星图自己的键 + OpenWithProgids / Capabilities 里星图的值）
# ---------------------------------------------------------------------------


def _set_if_changed(
    backend: Any, path: str, name: str, data: Any, reg_type: int = REG_SZ
) -> bool:
    current = backend.get_value(path, name)
    if current is not None and current[0] == data and int(current[1]) == int(reg_type):
        return False
    backend.set_value(path, name, data, reg_type)
    return True


def _ensure_value(backend: Any, path: str, name: str, data: str = "") -> bool:
    """只在值不存在时写入（不覆盖别人或旧版本留下的同名值）。"""

    if backend.get_value(path, name) is not None:
        return False
    backend.set_value(path, name, data, REG_SZ)
    return True


def _distinct_progids(exts: Sequence[str]) -> tuple[str, ...]:
    progids: list[str] = []
    for ext in exts:
        progid = EXTENSION_PROGIDS[ext]
        if progid not in progids:
            progids.append(progid)
    return tuple(progids)


def _registration_problems(
    backend: Any, target: LaunchTarget, exts: Sequence[str]
) -> list[str]:
    """校验注册结果是否完整且指向 ``target``；返回问题列表（空 = 通过）。"""

    problems: list[str] = []
    for ext in exts:
        progid = EXTENSION_PROGIDS[ext]
        base = f"{_CLASSES}\\{progid}"
        if _safe_str(backend, base, "") != PROGID_LABELS[progid]:
            problems.append(f"{progid}: 类型描述缺失")
        if not _same_text(_safe_str(backend, base + r"\DefaultIcon", ""), target.icon):
            problems.append(f"{progid}: DefaultIcon 不匹配")
        if not _same_text(_safe_str(backend, base + r"\shell\open\command", ""), target.command):
            problems.append(f"{progid}: 打开命令不匹配")
        if not _has_value(backend, f"{_CLASSES}\\{ext}\\OpenWithProgids", progid):
            problems.append(f"{ext}: OpenWithProgids 缺少 {progid}")
        if not _same_text(_safe_str(backend, CAPABILITIES_KEY + r"\FileAssociations", ext), progid):
            problems.append(f"{ext}: Capabilities\\FileAssociations 不匹配")

    if not _same_text(_safe_str(backend, APPLICATIONS_KEY + r"\shell\open\command", ""), target.command):
        problems.append(f"Applications\\{APP_EXE_NAME}: 打开命令不匹配")
    if not _same_text(_safe_str(backend, APPLICATIONS_KEY + r"\DefaultIcon", ""), target.icon):
        problems.append(f"Applications\\{APP_EXE_NAME}: DefaultIcon 不匹配")
    if _safe_str(backend, APPLICATIONS_KEY, "FriendlyAppName") != FRIENDLY_APP_NAME:
        problems.append(f"Applications\\{APP_EXE_NAME}: FriendlyAppName 不匹配")
    for ext in exts:
        if not _has_value(backend, APPLICATIONS_KEY + r"\SupportedTypes", ext):
            problems.append(f"Applications\\{APP_EXE_NAME}\\SupportedTypes 缺少 {ext}")
    if not _same_text(_safe_str(backend, REGISTERED_APPLICATIONS_KEY, APP_ID), CAPABILITIES_KEY):
        problems.append("RegisteredApplications 缺少 XingTu 值")
    if _safe_str(backend, CAPABILITIES_KEY, "ApplicationName") != APPLICATION_NAME:
        problems.append("Capabilities\\ApplicationName 不匹配")
    if not _same_text(_safe_str(backend, CAPABILITIES_KEY, "ApplicationIcon"), target.icon):
        problems.append("Capabilities\\ApplicationIcon 不匹配")
    if target.exe_path:
        if not _same_text(_safe_str(backend, APP_PATHS_KEY, ""), target.exe_path):
            problems.append("App Paths 默认值不匹配")
        expected_parent = str(Path(target.exe_path).parent)
        if not _same_text(_safe_str(backend, APP_PATHS_KEY, "Path"), expected_parent):
            problems.append("App Paths\\Path 不匹配")
    return problems


def _permission_message(exc: BaseException) -> str:
    return (
        "没有写入当前用户注册表（HKCU）的权限，文件关联未改动。"
        "请确认不是在受限沙箱中运行，或由用户手动确认后再试。"
        f"（{_safe(exc)}）"
    )


def register_file_types(
    exe_path: str | os.PathLike[str] | None = None,
    include_pdf: bool = True,
    *,
    extensions: Sequence[str] | None = None,
    backend: Any | None = None,
    backup: bool = True,
    backup_dir: str | os.PathLike[str] | None = None,
) -> AssociationResult:
    """写入星图文件关联（HKCU，无需管理员）；**不改变当前默认程序**。

    写入内容：4 个 ProgID（``DefaultIcon`` / ``shell\\open\\command``）、
    ``Applications\\XingTu.exe``（FriendlyAppName / DefaultIcon / open / SupportedTypes）、
    每个支持扩展名的 ``OpenWithProgids`` 星图值、``Software\\XingTu\\Capabilities``
    + ``FileAssociations``、``RegisteredApplications``、``App Paths\\XingTu.exe``。
    只加自己的值：绝不改扩展名默认值、不删 ``OpenWithProgids`` 里的其他值。

    ``backup=True``（默认）时在写之前先创建备份；备份失败则不写。幂等：
    已是最新时不做任何写入、不新增备份文件。
    """

    real_backend = backend is None
    backend = _backend(backend)
    try:
        target = resolve_launch_target(exe_path)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return AssociationResult(
            False,
            False,
            f"无法确定星图程序位置：{_safe(exc)}",
            error="target_not_found",
        )

    try:
        exts = _select_extensions(include_pdf, extensions)
    except ValueError as exc:
        return AssociationResult(False, False, str(exc), error="no_extensions")
    all_sections = [
        "ProgID",
        "Applications",
        "OpenWithProgids",
        "Capabilities",
        "RegisteredApplications",
    ]
    if target.exe_path:
        all_sections.append("AppPaths")

    # 幂等快速路径：全部正确 → 不备份、不写。
    try:
        if extensions is None and not _registration_problems(backend, target, exts):
            return AssociationResult(
                True,
                False,
                f"星图文件关联已是最新（{len(exts)} 种格式），无需更改。",
                applied=(),
                skipped=tuple(all_sections),
            )
    except OSError:
        pass  # 读失败就继续走正常写入路径，由写入错误统一报告

    backup_path: Path | None = None
    if backup:
        try:
            backup_path = backup_associations(
                target.exe_path or target.script_path,
                include_pdf=include_pdf,
                extensions=exts,
                backend=backend,
                backup_dir=backup_dir,
                label="register",
            )
        except OSError as exc:
            return AssociationResult(
                False,
                False,
                f"无法备份当前文件关联，已取消写入：{_safe(exc)}",
                error="backup_failed",
            )

    applied: list[str] = []
    skipped: list[str] = []
    try:
        progids = _distinct_progids(exts)

        # 1) 星图自己的 ProgID
        changed = False
        for progid in progids:
            base = f"{_CLASSES}\\{progid}"
            changed |= _set_if_changed(backend, base, "", PROGID_LABELS[progid])
            changed |= _set_if_changed(backend, base + r"\DefaultIcon", "", target.icon)
            changed |= _set_if_changed(backend, base + r"\shell\open\command", "", target.command)
        (applied if changed else skipped).append("ProgID")

        # 2) Applications\XingTu.exe（"打开方式" 里显示的应用身份）
        changed = False
        changed |= _set_if_changed(backend, APPLICATIONS_KEY, "FriendlyAppName", FRIENDLY_APP_NAME)
        changed |= _set_if_changed(backend, APPLICATIONS_KEY + r"\DefaultIcon", "", target.icon)
        changed |= _set_if_changed(
            backend, APPLICATIONS_KEY + r"\shell\open\command", "", target.command
        )
        for ext in exts:
            changed |= _ensure_value(backend, APPLICATIONS_KEY + r"\SupportedTypes", ext)
        (applied if changed else skipped).append("Applications")

        # 3) 每个扩展名的 OpenWithProgids：只加值，不删/不改别人的值
        changed = False
        for ext in exts:
            changed |= _ensure_value(
                backend, f"{_CLASSES}\\{ext}\\OpenWithProgids", EXTENSION_PROGIDS[ext]
            )
        (applied if changed else skipped).append("OpenWithProgids")

        # 4) 默认应用列表（设置 → 默认应用）里的星图条目
        changed = False
        changed |= _set_if_changed(backend, CAPABILITIES_KEY, "ApplicationName", APPLICATION_NAME)
        changed |= _set_if_changed(
            backend, CAPABILITIES_KEY, "ApplicationDescription", APPLICATION_DESCRIPTION
        )
        changed |= _set_if_changed(backend, CAPABILITIES_KEY, "ApplicationIcon", target.icon)
        for ext in exts:
            changed |= _set_if_changed(
                backend, CAPABILITIES_KEY + r"\FileAssociations", ext, EXTENSION_PROGIDS[ext]
            )
        if extensions is not None:
            # A user-customised subset must also drop our entries for formats
            # they unchecked (otherwise Windows "Default apps" still offers
            # those types for 星图).
            selected = set(exts)
            for ext in ALL_EXTENSIONS:
                if ext in selected:
                    continue
                key = CAPABILITIES_KEY + r"\FileAssociations"
                name = ext
                item = backend.get_value(key, name)
                if item is not None and str(item[0]) == EXTENSION_PROGIDS[ext]:
                    if backend.delete_value(key, name):
                        changed = True
        (applied if changed else skipped).append("Capabilities")

        # 5) RegisteredApplications（ms-settings:defaultapps?registeredAppUser=XingTu 依赖它）
        changed = _set_if_changed(backend, REGISTERED_APPLICATIONS_KEY, APP_ID, CAPABILITIES_KEY)
        (applied if changed else skipped).append("RegisteredApplications")

        # 6) App Paths（仅真正的 XingTu.exe；源码模式跳过）
        if target.exe_path:
            changed = False
            changed |= _set_if_changed(backend, APP_PATHS_KEY, "", target.exe_path)
            changed |= _set_if_changed(
                backend, APP_PATHS_KEY, "Path", str(Path(target.exe_path).parent)
            )
            (applied if changed else skipped).append("AppPaths")
        else:
            skipped.append("AppPaths（源码运行模式不写 App Paths）")

    except OSError as exc:
        permission = _is_permission_error(exc)
        return AssociationResult(
            False,
            False,
            _permission_message(exc) if permission else f"写入文件关联失败：{_safe(exc)}",
            applied=tuple(applied),
            skipped=tuple(skipped),
            backup_path=backup_path,
            error="permission_denied" if permission else "registry_error",
        )

    problems = _registration_problems(backend, target, exts)
    if problems:
        return AssociationResult(
            False,
            False,
            "注册写入后校验失败：" + "；".join(problems[:4]),
            applied=tuple(applied),
            skipped=tuple(skipped),
            backup_path=backup_path,
            error="verification_failed",
        )

    if applied:
        message = f"已注册星图文件关联（{len(exts)} 种格式）。"
    else:
        message = f"星图文件关联已是最新（{len(exts)} 种格式），无需更改。"
    if real_backend and applied:
        notify_shell_associations_changed()
    return AssociationResult(
        True,
        False,
        message,
        applied=tuple(applied),
        skipped=tuple(skipped),
        backup_path=backup_path,
    )


# ---------------------------------------------------------------------------
# 设为默认：注册 + 备份 + 写旧式默认值 + 实测是否真正生效
# ---------------------------------------------------------------------------


def _compose_needs_confirmation_message(applied: Sequence[str], pending: Sequence[str]) -> str:
    pending_text = _format_ext_list(pending)
    if applied:
        head = (
            f"已写入星图文件关联；{len(applied)} 种格式已由星图接管，"
            f"但 {len(pending)} 种格式（{pending_text}）仍由 Windows 的“用户选择”控制。"
        )
    else:
        head = (
            f"已写入星图文件关联并把默认项指向星图，但 Windows 11 仍由“用户选择”"
            f"控制 {len(pending)} 种格式（{pending_text}）。"
        )
    return (
        head
        + " Windows 不允许应用静默修改默认应用：请打开“设置 → 应用 → 默认应用 → 星图”，"
        "把这些文件类型设为星图（或右键文件 → 打开方式 → 星图 → 始终使用）。"
        "完成后可回来重新检测。"
    )


def set_default_viewer(
    exe_path: str | os.PathLike[str] | None = None,
    include_pdf: bool = True,
    *,
    extensions: Sequence[str] | None = None,
    backend: Any | None = None,
    backup_dir: str | os.PathLike[str] | None = None,
    state_path: str | os.PathLike[str] | None = None,
    open_settings: bool = False,
    effective_progid: Callable[[str], str | None] | None = None,
) -> AssociationResult:
    """把星图设为默认看图软件：注册 + 备份 + 写旧式扩展默认值 + 实测验证。

    Windows 10/11 上，只要某个扩展名存在有效的 ``UserChoice`` / ``UserChoiceLatest``
    （本机全部 14 种都有），系统保护项会压过 ``HKCU\\Software\\Classes\\.ext`` 默认值。
    本函数**不会**伪造哈希或删改这些受保护的键，而是：

    1. 备份涉及的键/值 → 失败则不写任何东西；
    2. :func:`register_file_types`（不备份，复用本次备份）注册星图；
    3. 把 ``HKCU\\Software\\Classes\\.ext`` 的旧式默认值写成星图（原值记入状态文件，
       :func:`unregister_file_types` 可还回去）；没有有效 UserChoice 的格式会立即生效；
    4. 用 ``AssocQueryStringW(ASSOCSTR_PROGID)`` 实测每个扩展名的有效 ProgID；
    5. 全部是星图 → ``success=True``；仍有被系统接管 → ``success=False``,
       ``needs_user_confirmation=True``、``pending_extensions`` 列出待确认格式；
       可在提示后调用 :func:`open_default_apps_settings` 打开 Windows 设置。

    ``open_settings=True`` 时，需要用户确认会自动打开默认应用设置（测试请保持 False）。
    """

    real_backend = backend is None
    backend = _backend(backend)
    try:
        target = resolve_launch_target(exe_path)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return AssociationResult(
            False,
            False,
            f"无法确定星图程序位置：{_safe(exc)}",
            error="target_not_found",
        )

    try:
        exts = _select_extensions(include_pdf, extensions)
    except ValueError as exc:
        return AssociationResult(False, False, str(exc), error="no_extensions")
    bdir = _resolve_backup_dir(backup_dir)
    state_file = _resolve_state_path(state_path, bdir)

    # 1) 先备份；失败则绝不写任何东西。
    try:
        backup_path = backup_associations(
            target.exe_path or target.script_path,
            include_pdf=include_pdf,
            extensions=exts,
            backend=backend,
            backup_dir=bdir,
            label="set-default",
        )
    except OSError as exc:
        return AssociationResult(
            False,
            False,
            f"无法备份当前文件关联，已取消修改默认程序：{_safe(exc)}",
            error="backup_failed",
        )

    # 2) 注册（备份已在上面做过，不再重复备份）。
    reg = register_file_types(
        exe_path,
        include_pdf=include_pdf,
        extensions=exts,
        backend=backend,
        backup=False,
    )
    if not reg.success:
        return AssociationResult(
            reg.success,
            reg.needs_user_confirmation,
            reg.message,
            applied=reg.applied,
            skipped=reg.skipped,
            pending_extensions=reg.pending_extensions,
            backup_path=backup_path,
            error=reg.error,
        )

    applied: list[str] = []
    skipped: list[str] = list(reg.skipped)
    warnings: list[str] = []

    # 3) 写旧式默认值（记录原值，unregister 可还原）。
    try:
        state = _load_state(state_file)
        legacy_state: dict[str, Any] = state.setdefault("legacy_defaults", {})
        state_changed = False
        for ext in exts:
            progid = EXTENSION_PROGIDS[ext]
            path = f"{_CLASSES}\\{ext}"
            current = _safe_str(backend, path, "")
            if current == progid:
                skipped.append(f"legacy-default:{ext}（已指向星图）")
                continue
            previous_entry = legacy_state.get(ext)
            entry = {
                "previous": current,
                "progid": progid,
                "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            if previous_entry != entry:
                legacy_state[ext] = entry
                state_changed = True
            _set_if_changed(backend, path, "", progid)
            applied.append(f"legacy-default:{ext}")
        if extensions is not None:
            # Restore legacy defaults for newly unchecked formats when they
            # still point at 星图, using the previous values we recorded.
            selected = set(exts)
            for ext in ALL_EXTENSIONS:
                if ext in selected:
                    continue
                progid = EXTENSION_PROGIDS[ext]
                path = f"{_CLASSES}\\{ext}"
                if _safe_str(backend, path, "") != progid:
                    continue
                entry = legacy_state.get(ext)
                if entry is not None and entry.get("progid") == progid and "previous" in entry:
                    previous = entry.get("previous")
                    if previous is None:
                        backend.delete_value(path, "")
                    elif previous != progid:
                        backend.set_value(path, "", previous, REG_SZ)
                    legacy_state.pop(ext, None)
                    state_changed = True
                    applied.append(f"legacy-default-cleared:{ext}")
                elif backend.delete_value(path, ""):
                    applied.append(f"legacy-default-cleared:{ext}")
        if state_changed:
            try:
                _save_state(state_file, state)
            except OSError as exc:
                warnings.append(f"无法保存旧默认值记录（卸载时将无法精确还原）：{_safe(exc)}")
    except OSError as exc:
        permission = _is_permission_error(exc)
        return AssociationResult(
            False,
            False,
            _permission_message(exc) if permission else f"写入默认项失败：{_safe(exc)}",
            applied=tuple(reg.applied) + tuple(applied),
            skipped=tuple(skipped),
            backup_path=backup_path,
            error="permission_denied" if permission else "registry_error",
        )

    # 4) 实测有效默认 ProgID（shell API；拿不到时 get_status 回退到注册表读取）。
    status = get_status(
        exe_path,
        include_pdf=include_pdf,
        extensions=exts,
        backend=backend,
        effective_progid=effective_progid,
    )
    pending = tuple(ext for ext in exts if not status.extensions[ext].is_default)
    applied_as_default = tuple(ext for ext in exts if status.extensions[ext].is_default)
    if real_backend:
        notify_shell_associations_changed()

    if not pending:
        message = (
            f"星图已设为默认看图软件：{len(exts)} 种格式现在由星图打开。"
        )
        if warnings:
            message += " 注意：" + "；".join(warnings)
        return AssociationResult(
            True,
            False,
            message,
            applied=tuple(reg.applied) + tuple(applied) + tuple(f"effective:{e}" for e in applied_as_default),
            skipped=tuple(skipped),
            pending_extensions=(),
            backup_path=backup_path,
        )

    message = _compose_needs_confirmation_message(applied_as_default, pending)
    if warnings:
        message += " 注意：" + "；".join(warnings)
    if open_settings:
        if open_default_apps_settings():
            message += " 已打开 Windows 默认应用设置。"
        else:
            message += " 未能自动打开默认应用设置，请手动前往“设置 → 应用 → 默认应用”。"
    return AssociationResult(
        False,
        True,
        message,
        applied=tuple(reg.applied) + tuple(applied) + tuple(f"effective:{e}" for e in applied_as_default),
        skipped=tuple(skipped),
        pending_extensions=pending,
        backup_path=backup_path,
        error=None,
    )


# ---------------------------------------------------------------------------
# 状态读取
# ---------------------------------------------------------------------------


def get_status(
    exe_path: str | os.PathLike[str] | None = None,
    *,
    include_pdf: bool = True,
    extensions: Sequence[str] | None = None,
    backend: Any | None = None,
    effective_progid: Callable[[str], str | None] | None = None,
) -> AssociationStatus:
    """只读检查注册与默认状态。

    ``effective_progid`` 可注入（测试）；默认调用 shell 的 ``AssocQueryStringW``。
    若查询返回空，则回退为读 ``UserChoiceLatest`` → ``UserChoice`` → 旧式默认值。

    ``registered``：星图自己的注册完整，且（若解析到目标程序）命令/图标与目标一致。
    ``extensions[ext].registered``：该扩展的结构性注册是否完整（不比较 exe 路径）。
    """

    backend = _backend(backend)
    exts = _select_extensions(include_pdf, extensions)

    target: LaunchTarget | None
    try:
        target = resolve_launch_target(exe_path)
    except (FileNotFoundError, ValueError, RuntimeError):
        target = None

    extensions: dict[str, ExtensionStatus] = {}
    structure_ok = True
    commands: list[str] = []
    for ext in exts:
        progid = EXTENSION_PROGIDS[ext]
        user_choice = _safe_str(backend, f"{FILE_EXTS_KEY}\\{ext}\\UserChoice", "ProgId")
        latest = _safe_str(
            backend, f"{FILE_EXTS_KEY}\\{ext}\\UserChoiceLatest\\ProgId", "ProgId"
        )
        if latest is None:
            latest = _safe_str(backend, f"{FILE_EXTS_KEY}\\{ext}\\UserChoiceLatest\\ProgId", "")
        legacy = _safe_str(backend, f"{_CLASSES}\\{ext}", "")

        effective: str | None = None
        if effective_progid is not None:
            try:
                effective = effective_progid(ext)
            except Exception:  # noqa: BLE001 - 外部注入函数异常时走回退
                effective = None
        else:
            effective = query_effective_progid(ext)
        if effective and effective.strip().lower() == "unknown":
            effective = None
        if not effective:
            effective = _effective_from_registry(backend, ext)

        command = _safe_str(backend, f"{_CLASSES}\\{progid}\\shell\\open\\command", "") or ""
        commands.append(command)
        cap = _safe_str(backend, CAPABILITIES_KEY + r"\FileAssociations", ext)
        open_with = _has_value(backend, f"{_CLASSES}\\{ext}\\OpenWithProgids", progid)
        ext_registered = bool(command) and open_with and _same_text(cap, progid)
        structure_ok = structure_ok and ext_registered

        extensions[ext] = ExtensionStatus(
            ext=ext,
            progid=progid,
            effective_progid=effective,
            user_choice_progid=user_choice,
            user_choice_latest_progid=latest,
            legacy_default=legacy,
            registered=ext_registered,
            is_default=_same_text(effective, progid),
        )

    apps_command = _safe_str(backend, APPLICATIONS_KEY + r"\shell\open\command", "") or ""
    apps_icon = _safe_str(backend, APPLICATIONS_KEY + r"\DefaultIcon", "") or ""
    apps_friendly = _safe_str(backend, APPLICATIONS_KEY, "FriendlyAppName") or ""
    apps_ok = bool(apps_command) and bool(apps_icon) and bool(apps_friendly)
    registered_app = _same_text(_safe_str(backend, REGISTERED_APPLICATIONS_KEY, APP_ID), CAPABILITIES_KEY)

    exe_matches = False
    if target is not None:
        icon_ok = all(
            _same_text(_safe_str(backend, f"{_CLASSES}\\{EXTENSION_PROGIDS[ext]}\\DefaultIcon", ""), target.icon)
            for ext in exts
        )
        exe_matches = (
            all(_same_text(command, target.command) for command in commands)
            and _same_text(apps_command, target.command)
            and _same_text(apps_icon, target.icon)
            and icon_ok
        )

    base_registered = structure_ok and apps_ok and registered_app
    if target is not None:
        registered = base_registered and exe_matches
    elif exe_path is not None:
        # 明确给了 exe 路径却解析不到（不存在/非法）→ 不能声称已正确注册
        registered = False
    else:
        registered = base_registered

    exe_label: str | None = None
    if target is not None:
        exe_label = target.exe_path or target.script_path
    return AssociationStatus(
        exe_path=exe_label,
        target_command=target.command if target is not None else None,
        registered=registered,
        exe_matches=exe_matches,
        extensions=extensions,
    )


# ---------------------------------------------------------------------------
# 卸载：只删除星图自己的键/值，并在记录允许时还原旧式默认值
# ---------------------------------------------------------------------------


def _user_choice_points_at_xingtu(backend: Any, exts: Sequence[str]) -> tuple[str, ...]:
    hits: list[str] = []
    our_progids = set(PROGID_LABELS)
    for ext in exts:
        for path, name in (
            (f"{FILE_EXTS_KEY}\\{ext}\\UserChoice", "ProgId"),
            (f"{FILE_EXTS_KEY}\\{ext}\\UserChoiceLatest\\ProgId", "ProgId"),
        ):
            value = _safe_str(backend, path, name)
            if value in our_progids:
                hits.append(ext)
                break
    return tuple(hits)


def unregister_file_types(
    *,
    backend: Any | None = None,
    restore_defaults: bool = True,
    state_path: str | os.PathLike[str] | None = None,
) -> AssociationResult:
    """移除星图的文件关联注册（只删自己的键/值；不动 UserChoice）。

    * 删除星图 4 个 ProgID、``Applications\\XingTu.exe``、``Software\\XingTu\\Capabilities``
      （以及空掉的 ``Software\\XingTu``）、``App Paths\\XingTu.exe``；
    * 只删 ``OpenWithProgids`` 里名为星图 ProgID 的值（其他值保留）；
    * 只删 ``RegisteredApplications`` 里值为 ``Software\\XingTu\\Capabilities`` 的 XingTu 值；
    * ``restore_defaults=True`` 时，若 ``HKCU\\Software\\Classes\\.ext`` 默认值仍是我们写的
      星图 ProgID，就还原成 :func:`set_default_viewer` 记录的原值（无记录则删除该值，
      回落到 HKLM 默认）；若用户后来改过就不再覆盖；
    * 从不改 ``UserChoice`` / ``UserChoiceLatest``；若其中仍有指向星图的记录，消息会提示
      用户去「默认应用」里改选其他程序。
    """

    real_backend = backend is None
    backend = _backend(backend)
    state_file = _resolve_state_path(state_path)
    applied: list[str] = []
    skipped: list[str] = []

    try:
        # 1) 旧式扩展默认值：还原为 set_default_viewer 记录的原值。
        if restore_defaults:
            state = _load_state(state_file)
            legacy_state: dict[str, Any] = state.get("legacy_defaults", {})
            state_changed = False
            for ext in ALL_EXTENSIONS:
                progid = EXTENSION_PROGIDS[ext]
                path = f"{_CLASSES}\\{ext}"
                current = _safe_str(backend, path, "")
                if current != progid:
                    continue
                entry = legacy_state.get(ext)
                if entry is not None and entry.get("progid") == progid and "previous" in entry:
                    previous = entry.get("previous")
                    if previous is None:
                        backend.delete_value(path, "")
                    elif previous != progid:
                        backend.set_value(path, "", previous, REG_SZ)
                    legacy_state.pop(ext, None)
                    state_changed = True
                    applied.append(f"legacy-default:{ext}")
                else:
                    # 没有记录（例如记录文件丢失）：至少把我们的值删掉，交回 HKLM 默认。
                    if backend.delete_value(path, ""):
                        applied.append(f"legacy-default:{ext}")
            if state_changed:
                try:
                    _save_state(state_file, state)
                except OSError:
                    skipped.append("state-save-failed")
        else:
            skipped.append("legacy-defaults（按要求保留）")

        # 2) OpenWithProgids：只删星图的值。
        changed = False
        for ext in ALL_EXTENSIONS:
            if backend.delete_value(
                f"{_CLASSES}\\{ext}\\OpenWithProgids", EXTENSION_PROGIDS[ext]
            ):
                changed = True
                applied.append(f"OpenWithProgids:{ext}")
        if not changed:
            skipped.append("OpenWithProgids")
        for ext in ALL_EXTENSIONS:
            # 仅当它们是空键时清掉（可能是我们注册时才创建的）；有别人的值/子键则保留。
            _prune_empty_ancestors(backend, f"{_CLASSES}\\{ext}\\OpenWithProgids")
            _prune_empty_ancestors(backend, f"{_CLASSES}\\{ext}")

        # 3) 星图自己的键（整树删除）。
        for progid in PROGID_LABELS:
            if backend.delete_tree(f"{_CLASSES}\\{progid}"):
                applied.append(f"ProgID:{progid}")
        if backend.delete_tree(APPLICATIONS_KEY):
            applied.append("Applications")
            _prune_empty_ancestors(backend, f"{_CLASSES}\\Applications")
        if backend.delete_tree(APP_PATHS_KEY):
            applied.append("AppPaths")
            _prune_empty_ancestors(backend, APP_PATHS_KEY)

        # 4) Capabilities：只删星图的子树；Software\XingTu 若因此为空才删掉。
        if backend.delete_tree(CAPABILITIES_KEY):
            applied.append("Capabilities")
        _prune_empty_ancestors(backend, rf"Software\{APP_ID}")

        # 5) RegisteredApplications：只删值等于我们 Capabilities 路径的 XingTu 值。
        current_reg = _safe_str(backend, REGISTERED_APPLICATIONS_KEY, APP_ID)
        if current_reg is not None:
            if _same_text(current_reg, CAPABILITIES_KEY):
                if backend.delete_value(REGISTERED_APPLICATIONS_KEY, APP_ID):
                    applied.append("RegisteredApplications")
            else:
                skipped.append("RegisteredApplications（值不是星图的，保留）")
        else:
            skipped.append("RegisteredApplications")

    except OSError as exc:
        permission = _is_permission_error(exc)
        return AssociationResult(
            False,
            False,
            _permission_message(exc) if permission else f"移除文件关联失败：{_safe(exc)}",
            applied=tuple(applied),
            skipped=tuple(skipped),
            error="permission_denied" if permission else "registry_error",
        )

    note = ""
    try:
        still_chosen = _user_choice_points_at_xingtu(backend, ALL_EXTENSIONS)
    except OSError:
        still_chosen = ()
    if still_chosen:
        note = (
            " 提示：系统“用户选择”中仍有指向星图的记录；本工具不改动这些受系统保护的键。"
            "如果星图曾被设为默认，请到“设置 → 应用 → 默认应用”中改选其他应用。"
        )
        skipped.append("UserChoice（系统保护，不改动）")

    if applied:
        message = f"已移除星图的文件关联注册（{len(applied)} 项）。" + note
    else:
        message = "没有需要移除的星图文件关联（可能尚未注册）。" + note
    if real_backend and applied:
        notify_shell_associations_changed()
    return AssociationResult(
        True,
        False,
        message,
        applied=tuple(applied),
        skipped=tuple(skipped),
    )


# ---------------------------------------------------------------------------
# 打开 Windows「默认应用」设置（文档化 ms-settings URI）
# ---------------------------------------------------------------------------


def open_default_apps_settings(ext: str | None = None) -> bool:
    """打开 Windows“设置 → 应用 → 默认应用”里星图的页面；成功发起返回 ``True``。

    使用微软文档化的每用户深链::

        ms-settings:defaultapps?registeredAppUser=XingTu

    （Windows 11 21H2/22H2 需 2023-04 累积更新，23H2+ 原生支持；本机 26200 支持）。
    失败时回落到 ``ms-settings:defaultapps``。该页面会列出星图在
    ``Capabilities\\FileAssociations`` 里登记的所有格式，用户点一下即可把默认设为星图。

    ``ext`` 参数仅为调用方便保留：微软没有文档化的“按扩展名直达”URI，所以无论是否传
    ``ext`` 都打开星图的应用页（该页同时列出所有支持的扩展名）。
    """

    _ = normalize_extension(ext) if ext else None
    if os.name != "nt":
        return False
    per_app_uri = f"ms-settings:defaultapps?registeredAppUser={quote(APP_ID, safe='')}"
    for uri in (per_app_uri, "ms-settings:defaultapps"):
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
            return True
        except OSError:
            continue
    return False
