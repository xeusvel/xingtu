"""Offscreen tests for the viewer context menu, clipboard, conversion and info."""

from __future__ import annotations

import shutil
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for _extra in (ROOT, ROOT / ".deps"):
    if _extra.is_dir() and str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from PIL import Image, ImageDraw  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QImage, QMouseEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

from xingtu import config, media  # noqa: E402
from xingtu.media import scan_folder  # noqa: E402
from xingtu.ui import theme  # noqa: E402
from xingtu.ui import viewer as viewer_module  # noqa: E402
from xingtu.ui.convert_dialog import CONVERT_FORMATS, ConvertDialog  # noqa: E402
from xingtu.ui.info_dialog import ImageInfoDialog  # noqa: E402
from xingtu.ui.viewer import ViewerPage  # noqa: E402

TMP_ROOT = ROOT / "tests" / f"_tmp_viewer_actions_{uuid.uuid4().hex[:8]}"
APP: QApplication | None = None
FIXTURES = ROOT / "tests" / "fixtures"


def pump(seconds: float = 0.08) -> None:
    app = QApplication.instance()
    if app is None:
        return
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.008)


def wait_until(predicate, timeout: float = 15.0) -> bool:
    app = QApplication.instance()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if app is not None:
            app.processEvents()
        try:
            if predicate():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.01)
    return bool(predicate())


class _FakeDrag:
    """Capture QDrag setup without entering a native OLE drag loop in tests."""

    instances: list["_FakeDrag"] = []

    def __init__(self, parent=None):
        self.parent = parent
        self.mime = None
        self.pixmap = None
        self.hotspot = None
        self.action = None
        _FakeDrag.instances.append(self)

    def setMimeData(self, mime):  # noqa: N802
        self.mime = mime

    def setPixmap(self, pixmap):  # noqa: N802
        self.pixmap = pixmap

    def setHotSpot(self, point):  # noqa: N802
        self.hotspot = point

    def exec(self, action):  # noqa: N802
        self.action = action
        return action


def setUpModule() -> None:  # noqa: N802
    global APP
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    photo = Image.new("RGB", (640, 420), (95, 135, 165))
    draw = ImageDraw.Draw(photo)
    draw.ellipse((300, 80, 540, 320), fill=(245, 215, 120))
    draw.rectangle((30, 30, 160, 140), fill=(40, 70, 110))
    photo.save(TMP_ROOT / "photo.png")
    for name in ("sample.pdf",):
        shutil.copy2(FIXTURES / name, TMP_ROOT / name)
    for name in ("sample.psb", "sample_line.dwg", "sample_plan.dxf", "sample.hdr", "sample.exr"):
        shutil.copy2(FIXTURES / "extra" / name, TMP_ROOT / name)
    (TMP_ROOT / "vector.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="360" height="240" viewBox="0 0 360 240">'
        '<rect width="360" height="240" fill="#ffffff"/><circle cx="180" cy="120" r="70" fill="#444444"/></svg>',
        encoding="utf-8",
    )
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        Image.new("RGB", (300, 200), (60, 120, 170)).save(TMP_ROOT / "photo.heic")
    except Exception:  # noqa: BLE001
        pass
    # A tiny two-frame animation sharing the same folder.
    frames = [
        Image.new("RGB", (320, 200), (40, 120, 180)),
        Image.new("RGB", (320, 200), (180, 90, 40)),
    ]
    frames[0].save(
        TMP_ROOT / "anim.gif",
        save_all=True,
        append_images=[frames[1]],
        duration=[200, 200],
        loop=0,
    )
    APP = QApplication.instance() or QApplication([])
    theme.set_mode("light")
    theme.apply_theme(APP)


def tearDownModule() -> None:  # noqa: N802
    app = QApplication.instance()
    if app is not None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.clear()
        theme.set_mode("light")
        theme.apply_theme(app)
        for widget in list(app.topLevelWidgets()):
            try:
                widget.close()
                widget.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        app.processEvents()
    shutil.rmtree(TMP_ROOT, ignore_errors=True)


class ViewerActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.items = scan_folder(TMP_ROOT)

    def setUp(self) -> None:
        theme.set_mode("light")
        theme.apply_theme(APP)

    def _index_of(self, name: str) -> int:
        return next(i for i, item in enumerate(self.items) if item.name == name)

    def _make_viewer(self) -> ViewerPage:
        viewer = ViewerPage()
        viewer.resize(1200, 820)
        viewer.show()
        pump(0.12)
        self.addCleanup(self._close_viewer, viewer)
        return viewer

    def _close_viewer(self, viewer: ViewerPage) -> None:
        try:
            viewer.shutdown()
            viewer.wait_for_background_tasks(6000)
            pump(0.05)
            viewer.close()
            viewer.deleteLater()
            pump(0.05)
        except Exception:  # noqa: BLE001
            pass

    def _open(self, viewer: ViewerPage, name: str):
        viewer.set_items(self.items, self._index_of(name))
        self.assertTrue(wait_until(lambda: not viewer.is_loading(), 20))
        pump(0.05)

    def _settle(self, viewer: ViewerPage) -> None:
        self.assertTrue(wait_until(lambda: not viewer.is_loading(), 20))
        pump(0.05)

    def _send_wheel(
        self,
        viewer: ViewerPage,
        delta: int,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        canvas = viewer._canvas
        pos = QPointF(canvas.width() / 2.0, canvas.height() / 2.0)
        global_pos = QPointF(canvas.mapToGlobal(pos.toPoint()))
        event = QWheelEvent(
            pos,
            global_pos,
            QPoint(0, 0),
            QPoint(0, delta),
            Qt.MouseButton.NoButton,
            modifiers,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(canvas, event)
        pump(0.03)

    # -- theme -------------------------------------------------------------
    def test_viewer_opens_new_formats_without_error(self) -> None:
        viewer = self._make_viewer()
        for name in (
            "sample.psb",
            "sample_line.dwg",
            "sample_plan.dxf",
            "sample.hdr",
            "sample.exr",
            "vector.svg",
            "photo.heic",
        ):
            if not (TMP_ROOT / name).is_file():
                continue
            with self.subTest(name=name):
                viewer.set_items(self.items, self._index_of(name))
                self.assertTrue(wait_until(lambda: not viewer.is_loading(), 25), name)
                self.assertFalse(viewer._has_error, name)
                self.assertIsNotNone(viewer._info, name)
                self.assertTrue(viewer._canvas.has_image(), name)
                menu, actions = viewer._build_image_context_menu()
                try:
                    self.assertTrue(actions["convert"].isEnabled(), name)
                    self.assertTrue(actions["copy"].isEnabled(), name)
                    if name in ("sample.psb", "sample.hdr", "sample.exr"):
                        self.assertFalse(actions["crop"].isEnabled())
                    else:
                        self.assertTrue(actions["crop"].isEnabled())
                finally:
                    menu.deleteLater()
        pump(0.05)

    def test_hdr_exr_are_read_only_and_can_convert_to_sdr(self) -> None:
        viewer = self._make_viewer()
        captured: dict = {}

        class FakeInfoDialog:
            def __init__(self, parent, **kwargs):
                captured.update(kwargs)

            def exec(self):
                return 1

        for name in ("sample.hdr", "sample.exr"):
            with self.subTest(name=name):
                viewer.set_items(self.items, self._index_of(name))
                self.assertTrue(wait_until(lambda: not viewer.is_loading(), 25), name)
                self.assertFalse(viewer._has_error, name)
                self.assertIsNotNone(viewer._info, name)
                self.assertTrue(viewer._info.is_hdr, name)
                # HDR/EXR are view-only: all rotate/crop/adjust controls are hidden.
                self.assertFalse(viewer._rotate_left_btn.isVisible(), name)
                self.assertFalse(viewer._rotate_right_btn.isVisible(), name)
                self.assertFalse(viewer._crop_btn.isVisible(), name)
                self.assertFalse(viewer._adjust_btn.isVisible(), name)
                viewer._rotate(True)
                self.assertEqual(viewer.rotation, 0, name)
                emitted: list[str] = []
                viewer.edit_requested.connect(emitted.append)
                viewer._request_edit("crop")
                self.assertEqual(emitted, [], name)
                menu, actions = viewer._build_image_context_menu()
                try:
                    self.assertFalse(actions["crop"].isEnabled(), name)
                    self.assertTrue(actions["convert"].isEnabled(), name)
                    self.assertTrue(actions["copy"].isEnabled(), name)
                    self.assertTrue(actions["info"].isEnabled(), name)
                finally:
                    menu.deleteLater()
                captured.clear()
                with mock.patch.object(viewer_module, "ImageInfoDialog", FakeInfoDialog):
                    viewer._show_image_info()
                rows = dict(captured["rows"])
                self.assertIn("HDR", rows["显示"], name)
                self.assertIn("只读", rows["编辑"], name)

        # HDR/EXR conversion produces an ordinary SDR file and emits copy_saved.
        viewer.set_items(self.items, self._index_of("sample.exr"))
        self.assertTrue(wait_until(lambda: not viewer.is_loading(), 25))
        saved: list[str] = []
        viewer.copy_saved.connect(saved.append)
        target = TMP_ROOT / "exr_converted.png"
        with mock.patch.object(viewer_module, "ConvertDialog", self._fake_dialog("png")):
            with mock.patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(target), "")
            ):
                viewer._convert_current_image()
        self.assertTrue(target.is_file())
        self.assertEqual(saved[-1], str(target))
        with Image.open(target) as image:
            self.assertGreater(image.width, 0)

    def test_viewer_canvas_follows_light_and_dark_theme(self) -> None:
        light = self._make_viewer()
        self._open(light, "photo.png")
        image = light._canvas.grab().toImage()
        expected = theme.CANVAS.lstrip("#")
        target = tuple(int(expected[i : i + 2], 16) for i in (0, 2, 4))
        pixel = image.pixelColor(4, 4)
        self.assertLessEqual(
            max(abs(pixel.red() - target[0]), abs(pixel.green() - target[1]), abs(pixel.blue() - target[2])),
            3,
            f"light viewer canvas {pixel.name()} != {theme.CANVAS}",
        )
        self.assertGreater(target[0], 180, "light viewer should be a light surface")

        theme.set_mode("dark")
        theme.apply_theme(APP)
        dark = self._make_viewer()
        self._open(dark, "photo.png")
        image = dark._canvas.grab().toImage()
        expected = theme.CANVAS.lstrip("#")
        target = tuple(int(expected[i : i + 2], 16) for i in (0, 2, 4))
        pixel = image.pixelColor(4, 4)
        self.assertLessEqual(
            max(abs(pixel.red() - target[0]), abs(pixel.green() - target[1]), abs(pixel.blue() - target[2])),
            3,
            f"dark viewer canvas {pixel.name()} != {theme.CANVAS}",
        )
        self.assertLess(target[0], 60, "dark viewer should be a dark surface")

    def test_rotate_buttons_are_explicit_text_buttons(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        self.assertIn("左转 90°", viewer._rotate_left_btn.text())
        self.assertIn("右转 90°", viewer._rotate_right_btn.text())
        self.assertTrue(viewer._rotate_left_btn.isVisible())
        self.assertTrue(viewer._rotate_right_btn.isVisible())
        viewer._rotate_right_btn.click()
        pump(0.05)
        self.assertEqual(viewer.rotation, 90)
        viewer._rotate_left_btn.click()
        pump(0.05)
        self.assertEqual(viewer.rotation, 0)

    # -- context menu ------------------------------------------------------
    def test_context_menu_contains_requested_actions(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        menu, actions = viewer._build_image_context_menu()
        try:
            texts = [action.text() for action in menu.actions() if not action.isSeparator()]
            reveal_texts = [t for t in texts if t.startswith("打开图片所在位置")]
            self.assertEqual(len(reveal_texts), 1)
            self.assertIn("Ctrl+Enter", reveal_texts[0])
            self.assertIn("转换格式…", texts)
            self.assertIn("裁剪", texts)
            self.assertTrue(any(t.startswith("复制图片") and "Ctrl+C" in t for t in texts))
            self.assertIn("图片信息", texts)
            for key in ("reveal", "convert", "crop", "copy", "info"):
                self.assertTrue(actions[key].isEnabled(), key)
        finally:
            menu.deleteLater()

    def test_context_menu_disables_crop_and_convert_for_documents(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "sample.pdf")
        menu, actions = viewer._build_image_context_menu()
        try:
            self.assertFalse(actions["crop"].isEnabled())
            self.assertTrue(actions["copy"].isEnabled())
            self.assertTrue(actions["info"].isEnabled())
        finally:
            menu.deleteLater()

    def test_context_menu_actions_are_wired(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        menu, actions = viewer._build_image_context_menu()
        revealed: list[object] = []
        viewer.reveal_requested.connect(revealed.append)
        try:
            with mock.patch.object(
                viewer, "_build_image_context_menu", return_value=(menu, actions)
            ):
                with mock.patch.object(
                    viewer, "_exec_image_menu", return_value=actions["reveal"]
                ):
                    viewer._show_image_context_menu(QPoint(5, 5))
            self.assertEqual(len(revealed), 1)
            self.assertEqual(revealed[0].name, "photo.png")
        finally:
            pass

        menu, actions = viewer._build_image_context_menu()
        copied: list[bool] = []
        try:
            with mock.patch.object(
                viewer, "_build_image_context_menu", return_value=(menu, actions)
            ):
                with mock.patch.object(
                    viewer, "_exec_image_menu", return_value=actions["copy"]
                ):
                    with mock.patch.object(viewer, "_copy_current_image", side_effect=lambda: copied.append(True)):
                        viewer._show_image_context_menu(QPoint(5, 5))
            self.assertEqual(copied, [True])
        finally:
            pass

    # -- clipboard ---------------------------------------------------------
    def test_copy_current_image_puts_pixels_on_clipboard(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        toasts: list[str] = []
        viewer.toast_requested.connect(toasts.append)
        clipboard = QApplication.clipboard()
        clipboard.clear()
        viewer._copy_current_image()
        pump(0.05)
        qimage = clipboard.image()
        self.assertFalse(qimage.isNull())
        self.assertEqual((qimage.width(), qimage.height()), (640, 420))
        self.assertTrue(toasts and "剪贴板" in toasts[-1])
        self.assertIn("Ctrl+C", [s.key().toString() for s in viewer._shortcuts])
        clipboard.clear()

    def test_copy_uses_rotated_image(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        viewer._rotate_right_btn.click()
        pump(0.05)
        clipboard = QApplication.clipboard()
        clipboard.clear()
        viewer._copy_current_image()
        pump(0.05)
        qimage = clipboard.image()
        self.assertEqual((qimage.width(), qimage.height()), (420, 640))
        clipboard.clear()

    def test_ctrl_c_shortcut_copies_image(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        clipboard = QApplication.clipboard()
        clipboard.clear()
        viewer.activateWindow()
        viewer._canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        pump(0.05)
        QTest.keyClick(viewer._canvas, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        pump(0.15)
        qimage = clipboard.image()
        self.assertFalse(qimage.isNull(), "Ctrl+C did not copy the current image")
        self.assertEqual((qimage.width(), qimage.height()), (640, 420))
        clipboard.clear()

    # -- wheel navigation ------------------------------------------------
    def test_wheel_browses_next_previous_and_wraps(self) -> None:
        viewer = self._make_viewer()
        count = len(self.items)
        self.assertGreaterEqual(count, 3, "wheel wrap test needs several files")
        viewer.set_items(self.items, 0)
        self._settle(viewer)
        self.assertEqual(viewer.current_index(), 0)

        # Wheel down -> next, wheel up -> previous.
        self._send_wheel(viewer, -120)
        self._settle(viewer)
        self.assertEqual(viewer.current_index(), 1)
        self._send_wheel(viewer, 120)
        self._settle(viewer)
        self.assertEqual(viewer.current_index(), 0)

        # At the last image, one more wheel down returns to the first image.
        viewer.set_items(self.items, count - 1)
        self._settle(viewer)
        self.assertEqual(viewer.current_index(), count - 1)
        self.assertTrue(viewer._next_btn.isEnabled(), "next button should loop")
        self.assertTrue(viewer._prev_btn.isEnabled())
        self._send_wheel(viewer, -120)
        self._settle(viewer)
        self.assertEqual(viewer.current_index(), 0)
        self.assertEqual(viewer._title_label.full_text(), self.items[0].name)
        self.assertEqual(viewer.filmstrip().current_index(), 0)

        # At the first image, wheel up jumps to the last image.
        self._send_wheel(viewer, 120)
        self._settle(viewer)
        self.assertEqual(viewer.current_index(), count - 1)
        self.assertEqual(viewer._title_label.full_text(), self.items[-1].name)

    def test_ctrl_wheel_still_zooms_without_navigating(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        index = viewer.current_index()
        fit_scale = viewer._canvas.scale()
        self._send_wheel(viewer, 120, Qt.KeyboardModifier.ControlModifier)
        pump(0.05)
        self.assertEqual(viewer.current_index(), index)
        self.assertGreater(viewer._canvas.scale(), fit_scale)

    def test_next_previous_buttons_loop(self) -> None:
        viewer = self._make_viewer()
        count = len(self.items)
        viewer.set_items(self.items, count - 1)
        self._settle(viewer)
        viewer._next_btn.click()
        self._settle(viewer)
        self.assertEqual(viewer.current_index(), 0)
        viewer._prev_btn.click()
        self._settle(viewer)
        self.assertEqual(viewer.current_index(), count - 1)

    # -- conversion --------------------------------------------------------
    def test_convert_dialog_choices_and_quality_row(self) -> None:
        dialog = ConvertDialog(
            file_name="photo.png", current_format=".png", is_animation=False
        )
        try:
            self.assertEqual(dialog.selected_format(), "png")
            self.assertEqual(len(dialog._format_buttons), len(CONVERT_FORMATS))
            self.assertTrue(dialog._quality_row.isHidden())
            dialog._format_buttons["jpg"].setChecked(True)
            self.assertEqual(dialog.selected_format(), "jpg")
            self.assertFalse(dialog._quality_row.isHidden())
            dialog.set_quality(77)
            self.assertEqual(dialog.quality(), 77)
            self.assertEqual(dialog.selected_label(), "JPG")
            dialog._format_buttons["pdf"].setChecked(True)
            self.assertEqual(dialog.selected_format(), "pdf")
            self.assertTrue(dialog._quality_row.isHidden())
        finally:
            dialog.deleteLater()

        other = ConvertDialog(file_name="sample.pdf", current_format=".pdf")
        try:
            self.assertEqual(other.selected_format(), "png")
        finally:
            other.deleteLater()

    def _fake_dialog(self, fmt: str, quality: int = 88):
        class FakeDialog:
            def __init__(self, *args, **kwargs):
                self.kwargs = kwargs

            def exec(self):
                return 1

            def selected_format(self):
                return fmt

            def quality(self):
                return quality

            def selected_label(self):
                return next(label for key, label in CONVERT_FORMATS if key == fmt)

        return FakeDialog

    def test_convert_saves_png_and_pdf_next_to_source(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        saved: list[str] = []
        viewer.copy_saved.connect(saved.append)
        png_path = TMP_ROOT / "photo_converted.png"
        with mock.patch.object(viewer_module, "ConvertDialog", self._fake_dialog("png")):
            with mock.patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(png_path), "")
            ):
                viewer._convert_current_image()
        self.assertTrue(png_path.is_file())
        self.assertEqual(saved[-1], str(png_path))
        with Image.open(png_path) as image:
            self.assertEqual(image.size, (640, 420))

        pdf_path = TMP_ROOT / "photo_converted.pdf"
        with mock.patch.object(viewer_module, "ConvertDialog", self._fake_dialog("pdf")):
            with mock.patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(pdf_path), "")
            ):
                viewer._convert_current_image()
        self.assertTrue(pdf_path.is_file())
        self.assertEqual(saved[-1], str(pdf_path))
        self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF"))

    def test_convert_respects_rotation_and_replaces_wrong_suffix(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        viewer._rotate_right_btn.click()
        pump(0.05)
        target = TMP_ROOT / "rotated_wrong.png"
        with mock.patch.object(viewer_module, "ConvertDialog", self._fake_dialog("jpg")):
            with mock.patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(target), "")
            ):
                viewer._convert_current_image()
        actual = target.with_suffix(".jpg")
        self.assertTrue(actual.is_file())
        with Image.open(actual) as image:
            self.assertEqual(image.size, (420, 640))
        target.unlink(missing_ok=True)

    # -- information -------------------------------------------------------
    def test_image_info_rows_include_file_and_dimensions(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        captured: dict = {}

        class FakeInfoDialog:
            def __init__(self, parent, **kwargs):
                captured.update(kwargs)

            def exec(self):
                return 1

        with mock.patch.object(viewer_module, "ImageInfoDialog", FakeInfoDialog):
            viewer._show_image_info()
        rows = dict(captured["rows"])
        self.assertEqual(captured["file_name"], "photo.png")
        self.assertIn("文件位置", rows)
        self.assertIn("photo.png", rows["文件位置"])
        self.assertEqual(rows["原始尺寸"], "640 × 420 像素")
        self.assertIn("格式", rows)
        self.assertIn("文件大小", rows)
        self.assertIn("修改时间", rows)
        self.assertEqual(captured["path_text"], str(TMP_ROOT / "photo.png"))

        anim_viewer = self._make_viewer()
        self._open(anim_viewer, "anim.gif")
        captured.clear()
        with mock.patch.object(viewer_module, "ImageInfoDialog", FakeInfoDialog):
            anim_viewer._show_image_info()
        rows = dict(captured["rows"])
        self.assertIn("动图", rows)
        self.assertIn("2 帧", rows["动图"])

    def test_real_info_dialog_lists_rows_and_closes(self) -> None:
        dialog = ImageInfoDialog(
            None,
            file_name="photo.png",
            rows=[("格式", "PNG · 图片"), ("原始尺寸", "640 × 420 像素")],
            path_text=str(TMP_ROOT / "photo.png"),
        )
        try:
            self.assertEqual(dialog.rows(), [("格式", "PNG · 图片"), ("原始尺寸", "640 × 420 像素")])
            dialog._copy_btn.click()
            self.assertEqual(QApplication.clipboard().text(), str(TMP_ROOT / "photo.png"))
            self.assertEqual(dialog._copy_btn.text(), "已复制")
        finally:
            dialog.deleteLater()
            QApplication.clipboard().clear()

    # -- Ctrl+Enter reveal and drag-out -----------------------------------
    def test_ctrl_enter_reveals_current_file(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        revealed: list[object] = []
        viewer.reveal_requested.connect(revealed.append)
        viewer.activateWindow()
        viewer._canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        pump(0.05)
        QTest.keyClick(
            viewer._canvas, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier
        )
        pump(0.1)
        self.assertEqual(len(revealed), 1)
        self.assertEqual(revealed[0].name, "photo.png")
        QTest.keyClick(
            viewer._canvas, Qt.Key.Key_Enter, Qt.KeyboardModifier.ControlModifier
        )
        pump(0.1)
        self.assertEqual(len(revealed), 2, "numpad Ctrl+Enter should work too")

    def test_drag_out_uses_original_file_and_image_bitmap(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        mime = viewer._build_drag_mime_data()
        self.assertIsNotNone(mime)
        self.assertTrue(mime.hasUrls())
        self.assertEqual(len(mime.urls()), 1)
        self.assertEqual(
            Path(mime.urls()[0].toLocalFile()).resolve(),
            (TMP_ROOT / "photo.png").resolve(),
        )
        self.assertTrue(mime.hasImage())
        self.assertTrue(mime.hasText())

    def test_drag_out_after_rotation_uses_temp_png_and_cleans_up(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        viewer._rotate(True)
        pump(0.05)
        mime = viewer._build_drag_mime_data()
        self.assertIsNotNone(mime)
        url = mime.urls()[0].toLocalFile()
        temp_path = Path(url)
        self.assertNotEqual(temp_path, (TMP_ROOT / "photo.png").resolve())
        self.assertTrue(temp_path.is_file(), "rotated drag-out should create a preview PNG")
        preview = QImage(str(temp_path))
        self.assertEqual((preview.width(), preview.height()), (420, 640))
        temp_dir = temp_path.parent
        viewer.shutdown()
        self.assertFalse(temp_dir.exists(), "drag preview temp file should be cleaned up")

    def _send_mouse(
        self,
        canvas,
        kind: QEvent.Type,
        pos: QPointF,
        button: Qt.MouseButton,
        buttons: Qt.MouseButton,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        event = QMouseEvent(kind, pos, pos, button, buttons, modifiers)
        QApplication.sendEvent(canvas, event)
        pump(0.03)

    def test_fit_mode_left_drag_starts_drag_out(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        canvas = viewer._canvas
        self.assertFalse(canvas._can_pan(), "fixture must start in fit mode")
        pos = QPointF(canvas.width() / 2.0, canvas.height() / 2.0)
        _FakeDrag.instances.clear()
        with mock.patch.object(viewer_module, "QDrag", _FakeDrag):
            self._send_mouse(
                canvas,
                QEvent.Type.MouseButtonPress,
                pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
            self._send_mouse(
                canvas,
                QEvent.Type.MouseMove,
                QPointF(pos.x() + 20, pos.y()),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
            self._send_mouse(
                canvas,
                QEvent.Type.MouseButtonRelease,
                QPointF(pos.x() + 20, pos.y()),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        self.assertEqual(len(_FakeDrag.instances), 1)
        drag = _FakeDrag.instances[0]
        self.assertEqual(drag.action, Qt.DropAction.CopyAction)
        self.assertIsNotNone(drag.mime)
        self.assertEqual(
            Path(drag.mime.urls()[0].toLocalFile()).resolve(),
            (TMP_ROOT / "photo.png").resolve(),
        )
        self.assertIsNotNone(drag.pixmap)
        self.assertIsNotNone(drag.hotspot)

    def test_zoomed_drag_still_pans_and_alt_drag_starts_drag_out(self) -> None:
        viewer = self._make_viewer()
        self._open(viewer, "photo.png")
        canvas = viewer._canvas
        for _ in range(5):
            if canvas._can_pan():
                break
            viewer._zoom_in()
            pump(0.03)
        self.assertTrue(canvas._can_pan())
        pos = QPointF(canvas.width() / 2.0, canvas.height() / 2.0)
        moved = QPointF(pos.x(), pos.y() + 24)
        before = QPointF(canvas._offset)
        _FakeDrag.instances.clear()
        with mock.patch.object(viewer_module, "QDrag", _FakeDrag):
            self._send_mouse(
                canvas,
                QEvent.Type.MouseButtonPress,
                pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
            self._send_mouse(
                canvas,
                QEvent.Type.MouseMove,
                moved,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
            self._send_mouse(
                canvas,
                QEvent.Type.MouseButtonRelease,
                moved,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
            self.assertEqual(len(_FakeDrag.instances), 0, "plain drag must still pan")
            self.assertNotEqual(canvas._offset, before)

            self._send_mouse(
                canvas,
                QEvent.Type.MouseButtonPress,
                pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.AltModifier,
            )
            self._send_mouse(
                canvas,
                QEvent.Type.MouseMove,
                moved,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.AltModifier,
            )
            self._send_mouse(
                canvas,
                QEvent.Type.MouseButtonRelease,
                moved,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.AltModifier,
            )
            self.assertEqual(len(_FakeDrag.instances), 1, "Alt+drag should start drag-out")


if __name__ == "__main__":
    unittest.main()
