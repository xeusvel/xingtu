"""Tests for light/dark palettes and the settings dialog."""

from __future__ import annotations

import unittest
import uuid
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication

from xingtu import associations, config
from xingtu.settings import AppSettings, SettingsStore
from xingtu.ui import theme
from xingtu.ui.settings_dialog import SettingsDialog


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _fake_status() -> associations.AssociationStatus:
    extensions = {}
    for ext in (".jpg", ".png", ".psd", ".pdf"):
        extensions[ext] = associations.ExtensionStatus(
            ext=ext,
            progid=associations.progid_for_extension(ext),
            registered=False,
            is_default=False,
        )
    return associations.AssociationStatus(
        exe_path=None,
        target_command=None,
        registered=False,
        exe_matches=False,
        extensions=extensions,
    )


class ThemeTests(unittest.TestCase):
    def tearDown(self) -> None:
        theme.set_mode("light")

    def test_two_palettes_and_stylesheets_are_distinct(self) -> None:
        theme.set_mode("light")
        light_qss = theme.build_stylesheet()
        light_accent = theme.ACCENT
        light_bg = theme.BG
        self.assertFalse(theme.is_dark())

        theme.set_mode("dark")
        dark_qss = theme.build_stylesheet()
        self.assertTrue(theme.is_dark())
        self.assertNotEqual(theme.ACCENT, light_accent)
        self.assertNotEqual(theme.BG, light_bg)
        self.assertNotEqual(light_qss, dark_qss)
        self.assertNotIn("$", dark_qss)
        self.assertNotIn("_SOFT", dark_qss)
        self.assertIn(theme.ACCENT, dark_qss)
        self.assertIn("chevron_down_dark.png", dark_qss)
        self.assertIn("check_on_dark.png", dark_qss)

    def test_set_mode_is_forgiving(self) -> None:
        self.assertEqual(theme.set_mode("not-a-mode"), "light")
        self.assertFalse(theme.is_dark())


class SettingsDialogTests(unittest.TestCase):
    def setUp(self) -> None:
        self._app = _app()
        self._dir = Path(__file__).parent / f"_tmp_settings_{uuid.uuid4().hex[:10]}"
        self._dir.mkdir()
        self._env = mock.patch.dict("os.environ", {"XINGTU_DATA_DIR": str(self._dir)})
        self._env.start()
        theme.set_mode("light")
        self._store = SettingsStore(self._dir / "settings.json")
        self._settings = AppSettings()
        self._store.save(self._settings)
        self._status = mock.patch.object(
            associations, "get_status", return_value=_fake_status()
        )
        self._status.start()

    def tearDown(self) -> None:
        self._status.stop()
        self._env.stop()
        theme.set_mode("light")
        import shutil

        shutil.rmtree(self._dir, ignore_errors=True)

    def test_dialog_saves_theme_and_toggles(self) -> None:
        dialog = SettingsDialog(self._settings, self._store)
        try:
            self.assertEqual(dialog._theme_choice, "light")
            self.assertTrue(dialog._filmstrip_check.isChecked())
            self.assertTrue(dialog._autoplay_check.isChecked())
            self.assertEqual(dialog.result(), 0)
            dialog._choose_theme("dark")
            dialog._filmstrip_check.setChecked(False)
            dialog._autoplay_check.setChecked(False)
            dialog._on_apply()
            self.assertEqual(dialog.result(), SettingsDialog.DialogCode.Accepted)
            stored = self._store.load()
            self.assertEqual(stored.theme_mode, "dark")
            self.assertFalse(stored.show_filmstrip)
            self.assertFalse(stored.autoplay_animations)
            # The dialog object (and hence the caller's AppSettings) was updated.
            self.assertEqual(self._settings.theme_mode, "dark")
            self.assertFalse(self._settings.show_filmstrip)
        finally:
            dialog.deleteLater()

    def test_dialog_starts_from_saved_values_and_can_cancel(self) -> None:
        self._settings.theme_mode = "dark"
        self._settings.show_filmstrip = False
        dialog = SettingsDialog(self._settings, self._store)
        try:
            self.assertEqual(dialog._theme_choice, "dark")
            self.assertFalse(dialog._filmstrip_check.isChecked())
            dialog._choose_theme("light")
            dialog.reject()
            self.assertEqual(dialog._settings.theme_mode, "dark")
            self.assertFalse(self._settings.show_filmstrip)
        finally:
            dialog.deleteLater()

    def test_default_viewer_button_handles_user_confirmation(self) -> None:
        result = associations.AssociationResult(
            success=False,
            needs_user_confirmation=True,
            message="Windows 需要你在默认应用里确认一次。",
            pending_extensions=(".jpg", ".png"),
        )
        dialog = SettingsDialog(self._settings, self._store)
        try:
            with mock.patch.object(
                associations, "set_default_viewer", return_value=result
            ) as mocked:
                dialog._on_set_default()
            self.assertIs(dialog._last_assoc_result, result)
            self.assertIn("Windows", dialog._assoc_feedback.text())
            self.assertEqual(
                mocked.call_args.kwargs["extensions"], list(config.ALL_EXTENSIONS)
            )
            self.assertFalse(dialog._open_defaults_btn.isHidden())
            self.assertTrue(dialog._set_default_btn.isEnabled())
        finally:
            dialog.deleteLater()

    def test_default_formats_are_checkable_and_customisable(self) -> None:
        dialog = SettingsDialog(self._settings, self._store)
        try:
            self.assertEqual(len(dialog._format_buttons), len(config.ALL_EXTENSIONS))
            self.assertTrue(all(b.isChecked() for b in dialog._format_buttons.values()))
            self.assertIn(".hdr", dialog._format_buttons)
            self.assertIn(".exr", dialog._format_buttons)
            # The extra modern/RAW formats are collapsed by default so the
            # important actions stay above the fold; the switch reveals them.
            self.assertTrue(dialog._more_formats_widget.isHidden())
            dialog._more_formats_btn.click()
            self.assertFalse(dialog._more_formats_widget.isHidden())
            dialog._more_formats_btn.click()
            self.assertTrue(dialog._more_formats_widget.isHidden())
            dialog._format_buttons[".pdf"].setChecked(False)
            dialog._format_buttons[".ai"].setChecked(False)
            self.assertEqual(
                dialog._selected_extensions(),
                [e for e in config.ALL_EXTENSIONS if e not in (".pdf", ".ai")],
            )
            dialog._choose_theme("dark")
            dialog._on_apply()
            stored = self._store.load()
            self.assertNotIn(".pdf", stored.default_extensions)
            self.assertNotIn(".ai", stored.default_extensions)
            self.assertIn(".jpg", stored.default_extensions)

            result = associations.AssociationResult(
                success=True,
                message="已设为默认。",
            )
            with mock.patch.object(
                associations, "set_default_viewer", return_value=result
            ) as mocked:
                dialog2 = SettingsDialog(stored, self._store)
                try:
                    dialog2._on_set_default()
                finally:
                    dialog2.deleteLater()
            passed = mocked.call_args.kwargs["extensions"]
            self.assertNotIn(".pdf", passed)
            self.assertNotIn(".ai", passed)
            self.assertIn(".jpg", passed)
        finally:
            dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
