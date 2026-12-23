#!/usr/bin/env python3
"""Install / uninstall XingTu's Explorer thumbnail handler for the current user (HKCU only).

Usage
-----
    python shell_ext/register.py install
    python shell_ext/register.py uninstall
    python shell_ext/register.py status

``install``
    Backs up every registry key it is about to touch (raw ``reg.exe`` exports + a JSON
    snapshot), then writes:
      * HKCU\\Software\\Classes\\CLSID\\{B1C9AB4F-...}\\...  (mscoree.dll, Class, Assembly,
        RuntimeVersion, CodeBase, ThreadingModel=Both)
      * HKCU\\Software\\Classes\\.{psd,pdf,ai}\\ShellEx\\{e357fccd-...} = our CLSID
    It never touches the file association (the default ProgID of .psd/.pdf/.ai), the preview
    handler, or any other value. Existing thumbnail handler values are saved in the backup
    and restored by ``uninstall``.

``uninstall``
    Restores the saved snapshot only where the current value is still ours. If another
    program has replaced our handler in the meantime that newer value is left alone and
    reported. The backup is then archived as ``backup-restored-<timestamp>.json``.

``--cli`` / ``--cli-args`` are development/test overrides: they write
``HKCU\\Software\\XingTu\\ShellExt\\ThumbCliExe`` (and ``ThumbCliArgs``) so the handler can
find a Python CLI when no XingTu.exe exists next to the DLL yet. Production installs do
not need them: the handler finds XingTu.exe next to the DLL, in its parent directories, via
App Paths / install registry values, or in %LOCALAPPDATA%\\Programs\\XingTu.

Only the current user's registry (HKCU) is modified; no administrator rights are needed.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime as _dt
import json
import os
import subprocess
import sys
from pathlib import Path

try:  # pragma: no cover - imported on Windows only
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore[assignment]

# --------------------------------------------------------------------------------------
# Constants (kept in sync with shell_ext/src/XingTu.ShellExt.cs and build.ps1)
# --------------------------------------------------------------------------------------
CLSID = "{B1C9AB4F-7953-4015-B99B-93FAF7654C5E}"
THUMBNAIL_HANDLER_IID = "{e357fccd-a995-4576-b01f-234630154e96}"
DOTNET_CATEGORY = "{62C8FE65-4EBB-45E7-B440-6E39B2CDBF29}"
PROGID = "XingTu.ShellExt.ThumbnailProvider"
TYPE_NAME = "XingTu.ShellExt.ThumbnailProvider"
DLL_NAME = "XingTu.ShellExt.dll"
ASSEMBLY = "XingTu.ShellExt, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null"
RUNTIME_VERSION = "v4.0.30319"
SERVER = "mscoree.dll"
DESCRIPTION = "XingTu thumbnail provider for PSD, AI and PDF"
DEFAULT_EXTENSIONS = (".psd", ".pdf", ".ai")
ALLOWED_EXTENSIONS = (".psd", ".pdf", ".ai")
DEV_CLI_KEY = r"Software\XingTu\ShellExt"
DEV_CLI_VALUES = ("ThumbCliExe", "ThumbCliArgs")
REG_SZ = 1
REG_EXPAND_SZ = 2
REG_BINARY = 3
REG_DWORD = 4
REG_MULTI_SZ = 7
REG_QWORD = 11
KEY_READ = 0x20019 if winreg is None else winreg.KEY_READ
KEY_WRITE = 0x20006 if winreg is None else winreg.KEY_WRITE
KEY_SET_VALUE = 0x2 if winreg is None else winreg.KEY_SET_VALUE
WOW64_64KEY = 0x0100 if winreg is None else winreg.KEY_WOW64_64KEY
SCHEMA_VERSION = 1

CLSID_KEY = rf"Software\Classes\CLSID\{CLSID}"
PROGID_KEY = rf"Software\Classes\{PROGID}"


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def _stamp() -> str:
    return _dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def default_backup_dir() -> Path:
    env = os.environ.get("XINGTU_SHELL_EXT_BACKUP_DIR")
    if env:
        return Path(env)
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "XingTu" / "shell_ext"


def default_dll_path() -> Path:
    return Path(__file__).resolve().parent / "bin" / DLL_NAME


def shell_ex_key(ext: str) -> str:
    """Registry path (relative to HKCU) of the thumbnail handler slot for an extension."""
    ext = ext if ext.startswith(".") else "." + ext
    return rf"Software\Classes\{ext.lower()}\ShellEx\{THUMBNAIL_HANDLER_IID}"


def parse_formats(text: str) -> tuple[str, ...]:
    out: list[str] = []
    for part in (text or "").replace(";", ",").split(","):
        part = part.strip().lower()
        if not part:
            continue
        if not part.startswith("."):
            part = "." + part
        if part not in ALLOWED_EXTENSIONS:
            raise ValueError(f"unsupported format {part!r}; allowed: {', '.join(ALLOWED_EXTENSIONS)}")
        if part not in out:
            out.append(part)
    if not out:
        raise ValueError("no formats selected")
    return tuple(out)


# --------------------------------------------------------------------------------------
# Registry access. RealRegistry talks to HKCU; tests substitute a dict-backed registry.
# --------------------------------------------------------------------------------------
class RealRegistry:
    """Thin winreg wrapper. All paths are relative to HKEY_CURRENT_USER (64-bit view)."""

    hive = None

    def __init__(self) -> None:
        if winreg is None:
            raise RuntimeError("winreg is only available on Windows")
        self.hive = winreg.HKEY_CURRENT_USER

    def key_exists(self, path: str) -> bool:
        try:
            handle = winreg.OpenKey(self.hive, path, 0, KEY_READ | WOW64_64KEY)
        except FileNotFoundError:
            return False
        winreg.CloseKey(handle)
        return True

    def read_value(self, path: str, name: str):
        try:
            handle = winreg.OpenKey(self.hive, path, 0, KEY_READ | WOW64_64KEY)
        except FileNotFoundError:
            return None
        try:
            try:
                return winreg.QueryValueEx(handle, name)
            except FileNotFoundError:
                return None
        finally:
            winreg.CloseKey(handle)

    def enum_values(self, path: str) -> list[tuple[str, object, int]]:
        out: list[tuple[str, object, int]] = []
        try:
            handle = winreg.OpenKey(self.hive, path, 0, KEY_READ | WOW64_64KEY)
        except FileNotFoundError:
            return out
        try:
            index = 0
            while True:
                try:
                    name, data, typ = winreg.EnumValue(handle, index)
                except OSError:
                    break
                out.append((name, data, typ))
                index += 1
        finally:
            winreg.CloseKey(handle)
        return out

    def enum_subkeys(self, path: str) -> list[str]:
        out: list[str] = []
        try:
            handle = winreg.OpenKey(self.hive, path, 0, KEY_READ | WOW64_64KEY)
        except FileNotFoundError:
            return out
        try:
            index = 0
            while True:
                try:
                    name = winreg.EnumKey(handle, index)
                except OSError:
                    break
                out.append(name)
                index += 1
        finally:
            winreg.CloseKey(handle)
        return out

    def ensure_key(self, path: str) -> None:
        current = ""
        for part in path.split("\\"):
            current = part if not current else current + "\\" + part
            handle = winreg.CreateKeyEx(
                self.hive, current, 0, KEY_WRITE | WOW64_64KEY
            )
            winreg.CloseKey(handle)

    def write_value(self, path: str, name: str, typ: int, data: object) -> None:
        self.ensure_key(path)
        handle = winreg.OpenKey(self.hive, path, 0, KEY_SET_VALUE | WOW64_64KEY)
        try:
            winreg.SetValueEx(handle, name, 0, typ, data)
        finally:
            winreg.CloseKey(handle)

    def delete_value(self, path: str, name: str) -> None:
        try:
            handle = winreg.OpenKey(self.hive, path, 0, KEY_SET_VALUE | WOW64_64KEY)
        except FileNotFoundError:
            return
        try:
            try:
                winreg.DeleteValue(handle, name)
            except FileNotFoundError:
                pass
        finally:
            winreg.CloseKey(handle)

    def delete_tree(self, path: str) -> None:
        for sub in self.enum_subkeys(path):
            self.delete_tree(path + "\\" + sub)
        try:
            winreg.DeleteKeyEx(self.hive, path, access=WOW64_64KEY, reserved=0)
        except FileNotFoundError:
            pass


# --------------------------------------------------------------------------------------
# Snapshot (de)serialisation
# --------------------------------------------------------------------------------------
def _encode_value(data: object, typ: int) -> object:
    if typ in (REG_SZ, REG_EXPAND_SZ):
        return data if isinstance(data, str) else str(data)
    if typ in (REG_DWORD, REG_QWORD):
        return int(data)  # type: ignore[arg-type]
    if typ == REG_MULTI_SZ:
        return list(data)  # type: ignore[arg-type]
    if isinstance(data, (bytes, bytearray)):
        return {"hex": bytes(data).hex()}
    return str(data)


def _decode_value(data: object, typ: int) -> object:
    if typ in (REG_SZ, REG_EXPAND_SZ):
        return data
    if typ in (REG_DWORD, REG_QWORD):
        return int(data)  # type: ignore[arg-type]
    if typ == REG_MULTI_SZ:
        return list(data)  # type: ignore[arg-type]
    if isinstance(data, dict) and "hex" in data:
        return bytes.fromhex(data["hex"])
    return data


def _entry(data: object, typ: int) -> dict:
    return {"type": int(typ), "data": _encode_value(data, typ)}


def snapshot_tree(reg, path: str) -> dict:
    """Deep snapshot of ``path`` and all of its subkeys (values only, plus structure)."""
    if not reg.key_exists(path):
        return {"existed": False, "keys": {}}
    keys: dict[str, dict] = {}
    stack = [path]
    while stack:
        current = stack.pop()
        values = {}
        for name, data, typ in reg.enum_values(current):
            values[name] = _entry(data, typ)
        keys[current] = {"values": values}
        for sub in reg.enum_subkeys(current):
            stack.append(current + "\\" + sub)
    return {"existed": True, "keys": keys}


def restore_tree(reg, path: str, snap: dict) -> None:
    """Make ``path`` look exactly like ``snap`` again (delete current tree first)."""
    if reg.key_exists(path):
        reg.delete_tree(path)
    if not snap.get("existed"):
        return
    for p in sorted(snap["keys"], key=lambda s: s.count("\\")):
        reg.ensure_key(p)
        for name, item in snap["keys"][p]["values"].items():
            reg.write_value(p, name, item["type"], _decode_value(item["data"], item["type"]))


def _empty_key(reg, path: str) -> bool:
    if not reg.key_exists(path):
        return False
    return not reg.enum_values(path) and not reg.enum_subkeys(path)


def _default_value(reg, path: str):
    item = reg.read_value(path, "")
    return None if item is None else item[0]


def _looks_like_our_class(reg) -> bool:
    item = reg.read_value(CLSID_KEY + r"\InprocServer32", "Class")
    return bool(item and item[0] == TYPE_NAME)


# --------------------------------------------------------------------------------------
# The values written by install
# --------------------------------------------------------------------------------------
def build_values(dll: Path, extensions: tuple[str, ...], cli: str | None = None,
                 cli_args: str | None = None) -> list[tuple[str, str, int, str]]:
    dll = Path(dll).resolve()
    if not dll.is_file():
        raise FileNotFoundError(f"DLL not found: {dll}")
    if dll.name.lower() != DLL_NAME.lower():
        raise ValueError(f"expected the DLL to be named {DLL_NAME}, got {dll.name}")
    codebase = dll.as_uri()
    inproc = CLSID_KEY + r"\InprocServer32"
    values: list[tuple[str, str, int, str]] = [
        (CLSID_KEY, "", REG_SZ, DESCRIPTION),
        (inproc, "", REG_SZ, SERVER),
        (inproc, "ThreadingModel", REG_SZ, "Both"),
        (inproc, "Class", REG_SZ, TYPE_NAME),
        (inproc, "Assembly", REG_SZ, ASSEMBLY),
        (inproc, "RuntimeVersion", REG_SZ, RUNTIME_VERSION),
        (inproc, "CodeBase", REG_SZ, codebase),
        (inproc + r"\1.0.0.0", "Class", REG_SZ, TYPE_NAME),
        (inproc + r"\1.0.0.0", "Assembly", REG_SZ, ASSEMBLY),
        (inproc + r"\1.0.0.0", "RuntimeVersion", REG_SZ, RUNTIME_VERSION),
        (inproc + r"\1.0.0.0", "CodeBase", REG_SZ, codebase),
        (CLSID_KEY + r"\ProgId", "", REG_SZ, PROGID),
        (CLSID_KEY + r"\Implemented Categories" + "\\" + DOTNET_CATEGORY, "", REG_SZ, ""),
        (PROGID_KEY, "", REG_SZ, DESCRIPTION),
        (PROGID_KEY + r"\CLSID", "", REG_SZ, CLSID),
    ]
    for ext in extensions:
        values.append((shell_ex_key(ext), "", REG_SZ, CLSID))
    if cli:
        values.append((DEV_CLI_KEY, "ThumbCliExe", REG_SZ, str(cli)))
        values.append((DEV_CLI_KEY, "ThumbCliArgs", REG_SZ, cli_args or ""))
    return values


def _snapshot_anchors(reg, extensions: tuple[str, ...]) -> tuple[dict, list[str]]:
    anchors = [CLSID_KEY, PROGID_KEY] + [shell_ex_key(ext) for ext in extensions]
    snaps = {path: snapshot_tree(reg, path) for path in anchors}
    created: list[str] = []
    for ext in extensions:
        for anc in (rf"Software\Classes\{ext.lower()}", rf"Software\Classes\{ext.lower()}\ShellEx"):
            if not reg.key_exists(anc) and anc not in created:
                created.append(anc)
    return snaps, created


def _snapshot_dev(reg) -> dict:
    """Remember the values we are about to replace in HKCU\\Software\\XingTu\\ShellExt."""
    snap = {"prior": {}, "ancestors_missing": []}
    for name in DEV_CLI_VALUES:
        item = reg.read_value(DEV_CLI_KEY, name)
        snap["prior"][name] = None if item is None else _entry(item[0], item[1])
    for anc in (r"Software\XingTu", DEV_CLI_KEY):
        if not reg.key_exists(anc):
            snap["ancestors_missing"].append(anc)
    return snap


def _export_raw(reg, backup_dir: Path, stamp: str, paths: list[str]) -> dict:
    """Raw ``reg.exe export`` copies of the keys we touch (best-effort safety net)."""
    raw_dir = backup_dir / f"raw-{stamp}"
    raw_dir.mkdir(parents=True, exist_ok=True)
    exported: dict[str, str | None] = {}
    for path in paths:
        if not reg.key_exists(path):
            exported[path] = None
            continue
        safe = path.replace("\\", "_").replace("{", "").replace("}", "").replace(".", "_")
        target = raw_dir / f"{safe}.reg"
        try:
            proc = subprocess.run(
                ["reg.exe", "export", "HKCU\\" + path, str(target), "/y", "/reg:64"],
                capture_output=True, text=True, timeout=60,
            )
        except Exception as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(f"reg.exe export failed for {path}: {exc}") from exc
        if proc.returncode != 0 or not target.exists():
            raise RuntimeError(
                f"reg.exe export failed for HKCU\\{path} (exit {proc.returncode}): "
                f"{(proc.stderr or proc.stdout).strip()}"
            )
        exported[path] = str(target.relative_to(backup_dir))
    return exported


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _load_state(backup_dir: Path) -> dict | None:
    f = backup_dir / "backup.json"
    if not f.is_file():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def notify_shell() -> None:
    """Tell Explorer that associations changed so cached handler lookups are refreshed."""
    try:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED
    except Exception:
        pass


# --------------------------------------------------------------------------------------
# install / uninstall / status
# --------------------------------------------------------------------------------------
def _installed_ours(reg, state: dict) -> bool:
    if not _looks_like_our_class(reg):
        return False
    for ext in state.get("extensions", []):
        cur = _default_value(reg, shell_ex_key(ext))
        if cur is None or cur.lower() != CLSID.lower():
            return False
    return True


def install(reg, dll: Path, extensions: tuple[str, ...] = DEFAULT_EXTENSIONS,
            backup_dir: Path | None = None, cli: str | None = None,
            cli_args: str | None = None, raw_export: bool = True,
            backup_name: str = "backup.json") -> dict:
    """Install the handler for the current user. Returns the persisted state dict."""
    backup_dir = Path(backup_dir) if backup_dir is not None else default_backup_dir()
    backup_file = backup_dir / backup_name
    values = build_values(dll, extensions, cli=cli, cli_args=cli_args)
    state = _load_state(backup_dir) if backup_name == "backup.json" else None
    upgrading = state is not None

    if upgrading:
        if not _installed_ours(reg, state):
            raise RuntimeError(
                "a backup.json from an earlier install exists, but the current registry no longer "
                "matches it. Run `register.py uninstall` first (it restores the old values), then "
                "install again."
            )
        if tuple(state.get("extensions", [])) != tuple(extensions):
            raise RuntimeError(
                "formats differ from the existing install; run `register.py uninstall` first to "
                "change which formats are registered."
            )
    else:
        state = {
            "schema": SCHEMA_VERSION,
            "created": _now_iso(),
            "dll": None,
            "codebase": None,
            "extensions": list(extensions),
            "anchors": {},
            "created_ancestors": [],
            "raw_exports": {},
            "dev_cli": None,
        }

    # --- 1. backups (before any write) -------------------------------------------------
    stamp = _stamp()
    anchors, created = _snapshot_anchors(reg, extensions)
    if not upgrading:
        state["anchors"] = anchors
        state["created_ancestors"] = created
    dev_prior = state.get("dev_cli")
    if upgrading and dev_prior:
        # The previous install may have left our dev override; restore the true prior values
        # before deciding what to write now, so a re-install without --cli removes it.
        for name in DEV_CLI_VALUES:
            prior = dev_prior["prior"].get(name)
            current = reg.read_value(DEV_CLI_KEY, name)
            ours = dev_prior.get("written", {}).get(name)
            if prior is None:
                if current is not None and (ours is None or current[0] == ours):
                    reg.delete_value(DEV_CLI_KEY, name)
            else:
                reg.write_value(DEV_CLI_KEY, name, prior["type"],
                                _decode_value(prior["data"], prior["type"]))
        _prune_empty(reg, dev_prior.get("ancestors_missing", []))
        state["dev_cli"] = None
        dev_prior = None

    if cli:
        if dev_prior is None:
            dev_prior = _snapshot_dev(reg)
        dev_prior["written"] = {"ThumbCliExe": str(cli), "ThumbCliArgs": cli_args or ""}
        state["dev_cli"] = dev_prior

    raw_paths = [CLSID_KEY, PROGID_KEY] + [shell_ex_key(ext) for ext in extensions]
    if cli:
        raw_paths.append(DEV_CLI_KEY)
    if raw_export:
        state["raw_exports"].update(_export_raw(reg, backup_dir, stamp, raw_paths))

    state["dll"] = str(Path(dll).resolve())
    state["codebase"] = Path(dll).resolve().as_uri()
    state["updated"] = _now_iso()
    _write_json_atomic(backup_file, state)

    # --- 2. writes ----------------------------------------------------------------------
    try:
        for path, name, typ, data in values:
            reg.write_value(path, name, typ, data)
        # Verify what we just wrote before declaring success.
        if not _installed_ours(reg, state):
            raise RuntimeError("verification after install failed: handler values are not in place")
    except Exception:
        # Best effort rollback to the snapshot so a partial install does not stay behind.
        try:
            for path, snap in state["anchors"].items():
                restore_tree(reg, path, snap)
            if state.get("dev_cli"):
                _restore_dev(reg, state["dev_cli"])
            _prune_empty(reg, state.get("created_ancestors", []))
        except Exception:
            pass
        raise

    notify_shell()
    return state


def _prune_empty(reg, paths: list[str]) -> list[str]:
    """Delete keys that we created and that are now empty (deepest first)."""
    removed: list[str] = []
    for path in sorted(paths, key=lambda s: s.count("\\"), reverse=True):
        if _empty_key(reg, path):
            reg.delete_tree(path)
            removed.append(path)
    return removed


def _anchor_state(reg, path: str) -> str:
    """Return 'ours', 'other' or 'absent' for one of the registry anchors we manage."""
    if not reg.key_exists(path):
        return "absent"
    if path == CLSID_KEY:
        return "ours" if _looks_like_our_class(reg) else "other"
    if path == PROGID_KEY:
        item = reg.read_value(path + r"\CLSID", "")
        return "ours" if (item and str(item[0]).lower() == CLSID.lower()) else "other"
    cur = _default_value(reg, path)
    return "ours" if (cur and cur.lower() == CLSID.lower()) else "other"


def _restore_dev(reg, dev: dict) -> list[str]:
    """Restore the dev CLI override values; only touch values that still equal ours."""
    notes: list[str] = []
    written = dev.get("written", {})
    for name in DEV_CLI_VALUES:
        prior = dev.get("prior", {}).get(name)
        current = reg.read_value(DEV_CLI_KEY, name)
        ours = written.get(name)
        if ours is not None and (current is None or current[0] != ours):
            notes.append(f"{name}: changed by someone else, left as is")
            continue
        if prior is None:
            reg.delete_value(DEV_CLI_KEY, name)
            notes.append(f"{name}: removed")
        else:
            reg.write_value(DEV_CLI_KEY, name, prior["type"],
                            _decode_value(prior["data"], prior["type"]))
            notes.append(f"{name}: restored previous value")
    _prune_empty(reg, dev.get("ancestors_missing", []))
    return notes


def uninstall(reg, backup_dir: Path | None = None, force: bool = False,
              backup_name: str = "backup.json") -> dict:
    """Restore the pre-install snapshot. Only values that are still ours are changed."""
    backup_dir = Path(backup_dir) if backup_dir is not None else default_backup_dir()
    backup_file = backup_dir / backup_name
    state = _load_state(backup_dir) if backup_name == "backup.json" else None
    notes: list[str] = []
    report: dict = {"restored": [], "skipped": [], "notes": notes, "forced": False}

    if state is None:
        if not force:
            raise FileNotFoundError(
                f"no backup found at {backup_file}; nothing to uninstall. "
                "Use --force to remove only keys that clearly point at this handler."
            )
        report["forced"] = True
        state = {
            "extensions": list(DEFAULT_EXTENSIONS),
            "anchors": {p: {"existed": False, "keys": {}} for p in
                        [CLSID_KEY, PROGID_KEY] + [shell_ex_key(e) for e in DEFAULT_EXTENSIONS]},
            "created_ancestors": [rf"Software\Classes\{ext}\ShellEx" for ext in DEFAULT_EXTENSIONS],
            "dev_cli": None,
        }
    else:
        if state.get("schema") not in (None, SCHEMA_VERSION):
            raise RuntimeError(f"unsupported backup schema: {state.get('schema')!r}")

    for path, snap in state.get("anchors", {}).items():
        anchor = _anchor_state(reg, path)
        if anchor == "ours":
            restore_tree(reg, path, snap)
            report["restored"].append(path)
        elif anchor == "absent" and snap.get("existed"):
            # Our key was removed by someone else; put the pre-install value back.
            restore_tree(reg, path, snap)
            report["restored"].append(path)
            notes.append(f"key was absent; restored pre-install value: {path}")
        elif anchor == "absent":
            report["skipped"].append(path)
        else:
            current = _describe_current(reg, path)
            report["skipped"].append(path)
            notes.append(f"left untouched (not ours now: {current}): {path}")

    report["pruned"] = _prune_empty(reg, state.get("created_ancestors", []))
    if state.get("dev_cli"):
        notes.extend(_restore_dev(reg, state["dev_cli"]))

    if backup_file.is_file():
        archived = backup_dir / f"backup-restored-{_stamp()}.json"
        if archived.exists():
            archived = backup_dir / f"backup-restored-{_stamp()}-{os.getpid()}.json"
        os.replace(backup_file, archived)
        report["archived"] = str(archived)

    notify_shell()
    return report


def _describe_current(reg, path: str) -> str:
    if path == CLSID_KEY:
        item = reg.read_value(path + r"\InprocServer32", "Class")
        return f"Class={item[0] if item else '?'}"
    if path == PROGID_KEY:
        item = reg.read_value(path + r"\CLSID", "")
        return f"CLSID={item[0] if item else '?'}"
    cur = _default_value(reg, path)
    return str(cur)


def status(reg, backup_dir: Path | None = None, backup_name: str = "backup.json") -> dict:
    backup_dir = Path(backup_dir) if backup_dir is not None else default_backup_dir()
    state = _load_state(backup_dir) if backup_name == "backup.json" else None
    extensions = state.get("extensions", list(DEFAULT_EXTENSIONS)) if state else list(DEFAULT_EXTENSIONS)
    info: dict = {
        "backup_file": str(backup_dir / backup_name),
        "backup_present": state is not None,
        "dll": state.get("dll") if state else None,
        "dll_exists": bool(state and state.get("dll") and Path(state["dll"]).is_file()),
        "extensions": list(extensions),
        "class_installed": _looks_like_our_class(reg),
        "codebase": (reg.read_value(CLSID_KEY + r"\InprocServer32", "CodeBase") or (None,))[0],
        "handlers": {},
        "other_handlers": {},
        "dev_cli": None,
        "installed_ours": bool(state and _installed_ours(reg, state)),
    }
    for ext in extensions:
        key = shell_ex_key(ext)
        cur = _default_value(reg, key)
        info["handlers"][ext] = cur
        # What was there before we installed (from the backup), if anything.
        if state:
            snap = state.get("anchors", {}).get(key, {})
            prior = None
            if snap.get("existed"):
                entry = snap.get("keys", {}).get(key, {}).get("values", {}).get("")
                prior = None if entry is None else entry.get("data")
            info["other_handlers"][ext] = prior
    if state and state.get("dev_cli"):
        info["dev_cli"] = state["dev_cli"].get("written")
    info["dev_cli_registry"] = {
        name: (reg.read_value(DEV_CLI_KEY, name) or (None,))[0] for name in DEV_CLI_VALUES
    }
    return info


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def _print_status(info: dict) -> None:
    print(f"backup:            {info['backup_file']} ({'present' if info['backup_present'] else 'absent'})")
    print(f"handler class:     {'installed' if info['class_installed'] else 'not installed'}")
    print(f"dll:               {info['dll']} ({'exists' if info['dll_exists'] else 'missing'})")
    print(f"codebase:          {info['codebase']}")
    for ext in info["extensions"]:
        cur = info["handlers"].get(ext)
        prior = info["other_handlers"].get(ext)
        print(f"thumbnail handler {ext}: {cur}   (before install: {prior})")
    if info.get("dev_cli"):
        print(f"dev cli override:  {info['dev_cli']}")
    print(f"dev cli registry:  {info['dev_cli_registry']}")
    print(f"installed (ours):  {info['installed_ours']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install/uninstall XingTu's Explorer thumbnail handler for the current user (HKCU).")
    parser.add_argument("command", choices=["install", "uninstall", "status"])
    parser.add_argument("--dll", default=None, help="path to XingTu.ShellExt.dll")
    parser.add_argument("--formats", default="psd,pdf,ai",
                        help="comma separated extensions to register (default: psd,pdf,ai)")
    parser.add_argument("--cli", default=None,
                        help="development only: override XingTu thumbnail CLI (exe or .py)")
    parser.add_argument("--cli-args", default=None,
                        help="development only: raw arguments prefix for --cli (e.g. a run script)")
    parser.add_argument("--backup-dir", default=None,
                        help="where backup.json and raw .reg exports live "
                             "(default: %%LOCALAPPDATA%%\\XingTu\\shell_ext)")
    parser.add_argument("--force", action="store_true",
                        help="uninstall without a backup: only remove keys that clearly point at us")
    parser.add_argument("--no-raw-export", action="store_true",
                        help="skip reg.exe .reg exports (the JSON snapshot is still written)")
    args = parser.parse_args(argv)

    backup_dir = Path(args.backup_dir) if args.backup_dir else default_backup_dir()
    try:
        reg = RealRegistry()
        if args.command == "install":
            extensions = parse_formats(args.formats)
            dll = Path(args.dll) if args.dll else default_dll_path()
            state = install(reg, dll, extensions=extensions, backup_dir=backup_dir,
                            cli=args.cli, cli_args=args.cli_args,
                            raw_export=not args.no_raw_export)
            print(f"installed XingTu thumbnail handler for {', '.join(extensions)}")
            print(f"  dll:       {state['dll']}")
            print(f"  codebase:  {state['codebase']}")
            print(f"  backup:    {backup_dir / 'backup.json'}")
            if args.cli:
                print(f"  dev cli:   {args.cli} {args.cli_args or ''}")
            print("Explorer may keep showing cached thumbnails until it is restarted or the "
                  "thumbnail cache is cleared.")
            return 0
        if args.command == "uninstall":
            report = uninstall(reg, backup_dir=backup_dir, force=args.force)
            print("uninstalled XingTu thumbnail handler")
            for path in report["restored"]:
                print(f"  restored/removed: {path}")
            for path in report["skipped"]:
                print(f"  left untouched:   {path}")
            for path in report.get("pruned", []):
                print(f"  pruned empty key: {path}")
            for note in report.get("notes", []):
                print(f"  note: {note}")
            if report.get("archived"):
                print(f"  backup archived:  {report['archived']}")
            return 0
        if args.command == "status":
            info = status(reg, backup_dir=backup_dir)
            _print_status(info)
            return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
