"""Offscreen tests for xingtu.ui.batch_dialog.BatchDialog.

The dialog is exercised without blocking modal calls: file dialogs and the
desktop opener are replaced by fakes, conversions are awaited through signal
processing, and every dialog is rejected in tear-down so no QThread survives.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
import types
import unittest
import uuid
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TMP_ROOT = ROOT / "tests" / "_tmp_batch"

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", str(ROOT / "artifacts" / "fonts"))
os.environ.setdefault("XINGTU_UI_FONT", "DengXian")
os.environ.setdefault("XINGTU_DATA_DIR", str(TMP_ROOT / "data"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import xingtu  # noqa: E402,F401  (adds the bundled .deps directory to sys.path)

from PIL import Image  # noqa: E402
from PySide6.QtCore import QEventLoop, QThread, QUrl  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from xingtu import batch  # noqa: E402
from xingtu.media import MediaItem, scan_folder  # noqa: E402
from xingtu.ui import batch_dialog as batch_dialog_module  # noqa: E402
from xingtu.ui import theme  # noqa: E402
from xingtu.ui.batch_dialog import PREVIEW_LIMIT, BatchDialog  # noqa: E402


class DialogTestCase(unittest.TestCase):
    """QApplication + isolated workspace folder/data dir per test."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])
        theme.apply_theme(cls.app)

    def setUp(self):
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.work = TMP_ROOT / f"dlg_{uuid.uuid4().hex[:12]}"
        self.folder = self.work / "相册"
        self.folder.mkdir(parents=True)
        self._old_data = os.environ.get("XINGTU_DATA_DIR")
        os.environ["XINGTU_DATA_DIR"] = str(self.work / "data")
        self._dialogs: list[BatchDialog] = []

    def tearDown(self):
        for dialog in self._dialogs:
            try:
                dialog.reject()
            except RuntimeError:
                pass
        self._process_events(20)
        self._process_events(20)
        shutil.rmtree(self.work, ignore_errors=True)
        if self._old_data is None:
            os.environ.pop("XINGTU_DATA_DIR", None)
        else:
            os.environ["XINGTU_DATA_DIR"] = self._old_data

    # -- event loop helpers ------------------------------------------------
    @staticmethod
    def _process_events(ms: int = 0) -> None:
        app = QApplication.instance()
        if app is not None:
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, ms)

    def wait_until(self, predicate, timeout: float = 20.0, message: str = "condition not reached"):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._process_events(20)
            if predicate():
                return
            time.sleep(0.005)
        self._process_events(20)
        self.assertTrue(predicate(), msg=message)

    def wait_convert(self, dialog: BatchDialog, timeout: float = 25.0) -> None:
        self.wait_until(
            lambda: not dialog._convert_running and dialog._convert_thread is None,
            timeout=timeout,
            message="conversion worker did not finish",
        )
        self._process_events(10)

    def assert_no_running_threads(self, dialog: BatchDialog) -> None:
        self.assertIsNone(dialog._convert_thread)
        for thread in dialog.findChildren(QThread):
            try:
                running = thread.isRunning()
            except RuntimeError:
                continue
            self.assertFalse(running, msg="a conversion QThread is still running")

    # -- fixture helpers ---------------------------------------------------
    def make_image(
        self,
        name: str,
        size: tuple[int, int] = (80, 60),
        color: tuple[int, ...] = (200, 90, 60),
        mode: str = "RGB",
    ) -> Path:
        path = self.folder / name
        fmt = {
            ".jpg": "JPEG",
            ".jpeg": "JPEG",
            ".png": "PNG",
            ".webp": "WEBP",
            ".bmp": "BMP",
        }.get(path.suffix.lower(), "PNG")
        image = Image.new(mode, size, color)
        try:
            image.save(path, format=fmt)
        finally:
            image.close()
        return path

    def write_marker(self, name: str, text: str | None = None) -> Path:
        path = self.folder / name
        path.write_text(text if text is not None else f"content of {name}", encoding="utf-8")
        return path

    @staticmethod
    def marker(path: Path) -> str:
        return Path(path).read_text(encoding="utf-8")

    def items(self) -> list[MediaItem]:
        return sorted(scan_folder(self.folder), key=lambda item: item.name)

    def make_dialog(
        self,
        selected: list[MediaItem] | None = None,
        *,
        initial_tab: str = "convert",
        all_items: list[MediaItem] | None = None,
    ) -> BatchDialog:
        items = self.items() if all_items is None else list(all_items)
        dialog = BatchDialog(
            self.folder, items, list(selected or []), parent=None, initial_tab=initial_tab
        )
        self._dialogs.append(dialog)
        return dialog

    def names(self) -> list[str]:
        """File names directly inside the folder (ignores output sub-folders)."""

        return sorted(p.name for p in self.folder.iterdir() if p.is_file())

    @staticmethod
    def row_color(dialog: BatchDialog, row: int, column: int) -> QColor:
        return dialog.rename_preview.topLevelItem(row).foreground(column).color()


# ===========================================================================
# Basics: construction, tabs, scope, convert settings, placeholders
# ===========================================================================


class BatchDialogBasicsTest(DialogTestCase):
    def test_defaults_and_convert_page_widgets(self):
        self.make_image("a.jpg")
        self.make_image("b.png", (50, 40), (10, 120, 200))
        self.make_image("c.webp", (40, 40), (10, 180, 90))
        dlg = self.make_dialog()

        self.assertFalse(dlg.changed)
        self.assertIn("批量处理", dlg.windowTitle())
        self.assertEqual(dlg.width(), 920)
        self.assertEqual(dlg.height(), 700)
        self.assertLessEqual(dlg.minimumWidth(), 920)
        self.assertLessEqual(dlg.minimumHeight(), 700)
        self.assertEqual(dlg.stack.currentIndex(), 0)
        self.assertTrue(dlg.tab_convert_button.isChecked())
        self.assertFalse(dlg.tab_rename_button.isChecked())
        self.assertTrue(dlg.tab_group.exclusive())

        # Format chips: JPG default, exclusive.
        self.assertEqual(list(dlg.format_buttons), ["jpg", "png", "webp"])
        self.assertTrue(dlg.format_buttons["jpg"].isChecked())
        self.assertFalse(dlg.format_buttons["webp"].isChecked())
        self.assertTrue(dlg.format_group.exclusive())
        self.assertEqual(dlg.quality_slider.value(), 88)
        self.assertTrue(dlg.quality_slider.isEnabled())
        self.assertEqual(dlg.quality_value_label.text(), "88")
        self.assertFalse(dlg.max_edge_check.isChecked())
        self.assertFalse(dlg.max_edge_spin.isEnabled())
        self.assertEqual(dlg.max_edge_spin.value(), 1920)
        self.assertEqual(dlg.output_edit.text(), str(self.folder / "转换结果"))
        self.assertEqual(dlg.output_edit.cursorPosition(), 0)

        self.assertTrue(dlg.start_convert_button.isEnabled())
        self.assertFalse(dlg.cancel_convert_button.isEnabled())
        self.assertFalse(dlg.open_output_button.isEnabled())
        self.assertEqual(dlg.progress_bar.value(), 0)
        self.assertTrue(dlg.convert_failures_label.isHidden())
        self.assertIsNone(dlg._convert_thread)
        self.assertFalse(dlg._convert_running)

        # No selected subset -> only the "all" scope is offered.
        self.assertTrue(dlg.scope_selected_button.isHidden())
        self.assertTrue(dlg.scope_all_button.isChecked())
        self.assertEqual(dlg.scope_all_button.text(), "当前列表全部 3 项")
        self.assertEqual(dlg.convert_count_label.text(), "将转换当前列表全部 3 项")

        # Rename page defaults (preview kept in sync even while hidden).
        self.assertEqual(dlg.template_edit.text(), "{name}_{n:03d}")
        self.assertEqual(dlg.start_spin.value(), 1)
        self.assertEqual(dlg.rename_example_label.text(), "示例：旅行_{n:03d} → 旅行_001.jpg")
        self.assertEqual(dlg.insert_name_button.text(), "原文件名 {name}")
        self.assertEqual(dlg.insert_n_button.text(), "序号 {n:03d}")
        self.assertEqual(dlg.insert_date_button.text(), "日期 {date}")
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 3)
        row = dlg.rename_preview.topLevelItem(0)
        self.assertEqual(row.text(0), "a.jpg")
        self.assertEqual(row.text(1), "a_001.jpg")
        self.assertEqual(dlg.rename_button.text(), "重命名 3 个文件")
        self.assertTrue(dlg.rename_button.isEnabled())
        self.assertFalse(dlg.undo_button.isEnabled())
        self.assertTrue(dlg.rename_error_label.isHidden())
        self.assertTrue(dlg.rename_template_error_label.isHidden())
        self.assertTrue(dlg.rename_summary_label.isHidden())
        dlg.reject()

    def test_initial_tab_and_tab_switching(self):
        self.make_image("a.jpg")
        rename_dlg = self.make_dialog(initial_tab="rename")
        self.assertEqual(rename_dlg.stack.currentIndex(), 1)
        self.assertTrue(rename_dlg.tab_rename_button.isChecked())
        self.assertFalse(rename_dlg.tab_convert_button.isChecked())

        rename_dlg.tab_convert_button.click()
        self._process_events()
        self.assertEqual(rename_dlg.stack.currentIndex(), 0)
        self.assertTrue(rename_dlg.tab_convert_button.isChecked())
        rename_dlg.tab_rename_button.click()
        self._process_events()
        self.assertEqual(rename_dlg.stack.currentIndex(), 1)
        rename_dlg.tab_rename_button.click()  # exclusive chip stays checked
        self.assertEqual(rename_dlg.stack.currentIndex(), 1)
        self.assertTrue(rename_dlg.tab_rename_button.isChecked())

        convert_dlg = self.make_dialog()
        self.assertEqual(convert_dlg.stack.currentIndex(), 0)
        bogus = self.make_dialog(initial_tab="no-such-tab")
        self.assertEqual(bogus.stack.currentIndex(), 0)

    def test_selected_scope_offers_both_and_updates_both_pages(self):
        for name in ("a.jpg", "b.png", "c.webp", "d.jpg"):
            self.make_image(name)
        items = self.items()
        selected = [items[0], items[2]]
        dlg = self.make_dialog(selected=selected)

        self.assertFalse(dlg.scope_selected_button.isHidden())
        self.assertTrue(dlg.scope_selected_button.isChecked())
        self.assertFalse(dlg.scope_all_button.isChecked())
        self.assertEqual(dlg.scope_selected_button.text(), "选中的 2 项")
        self.assertEqual(dlg.scope_all_button.text(), "当前列表全部 4 项")
        self.assertEqual(dlg.convert_count_label.text(), "将转换选中的 2 项")
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 2)
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(0), "a.jpg")
        self.assertEqual(dlg.rename_preview.topLevelItem(1).text(0), "c.webp")
        self.assertEqual(dlg.rename_button.text(), "重命名 2 个文件")

        dlg.scope_all_button.click()
        self._process_events()
        self.assertTrue(dlg.scope_all_button.isChecked())
        self.assertFalse(dlg.scope_selected_button.isChecked())
        self.assertEqual(dlg.convert_count_label.text(), "将转换当前列表全部 4 项")
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 4)
        self.assertEqual(dlg.rename_button.text(), "重命名 4 个文件")
        self.assertEqual(dlg.rename_preview.topLevelItem(3).text(1), "d_004.jpg")

        # Clicking the already-checked chip must not uncheck it (exclusive group).
        dlg.scope_all_button.click()
        self.assertTrue(dlg.scope_all_button.isChecked())

        dlg.scope_selected_button.click()
        self._process_events()
        self.assertTrue(dlg.scope_selected_button.isChecked())
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 2)
        self.assertEqual(dlg.convert_count_label.text(), "将转换选中的 2 项")

        # Scope is shared across tabs.
        dlg.tab_rename_button.click()
        self._process_events()
        self.assertTrue(dlg.scope_selected_button.isChecked())
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 2)
        dlg.tab_convert_button.click()
        self._process_events()
        self.assertEqual(dlg.convert_count_label.text(), "将转换选中的 2 项")

    def test_selecting_every_item_is_not_a_subset(self):
        for name in ("a.jpg", "b.jpg", "c.jpg"):
            self.make_image(name)
        items = self.items()
        dlg = self.make_dialog(selected=items)
        self.assertTrue(dlg.scope_selected_button.isHidden())
        self.assertTrue(dlg.scope_all_button.isChecked())
        self.assertEqual(dlg.scope_all_button.text(), "当前列表全部 3 项")
        self.assertEqual(dlg.convert_count_label.text(), "将转换当前列表全部 3 项")
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 3)
        self.assertEqual(dlg.rename_button.text(), "重命名 3 个文件")

    def test_png_disables_quality_and_explains_lossless(self):
        for name in ("a.jpg", "b.jpg"):
            self.make_image(name)
        dlg = self.make_dialog()
        self.assertEqual(dlg.quality_value_label.property("role"), "caption")

        dlg.format_buttons["png"].click()
        self._process_events()
        self.assertEqual(dlg._fmt, "png")
        self.assertTrue(dlg.format_buttons["png"].isChecked())
        self.assertFalse(dlg.format_buttons["jpg"].isChecked())
        self.assertFalse(dlg.quality_slider.isEnabled())
        self.assertEqual(dlg.quality_value_label.text(), "PNG 无损，无需设置质量")
        self.assertEqual(dlg.quality_value_label.property("role"), "hint")

        dlg.format_buttons["webp"].click()
        self._process_events()
        self.assertEqual(dlg._fmt, "webp")
        self.assertTrue(dlg.quality_slider.isEnabled())
        self.assertEqual(dlg.quality_value_label.text(), "88")
        self.assertEqual(dlg.quality_value_label.property("role"), "caption")

        dlg.quality_slider.setValue(63)
        self._process_events()
        self.assertEqual(dlg.quality_value_label.text(), "63")
        dlg.format_buttons["jpg"].click()
        self._process_events()
        self.assertTrue(dlg.quality_slider.isEnabled())
        self.assertEqual(dlg.quality_value_label.text(), "63")

        dlg.format_buttons["png"].click()
        self._process_events()
        self.assertFalse(dlg.quality_slider.isEnabled())
        self.assertEqual(dlg.quality_value_label.text(), "PNG 无损，无需设置质量")
        dlg.format_buttons["webp"].click()
        self._process_events()
        self.assertTrue(dlg.quality_slider.isEnabled())
        self.assertEqual(dlg.quality_value_label.text(), "63")

    def test_max_edge_checkbox_toggles_spin(self):
        self.make_image("a.jpg")
        dlg = self.make_dialog()
        self.assertFalse(dlg.max_edge_check.isChecked())
        self.assertFalse(dlg.max_edge_spin.isEnabled())
        dlg.max_edge_check.setChecked(True)
        self._process_events()
        self.assertTrue(dlg.max_edge_spin.isEnabled())
        dlg.max_edge_spin.setValue(1000)
        self._process_events()
        self.assertEqual(dlg.max_edge_spin.value(), 1000)
        dlg.max_edge_check.setChecked(False)
        self._process_events()
        self.assertFalse(dlg.max_edge_spin.isEnabled())
        dlg.max_edge_check.setChecked(True)
        self._process_events()
        self.assertEqual(dlg.max_edge_spin.value(), 1000)

    def test_choose_output_and_restore_default(self):
        self.make_image("a.jpg")
        dlg = self.make_dialog()
        default = self.folder / "转换结果"
        picked = self.work / "我的 输出"
        picked.mkdir()
        fake_dialog = types.SimpleNamespace(
            getExistingDirectory=mock.Mock(return_value=str(picked))
        )

        dlg._show_output_error("之前的错误")
        self.assertFalse(dlg.output_error_label.isHidden())
        with mock.patch.object(batch_dialog_module, "QFileDialog", fake_dialog):
            dlg.choose_output_button.click()
            self._process_events()
        fake_dialog.getExistingDirectory.assert_called_once()
        args = fake_dialog.getExistingDirectory.call_args.args
        self.assertIs(args[0], dlg)
        self.assertEqual(args[1], "选择输出文件夹")
        self.assertEqual(args[2], str(default))
        self.assertEqual(dlg.output_edit.text(), str(picked))
        self.assertTrue(dlg.output_error_label.isHidden())

        # Cancelling the picker keeps the current text.
        fake_dialog.getExistingDirectory = mock.Mock(return_value="")
        with mock.patch.object(batch_dialog_module, "QFileDialog", fake_dialog):
            dlg.choose_output_button.click()
            self._process_events()
        self.assertEqual(dlg.output_edit.text(), str(picked))

        dlg.reset_output_button.click()
        self._process_events()
        self.assertEqual(dlg.output_edit.text(), str(default))
        self.assertEqual(dlg.output_edit.cursorPosition(), 0)

        # Editing the path clears a stale inline error.
        dlg._show_output_error("错误")
        self.assertFalse(dlg.output_error_label.isHidden())
        dlg.output_edit.setText(str(self.work / "另一个"))
        self._process_events()
        self.assertTrue(dlg.output_error_label.isHidden())

    def test_placeholder_buttons_insert_at_cursor(self):
        self.make_image("旅行.jpg")
        dlg = self.make_dialog()

        dlg.template_edit.setText("{n:03d}")
        dlg.template_edit.setCursorPosition(0)
        dlg.insert_name_button.click()
        self._process_events()
        self.assertEqual(dlg.template_edit.text(), "{name}{n:03d}")
        self.assertEqual(dlg.template_edit.cursorPosition(), len("{name}"))

        dlg.insert_date_button.click()
        self._process_events()
        self.assertEqual(dlg.template_edit.text(), "{name}{date}{n:03d}")
        self.assertEqual(dlg.template_edit.cursorPosition(), len("{name}{date}"))
        today = date.today().isoformat()
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), f"旅行{today}001.jpg")

        # A selection is replaced by the inserted placeholder.
        dlg.template_edit.setText("旧的模板")
        dlg.template_edit.selectAll()
        dlg.template_edit.setFocus()
        dlg.insert_n_button.click()
        self._process_events()
        self.assertEqual(dlg.template_edit.text(), "{n:03d}")
        self.assertEqual(dlg.template_edit.cursorPosition(), len("{n:03d}"))
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "001.jpg")
        self.assertTrue(dlg.rename_button.isEnabled())

        # The template text box itself accepts typing and re-plans immediately.
        dlg.template_edit.setText("{name}_x")
        self._process_events()
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "旅行_x.jpg")

    def test_empty_items_dialog_is_safe(self):
        dlg = BatchDialog(self.folder, [], [], parent=None)
        self._dialogs.append(dlg)
        self.assertFalse(dlg.start_convert_button.isEnabled())
        self.assertFalse(dlg.rename_button.isEnabled())
        self.assertTrue(dlg.scope_selected_button.isHidden())
        self.assertEqual(dlg.scope_all_button.text(), "当前列表全部 0 项")
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 0)
        self.assertEqual(dlg.rename_meta_label.text(), "共 0 项")
        self.assertEqual(dlg.convert_count_label.text(), "没有可转换的文件")
        self.assertEqual(dlg.rename_button.text(), "重命名 0 个文件")

        dlg._on_start_convert_clicked()
        self.assertFalse(dlg._convert_running)
        self.assertIsNone(dlg._convert_thread)
        self.assertIn("没有可转换", dlg.convert_summary_label.text())
        dlg._on_rename_clicked()
        self.assertIn("没有可重命名", dlg.rename_summary_label.text())
        self.assertFalse(dlg.changed)
        dlg.reject()


# ===========================================================================
# Rename preview / validation
# ===========================================================================


class RenamePreviewTest(DialogTestCase):
    def test_preview_updates_with_template_start_and_date(self):
        self.write_marker("旅行.jpg", "1")
        self.write_marker("海边.png", "2")
        self.write_marker("城市.webp", "3")
        dlg = self.make_dialog()
        # The preview follows the list order (natural name order from the caller).
        items = dlg.all_items
        self.assertEqual(len(items), 3)
        stems = [Path(item.name).stem for item in items]
        exts = [Path(item.name).suffix for item in items]
        expected = [
            (item.name, f"{stem}_{index:03d}{ext}")
            for index, (item, stem, ext) in enumerate(zip(items, stems, exts), start=1)
        ]
        self.assertEqual(
            [
                (dlg.rename_preview.topLevelItem(i).text(0), dlg.rename_preview.topLevelItem(i).text(1))
                for i in range(3)
            ],
            expected,
        )

        dlg.start_spin.setValue(9)
        self._process_events()
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), f"{stems[0]}_009{exts[0]}")
        self.assertEqual(dlg.rename_preview.topLevelItem(2).text(1), f"{stems[2]}_011{exts[2]}")
        self.assertEqual(dlg.rename_button.text(), "重命名 3 个文件")
        self.assertTrue(dlg.rename_button.isEnabled())

        dlg.template_edit.setText("{date}_{name}")
        self._process_events()
        today = date.today().isoformat()
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), f"{today}_{items[0].name}")
        self.assertTrue(dlg.rename_template_error_label.isHidden())
        self.assertTrue(dlg.rename_error_label.isHidden())

        dlg.template_edit.setText("{name}")
        self._process_events()
        self.assertTrue(dlg.rename_button.isEnabled())
        self.assertTrue(dlg.rename_error_label.isHidden())
        self.assertEqual(self.row_color(dlg, 0, 1), QColor(theme.TEXT_2))
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), items[0].name)

        dlg.template_edit.setText("{name}_x")
        self._process_events()
        self.assertEqual(self.row_color(dlg, 0, 1), QColor(theme.TEXT))
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), f"{stems[0]}_x{exts[0]}")

    def test_template_errors_show_red_message_and_disable_execute(self):
        self.write_marker("a.jpg", "A")
        self.write_marker("b.jpg", "B")
        dlg = self.make_dialog()
        cases = [
            ("{bogus}", "未知占位符"),
            ("{name", "花括号"),
            ("", "不能为空"),
            ("{n:03x}", "序号格式"),
            ("{name!r}", "格式转换"),
        ]
        for template, keyword in cases:
            with self.subTest(template=template):
                dlg.template_edit.setText(template)
                self._process_events()
                self.assertFalse(dlg.rename_template_error_label.isHidden())
                self.assertIn(keyword, dlg.rename_template_error_label.text())
                self.assertTrue(dlg.rename_error_label.isHidden())
                self.assertFalse(dlg.rename_button.isEnabled())
                self.assertEqual(dlg.rename_preview.topLevelItemCount(), 2)
                for row in range(2):
                    self.assertEqual(dlg.rename_preview.topLevelItem(row).text(1), "—")
                    self.assertEqual(self.row_color(dlg, row, 1), QColor(theme.DANGER))
                    self.assertEqual(self.row_color(dlg, row, 0), QColor(theme.DANGER))
                # Calling the handler directly must also refuse to touch files.
                dlg._on_rename_clicked()
                self.assertIn("请先修正", dlg.rename_summary_label.text())
                self.assertEqual(self.names(), ["a.jpg", "b.jpg"])
                self.assertFalse(dlg.changed)

        dlg.template_edit.setText("{name}_x")
        self._process_events()
        self.assertTrue(dlg.rename_template_error_label.isHidden())
        self.assertTrue(dlg.rename_error_label.isHidden())
        self.assertTrue(dlg.rename_button.isEnabled())
        self.assertEqual(self.row_color(dlg, 0, 1), QColor(theme.TEXT))

    def test_existing_file_conflict_marks_red_and_blocks_execute(self):
        a = self.write_marker("a.jpg", "A")
        b = self.write_marker("b.jpg", "B")
        taken = self.write_marker("taken.jpg", "TAKEN")
        all_items = [item for item in self.items() if item.name != "taken.jpg"]
        dlg = self.make_dialog(selected=[all_items[0]], all_items=all_items)
        dlg.template_edit.setText("taken")
        self._process_events()

        self.assertFalse(dlg.rename_error_label.isHidden())
        self.assertIn("目标文件已存在", dlg.rename_error_label.text())
        self.assertIn("taken.jpg", dlg.rename_error_label.text())
        self.assertTrue(dlg.rename_template_error_label.isHidden())
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(0), "a.jpg")
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "taken.jpg")
        self.assertEqual(self.row_color(dlg, 0, 1), QColor(theme.DANGER))
        self.assertEqual(self.row_color(dlg, 0, 0), QColor(theme.DANGER))
        self.assertFalse(dlg.rename_button.isEnabled())
        self.assertEqual(dlg.rename_button.text(), "重命名 1 个文件")
        self.assertIn("目标文件已存在", dlg.rename_preview.topLevelItem(0).toolTip(0))

        dlg._on_rename_clicked()
        self.assertFalse(dlg.rename_summary_label.isHidden())
        self.assertIn("请先修正", dlg.rename_summary_label.text())
        self.assertEqual(self.names(), ["a.jpg", "b.jpg", "taken.jpg"])
        self.assertEqual(self.marker(a), "A")
        self.assertEqual(self.marker(b), "B")
        self.assertEqual(self.marker(taken), "TAKEN")
        self.assertFalse(dlg.changed)
        self.assertFalse(dlg.undo_button.isEnabled())

        dlg.template_edit.setText("{name}_x")
        self._process_events()
        self.assertTrue(dlg.rename_error_label.isHidden())
        self.assertTrue(dlg.rename_button.isEnabled())
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "a_x.jpg")

    def test_duplicate_targets_mark_every_row_and_disable_execute(self):
        self.write_marker("a.jpg", "A")
        self.write_marker("b.jpg", "B")
        dlg = self.make_dialog()
        dlg.template_edit.setText("same")
        self._process_events()
        self.assertFalse(dlg.rename_button.isEnabled())
        self.assertFalse(dlg.rename_error_label.isHidden())
        self.assertIn("重名", dlg.rename_error_label.text())
        self.assertIn("same.jpg", dlg.rename_error_label.text())
        for row in range(2):
            self.assertEqual(self.row_color(dlg, row, 1), QColor(theme.DANGER))
            self.assertEqual(dlg.rename_preview.topLevelItem(row).text(1), "same.jpg")
        dlg._on_rename_clicked()
        self.assertEqual(self.names(), ["a.jpg", "b.jpg"])
        self.assertFalse(dlg.changed)

    def test_preview_limit_and_remaining_count(self):
        items: list[MediaItem] = []
        for index in range(156):
            path = self.write_marker(f"f{index:03d}.jpg", str(index))
            items.append(
                MediaItem(
                    path=path.resolve(),
                    name=path.name,
                    ext=".jpg",
                    kind="image",
                    size=path.stat().st_size,
                    mtime=path.stat().st_mtime,
                )
            )
        dlg = self.make_dialog(all_items=items)
        self.assertEqual(PREVIEW_LIMIT, 150)
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 150)
        meta = dlg.rename_meta_label.text()
        self.assertIn("共 156 项", meta)
        self.assertIn("仅显示前 150 条", meta)
        self.assertIn("剩余 6 条", meta)
        self.assertEqual(dlg.rename_button.text(), "重命名 156 个文件")
        self.assertTrue(dlg.rename_button.isEnabled())
        last = dlg.rename_preview.topLevelItem(149)
        self.assertEqual(last.text(0), "f149.jpg")
        self.assertEqual(last.text(1), "f149_150.jpg")
        # Row 151 exists in the plan, just not in the widget tree.
        self.assertEqual(len(dlg._plan.entries), 156)
        self.assertEqual(dlg._plan.entries[155].target.name, "f155_156.jpg")
        self.assertEqual(dlg.scope_all_button.text(), "当前列表全部 156 项")

    def test_changing_scope_or_template_clears_stale_summary(self):
        self.write_marker("a.jpg", "A")
        self.write_marker("b.jpg", "B")
        items = self.items()
        dlg = self.make_dialog(selected=[items[0]])
        dlg.template_edit.setText("{name}_x")
        dlg.rename_button.click()
        self._process_events()
        self.assertFalse(dlg.rename_summary_label.isHidden())
        self.assertIn("已重命名 1 个文件", dlg.rename_summary_label.text())

        dlg.template_edit.setText("{name}_y")
        self._process_events()
        self.assertTrue(dlg.rename_summary_label.isHidden())
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "a_x_y.jpg")

        dlg.scope_all_button.click()
        self._process_events()
        self.assertTrue(dlg.rename_summary_label.isHidden())
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 2)


# ===========================================================================
# Rename flow: execute -> rescan -> continue -> undo
# ===========================================================================


class RenameFlowTest(DialogTestCase):
    def test_rename_rescan_continue_and_undo(self):
        self.write_marker("a.jpg", "A")
        self.write_marker("b.jpg", "B")
        self.write_marker("c.jpg", "C")
        dlg = self.make_dialog()
        events: list = []
        dlg.rename_finished.connect(events.append)
        history_file = self.work / "data" / "rename_history.json"

        dlg.rename_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a_001.jpg", "b_002.jpg", "c_003.jpg"])
        self.assertEqual(self.marker(self.folder / "a_001.jpg"), "A")
        self.assertEqual(self.marker(self.folder / "b_002.jpg"), "B")
        self.assertEqual(self.marker(self.folder / "c_003.jpg"), "C")
        self.assertTrue(dlg.changed)
        self.assertTrue(dlg.undo_button.isEnabled())
        self.assertFalse(dlg.rename_summary_label.isHidden())
        self.assertEqual(dlg.rename_summary_label.property("role"), "success")
        self.assertIn("已重命名 3 个文件", dlg.rename_summary_label.text())
        self.assertEqual(len(events), 1)
        self.assertEqual(len(events[0][0]), 3)
        self.assertEqual(events[0][1], [])
        self.assertTrue(history_file.is_file())
        self.assertEqual(sorted(item.name for item in dlg.all_items), ["a_001.jpg", "b_002.jpg", "c_003.jpg"])
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 3)
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(0), "a_001.jpg")
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "a_001_001.jpg")
        self.assertEqual(dlg.rename_meta_label.text(), "共 3 项")
        self.assertTrue(dlg.rename_button.isEnabled())
        self.assertEqual(dlg.rename_button.text(), "重命名 3 个文件")

        # Continue in the same dialog: the refreshed list is used.
        dlg.template_edit.setText("{n}")
        dlg.start_spin.setValue(10)
        self._process_events()
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(0), "a_001.jpg")
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "10.jpg")
        dlg.rename_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["10.jpg", "11.jpg", "12.jpg"])
        self.assertEqual(self.marker(self.folder / "10.jpg"), "A")
        self.assertEqual(self.marker(self.folder / "12.jpg"), "C")
        self.assertTrue(dlg.changed)
        self.assertTrue(dlg.undo_button.isEnabled())
        self.assertEqual(sorted(item.name for item in dlg.all_items), ["10.jpg", "11.jpg", "12.jpg"])
        # With the same template and start, 10.jpg -> 10.jpg is a no-op row.
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(0), "10.jpg")
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "10.jpg")
        self.assertEqual(len(events), 2)

        # Undo the latest rename (the second one) through the real helper.
        with mock.patch.object(
            batch_dialog_module.batch, "undo_last_rename", wraps=batch.undo_last_rename
        ) as undo_spy:
            dlg.undo_button.click()
            self._process_events()
        self.assertEqual(undo_spy.call_count, 1)
        self.assertEqual(self.names(), ["a_001.jpg", "b_002.jpg", "c_003.jpg"])
        self.assertEqual(self.marker(self.folder / "a_001.jpg"), "A")
        self.assertFalse(dlg.undo_button.isEnabled())
        self.assertTrue(dlg.changed)
        self.assertFalse(dlg.rename_summary_label.isHidden())
        self.assertIn("已撤销", dlg.rename_summary_label.text())
        self.assertIn("恢复了 3 个", dlg.rename_summary_label.text())
        self.assertEqual(sorted(item.name for item in dlg.all_items), ["a_001.jpg", "b_002.jpg", "c_003.jpg"])
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 3)
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(0), "a_001.jpg")
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "10.jpg")

        # The undo button is disabled now; a forced call does nothing.
        dlg._on_undo_clicked()
        self.assertEqual(self.names(), ["a_001.jpg", "b_002.jpg", "c_003.jpg"])
        history = __import__("json").loads(history_file.read_text(encoding="utf-8"))
        self.assertTrue(history["undone"])

        # A further rename in the same dialog works on the refreshed list again.
        dlg.template_edit.setText("{name}_done")
        self._process_events()
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "a_001_done.jpg")
        dlg.rename_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a_001_done.jpg", "b_002_done.jpg", "c_003_done.jpg"])
        self.assertTrue(dlg.changed)
        self.assertTrue(dlg.undo_button.isEnabled())
        self.assertEqual(len(events), 3)

    def test_selected_scope_survives_rename_and_undo(self):
        self.write_marker("a.jpg", "A")
        self.write_marker("b.jpg", "B")
        self.write_marker("c.jpg", "C")
        items = self.items()
        dlg = self.make_dialog(selected=[items[1]])
        self.assertTrue(dlg.scope_selected_button.isChecked())
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 1)
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(0), "b.jpg")
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "b_001.jpg")

        dlg.rename_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a.jpg", "b_001.jpg", "c.jpg"])
        self.assertEqual(self.marker(self.folder / "b_001.jpg"), "B")
        self.assertFalse(dlg.scope_selected_button.isHidden())
        self.assertTrue(dlg.scope_selected_button.isChecked())
        self.assertEqual(dlg.scope_selected_button.text(), "选中的 1 项")
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 1)
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(0), "b_001.jpg")
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "b_001_001.jpg")
        self.assertEqual(dlg.rename_button.text(), "重命名 1 个文件")
        self.assertEqual(sorted(item.name for item in dlg.all_items), ["a.jpg", "b_001.jpg", "c.jpg"])
        self.assertTrue(dlg.changed)

        dlg.undo_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a.jpg", "b.jpg", "c.jpg"])
        self.assertTrue(dlg.changed)
        self.assertFalse(dlg.undo_button.isEnabled())
        self.assertTrue(dlg.scope_selected_button.isChecked())
        self.assertEqual(dlg.scope_selected_button.text(), "选中的 1 项")
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 1)
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(0), "b.jpg")
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "b_001.jpg")
        self.assertEqual(sorted(item.name for item in dlg.all_items), ["a.jpg", "b.jpg", "c.jpg"])

        # Switching to "all" still works after the refresh.
        dlg.scope_all_button.click()
        self._process_events()
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 3)
        self.assertEqual(dlg.rename_button.text(), "重命名 3 个文件")

        # Continue with the selection restored: only b gets renamed again.
        dlg.scope_selected_button.click()
        dlg.template_edit.setText("{name}_x")
        self._process_events()
        dlg.rename_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a.jpg", "b_x.jpg", "c.jpg"])
        self.assertTrue(dlg.changed)
        self.assertTrue(dlg.undo_button.isEnabled())

    def test_noop_template_does_not_mark_changed(self):
        self.write_marker("a.jpg", "A")
        self.write_marker("b.jpg", "B")
        dlg = self.make_dialog()
        dlg.template_edit.setText("{name}")
        self._process_events()
        self.assertTrue(dlg.rename_button.isEnabled())
        self.assertTrue(dlg.rename_error_label.isHidden())
        dlg.rename_button.click()
        self._process_events()
        self.assertFalse(dlg.rename_summary_label.isHidden())
        self.assertIn("文件名没有变化", dlg.rename_summary_label.text())
        self.assertFalse(dlg.changed)
        self.assertFalse(dlg.undo_button.isEnabled())
        self.assertEqual(self.names(), ["a.jpg", "b.jpg"])
        self.assertFalse((self.work / "data" / "rename_history.json").exists())

    def test_stale_preview_is_revalidated_before_executing(self):
        self.write_marker("a.jpg", "A")
        dlg = self.make_dialog()
        dlg.template_edit.setText("new")
        self._process_events()
        self.assertTrue(dlg.rename_button.isEnabled())
        self.assertEqual(dlg.rename_preview.topLevelItem(0).text(1), "new.jpg")

        late = self.write_marker("new.jpg", "LATE")  # appears after the preview
        dlg.rename_button.click()  # still enabled from the stale preview
        self._process_events()
        self.assertEqual(self.names(), ["a.jpg", "new.jpg"])
        self.assertEqual(self.marker(self.folder / "a.jpg"), "A")
        self.assertEqual(self.marker(late), "LATE")
        self.assertFalse(dlg.changed)
        self.assertFalse(dlg.undo_button.isEnabled())
        self.assertFalse(dlg.rename_error_label.isHidden())
        self.assertIn("目标文件已存在", dlg.rename_error_label.text())
        self.assertIn("请先修正", dlg.rename_summary_label.text())
        self.assertEqual(dlg.rename_summary_label.property("role"), "error")
        self.assertFalse(dlg.rename_button.isEnabled())

    def test_execute_failure_is_reported_and_leaves_undo_off(self):
        self.write_marker("a.jpg", "A")
        self.write_marker("b.jpg", "B")
        dlg = self.make_dialog()
        failure = batch.BatchFailure(self.folder / "a.jpg", "模拟磁盘错误")
        with mock.patch.object(
            batch_dialog_module.batch, "execute_rename", return_value=([], [failure])
        ) as execute_spy:
            dlg.rename_button.click()
            self._process_events()
        self.assertEqual(execute_spy.call_count, 1)
        self.assertFalse(dlg.rename_summary_label.isHidden())
        self.assertEqual(dlg.rename_summary_label.property("role"), "error")
        self.assertIn("未能完成重命名", dlg.rename_summary_label.text())
        self.assertIn("模拟磁盘错误", dlg.rename_summary_label.text())
        self.assertFalse(dlg.changed)
        self.assertFalse(dlg.undo_button.isEnabled())
        self.assertEqual(self.names(), ["a.jpg", "b.jpg"])
        self.assertEqual(dlg.rename_preview.topLevelItemCount(), 2)
        self.assertTrue(dlg.rename_button.isEnabled())

        # Without the simulated failure the same dialog can still rename.
        dlg.rename_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a_001.jpg", "b_002.jpg"])
        self.assertTrue(dlg.changed)
        self.assertTrue(dlg.undo_button.isEnabled())

    def test_undo_without_history_disables_button(self):
        self.write_marker("a.jpg", "A")
        dlg = self.make_dialog()
        dlg.rename_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a_001.jpg"])
        self.assertTrue(dlg.undo_button.isEnabled())
        history_file = self.work / "data" / "rename_history.json"
        history_file.unlink()

        dlg.undo_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a_001.jpg"])
        self.assertFalse(dlg.undo_button.isEnabled())
        self.assertTrue(dlg.changed)
        self.assertFalse(dlg.rename_summary_label.isHidden())
        self.assertEqual(dlg.rename_summary_label.property("role"), "error")
        self.assertIn("没有可撤销", dlg.rename_summary_label.text())

    def test_empty_scope_rename_handler(self):
        dlg = BatchDialog(self.folder, [], [], parent=None)
        self._dialogs.append(dlg)
        dlg._on_rename_clicked()
        self.assertIn("没有可重命名", dlg.rename_summary_label.text())
        self.assertFalse(dlg.changed)

    def test_leave_and_reenter_dialog_lists_current_files(self):
        self.write_marker("a.jpg", "A")
        self.write_marker("b.jpg", "B")
        dlg = self.make_dialog()
        dlg.rename_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a_001.jpg", "b_002.jpg"])

        # A fresh dialog (what the main window creates after changed=True) sees
        # the re-scanned files, and a new rename continues from there.
        fresh = BatchDialog(self.folder, self.items(), [], parent=None)
        self._dialogs.append(fresh)
        self.assertEqual(fresh.rename_preview.topLevelItem(0).text(0), "a_001.jpg")
        fresh.template_edit.setText("{name}_again")
        self._process_events()
        fresh.rename_button.click()
        self._process_events()
        self.assertEqual(self.names(), ["a_001_again.jpg", "b_002_again.jpg"])
        self.assertTrue(fresh.changed)


# ===========================================================================
# Convert flow
# ===========================================================================


class ConvertFlowTest(DialogTestCase):
    def test_convert_success_rerun_and_open_output(self):
        self.make_image("a.jpg", (80, 60), (200, 40, 40))
        self.make_image("b.png", (100, 50), (20, 140, 220, 128), "RGBA")
        self.make_image("c.webp", (40, 40), (20, 180, 90))
        out = self.folder / "转换结果"
        before = self.names()
        dlg = self.make_dialog()
        events: list = []
        dlg.convert_finished.connect(events.append)

        # Before any run there is nothing to open.
        fake_desktop = types.SimpleNamespace(openUrl=mock.Mock(return_value=True))
        with mock.patch.object(batch_dialog_module, "QDesktopServices", fake_desktop):
            dlg._on_open_output_clicked()
        self.assertEqual(fake_desktop.openUrl.call_count, 0)
        self.assertFalse(dlg.output_error_label.isHidden())
        self.assertIn("还没有可打开的输出文件夹", dlg.output_error_label.text())
        dlg._hide_output_error()

        dlg.start_convert_button.click()
        # While the worker runs the controls are locked and cancel is offered.
        self.assertTrue(dlg._convert_running)
        self.assertFalse(dlg.start_convert_button.isEnabled())
        self.assertTrue(dlg.cancel_convert_button.isEnabled())
        self.assertFalse(dlg.tab_convert_button.isEnabled())
        self.assertFalse(dlg.tab_rename_button.isEnabled())
        self.assertFalse(dlg.format_buttons["png"].isEnabled())
        self.assertFalse(dlg.output_edit.isEnabled())
        self.assertFalse(dlg.scope_all_button.isEnabled())
        self.assertFalse(dlg.template_edit.isEnabled())
        self.assertFalse(dlg.rename_button.isEnabled())
        self.assertEqual(dlg.progress_bar.maximum(), 3)
        self.assertEqual(dlg.progress_bar.value(), 0)

        self.wait_convert(dlg)
        self.assertTrue(dlg.changed)
        self.assertIn("成功 3 个", dlg.convert_summary_label.text())
        self.assertIn("全部完成", dlg.convert_summary_label.text())
        self.assertEqual(dlg.convert_summary_label.property("role"), "success")
        self.assertTrue(dlg.convert_failures_label.isHidden())
        self.assertIn("转换完成", dlg.convert_status_label.full_text())
        self.assertEqual(dlg.progress_bar.maximum(), 3)
        self.assertEqual(dlg.progress_bar.value(), 3)
        self.assertTrue(dlg.open_output_button.isEnabled())
        self.assertTrue(dlg.start_convert_button.isEnabled())
        self.assertEqual(dlg.start_convert_button.text(), "开始转换")
        self.assertFalse(dlg.cancel_convert_button.isEnabled())
        self.assertTrue(dlg.tab_convert_button.isEnabled())
        self.assertTrue(dlg.tab_rename_button.isEnabled())
        self.assertTrue(dlg.format_buttons["png"].isEnabled())
        self.assertTrue(dlg.output_edit.isEnabled())
        self.assertTrue(dlg.scope_all_button.isEnabled())
        self.assertTrue(dlg.template_edit.isEnabled())
        self.assertIsNone(dlg._convert_thread)
        self.assert_no_running_threads(dlg)
        self.assertEqual(len(events), 1)
        first = events[0]
        self.assertIsInstance(first, batch.BatchConvertResult)
        self.assertEqual(len(first.succeeded), 3)
        self.assertEqual(first.failed, [])
        self.assertFalse(first.cancelled)
        self.assertEqual(first.output_dir, out)

        self.assertEqual(self.names(), before)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["a.jpg", "b.jpg", "c.jpg"])
        for name, size in (("a.jpg", (80, 60)), ("b.jpg", (100, 50)), ("c.jpg", (40, 40))):
            with Image.open(out / name) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertEqual(image.size, size)

        # Open output folder -> QDesktopServices.openUrl(local folder URL).
        fake_desktop = types.SimpleNamespace(openUrl=mock.Mock(return_value=True))
        with mock.patch.object(batch_dialog_module, "QDesktopServices", fake_desktop):
            dlg.open_output_button.click()
            self._process_events()
        fake_desktop.openUrl.assert_called_once()
        url = fake_desktop.openUrl.call_args.args[0]
        self.assertIsInstance(url, QUrl)
        self.assertEqual(Path(url.toLocalFile()), out)
        self.assertTrue(dlg.output_error_label.isHidden())

        # A second run is allowed and never overwrites the first results.
        dlg.start_convert_button.click()
        self.assertTrue(dlg._convert_running)
        self.wait_convert(dlg)
        self.assertEqual(
            sorted(p.name for p in out.iterdir()),
            ["a.jpg", "a_2.jpg", "b.jpg", "b_2.jpg", "c.jpg", "c_2.jpg"],
        )
        self.assertEqual(len(events), 2)
        self.assertIn("成功 3 个", dlg.convert_summary_label.text())
        self.assertTrue(dlg.changed)
        self.assertTrue(dlg.start_convert_button.isEnabled())
        self.assert_no_running_threads(dlg)

    def test_options_are_passed_to_batch_convert(self):
        self.make_image("big.png", (400, 200), (30, 60, 90))
        self.make_image("small.jpg", (40, 30), (90, 60, 30))
        dlg = self.make_dialog()
        custom_out = self.work / "自定义 输出"
        captured: dict = {}
        real_convert = batch.batch_convert

        def spy(sources, options, progress=None, should_cancel=None):
            captured["sources"] = list(sources)
            captured["options"] = options
            return real_convert(
                sources, options, progress=progress, should_cancel=should_cancel
            )

        with mock.patch.object(batch_dialog_module.batch, "batch_convert", side_effect=spy):
            dlg.format_buttons["webp"].click()
            dlg.quality_slider.setValue(63)
            dlg.max_edge_check.setChecked(True)
            dlg.max_edge_spin.setValue(120)
            dlg.output_edit.setText(str(custom_out))
            self._process_events()
            self.assertTrue(dlg.output_error_label.isHidden())
            dlg.start_convert_button.click()
            self.wait_convert(dlg)

        options = captured["options"]
        self.assertIsInstance(options, batch.BatchConvertOptions)
        self.assertEqual(options.fmt, "webp")
        self.assertEqual(options.quality, 63)
        self.assertEqual(options.max_long_edge, 120)
        self.assertEqual(options.output_dir, custom_out)
        self.assertFalse(options.overwrite)
        self.assertEqual(captured["sources"], [item.path for item in dlg.all_items])
        self.assertTrue(custom_out.is_dir())
        self.assertEqual(sorted(p.name for p in custom_out.iterdir()), ["big.webp", "small.webp"])
        with Image.open(custom_out / "big.webp") as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (120, 60))  # resized to the max edge
        with Image.open(custom_out / "small.webp") as image:
            self.assertEqual(image.size, (40, 30))  # never upscaled
        self.assertTrue(dlg.changed)
        self.assertTrue(dlg.open_output_button.isEnabled())
        self.assertEqual(dlg._last_output_dir, custom_out)
        self.assertIn("成功 2 个", dlg.convert_summary_label.text())

    def test_convert_selected_scope_only(self):
        self.make_image("a.jpg", (50, 40), (200, 10, 10))
        self.make_image("b.jpg", (50, 40), (10, 200, 10))
        self.make_image("c.jpg", (50, 40), (10, 10, 200))
        items = self.items()
        dlg = self.make_dialog(selected=[items[0], items[2]])
        self.assertEqual(dlg.convert_count_label.text(), "将转换选中的 2 项")
        dlg.start_convert_button.click()
        self.wait_convert(dlg)
        out = self.folder / "转换结果"
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["a.jpg", "c.jpg"])
        self.assertEqual(self.names(), ["a.jpg", "b.jpg", "c.jpg"])
        self.assertTrue(dlg.changed)
        self.assertIn("成功 2 个", dlg.convert_summary_label.text())
        self.assertTrue(dlg.scope_selected_button.isChecked())

    def test_cancel_midway_keeps_finished_results_and_allows_retry(self):
        self.make_image("a.jpg", (60, 40), (200, 20, 20))
        self.make_image("b.jpg", (60, 40), (20, 200, 20))
        self.make_image("c.jpg", (60, 40), (20, 20, 200))
        dlg = self.make_dialog()
        events: list = []
        dlg.convert_finished.connect(events.append)
        out = self.folder / "转换结果"
        first_output = out / "a.jpg"
        real_convert = batch.batch_convert

        def cancelling_after_first(sources, options, progress=None, should_cancel=None):
            def cancel():
                if first_output.exists():
                    return True
                return bool(should_cancel is not None and should_cancel())

            return real_convert(sources, options, progress=progress, should_cancel=cancel)

        with mock.patch.object(
            batch_dialog_module.batch, "batch_convert", side_effect=cancelling_after_first
        ):
            dlg.start_convert_button.click()
            self.wait_convert(dlg)

        self.assertTrue(dlg.changed)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["a.jpg"])
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0].cancelled)
        self.assertEqual(len(events[0].succeeded), 1)
        self.assertEqual(events[0].failed, [])
        self.assertIn("已取消", dlg.convert_summary_label.text())
        self.assertIn("成功 1 个", dlg.convert_summary_label.text())
        self.assertEqual(dlg.convert_summary_label.property("role"), "warning")
        self.assertIn("已取消", dlg.convert_status_label.full_text())
        self.assertEqual(dlg.progress_bar.value(), 1)
        self.assertEqual(dlg.progress_bar.maximum(), 3)
        self.assertTrue(dlg.start_convert_button.isEnabled())
        self.assertFalse(dlg.cancel_convert_button.isEnabled())
        self.assert_no_running_threads(dlg)

        # Retry without the artificial cancellation: finished outputs stay,
        # new names get _2 instead of overwriting.
        dlg.start_convert_button.click()
        self.wait_convert(dlg)
        self.assertEqual(
            sorted(p.name for p in out.iterdir()), ["a.jpg", "a_2.jpg", "b.jpg", "c.jpg"]
        )
        self.assertIn("成功 3 个", dlg.convert_summary_label.text())
        self.assertEqual(dlg.convert_summary_label.property("role"), "success")
        self.assertTrue(dlg.changed)

    def test_cancel_button_stops_worker_and_reports_cancelled(self):
        self.make_image("a.jpg")
        self.make_image("b.jpg")
        dlg = self.make_dialog()
        events: list = []
        dlg.convert_finished.connect(events.append)
        state = {"started": False, "cancelled": False}

        def slow_convert(sources, options, progress=None, should_cancel=None):
            state["started"] = True
            if progress is not None:
                progress(1, len(sources), str(sources[0]))
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                if should_cancel is not None and should_cancel():
                    state["cancelled"] = True
                    return batch.BatchConvertResult(
                        succeeded=[], failed=[], cancelled=True, output_dir=options.output_dir
                    )
                time.sleep(0.01)
            return batch.BatchConvertResult(
                succeeded=[], failed=[], cancelled=True, output_dir=options.output_dir
            )

        with mock.patch.object(
            batch_dialog_module.batch, "batch_convert", side_effect=slow_convert
        ):
            dlg.start_convert_button.click()
            self.wait_until(
                lambda: state["started"]
                and "正在处理 1 / 2" in dlg.convert_status_label.full_text()
            )
            self.assertTrue(dlg._convert_running)
            self.assertTrue(dlg.cancel_convert_button.isEnabled())
            dlg.cancel_convert_button.click()
            # These two happen synchronously in the click handler.
            self.assertFalse(dlg.cancel_convert_button.isEnabled())
            self.assertIn("正在取消", dlg.convert_status_label.full_text())
            self.wait_convert(dlg, timeout=10.0)

        self.assertTrue(state["cancelled"])
        self.assertFalse(dlg.changed)
        self.assertTrue(events[0].cancelled)
        self.assertIn("已取消", dlg.convert_summary_label.text())
        self.assertEqual(dlg.convert_summary_label.property("role"), "warning")
        self.assertIn("成功 0 个", dlg.convert_summary_label.text())
        self.assertIn("失败 0 个", dlg.convert_summary_label.text())
        self.assertTrue(dlg.start_convert_button.isEnabled())
        self.assertFalse(dlg.cancel_convert_button.isEnabled())
        self.assert_no_running_threads(dlg)
        # Nothing finished, so the bar is back at zero (no result exists yet).
        self.assertEqual(dlg.progress_bar.value(), 0)

    def test_failures_list_first_three_reasons(self):
        self.make_image("a.jpg", (50, 50), (200, 50, 50))
        for name in ("bad1.png", "bad2.png", "bad3.png", "bad4.png"):
            (self.folder / name).write_bytes(b"definitely not an image")
        dlg = self.make_dialog()
        self.assertEqual(len(dlg.all_items), 5)
        dlg.start_convert_button.click()
        self.wait_convert(dlg)

        self.assertTrue(dlg.changed)
        summary = dlg.convert_summary_label.text()
        self.assertIn("成功 1 个", summary)
        self.assertIn("失败 4 个", summary)
        self.assertEqual(dlg.convert_summary_label.property("role"), "error")
        self.assertFalse(dlg.convert_failures_label.isHidden())
        text = dlg.convert_failures_label.text()
        self.assertIn("失败原因", text)
        self.assertIn("bad1.png", text)
        self.assertIn("bad2.png", text)
        self.assertIn("bad3.png", text)
        self.assertNotIn("bad4.png", text)
        self.assertIn("另有 1 个失败未列出", text)
        self.assertEqual(dlg.progress_bar.value(), 5)
        self.assertTrue(dlg.open_output_button.isEnabled())
        self.assertTrue(dlg.start_convert_button.isEnabled())
        self.assertEqual(sorted(p.name for p in (self.folder / "转换结果").iterdir()), ["a.jpg"])
        self.assert_no_running_threads(dlg)

    def test_all_failed_does_not_crash_or_mark_changed(self):
        (self.folder / "bad.png").write_bytes(b"nope")
        dlg = self.make_dialog()
        events: list = []
        dlg.convert_finished.connect(events.append)
        dlg.start_convert_button.click()
        self.wait_convert(dlg)
        self.assertFalse(dlg.changed)
        self.assertIn("成功 0 个", dlg.convert_summary_label.text())
        self.assertIn("失败 1 个", dlg.convert_summary_label.text())
        self.assertEqual(dlg.convert_summary_label.property("role"), "error")
        self.assertFalse(dlg.convert_failures_label.isHidden())
        self.assertIn("bad.png", dlg.convert_failures_label.text())
        self.assertEqual(len(events), 1)
        self.assertEqual(len(events[0].failed), 1)
        self.assertTrue(dlg.start_convert_button.isEnabled())
        self.assertFalse(dlg.cancel_convert_button.isEnabled())
        self.assert_no_running_threads(dlg)

    def test_worker_crash_is_reported(self):
        self.make_image("a.jpg")
        dlg = self.make_dialog()
        events: list = []
        dlg.convert_finished.connect(events.append)
        with mock.patch.object(
            batch_dialog_module.batch, "batch_convert", side_effect=RuntimeError("模拟崩溃")
        ):
            dlg.start_convert_button.click()
            self.wait_convert(dlg)
        self.assertFalse(dlg.changed)
        self.assertIn("转换失败", dlg.convert_summary_label.text())
        self.assertIn("模拟崩溃", dlg.convert_summary_label.text())
        self.assertEqual(dlg.convert_summary_label.property("role"), "error")
        self.assertIn("中断", dlg.convert_status_label.full_text())
        self.assertFalse(dlg.open_output_button.isEnabled())
        self.assertTrue(dlg.start_convert_button.isEnabled())
        self.assertFalse(dlg.cancel_convert_button.isEnabled())
        self.assertTrue(dlg.convert_failures_label.isHidden())
        self.assertEqual(events, [None])
        self.assert_no_running_threads(dlg)

    def test_empty_output_dir_and_file_as_output_are_rejected_inline(self):
        self.make_image("a.jpg")
        dlg = self.make_dialog()
        dlg.output_edit.setText("")
        dlg.start_convert_button.click()
        self._process_events()
        self.assertFalse(dlg._convert_running)
        self.assertIsNone(dlg._convert_thread)
        self.assertFalse(dlg.output_error_label.isHidden())
        self.assertIn("请填写输出文件夹", dlg.output_error_label.text())
        self.assertTrue(dlg.start_convert_button.isEnabled())
        self.assertEqual(self.names(), ["a.jpg"])

        blocker = self.work / "输出是一个文件"
        blocker.write_text("x", encoding="utf-8")
        dlg.output_edit.setText(str(blocker))
        self._process_events()
        self.assertTrue(dlg.output_error_label.isHidden())  # editing clears the old error
        dlg.start_convert_button.click()
        self._process_events()
        self.assertFalse(dlg._convert_running)
        self.assertFalse(dlg.output_error_label.isHidden())
        self.assertIn("指向的是一个文件", dlg.output_error_label.text())
        self.assertFalse(dlg.changed)
        self.assertIsNone(dlg._convert_thread)

    def test_png_choice_is_used_for_conversion(self):
        self.make_image("a.jpg", (30, 20), (10, 20, 30))
        dlg = self.make_dialog()
        dlg.format_buttons["png"].click()
        self._process_events()
        self.assertFalse(dlg.quality_slider.isEnabled())
        dlg.start_convert_button.click()
        self.wait_convert(dlg)
        out = self.folder / "转换结果"
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["a.png"])
        with Image.open(out / "a.png") as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (30, 20))
        self.assertTrue(dlg.changed)
        self.assertIn("成功 1 个", dlg.convert_summary_label.text())
        self.assertEqual(dlg.convert_summary_label.property("role"), "success")
        # Quality is usable again after the run for JPG/WebP, not for PNG.
        self.assertFalse(dlg.quality_slider.isEnabled())
        dlg.format_buttons["webp"].click()
        self._process_events()
        self.assertTrue(dlg.quality_slider.isEnabled())


# ===========================================================================
# Thread lifecycle: closing while a conversion is running
# ===========================================================================


class ConvertShutdownTest(DialogTestCase):
    @staticmethod
    def _slow_worker(state: dict, delay: float = 0.01):
        def slow_convert(sources, options, progress=None, should_cancel=None):
            state["started"] = True
            if progress is not None:
                progress(1, len(sources), str(sources[0]))
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                if should_cancel is not None and should_cancel():
                    state["cancelled"] = True
                    return batch.BatchConvertResult(
                        succeeded=[], failed=[], cancelled=True, output_dir=options.output_dir
                    )
                time.sleep(delay)
            state["timeout"] = True
            return batch.BatchConvertResult(
                succeeded=[], failed=[], cancelled=True, output_dir=options.output_dir
            )

        return slow_convert

    def test_reject_while_running_cancels_and_waits(self):
        self.make_image("a.jpg")
        self.make_image("b.jpg")
        dlg = self.make_dialog()
        events: list = []
        dlg.convert_finished.connect(events.append)
        state: dict = {"started": False, "cancelled": False}

        with mock.patch.object(
            batch_dialog_module.batch, "batch_convert", side_effect=self._slow_worker(state)
        ):
            dlg.start_convert_button.click()
            self.wait_until(lambda: state["started"])
            self.assertTrue(dlg._convert_running)
            started_at = time.monotonic()
            dlg.reject()
            elapsed = time.monotonic() - started_at

        self.assertTrue(state["cancelled"], msg=f"worker state: {state}")
        self.assertLess(elapsed, 5.0)
        self.assertFalse(dlg._convert_running)
        self.assertIsNone(dlg._convert_thread)
        self.assertFalse(dlg.changed)
        self.assert_no_running_threads(dlg)
        # Queued progress/completion events that arrive afterwards are ignored.
        self._process_events(50)
        self._process_events(50)
        self.assertFalse(dlg._convert_running)
        self.assertIsNone(dlg._convert_thread)
        self.assertEqual(events, [])

    def test_close_event_while_running_cancels_and_waits(self):
        self.make_image("a.jpg")
        dlg = self.make_dialog()
        state: dict = {"started": False, "cancelled": False}
        dlg.show()
        self._process_events(20)
        self.assertTrue(dlg.isVisible())

        with mock.patch.object(
            batch_dialog_module.batch, "batch_convert", side_effect=self._slow_worker(state)
        ):
            dlg.start_convert_button.click()
            self.wait_until(lambda: state["started"])
            self.assertTrue(dlg._convert_running)
            started_at = time.monotonic()
            dlg.close()
            elapsed = time.monotonic() - started_at

        self.assertTrue(state["cancelled"], msg=f"worker state: {state}")
        self.assertLess(elapsed, 5.0)
        self.assertFalse(dlg._convert_running)
        self.assertIsNone(dlg._convert_thread)
        self.assert_no_running_threads(dlg)
        self.assertFalse(dlg.isVisible())
        self._process_events(50)
        self._process_events(50)
        self.assertFalse(dlg._convert_running)

    def test_close_after_completion_is_safe_and_keeps_changed(self):
        self.make_image("a.jpg")
        dlg = self.make_dialog()
        dlg.show()
        self._process_events(20)
        dlg.start_convert_button.click()
        self.wait_convert(dlg)
        self.assertTrue(dlg.changed)
        dlg.close()
        self._process_events(20)
        self.assertFalse(dlg.isVisible())
        self.assertTrue(dlg.changed)
        self.assertIsNone(dlg._convert_thread)
        self.assert_no_running_threads(dlg)
        self._process_events(30)
        self.assertIsNone(dlg._convert_thread)


if __name__ == "__main__":
    unittest.main()
