"""Unit tests for ``xingtu.associations`` (file-type registration / default viewer).

All tests use an in-memory registry (``MemoryRegistry``) and a temporary fake
``XingTu.exe``; nothing here touches the real HKCU or opens Windows Settings.
The live, backup/restore script is ``tools/test_associations_live.py``.
"""

from __future__ import annotations

import copy
import json
import shutil
import unittest
import uuid
from pathlib import Path
from unittest import mock

from xingtu import associations as assoc
from xingtu import config

CLASSES = r"Software\Classes"
REGAPPS = r"Software\RegisteredApplications"
APP_PATHS = r"Software\Microsoft\Windows\CurrentVersion\App Paths\XingTu.exe"
FILE_EXTS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts"


# ---------------------------------------------------------------------------
# In-memory HKCU replacement (same duck-typed interface as assoc.Registry)
# ---------------------------------------------------------------------------


class MemoryRegistry:
    """Tiny case-insensitive HKCU stand-in; records every write."""

    def __init__(self) -> None:
        self._keys: dict[str, dict] = {}
        self.write_log: list[tuple] = []
        self.deny_write = False

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _norm(path: str) -> str:
        return path.strip("\\").casefold()

    def _check_write(self, path: str) -> None:
        if self.deny_write:
            raise PermissionError(13, "Access is denied")

    def _ensure(self, path: str) -> str:
        parts = [part for part in path.strip("\\").split("\\") if part]
        current = ""
        for part in parts:
            nxt = part if not current else current + "\\" + part
            norm = self._norm(nxt)
            if norm not in self._keys:
                self._keys[norm] = {"values": {}, "subkeys": {}}
                if current:
                    self._keys[self._norm(current)]["subkeys"][part.casefold()] = part
            current = nxt
        return current

    # -- backend API -------------------------------------------------------
    def get_value(self, path: str, name: str = ""):
        key = self._keys.get(self._norm(path))
        if key is None:
            return None
        item = key["values"].get(name.casefold())
        if item is None:
            return None
        _original_name, data, reg_type = item
        return copy.deepcopy(data), reg_type

    def set_value(self, path: str, name: str, data, reg_type: int = 1) -> None:
        self._check_write(path)
        self._ensure(path)
        self._keys[self._norm(path)]["values"][name.casefold()] = (
            name,
            copy.deepcopy(data),
            int(reg_type),
        )
        self.write_log.append(("set", path, name))

    def delete_value(self, path: str, name: str) -> bool:
        self._check_write(path)
        key = self._keys.get(self._norm(path))
        if key is None or name.casefold() not in key["values"]:
            return False
        del key["values"][name.casefold()]
        self.write_log.append(("delete_value", path, name))
        return True

    def key_exists(self, path: str) -> bool:
        return self._norm(path) in self._keys

    def ensure_key(self, path: str) -> None:
        self._check_write(path)
        self._ensure(path)
        self.write_log.append(("ensure_key", path, ""))

    def list_values(self, path: str):
        key = self._keys.get(self._norm(path))
        if key is None:
            return []
        return [
            (original_name, copy.deepcopy(data), reg_type)
            for original_name, data, reg_type in key["values"].values()
        ]

    def list_subkeys(self, path: str):
        key = self._keys.get(self._norm(path))
        if key is None:
            return []
        return list(key["subkeys"].values())

    def delete_tree(self, path: str) -> bool:
        self._check_write(path)
        norm = self._norm(path)
        if norm not in self._keys:
            return False
        for key_norm in list(self._keys):
            if key_norm == norm or key_norm.startswith(norm + "\\"):
                del self._keys[key_norm]
        if "\\" in norm:
            parent, _sep, leaf = norm.rpartition("\\")
            parent_key = self._keys.get(parent)
            if parent_key is not None:
                parent_key["subkeys"].pop(leaf, None)
        self.write_log.append(("delete_tree", path, ""))
        return True

    # -- test conveniences -------------------------------------------------
    def dump(self) -> dict:
        return copy.deepcopy(self._keys)

    def values_at(self, path: str) -> dict[str, object]:
        key = self._keys.get(self._norm(path))
        if key is None:
            return {}
        return {name: copy.deepcopy(data) for name, data, _t in key["values"].values()}

    def subkeys_at(self, path: str) -> list[str]:
        return self.list_subkeys(path)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


FOREIGN_HASH = "FAKEHASH=="


def foreign_progid(ext: str) -> str:
    return f"Other.Viewer{ext}"


def seed_world(reg: MemoryRegistry) -> None:
    """Seed foreign defaults + OpenWithProgids + an unrelated file type."""

    for ext in assoc.ALL_EXTENSIONS:
        # Legacy HKCU\Software\Classes\.ext default: some foreign viewer.
        reg.set_value(f"{CLASSES}\\{ext}", "", foreign_progid(ext), 1)
        # Existing OpenWithProgids entry from another viewer: must never be removed.
        reg.set_value(f"{CLASSES}\\{ext}\\OpenWithProgids", foreign_progid(ext), "", 1)
    reg.set_value(REGAPPS, "OtherApp", r"Software\OtherApp\Capabilities", 1)
    reg.set_value(
        r"Software\Classes\Applications\OtherViewer.exe\shell\open\command",
        "",
        '"C:\\Other\\OtherViewer.exe" "%1"',
        1,
    )
    # Unrelated types that no operation may touch.
    reg.set_value(r"Software\Classes\.txt", "", "txtfile", 1)
    reg.set_value(r"Software\Classes\.html", "", "htmlfile", 1)
    reg.set_value(f"{FILE_EXTS}\\.txt\\UserChoice", "ProgId", "txtfile", 1)
    reg.set_value(f"{FILE_EXTS}\\.txt\\UserChoice", "Hash", FOREIGN_HASH, 1)
    reg.set_value(f"{FILE_EXTS}\\.html\\UserChoice", "ProgId", "htmlfile", 1)
    reg.write_log.clear()


def add_user_choice(
    reg: MemoryRegistry,
    exts,
    *,
    latest: bool = False,
    progid: str | None = None,
) -> None:
    """Simulate Windows' protected user choice. ``latest=True`` also adds UserChoiceLatest."""

    for ext in exts:
        chosen = progid or foreign_progid(ext)
        if latest:
            # Win11 24H2+ shape: UserChoiceLatest\\ProgId\\ProgId = actual choice, Hash alongside.
            reg.set_value(f"{FILE_EXTS}\\{ext}\\UserChoiceLatest", "Hash", FOREIGN_HASH, 1)
            reg.set_value(
                f"{FILE_EXTS}\\{ext}\\UserChoiceLatest\\ProgId", "ProgId", chosen, 1
            )
            # The legacy UserChoice key still exists too (often stale).
            reg.set_value(f"{FILE_EXTS}\\{ext}\\UserChoice", "ProgId", chosen, 1)
            reg.set_value(f"{FILE_EXTS}\\{ext}\\UserChoice", "Hash", FOREIGN_HASH, 1)
        else:
            reg.set_value(f"{FILE_EXTS}\\{ext}\\UserChoice", "ProgId", chosen, 1)
            reg.set_value(f"{FILE_EXTS}\\{ext}\\UserChoice", "Hash", FOREIGN_HASH, 1)
    reg.write_log.clear()


def effective_from_registry(reg: MemoryRegistry):
    """Simulate the shell's precedence: UserChoiceLatest → UserChoice → legacy default."""

    def query(ext: str) -> str | None:
        latest = reg.get_value(f"{FILE_EXTS}\\{ext}\\UserChoiceLatest\\ProgId", "ProgId")
        if latest is not None and isinstance(latest[0], str) and latest[0]:
            return latest[0]
        user_choice = reg.get_value(f"{FILE_EXTS}\\{ext}\\UserChoice", "ProgId")
        if user_choice is not None and isinstance(user_choice[0], str) and user_choice[0]:
            return user_choice[0]
        legacy = reg.get_value(f"{CLASSES}\\{ext}", "")
        return legacy[0] if legacy is not None and isinstance(legacy[0], str) else None

    return query


def read_value(reg: MemoryRegistry, path: str, name: str = ""):
    item = reg.get_value(path, name)
    return None if item is None else item[0]


class AssocTestCase(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        # Workspace-local temp dir (the project convention; the DSH sandbox blocks
        # nested directory creation inside Python's %TEMP% folder).
        self.tmp = (
            Path(__file__).resolve().parent
            / f"_tmp_associations_{uuid.uuid4().hex[:10]}"
        )
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.exe = self.tmp / "Apps Folder" / "星图 (x64)" / "XingTu.exe"
        self.exe.parent.mkdir(parents=True, exist_ok=True)
        self.exe.write_bytes(b"MZ fake exe")
        self.backup_dir = self.tmp / "associations"
        self.state_path = self.backup_dir / "state.json"
        self.reg = MemoryRegistry()
        seed_world(self.reg)
        self.effective = effective_from_registry(self.reg)

    # -- small assertion helpers ------------------------------------------
    def assert_ok(self, result: assoc.AssociationResult) -> None:
        self.assertTrue(result.success, result.message)
        self.assertFalse(result.needs_user_confirmation, result.message)
        self.assertIsNone(result.error, result.message)

    def assert_no_foreign_writes(self, *, allow_classes: bool = True, allow_regapps: bool = True) -> None:
        for op, path, name in self.reg.write_log:
            norm = path.casefold()
            self.assertFalse(
                norm.startswith(FILE_EXTS.casefold()),
                f"must never write UserChoice/FileExts: {op} {path} {name}",
            )
            if not allow_classes:
                self.assertFalse(norm.startswith(CLASSES.casefold()))
            if not allow_regapps:
                self.assertFalse(norm.startswith(REGAPPS.casefold()))


# ---------------------------------------------------------------------------
# Mapping / constants
# ---------------------------------------------------------------------------


class MappingTests(unittest.TestCase):
    def test_all_extensions_come_from_config(self) -> None:
        expected = (
            tuple(config.IMAGE_EXTENSIONS)
            + tuple(config.PSD_EXTENSIONS)
            + tuple(config.AI_EXTENSIONS)
            + tuple(config.PDF_EXTENSIONS)
        )
        self.assertEqual(set(assoc.ALL_EXTENSIONS), set(expected))
        self.assertEqual(len(assoc.ALL_EXTENSIONS), len(set(assoc.ALL_EXTENSIONS)))
        self.assertEqual(len(assoc.ALL_EXTENSIONS), len(config.ALL_EXTENSIONS))
        self.assertEqual(len(assoc.ALL_EXTENSIONS), 35)
        self.assertIn(".jpe", assoc.ALL_EXTENSIONS)
        self.assertIn(".jfif", assoc.ALL_EXTENSIONS)
        self.assertIn(".psb", assoc.ALL_EXTENSIONS)
        self.assertIn(".dwg", assoc.ALL_EXTENSIONS)
        self.assertIn(".heic", assoc.ALL_EXTENSIONS)
        self.assertIn(".hdr", assoc.ALL_EXTENSIONS)
        self.assertIn(".exr", assoc.ALL_EXTENSIONS)
        self.assertEqual(assoc.ALL_EXTENSIONS[-1], ".pdf")

    def test_include_pdf_flag(self) -> None:
        self.assertIn(".pdf", assoc.supported_extensions(True))
        without_pdf = assoc.supported_extensions(False)
        self.assertNotIn(".pdf", without_pdf)
        self.assertEqual(len(without_pdf), len(assoc.ALL_EXTENSIONS) - 1)
        self.assertIn(".psd", without_pdf)
        self.assertIn(".ai", without_pdf)

    def test_extension_to_progid_mapping(self) -> None:
        image_exts = [
            e
            for e in assoc.ALL_EXTENSIONS
            if e
            not in (
                *config.PSD_EXTENSIONS,
                *config.AI_EXTENSIONS,
                *config.PDF_EXTENSIONS,
            )
        ]
        self.assertEqual(image_exts, list(config.IMAGE_EXTENSIONS))
        for ext in image_exts:
            self.assertEqual(assoc.progid_for_extension(ext), "XingTu.Image")
        self.assertEqual(assoc.progid_for_extension(".psd"), "XingTu.PSD")
        self.assertEqual(assoc.progid_for_extension(".psb"), "XingTu.PSD")
        self.assertEqual(assoc.progid_for_extension(".dwg"), "XingTu.Image")
        self.assertEqual(assoc.progid_for_extension(".hdr"), "XingTu.Image")
        self.assertEqual(assoc.progid_for_extension(".exr"), "XingTu.Image")
        self.assertEqual(assoc.progid_for_extension(".ai"), "XingTu.AI")
        self.assertEqual(assoc.progid_for_extension(".pdf"), "XingTu.PDF")

    def test_progid_lookup_normalizes_input(self) -> None:
        self.assertEqual(assoc.progid_for_extension("JPG"), "XingTu.Image")
        self.assertEqual(assoc.progid_for_extension(".JPG"), "XingTu.Image")
        self.assertEqual(assoc.progid_for_extension("*.png"), "XingTu.Image")
        self.assertEqual(assoc.normalize_extension(" *.JfIf "), ".jfif")
        with self.assertRaises(KeyError):
            assoc.progid_for_extension(".txt")
        with self.assertRaises(KeyError):
            assoc.progid_for_extension("")

    def test_every_used_progid_has_a_label(self) -> None:
        used = set(assoc.EXTENSION_PROGIDS.values())
        self.assertEqual(used, {"XingTu.Image", "XingTu.PSD", "XingTu.AI", "XingTu.PDF"})
        self.assertTrue(used.issubset(assoc.PROGID_LABELS))
        for label in assoc.PROGID_LABELS.values():
            self.assertTrue(label.strip())

    def test_result_dataclass_positional_compatibility(self) -> None:
        result = assoc.AssociationResult(True, False, "ok", ("a",), ("b",))
        self.assertTrue(result.success)
        self.assertFalse(result.needs_user_confirmation)
        self.assertEqual(result.message, "ok")
        self.assertEqual(result.applied, ("a",))
        self.assertEqual(result.skipped, ("b",))
        self.assertEqual(result.pending_extensions, ())
        self.assertIsNone(result.backup_path)
        self.assertIsNone(result.error)


# ---------------------------------------------------------------------------
# Launch target / command escaping
# ---------------------------------------------------------------------------


class LaunchTargetTests(AssocTestCase):
    def test_exe_command_quotes_path_with_spaces_unicode_and_ampersand(self) -> None:
        exe = self.tmp / "Apps Folder" / "星图 (x64) & Co" / "XingTu.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        target = assoc.resolve_launch_target(exe)
        self.assertFalse(target.source_mode)
        self.assertIsNone(target.script_path)
        self.assertEqual(target.exe_path, str(exe.resolve()))
        self.assertEqual(target.command, f'"{exe.resolve()}" "%1"')
        self.assertEqual(target.icon, f"{exe.resolve()},0")
        self.assertEqual(target.command.count('"%1"'), 1)
        self.assertTrue(target.command.startswith('"'))
        self.assertTrue(target.command.endswith('"%1"'))

    def test_percent_in_directory_is_allowed_but_percent_placeholders_rejected(self) -> None:
        exe = self.tmp / "100% done & safe" / "XingTu.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        target = assoc.resolve_launch_target(exe)
        self.assertEqual(target.command, f'"{exe.resolve()}" "%1"')

        for bad in ('bad"quote', "bad\nline", "bad%1placeholder", "bad%9placeholder"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    assoc.resolve_launch_target(self.tmp / bad / "XingTu.exe")

    def test_missing_or_directory_target_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            assoc.resolve_launch_target(self.tmp / "Missing" / "XingTu.exe")
        with self.assertRaises(FileNotFoundError):
            assoc.resolve_launch_target(self.tmp / "missing_script.py")
        with self.assertRaises(FileNotFoundError):
            assoc.resolve_launch_target(self.tmp)  # a directory, not an exe

    def test_script_target_uses_pythonw_and_run_script(self) -> None:
        script = self.tmp / "run_xingtu.py"
        script.write_text("# fake entry\n", encoding="utf-8")
        target = assoc.resolve_launch_target(script)
        self.assertTrue(target.source_mode)
        self.assertIsNone(target.exe_path)
        self.assertEqual(target.script_path, str(script.resolve()))
        self.assertTrue(
            target.python_path
            and target.python_path.lower().endswith(("python.exe", "pythonw.exe"))
        )
        self.assertEqual(
            target.command,
            f'"{target.python_path}" "{target.script_path}" "%1"',
        )
        icon = config.asset_dir() / "xingtu.ico"
        if icon.is_file():
            self.assertEqual(target.icon, f"{icon},0")
        else:  # pragma: no cover - repo always ships the icon
            self.assertEqual(target.icon, f"{target.python_path},0")

    def test_explicit_none_in_source_mode_falls_back_to_run_script(self) -> None:
        # In this repo run_xingtu.py exists next to the package, so None resolves to source mode.
        target = assoc.resolve_launch_target(None)
        self.assertTrue(target.source_mode)
        self.assertTrue(target.script_path and target.script_path.endswith("run_xingtu.py"))
        self.assertIn('"%1"', target.command)

    def test_default_icon_is_exe_zero(self) -> None:
        target = assoc.resolve_launch_target(self.exe)
        self.assertEqual(target.icon, f"{self.exe.resolve()},0")


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


class RegisterTests(AssocTestCase):
    def test_register_writes_complete_per_user_layout(self) -> None:
        before = self.reg.dump()
        result = assoc.register_file_types(
            self.exe, backend=self.reg, backup_dir=self.backup_dir
        )
        self.assert_ok(result)
        self.assertFalse(result.needs_user_confirmation)
        self.assertIsNotNone(result.backup_path)
        self.assertTrue(Path(result.backup_path).is_file())
        for section in (
            "ProgID",
            "Applications",
            "OpenWithProgids",
            "Capabilities",
            "RegisteredApplications",
            "AppPaths",
        ):
            self.assertIn(section, result.applied)
        self.assertEqual(result.pending_extensions, ())

        target = assoc.resolve_launch_target(self.exe)
        command = f'"{self.exe.resolve()}" "%1"'
        self.assertEqual(target.command, command)
        icon = f"{self.exe.resolve()},0"

        for ext in assoc.ALL_EXTENSIONS:
            progid = assoc.EXTENSION_PROGIDS[ext]
            base = f"{CLASSES}\\{progid}"
            with self.subTest(ext=ext):
                self.assertEqual(read_value(self.reg, base, ""), assoc.PROGID_LABELS[progid])
                self.assertEqual(read_value(self.reg, base + r"\DefaultIcon", ""), icon)
                self.assertEqual(read_value(self.reg, base + r"\shell\open\command", ""), command)
                # OpenWithProgids: our value added, foreign value kept, default untouched.
                self.assertIsNotNone(self.reg.get_value(f"{CLASSES}\\{ext}\\OpenWithProgids", progid))
                self.assertIsNotNone(
                    self.reg.get_value(f"{CLASSES}\\{ext}\\OpenWithProgids", foreign_progid(ext))
                )
                self.assertEqual(read_value(self.reg, f"{CLASSES}\\{ext}", ""), foreign_progid(ext))
                self.assertEqual(
                    read_value(self.reg, assoc.CAPABILITIES_KEY + r"\FileAssociations", ext), progid
                )
                self.assertIsNotNone(
                    self.reg.get_value(assoc.APPLICATIONS_KEY + r"\SupportedTypes", ext)
                )

        self.assertEqual(read_value(self.reg, assoc.APPLICATIONS_KEY, "FriendlyAppName"), assoc.FRIENDLY_APP_NAME)
        self.assertEqual(read_value(self.reg, assoc.APPLICATIONS_KEY + r"\DefaultIcon", ""), icon)
        self.assertEqual(
            read_value(self.reg, assoc.APPLICATIONS_KEY + r"\shell\open\command", ""), command
        )
        self.assertEqual(read_value(self.reg, assoc.CAPABILITIES_KEY, "ApplicationName"), "星图")
        self.assertEqual(read_value(self.reg, assoc.CAPABILITIES_KEY, "ApplicationIcon"), icon)
        self.assertTrue(read_value(self.reg, assoc.CAPABILITIES_KEY, "ApplicationDescription"))
        self.assertEqual(read_value(self.reg, REGAPPS, assoc.APP_ID), assoc.CAPABILITIES_KEY)
        self.assertEqual(read_value(self.reg, REGAPPS, "OtherApp"), r"Software\OtherApp\Capabilities")
        self.assertEqual(read_value(self.reg, APP_PATHS, ""), str(self.exe.resolve()))
        self.assertEqual(read_value(self.reg, APP_PATHS, "Path"), str(self.exe.resolve().parent))

        # No protected / unrelated key was written.
        self.assert_no_foreign_writes()

        # Untouched unrelated file types.
        self.assertEqual(read_value(self.reg, r"Software\Classes\.txt", ""), "txtfile")
        self.assertEqual(read_value(self.reg, f"{FILE_EXTS}\\.txt\\UserChoice", "ProgId"), "txtfile")
        self.assertEqual(read_value(self.reg, r"Software\Classes\.html", ""), "htmlfile")
        self.assertEqual(read_value(self.reg, f"{FILE_EXTS}\\.html\\UserChoice", "ProgId"), "htmlfile")

        # Backup records the pre-existing state.
        payload = json.loads(Path(result.backup_path).read_text(encoding="utf-8"))
        self.assertEqual(payload["format"], assoc.BACKUP_FORMAT)
        self.assertEqual(payload["version"], assoc.BACKUP_VERSION)
        self.assertEqual(payload["extensions"], list(assoc.ALL_EXTENSIONS))
        self.assertEqual(payload["label"], "register")
        self.assertIn("observed", payload)
        self.assertEqual(payload["observed"][".jpg"]["legacy_default"], foreign_progid(".jpg"))
        # Backup is read-only: it must not have changed anything itself.
        self.assertNotEqual(before, {})  # seeded
        self.assertEqual(read_value(self.reg, f"{CLASSES}\\.jpg", ""), foreign_progid(".jpg"))

    def test_register_is_idempotent_and_creates_no_extra_backup(self) -> None:
        first = assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        self.assert_ok(first)
        after_first = self.reg.dump()
        writes_after_first = len(self.reg.write_log)
        backups_after_first = assoc.list_backups(backup_dir=self.backup_dir)
        self.assertEqual(len(backups_after_first), 1)

        second = assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        self.assert_ok(second)
        self.assertEqual(second.applied, ())
        self.assertEqual(second.skipped, ("ProgID", "Applications", "OpenWithProgids", "Capabilities", "RegisteredApplications", "AppPaths"))
        self.assertIsNone(second.backup_path)
        self.assertEqual(self.reg.dump(), after_first)
        self.assertEqual(len(self.reg.write_log), writes_after_first)
        self.assertEqual(assoc.list_backups(backup_dir=self.backup_dir), backups_after_first)

    def test_include_pdf_false_skips_pdf_everywhere(self) -> None:
        result = assoc.register_file_types(
            self.exe, include_pdf=False, backend=self.reg, backup_dir=self.backup_dir
        )
        self.assert_ok(result)
        self.assertFalse(self.reg.key_exists(f"{CLASSES}\\XingTu.PDF"))
        self.assertIsNone(self.reg.get_value(f"{CLASSES}\\.pdf\\OpenWithProgids", "XingTu.PDF"))
        self.assertIsNone(self.reg.get_value(assoc.CAPABILITIES_KEY + r"\FileAssociations", ".pdf"))
        self.assertIsNone(self.reg.get_value(assoc.APPLICATIONS_KEY + r"\SupportedTypes", ".pdf"))
        # PDF legacy default is untouched.
        self.assertEqual(read_value(self.reg, f"{CLASSES}\\.pdf", ""), foreign_progid(".pdf"))
        # PSD/AI still registered.
        self.assertTrue(self.reg.key_exists(f"{CLASSES}\\XingTu.PSD"))
        self.assertTrue(self.reg.key_exists(f"{CLASSES}\\XingTu.AI"))
        self.assertTrue(self.reg.key_exists(f"{CLASSES}\\XingTu.Image"))

        status_no_pdf = assoc.get_status(
            self.exe, include_pdf=False, backend=self.reg, effective_progid=self.effective
        )
        self.assertTrue(status_no_pdf.registered)
        self.assertNotIn(".pdf", status_no_pdf.extensions)
        status_all = assoc.get_status(
            self.exe, include_pdf=True, backend=self.reg, effective_progid=self.effective
        )
        self.assertFalse(status_all.registered)  # PDF registration missing
        self.assertIn(".pdf", status_all.extensions)

    def test_register_in_source_mode_uses_pythonw_and_skips_app_paths(self) -> None:
        script = self.tmp / "run_xingtu.py"
        script.write_text("# fake entry\n", encoding="utf-8")
        target = assoc.resolve_launch_target(script)
        result = assoc.register_file_types(
            script, backend=self.reg, backup_dir=self.backup_dir
        )
        self.assert_ok(result)
        self.assertIn("Applications", result.applied)
        self.assertNotIn("AppPaths", result.applied)
        self.assertTrue(any("AppPaths" in token for token in result.skipped))
        self.assertEqual(
            read_value(self.reg, f"{CLASSES}\\XingTu.Image\\shell\\open\\command", ""),
            target.command,
        )
        self.assertEqual(
            read_value(self.reg, assoc.APPLICATIONS_KEY + r"\shell\open\command", ""),
            target.command,
        )
        self.assertEqual(
            read_value(self.reg, f"{CLASSES}\\XingTu.Image\\DefaultIcon", ""), target.icon
        )
        self.assertFalse(self.reg.key_exists(APP_PATHS))
        status = assoc.get_status(
            script, backend=self.reg, effective_progid=self.effective
        )
        self.assertTrue(status.registered)
        self.assertTrue(status.exe_matches)
        self.assertEqual(status.exe_path, target.script_path)

    def test_register_backup_failure_aborts_before_any_write(self) -> None:
        blocker = self.tmp / "blocker"
        blocker.write_text("not a directory", encoding="utf-8")
        bad_backup_dir = blocker / "associations"
        result = assoc.register_file_types(
            self.exe, backend=self.reg, backup_dir=bad_backup_dir
        )
        self.assertFalse(result.success)
        self.assertFalse(result.needs_user_confirmation)
        self.assertEqual(result.error, "backup_failed")
        self.assertIn("备份", result.message)
        self.assertEqual(self.reg.write_log, [])
        self.assertFalse(self.reg.key_exists(f"{CLASSES}\\XingTu.Image"))

    def test_register_permission_denied_is_reported_honestly(self) -> None:
        self.reg.deny_write = True
        result = assoc.register_file_types(
            self.exe, backend=self.reg, backup_dir=self.backup_dir
        )
        self.assertFalse(result.success)
        self.assertFalse(result.needs_user_confirmation)
        self.assertEqual(result.error, "permission_denied")
        self.assertIn("HKCU", result.message)
        self.assertEqual(result.applied, ())
        self.assertEqual(self.reg.write_log, [])

    def test_register_missing_exe_returns_target_error(self) -> None:
        result = assoc.register_file_types(self.tmp / "nope.exe", backend=self.reg)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "target_not_found")
        self.assertEqual(self.reg.write_log, [])

    def test_register_does_not_destroy_other_openwith_values(self) -> None:
        self.reg.set_value(f"{CLASSES}\\.jpg\\OpenWithProgids", "Other.Second", "", 1)
        self.reg.set_value(f"{CLASSES}\\.jpg\\OpenWithProgids", "Other.Third", "", 1)
        self.reg.write_log.clear()
        self.assert_ok(assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir))
        for name in ("Other.Viewer.jpg", "Other.Second", "Other.Third", "XingTu.Image"):
            self.assertIsNotNone(self.reg.get_value(f"{CLASSES}\\.jpg\\OpenWithProgids", name), name)


# ---------------------------------------------------------------------------
# set_default_viewer
# ---------------------------------------------------------------------------


class SetDefaultTests(AssocTestCase):
    def test_without_user_choice_legacy_default_makes_it_effective(self) -> None:
        result = assoc.set_default_viewer(
            self.exe,
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        self.assert_ok(result)
        self.assertFalse(result.needs_user_confirmation)
        self.assertEqual(result.pending_extensions, ())
        self.assertIsNotNone(result.backup_path)
        self.assertTrue(Path(result.backup_path).is_file())
        self.assertTrue(self.state_path.is_file())
        self.assertTrue(any(token.startswith("legacy-default:") for token in result.applied))

        for ext in assoc.ALL_EXTENSIONS:
            self.assertEqual(read_value(self.reg, f"{CLASSES}\\{ext}", ""), assoc.EXTENSION_PROGIDS[ext])
            self.assertEqual(self.effective(ext), assoc.EXTENSION_PROGIDS[ext])

        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=self.effective
        )
        self.assertTrue(status.registered)
        self.assertTrue(status.exe_matches)
        self.assertTrue(status.all_default)
        self.assertEqual(status.pending_extensions, ())
        self.assertEqual(status.default_extensions, assoc.ALL_EXTENSIONS)

        # State recorded the originals for precise unregister/restore.
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        for ext in assoc.ALL_EXTENSIONS:
            entry = state["legacy_defaults"][ext]
            self.assertEqual(entry["previous"], foreign_progid(ext))
            self.assertEqual(entry["progid"], assoc.EXTENSION_PROGIDS[ext])
        self.assert_no_foreign_writes()

    def test_with_user_choice_returns_needs_user_confirmation(self) -> None:
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        result = assoc.set_default_viewer(
            self.exe,
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        self.assertFalse(result.success)
        self.assertTrue(result.needs_user_confirmation)
        self.assertIsNone(result.error)
        self.assertEqual(result.pending_extensions, assoc.ALL_EXTENSIONS)
        self.assertIn("默认应用", result.message)
        self.assertIn("用户选择", result.message)
        self.assertIsNotNone(result.backup_path)
        self.assertTrue(self.state_path.is_file())

        # Registration + legacy defaults were written, but effective defaults are still foreign.
        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=self.effective
        )
        self.assertTrue(status.registered)
        self.assertTrue(status.exe_matches)
        self.assertFalse(status.all_default)
        self.assertEqual(status.pending_extensions, assoc.ALL_EXTENSIONS)
        for ext in assoc.ALL_EXTENSIONS:
            item = status.extensions[ext]
            self.assertFalse(item.is_default)
            self.assertEqual(item.legacy_default, assoc.EXTENSION_PROGIDS[ext])
            self.assertEqual(item.user_choice_latest_progid, foreign_progid(ext))
            self.assertEqual(item.user_choice_progid, foreign_progid(ext))
            self.assertEqual(item.effective_progid, foreign_progid(ext))

        # Protected keys untouched.
        self.assert_no_foreign_writes()
        self.assertEqual(
            read_value(self.reg, f"{FILE_EXTS}\\.jpg\\UserChoiceLatest\\ProgId", "ProgId"),
            foreign_progid(".jpg"),
        )

    def test_mixed_user_choice_only_blocks_the_protected_extensions(self) -> None:
        blocked = (".jpg", ".png", ".pdf")
        add_user_choice(self.reg, blocked, latest=True)
        result = assoc.set_default_viewer(
            self.exe,
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        self.assertFalse(result.success)
        self.assertTrue(result.needs_user_confirmation)
        self.assertEqual(result.pending_extensions, blocked)
        self.assertIn(".jpg", result.message)
        self.assertIn("3 种", result.message)
        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=self.effective
        )
        self.assertEqual(status.pending_extensions, blocked)
        for ext in assoc.ALL_EXTENSIONS:
            self.assertEqual(
                status.extensions[ext].is_default, ext not in blocked, ext
            )
            self.assertEqual(
                read_value(self.reg, f"{CLASSES}\\{ext}", ""),
                assoc.EXTENSION_PROGIDS[ext],
                ext,
            )

    def test_user_confirmation_then_status_shows_all_default(self) -> None:
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        result = assoc.set_default_viewer(
            self.exe,
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        self.assertTrue(result.needs_user_confirmation)

        # Simulate the user choosing 星图 for every type in Settings.
        for ext in assoc.ALL_EXTENSIONS:
            self.reg.set_value(
                f"{FILE_EXTS}\\{ext}\\UserChoiceLatest\\ProgId",
                "ProgId",
                assoc.EXTENSION_PROGIDS[ext],
                1,
            )
        before = self.reg.dump()
        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=self.effective
        )
        self.assertTrue(status.all_default)
        self.assertEqual(status.pending_extensions, ())
        self.assertTrue(status.registered)
        self.assertEqual(self.reg.dump(), before)  # status is read-only

    def test_open_settings_flag_only_invoked_when_confirmation_needed(self) -> None:
        add_user_choice(self.reg, (".jpg", ".png"), latest=True)
        with mock.patch.object(
            assoc, "open_default_apps_settings", return_value=True
        ) as opener:
            result = assoc.set_default_viewer(
                self.exe,
                backend=self.reg,
                backup_dir=self.backup_dir,
                state_path=self.state_path,
                effective_progid=self.effective,
                open_settings=True,
            )
        self.assertTrue(result.needs_user_confirmation)
        opener.assert_called_once_with()
        self.assertIn("已打开", result.message)

        # Without pending extensions the settings page is not opened.
        self.reg2 = MemoryRegistry()
        seed_world(self.reg2)
        with mock.patch.object(
            assoc, "open_default_apps_settings", return_value=True
        ) as opener2:
            result2 = assoc.set_default_viewer(
                self.exe,
                backend=self.reg2,
                backup_dir=self.tmp / "backup2",
                state_path=self.tmp / "backup2" / "state.json",
                effective_progid=effective_from_registry(self.reg2),
                open_settings=True,
            )
        self.assertTrue(result2.success)
        opener2.assert_not_called()

    def test_open_settings_failure_is_mentioned(self) -> None:
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        with mock.patch.object(assoc, "open_default_apps_settings", return_value=False):
            result = assoc.set_default_viewer(
                self.exe,
                backend=self.reg,
                backup_dir=self.backup_dir,
                state_path=self.state_path,
                effective_progid=self.effective,
                open_settings=True,
            )
        self.assertTrue(result.needs_user_confirmation)
        self.assertIn("未能自动打开", result.message)

    def test_default_does_not_open_settings(self) -> None:
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        with mock.patch.object(assoc, "open_default_apps_settings") as opener:
            assoc.set_default_viewer(
                self.exe,
                backend=self.reg,
                backup_dir=self.backup_dir,
                state_path=self.state_path,
                effective_progid=self.effective,
            )
        opener.assert_not_called()

    def test_backup_failure_aborts_before_any_write(self) -> None:
        blocker = self.tmp / "blocker"
        blocker.write_text("not a directory", encoding="utf-8")
        before = self.reg.dump()
        result = assoc.set_default_viewer(
            self.exe,
            backend=self.reg,
            backup_dir=blocker / "associations",
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        self.assertFalse(result.success)
        self.assertFalse(result.needs_user_confirmation)
        self.assertEqual(result.error, "backup_failed")
        self.assertIn("备份", result.message)
        self.assertEqual(self.reg.write_log, [])
        self.assertEqual(self.reg.dump(), before)
        self.assertFalse(self.state_path.exists())

    def test_permission_denied_is_reported_and_not_success(self) -> None:
        self.reg.deny_write = True
        result = assoc.set_default_viewer(
            self.exe,
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        self.assertFalse(result.success)
        self.assertFalse(result.needs_user_confirmation)
        self.assertEqual(result.error, "permission_denied")
        self.assertIn("HKCU", result.message)
        self.assertEqual(self.reg.write_log, [])

    def test_idempotent_and_keeps_original_previous_value(self) -> None:
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        kwargs = dict(
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        first = assoc.set_default_viewer(self.exe, **kwargs)
        self.assertTrue(first.needs_user_confirmation)
        writes_after_first = len(self.reg.write_log)
        state_after_first = json.loads(self.state_path.read_text(encoding="utf-8"))
        backups_after_first = len(assoc.list_backups(backup_dir=self.backup_dir))

        second = assoc.set_default_viewer(self.exe, **kwargs)
        self.assertFalse(second.success)
        self.assertTrue(second.needs_user_confirmation)
        self.assertEqual(second.pending_extensions, assoc.ALL_EXTENSIONS)
        # No registry writes on the second call (registration is current, legacy defaults already ours).
        self.assertEqual(len(self.reg.write_log), writes_after_first)
        self.assertEqual(second.applied, ())
        self.assert_ok_skipped_has_legacy(second)
        # Original previous values are preserved, not overwritten with our own ProgID.
        state_after_second = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(state_after_first, state_after_second)
        for ext in assoc.ALL_EXTENSIONS:
            self.assertEqual(state_after_second["legacy_defaults"][ext]["previous"], foreign_progid(ext))
        self.assertGreaterEqual(len(assoc.list_backups(backup_dir=self.backup_dir)), backups_after_first + 1)

    def assert_ok_skipped_has_legacy(self, result: assoc.AssociationResult) -> None:
        self.assertTrue(any(token.startswith("legacy-default:") for token in result.skipped), result.skipped)

    def test_previous_value_is_updated_if_legacy_default_changed_between_calls(self) -> None:
        kwargs = dict(
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        self.assertTrue(assoc.set_default_viewer(self.exe, **kwargs).needs_user_confirmation)
        # User (or another app) changes the legacy default without touching the protected UserChoice.
        self.reg.set_value(f"{CLASSES}\\.jpg", "", "Other.New.Jpg", 1)
        self.reg.write_log.clear()
        self.assertTrue(assoc.set_default_viewer(self.exe, **kwargs).needs_user_confirmation)
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(state["legacy_defaults"][".jpg"]["previous"], "Other.New.Jpg")
        self.assertEqual(read_value(self.reg, f"{CLASSES}\\.jpg", ""), "XingTu.Image")
        # And unregister later restores the *new* previous value, not the stale one.
        self.assert_ok(assoc.unregister_file_types(backend=self.reg, state_path=self.state_path))
        self.assertEqual(read_value(self.reg, f"{CLASSES}\\.jpg", ""), "Other.New.Jpg")


# ---------------------------------------------------------------------------
# get_status
# ---------------------------------------------------------------------------


class StatusTests(AssocTestCase):
    def test_initial_foreign_status(self) -> None:
        add_user_choice(self.reg, (".png", ".psd"), latest=True)
        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=self.effective
        )
        self.assertFalse(status.registered)
        self.assertFalse(status.exe_matches)
        self.assertFalse(status.all_default)
        self.assertEqual(status.pending_extensions, assoc.ALL_EXTENSIONS)
        self.assertEqual(set(status.extensions), set(assoc.ALL_EXTENSIONS))
        for ext in assoc.ALL_EXTENSIONS:
            item = status.extensions[ext]
            self.assertFalse(item.is_default)
            self.assertFalse(item.registered)
            self.assertEqual(item.progid, assoc.EXTENSION_PROGIDS[ext])
            self.assertEqual(item.legacy_default, foreign_progid(ext))
            self.assertEqual(item.effective_progid, foreign_progid(ext))
        png = status.extensions[".png"]
        self.assertEqual(png.user_choice_latest_progid, foreign_progid(".png"))
        self.assertEqual(png.user_choice_progid, foreign_progid(".png"))
        self.assertIsNone(status.extensions[".jpg"].user_choice_latest_progid)

    def test_after_register_only_registered_but_not_default(self) -> None:
        self.assert_ok(assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir))
        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=self.effective
        )
        self.assertTrue(status.registered)
        self.assertTrue(status.exe_matches)
        self.assertFalse(status.all_default)
        self.assertEqual(status.pending_extensions, assoc.ALL_EXTENSIONS)
        for ext in assoc.ALL_EXTENSIONS:
            item = status.extensions[ext]
            self.assertTrue(item.registered)
            self.assertFalse(item.is_default)

    def test_status_does_not_write(self) -> None:
        writes = len(self.reg.write_log)
        assoc.get_status(self.exe, backend=self.reg, effective_progid=self.effective)
        self.assertEqual(len(self.reg.write_log), writes)

    def test_exe_mismatch_flags_registered_false_but_structure_true(self) -> None:
        self.assert_ok(assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir))
        other = self.tmp / "OtherInstall" / "XingTu.exe"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"MZ")
        other_status = assoc.get_status(other, backend=self.reg, effective_progid=self.effective)
        self.assertFalse(other_status.registered)
        self.assertFalse(other_status.exe_matches)
        self.assertFalse(other_status.all_default)
        self.assertTrue(all(item.registered for item in other_status.extensions.values()))

        own_status = assoc.get_status(self.exe, backend=self.reg, effective_progid=self.effective)
        self.assertTrue(own_status.registered)
        self.assertTrue(own_status.exe_matches)

    def test_missing_explicit_exe_does_not_claim_registered(self) -> None:
        self.assert_ok(assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir))
        status = assoc.get_status(
            self.tmp / "gone.exe", backend=self.reg, effective_progid=self.effective
        )
        self.assertFalse(status.registered)
        self.assertFalse(status.exe_matches)
        self.assertIsNone(status.exe_path)
        self.assertIsNone(status.target_command)

    def test_registry_fallback_when_shell_query_returns_none(self) -> None:
        # No UserChoice → fallback uses legacy default.
        assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=lambda ext: None
        )
        self.assertEqual(status.pending_extensions, assoc.ALL_EXTENSIONS)

        # UserChoiceLatest wins over legacy default and over legacy UserChoice.
        self.reg.set_value(f"{CLASSES}\\.jpg", "", "XingTu.Image", 1)  # legacy would be ours...
        self.reg.set_value(f"{FILE_EXTS}\\.jpg\\UserChoice", "ProgId", "Other.Legacy", 1)
        self.reg.set_value(f"{FILE_EXTS}\\.jpg\\UserChoiceLatest\\ProgId", "ProgId", "Other.Latest", 1)
        self.reg.set_value(f"{FILE_EXTS}\\.png\\UserChoiceLatest\\ProgId", "ProgId", "XingTu.Image", 1)
        self.reg.set_value(f"{CLASSES}\\.png", "", "XingTu.Image", 1)
        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=lambda ext: None
        )
        self.assertEqual(status.extensions[".jpg"].effective_progid, "Other.Latest")
        self.assertFalse(status.extensions[".jpg"].is_default)
        self.assertEqual(status.extensions[".png"].effective_progid, "XingTu.Image")
        self.assertTrue(status.extensions[".png"].is_default)

    def test_unknown_shell_answer_is_not_treated_as_default(self) -> None:
        assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        # Simulate a broken UserChoice pointing at a missing ProgID (shell says "Unknown").
        self.reg.set_value(f"{FILE_EXTS}\\.ai\\UserChoice", "ProgId", "Missing.Progid", 1)
        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=lambda ext: "Unknown" if ext == ".ai" else "Other.App"
        )
        # "Unknown" is treated as no effective default → registry fallback sees the stale UserChoice.
        self.assertFalse(status.extensions[".ai"].is_default)
        self.assertEqual(status.extensions[".ai"].effective_progid, "Missing.Progid")

    def test_status_properties(self) -> None:
        status = assoc.get_status(self.exe, backend=self.reg, effective_progid=self.effective)
        self.assertEqual(status.default_extensions, ())
        self.assertEqual(status.pending_extensions, assoc.ALL_EXTENSIONS)
        self.assertFalse(status.all_default)
        empty = assoc.AssociationStatus()
        self.assertFalse(empty.all_default)
        self.assertEqual(empty.pending_extensions, ())
        self.assertEqual(empty.default_extensions, ())


# ---------------------------------------------------------------------------
# Backup / restore
# ---------------------------------------------------------------------------


class BackupRestoreTests(AssocTestCase):
    def test_backup_is_read_only_and_roundtrips_full_state(self) -> None:
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        baseline = self.reg.dump()
        writes = len(self.reg.write_log)

        backup = assoc.backup_associations(
            self.exe, backend=self.reg, backup_dir=self.backup_dir, label="unit"
        )
        self.assertTrue(backup.is_file())
        self.assertEqual(len(self.reg.write_log), writes)
        self.assertEqual(self.reg.dump(), baseline)
        payload = json.loads(backup.read_text(encoding="utf-8"))
        self.assertEqual(payload["format"], assoc.BACKUP_FORMAT)
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["label"], "unit")
        self.assertEqual(payload["extensions"], list(assoc.ALL_EXTENSIONS))
        self.assertEqual(payload["observed"][".jpg"]["user_choice_latest_progid"], foreign_progid(".jpg"))
        self.assertIn("trees", payload)
        self.assertIn("values", payload)
        tree_paths = [item["path"] for item in payload["trees"]]
        self.assertIn(r"Software\Classes\XingTu.Image", tree_paths)
        self.assertIn(r"Software\Classes\Applications\XingTu.exe", tree_paths)
        self.assertIn(r"Software\XingTu", tree_paths)
        self.assertIn(APP_PATHS, tree_paths)
        self.assertTrue(any(entry["path"] == r"Software\Classes\.jpg" and entry["name"] == "" for entry in payload["values"]))

        # Modify everything the module can modify.
        self.assertTrue(
            assoc.set_default_viewer(
                self.exe,
                backend=self.reg,
                backup_dir=self.tmp / "set-default-backups",
                state_path=self.tmp / "set-default-backups" / "state.json",
                effective_progid=self.effective,
            ).needs_user_confirmation
        )
        self.assertNotEqual(self.reg.dump(), baseline)
        write_before_restore = len(self.reg.write_log)

        result = assoc.restore_associations(backup, backend=self.reg)
        self.assert_ok(result)
        self.assertEqual(self.reg.dump(), baseline)
        self.assertGreater(len(self.reg.write_log), write_before_restore)

        ok, problems = assoc.verify_backup(backup, backend=self.reg)
        self.assertTrue(ok, problems)
        self.assertEqual(problems, [])
        # UserChoice never changed throughout.
        self.assertEqual(
            read_value(self.reg, f"{FILE_EXTS}\\.jpg\\UserChoiceLatest\\ProgId", "ProgId"),
            foreign_progid(".jpg"),
        )

    def test_restore_exact_even_when_ext_keys_did_not_exist(self) -> None:
        # Fresh world with only .jpg present; all other extension keys are absent.
        reg = MemoryRegistry()
        reg.set_value(f"{CLASSES}\\.jpg", "", "Other.Old", 1)
        reg.set_value(f"{CLASSES}\\.jpg\\OpenWithProgids", "Other.Old", "", 1)
        reg.set_value(f"{FILE_EXTS}\\.jpg\\UserChoice", "ProgId", "Other.Old", 1)
        baseline = reg.dump()
        reg.write_log.clear()
        backup = assoc.backup_associations(
            self.exe, backend=reg, backup_dir=self.tmp / "b", label="sparse"
        )
        self.assertTrue(
            assoc.set_default_viewer(
                self.exe,
                backend=reg,
                backup_dir=self.tmp / "b",
                state_path=self.tmp / "b" / "state.json",
                effective_progid=effective_from_registry(reg),
            ).needs_user_confirmation
        )
        self.assertEqual(
            read_value(reg, f"{CLASSES}\\.jpeg", ""), "XingTu.Image"
        )  # legacy default written for a brand new key
        result = assoc.restore_associations(backup, backend=reg)
        self.assert_ok(result)
        self.assertEqual(reg.dump(), baseline)
        ok, problems = assoc.verify_backup(backup, backend=reg)
        self.assertTrue(ok, problems)

    def test_restore_without_any_prior_xingtu_keys(self) -> None:
        fresh = MemoryRegistry()
        fresh.set_value(r"Software\Classes\.txt", "", "txtfile", 1)
        fresh.set_value(f"{FILE_EXTS}\\.txt\\UserChoice", "ProgId", "txtfile", 1)
        baseline = fresh.dump()
        fresh.write_log.clear()
        backup = assoc.backup_associations(self.exe, backend=fresh, backup_dir=self.tmp / "fresh", label="empty")
        self.assert_ok(assoc.register_file_types(self.exe, backend=fresh, backup_dir=self.tmp / "fresh"))
        self.assert_ok(assoc.set_default_viewer(
            self.exe, backend=fresh, backup_dir=self.tmp / "fresh",
            state_path=self.tmp / "fresh" / "state.json",
            effective_progid=effective_from_registry(fresh),
        ))
        self.assert_ok(assoc.restore_associations(backup, backend=fresh))
        self.assertEqual(fresh.dump(), baseline)
        ok, problems = assoc.verify_backup(backup, backend=fresh)
        self.assertTrue(ok, problems)

    def test_verify_backup_reports_differences(self) -> None:
        backup = assoc.backup_associations(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        ok, problems = assoc.verify_backup(backup, backend=self.reg)
        self.assertTrue(ok, problems)
        self.reg.set_value(f"{CLASSES}\\.jpg", "", "Other.Changed", 1)
        ok, problems = assoc.verify_backup(backup, backend=self.reg)
        self.assertFalse(ok)
        self.assertTrue(any(".jpg" in problem for problem in problems), problems)

    def test_invalid_backup_files_are_rejected(self) -> None:
        bad = self.tmp / "not-a-backup.json"
        bad.write_text("not json at all", encoding="utf-8")
        result = assoc.restore_associations(bad, backend=self.reg)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "backup_invalid")
        self.assertIn("备份", result.message)

        wrong_format = self.tmp / "wrong-format.json"
        wrong_format.write_text(json.dumps({"format": "other", "version": 1}), encoding="utf-8")
        result = assoc.restore_associations(wrong_format, backend=self.reg)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "backup_invalid")

        wrong_version = self.tmp / "wrong-version.json"
        wrong_version.write_text(
            json.dumps({"format": assoc.BACKUP_FORMAT, "version": 999, "trees": [], "values": []}),
            encoding="utf-8",
        )
        result = assoc.restore_associations(wrong_version, backend=self.reg)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "backup_invalid")

        result = assoc.restore_associations(self.tmp / "does-not-exist.json", backend=self.reg)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "backup_invalid")

        ok, problems = assoc.verify_backup(bad, backend=self.reg)
        self.assertFalse(ok)
        self.assertTrue(problems)

    def test_restore_permission_denied(self) -> None:
        backup = assoc.backup_associations(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        self.reg.deny_write = True
        result = assoc.restore_associations(backup, backend=self.reg)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "permission_denied")

    def test_list_backups_returns_sorted_files(self) -> None:
        b1 = assoc.backup_associations(self.exe, backend=self.reg, backup_dir=self.backup_dir, label="one")
        b2 = assoc.backup_associations(self.exe, backend=self.reg, backup_dir=self.backup_dir, label="two")
        listed = assoc.list_backups(backup_dir=self.backup_dir)
        self.assertEqual(listed, sorted(listed))
        self.assertIn(b1, listed)
        self.assertIn(b2, listed)
        self.assertEqual(assoc.list_backups(backup_dir=self.tmp / "missing-dir"), [])

    def test_backup_label_is_sanitised(self) -> None:
        backup = assoc.backup_associations(
            self.exe, backend=self.reg, backup_dir=self.backup_dir, label="weird label/../x"
        )
        self.assertEqual(backup.parent, self.backup_dir)
        self.assertNotIn("..", backup.name)
        self.assertNotIn("/", backup.name)


# ---------------------------------------------------------------------------
# Unregister
# ---------------------------------------------------------------------------


class UnregisterTests(AssocTestCase):
    def test_unregister_roundtrip_removes_only_ours_and_restores_legacy(self) -> None:
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        baseline = self.reg.dump()
        self.assert_ok(assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir))
        result = assoc.set_default_viewer(
            self.exe,
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        self.assertTrue(result.needs_user_confirmation)
        self.assertNotEqual(self.reg.dump(), baseline)

        result = assoc.unregister_file_types(backend=self.reg, state_path=self.state_path)
        self.assert_ok(result)
        self.assertEqual(self.reg.dump(), baseline)
        self.assertEqual(result.pending_extensions, ())
        self.assertFalse(self.reg.key_exists(f"{CLASSES}\\XingTu.Image"))
        self.assertFalse(self.reg.key_exists(f"{CLASSES}\\XingTu.PSD"))
        self.assertFalse(self.reg.key_exists(f"{CLASSES}\\XingTu.AI"))
        self.assertFalse(self.reg.key_exists(f"{CLASSES}\\XingTu.PDF"))
        self.assertFalse(self.reg.key_exists(assoc.APPLICATIONS_KEY))
        self.assertFalse(self.reg.key_exists(APP_PATHS))
        self.assertFalse(self.reg.key_exists(r"Software\XingTu"))
        self.assertIsNone(self.reg.get_value(REGAPPS, assoc.APP_ID))
        self.assertEqual(read_value(self.reg, REGAPPS, "OtherApp"), r"Software\OtherApp\Capabilities")

        # Foreign OpenWithProgids values and defaults still there; our values gone.
        for ext in assoc.ALL_EXTENSIONS:
            self.assertIsNotNone(
                self.reg.get_value(f"{CLASSES}\\{ext}\\OpenWithProgids", foreign_progid(ext)), ext
            )
            self.assertIsNone(
                self.reg.get_value(f"{CLASSES}\\{ext}\\OpenWithProgids", assoc.EXTENSION_PROGIDS[ext]), ext
            )
            self.assertEqual(read_value(self.reg, f"{CLASSES}\\{ext}", ""), foreign_progid(ext), ext)
            # UserChoice untouched, too.
            self.assertEqual(self.effective(ext), foreign_progid(ext), ext)

        self.assert_no_foreign_writes()
        status = assoc.get_status(self.exe, backend=self.reg, effective_progid=self.effective)
        self.assertFalse(status.registered)
        self.assertFalse(status.exe_matches)

    def test_unregister_is_idempotent(self) -> None:
        assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        assoc.set_default_viewer(
            self.exe, backend=self.reg, backup_dir=self.backup_dir,
            state_path=self.state_path, effective_progid=self.effective,
        )
        first = assoc.unregister_file_types(backend=self.reg, state_path=self.state_path)
        self.assert_ok(first)
        self.assertTrue(first.applied)
        after_first = self.reg.dump()
        writes = len(self.reg.write_log)
        second = assoc.unregister_file_types(backend=self.reg, state_path=self.state_path)
        self.assert_ok(second)
        self.assertEqual(second.applied, ())
        self.assertEqual(self.reg.dump(), after_first)
        self.assertEqual(len(self.reg.write_log), writes)

    def test_unregister_never_touches_user_choice_pointing_at_xingtu(self) -> None:
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        assoc.set_default_viewer(
            self.exe, backend=self.reg, backup_dir=self.backup_dir,
            state_path=self.state_path, effective_progid=self.effective,
        )
        # Simulate the user confirming 星图 in Settings.
        for ext in assoc.ALL_EXTENSIONS:
            self.reg.set_value(
                f"{FILE_EXTS}\\{ext}\\UserChoiceLatest\\ProgId", "ProgId",
                assoc.EXTENSION_PROGIDS[ext], 1,
            )
        self.reg.write_log.clear()  # the test itself just simulated the user's choice
        uc_before = {
            ext: (
                self.reg.get_value(f"{FILE_EXTS}\\{ext}\\UserChoice", "ProgId"),
                self.reg.get_value(f"{FILE_EXTS}\\{ext}\\UserChoiceLatest\\ProgId", "ProgId"),
                self.reg.get_value(f"{FILE_EXTS}\\{ext}\\UserChoiceLatest", "Hash"),
            )
            for ext in assoc.ALL_EXTENSIONS
        }
        result = assoc.unregister_file_types(backend=self.reg, state_path=self.state_path)
        self.assert_ok(result)
        for ext in assoc.ALL_EXTENSIONS:
            uc_after = (
                self.reg.get_value(f"{FILE_EXTS}\\{ext}\\UserChoice", "ProgId"),
                self.reg.get_value(f"{FILE_EXTS}\\{ext}\\UserChoiceLatest\\ProgId", "ProgId"),
                self.reg.get_value(f"{FILE_EXTS}\\{ext}\\UserChoiceLatest", "Hash"),
            )
            self.assertEqual(uc_after, uc_before[ext], ext)
        self.assertIn("用户选择", result.message)
        self.assertIn("默认应用", result.message)
        self.assertIn("UserChoice（系统保护，不改动）", result.skipped)
        # Our own keys and legacy defaults are gone though.
        self.assertFalse(self.reg.key_exists(f"{CLASSES}\\XingTu.Image"))
        self.assertEqual(read_value(self.reg, f"{CLASSES}\\.jpg", ""), foreign_progid(".jpg"))
        self.assert_no_foreign_writes()

    def test_unregister_does_not_overwrite_legacy_changed_by_user(self) -> None:
        add_user_choice(self.reg, assoc.ALL_EXTENSIONS, latest=True)
        assoc.set_default_viewer(
            self.exe, backend=self.reg, backup_dir=self.backup_dir,
            state_path=self.state_path, effective_progid=self.effective,
        )
        self.reg.set_value(f"{CLASSES}\\.jpg", "", "Other.Custom.Viewer", 1)
        result = assoc.unregister_file_types(backend=self.reg, state_path=self.state_path)
        self.assert_ok(result)
        self.assertEqual(read_value(self.reg, f"{CLASSES}\\.jpg", ""), "Other.Custom.Viewer")
        for ext in assoc.ALL_EXTENSIONS:
            if ext != ".jpg":
                self.assertEqual(read_value(self.reg, f"{CLASSES}\\{ext}", ""), foreign_progid(ext), ext)

    def test_unregister_without_state_deletes_our_legacy_value(self) -> None:
        self.reg.set_value(f"{CLASSES}\\.jpg", "", "XingTu.Image", 1)
        self.reg.set_value(f"{CLASSES}\\.png", "", "Other.Keep", 1)
        missing_state = self.tmp / "no-such-state.json"
        result = assoc.unregister_file_types(backend=self.reg, state_path=missing_state)
        self.assert_ok(result)
        self.assertIsNone(self.reg.get_value(f"{CLASSES}\\.jpg", ""))
        self.assertEqual(read_value(self.reg, f"{CLASSES}\\.png", ""), "Other.Keep")

    def test_unregister_can_keep_legacy_defaults_on_request(self) -> None:
        assoc.set_default_viewer(
            self.exe, backend=self.reg, backup_dir=self.backup_dir,
            state_path=self.state_path, effective_progid=self.effective,
        )
        result = assoc.unregister_file_types(
            backend=self.reg, state_path=self.state_path, restore_defaults=False
        )
        self.assert_ok(result)
        self.assertEqual(read_value(self.reg, f"{CLASSES}\\.jpg", ""), "XingTu.Image")
        self.assertFalse(self.reg.key_exists(f"{CLASSES}\\XingTu.Image"))
        self.assertTrue(any("legacy-defaults" in token for token in result.skipped))
        # A follow-up unregister with restore_defaults=True can still restore from state.
        result2 = assoc.unregister_file_types(backend=self.reg, state_path=self.state_path)
        self.assert_ok(result2)
        self.assertEqual(read_value(self.reg, f"{CLASSES}\\.jpg", ""), foreign_progid(".jpg"))

    def test_unregister_keeps_foreign_registered_applications_value(self) -> None:
        assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        self.reg.set_value(REGAPPS, assoc.APP_ID, r"Software\Other\Capabilities", 1)
        result = assoc.unregister_file_types(backend=self.reg, state_path=self.state_path)
        self.assert_ok(result)
        self.assertEqual(read_value(self.reg, REGAPPS, assoc.APP_ID), r"Software\Other\Capabilities")
        self.assertTrue(any("RegisteredApplications" in token for token in result.skipped))

    def test_unregister_permission_denied(self) -> None:
        assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        self.reg.deny_write = True
        result = assoc.unregister_file_types(backend=self.reg, state_path=self.state_path)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "permission_denied")
        self.assertFalse(result.needs_user_confirmation)

    def test_unregister_keeps_pre_existing_other_subkeys_under_software_xingtu(self) -> None:
        self.reg.set_value(r"Software\XingTu\OtherFeature", "kept", "1", 1)
        baseline_other = self.reg.values_at(r"Software\XingTu\OtherFeature")
        assoc.register_file_types(self.exe, backend=self.reg, backup_dir=self.backup_dir)
        self.assert_ok(assoc.unregister_file_types(backend=self.reg, state_path=self.state_path))
        self.assertFalse(self.reg.key_exists(assoc.CAPABILITIES_KEY))
        self.assertEqual(self.reg.values_at(r"Software\XingTu\OtherFeature"), baseline_other)


# ---------------------------------------------------------------------------
# open_default_apps_settings (documented ms-settings URI)
# ---------------------------------------------------------------------------


class OpenSettingsTests(unittest.TestCase):
    def test_uses_documented_per_user_app_page(self) -> None:
        with mock.patch.object(assoc.os, "startfile", create=True) as startfile:
            self.assertTrue(assoc.open_default_apps_settings())
        startfile.assert_called_once_with("ms-settings:defaultapps?registeredAppUser=XingTu")

    def test_ext_argument_still_opens_the_app_page(self) -> None:
        with mock.patch.object(assoc.os, "startfile", create=True) as startfile:
            self.assertTrue(assoc.open_default_apps_settings(".jpg"))
        startfile.assert_called_once_with("ms-settings:defaultapps?registeredAppUser=XingTu")

    def test_falls_back_to_general_default_apps_page(self) -> None:
        calls = []

        def fake_startfile(uri):
            calls.append(uri)
            if len(calls) == 1:
                raise OSError("deep link not supported")

        with mock.patch.object(assoc.os, "startfile", create=True, side_effect=fake_startfile):
            self.assertTrue(assoc.open_default_apps_settings())
        self.assertEqual(
            calls,
            [
                "ms-settings:defaultapps?registeredAppUser=XingTu",
                "ms-settings:defaultapps",
            ],
        )

    def test_returns_false_when_both_uris_fail(self) -> None:
        with mock.patch.object(assoc.os, "startfile", create=True, side_effect=OSError("nope")) as startfile:
            self.assertFalse(assoc.open_default_apps_settings())
        self.assertEqual(startfile.call_count, 2)

    def test_non_windows_returns_false_without_starting_anything(self) -> None:
        with mock.patch.object(assoc.os, "name", "posix"), mock.patch.object(
            assoc.os, "startfile", create=True
        ) as startfile:
            self.assertFalse(assoc.open_default_apps_settings())
            startfile.assert_not_called()


class SubsetTests(AssocTestCase):
    """User-customised default format selection (settings dialog checkboxes)."""

    def test_register_only_selected_formats(self) -> None:
        subset = (".jpg", ".png", ".psd", ".pdf")
        result = assoc.register_file_types(
            self.exe,
            backend=self.reg,
            backup_dir=self.backup_dir,
            extensions=subset,
        )
        self.assert_ok(result)
        for ext in subset:
            self.assertIsNotNone(
                self.reg.get_value(f"{assoc.CAPABILITIES_KEY}\\FileAssociations", ext),
                ext,
            )
            self.assertIsNotNone(
                self.reg.get_value(f"{CLASSES}\\{ext}\\OpenWithProgids", assoc.EXTENSION_PROGIDS[ext]),
                ext,
            )
        for ext in (".webp", ".ai", ".ico"):
            self.assertIsNone(
                self.reg.get_value(f"{assoc.CAPABILITIES_KEY}\\FileAssociations", ext),
                ext,
            )
        self.assertTrue(assoc.get_status(self.exe, backend=self.reg, extensions=subset).registered)
        self.assertFalse(assoc.get_status(self.exe, backend=self.reg).registered)

    def test_unchecking_a_format_restores_its_previous_legacy_default(self) -> None:
        before = {
            ext: read_value(self.reg, f"{CLASSES}\\{ext}", "")
            for ext in assoc.ALL_EXTENSIONS
        }
        first = assoc.set_default_viewer(
            self.exe,
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
        )
        self.assert_ok(first)
        for ext in assoc.ALL_EXTENSIONS:
            self.assertEqual(
                read_value(self.reg, f"{CLASSES}\\{ext}", ""),
                assoc.EXTENSION_PROGIDS[ext],
            )

        subset = (".jpg", ".png", ".psd")
        second = assoc.set_default_viewer(
            self.exe,
            backend=self.reg,
            backup_dir=self.backup_dir,
            state_path=self.state_path,
            effective_progid=self.effective,
            extensions=subset,
        )
        self.assert_ok(second)
        for ext in subset:
            self.assertEqual(
                read_value(self.reg, f"{CLASSES}\\{ext}", ""),
                assoc.EXTENSION_PROGIDS[ext],
            )
        for ext in assoc.ALL_EXTENSIONS:
            if ext in subset:
                continue
            self.assertNotEqual(
                read_value(self.reg, f"{CLASSES}\\{ext}", ""),
                assoc.EXTENSION_PROGIDS[ext],
                ext,
            )
            self.assertEqual(
                read_value(self.reg, f"{CLASSES}\\{ext}", ""), before[ext], ext
            )
            self.assertIsNone(
                self.reg.get_value(f"{assoc.CAPABILITIES_KEY}\\FileAssociations", ext),
                ext,
            )
        status = assoc.get_status(
            self.exe, backend=self.reg, effective_progid=self.effective, extensions=subset
        )
        self.assertEqual(set(status.extensions), set(subset))
        self.assertTrue(status.registered)

    def test_empty_subset_is_rejected(self) -> None:
        result = assoc.set_default_viewer(
            self.exe, backend=self.reg, backup_dir=self.backup_dir, extensions=()
        )
        self.assertFalse(result.success)
        self.assertEqual(result.error, "no_extensions")
        self.assertEqual(self.reg.write_log, [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
