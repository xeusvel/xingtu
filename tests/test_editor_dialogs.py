"""Offscreen GUI tests for the crop / adjust-compress dialogs of 星图.

Run from the project root:
    python -m unittest tests.test_editor_dialogs -v

The platform/font environment is configured before Qt is imported.  Native
file dialogs and message boxes are mocked so the tests never block.  Temp
images live in ``tests/fixtures/editor`` and are cleaned up afterwards.
(``tempfile.mkdtemp`` is avoided: in this sandbox it creates folders the
process cannot write into.)
"""

from __future__ import annotations

import os
import shutil
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "editor"
os.environ.setdefault("XINGTU_DATA_DIR", str(FIXTURE_DIR / "_data"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import xingtu  # noqa: E402,F401  (adds .deps to sys.path)

from PIL import Image  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox  # noqa: E402

from xingtu import imaging, rendering  # noqa: E402
from xingtu.media import format_size  # noqa: E402
from xingtu.ui import theme  # noqa: E402
from xingtu.ui.adjust_dialog import AdjustDialog  # noqa: E402
from xingtu.ui.crop_dialog import (  # noqa: E402
    CropDialog,
    apply_ratio_to_crop,
    clamp_crop_box,
    crop_dimensions,
    move_crop_box,
    new_crop_box,
    resize_crop_box,
)

PNG_FILTER = "PNG 图片（无损） (*.png)"
JPG_FILTER = "JPG 图片 (*.jpg *.jpeg *.jpe *.jfif)"
WEBP_FILTER = "WebP 图片 (*.webp)"


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["xingtu-tests"])
    theme.apply_theme(app)
    return app


def pattern_image(width: int, height: int, mode: str = "RGB") -> Image.Image:
    """Per-pixel unique colours: any off-by-one crop is detectable."""

    image = Image.new("RGB", (width, height))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            pixels[x, y] = (
                (x * 17 + 3) % 256,
                (y * 23 + 7) % 256,
                ((x * 5 + y * 7) * 3 + 11) % 256,
            )
    if mode != "RGB":
        image = image.convert(mode)
    return image


def noise_image(width: int, height: int) -> Image.Image:
    image = Image.new("RGB", (width, height))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            value = (x * 7919 + y * 104729 + x * y * 31) % 256
            pixels[x, y] = (
                value,
                (value * 37 + 11) % 256,
                (value * 91 + 200) % 256,
            )
    return image


class _DialogTestCase(unittest.TestCase):
    app: QApplication

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.app = _ensure_app()

    def setUp(self) -> None:
        FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
        self.tmp = FIXTURE_DIR / f"tmp_dialogs_{uuid.uuid4().hex[:10]}"
        self.tmp.mkdir()
        self._dialogs: list = []
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        for dialog in reversed(self._dialogs):
            try:
                dialog.close()
                dialog.deleteLater()
            except RuntimeError:
                pass
        self._dialogs.clear()
        try:
            self.app.processEvents()
        except RuntimeError:
            pass
        for _ in range(3):
            try:
                shutil.rmtree(self.tmp)
                return
            except OSError:
                time.sleep(0.02)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- event-loop helpers -------------------------------------------
    def _pump(self, predicate=None, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            self.app.processEvents()
            if predicate is None or predicate():
                return True
            if time.monotonic() > deadline:
                return False
            time.sleep(0.01)

    def _wait_loaded(self, dialog, timeout: float = 15.0):
        ok = self._pump(lambda: dialog._is_loaded or bool(dialog._load_error), timeout)
        self.assertTrue(ok, "对话框在限定时间内没有完成加载")
        self.app.processEvents()
        return dialog

    def _open_crop(self, source, **kwargs) -> CropDialog:
        dialog = CropDialog(source, **kwargs)
        self._dialogs.append(dialog)
        dialog.resize(1040, 740)
        dialog.show()
        self._wait_loaded(dialog)
        return dialog

    def _open_adjust(self, source, **kwargs) -> AdjustDialog:
        dialog = AdjustDialog(source, **kwargs)
        self._dialogs.append(dialog)
        dialog.resize(1040, 740)
        dialog.show()
        self._wait_loaded(dialog)
        return dialog

    def _wait_estimate(self, dialog, timeout: float = 15.0) -> int:
        ok = self._pump(lambda: dialog.estimated_bytes is not None, timeout)
        self.assertTrue(ok, f"估算未完成；当前标签：{dialog._estimate_label.text()}")
        self.app.processEvents()
        return int(dialog.estimated_bytes)

    # -- file helpers ---------------------------------------------------
    def _pattern_file(self, name: str = "sample.png", size=(320, 240)) -> Path:
        path = self.tmp / name
        pattern_image(*size).save(path)
        return path

    def _noise_file(self, name: str = "noise.png", size=(240, 160)) -> Path:
        path = self.tmp / name
        noise_image(*size).save(path)
        return path

    def _save_patches(self, path, selected_filter: str = ""):
        """Return the stack of mocks needed to run a save without real dialogs."""

        return (
            mock.patch.object(
                QFileDialog,
                "getSaveFileName",
                return_value=(str(path), selected_filter),
            ),
            mock.patch.object(QMessageBox, "information"),
            mock.patch.object(QMessageBox, "critical"),
            mock.patch.object(QMessageBox, "question"),
        )


# ===========================================================================
# Pure crop geometry (no widgets involved)
# ===========================================================================


class CropGeometryTests(unittest.TestCase):
    def test_crop_dimensions(self) -> None:
        self.assertEqual(crop_dimensions((5, 7, 25, 19)), (20, 12))
        self.assertEqual(crop_dimensions((0, 0, 0, 0)), (0, 0))

    def test_clamp_crop_box_rounds_sorts_and_clamps(self) -> None:
        self.assertEqual(clamp_crop_box((-10, -5, 200, 300), (100, 80)), (0, 0, 100, 80))
        self.assertEqual(clamp_crop_box((70, 60, 20, 10), (100, 80)), (20, 10, 70, 60))
        self.assertEqual(
            clamp_crop_box((1.2, 2.8, 10.6, 20.4), (100, 80)), (1, 3, 11, 20)
        )
        # Minimum size expands toward the inside.
        self.assertEqual(clamp_crop_box((5, 5, 5, 5), (100, 80), min_size=8), (5, 5, 13, 13))
        self.assertEqual(clamp_crop_box((98, 78, 99, 79), (100, 80), min_size=8), (92, 72, 100, 80))
        self.assertEqual(clamp_crop_box((0, 0, 10, 10), (0, 0)), (0, 0, 0, 0))

    def test_move_clamps_and_preserves_size(self) -> None:
        self.assertEqual(move_crop_box((10, 20, 50, 60), 5, -7, (100, 80)), (15, 13, 55, 53))
        self.assertEqual(move_crop_box((10, 20, 50, 60), -50, -50, (100, 80)), (0, 0, 40, 40))
        self.assertEqual(move_crop_box((10, 20, 50, 60), 500, 500, (100, 80)), (60, 40, 100, 80))
        self.assertEqual(move_crop_box((0, 0, 100, 80), 10, 10, (100, 80)), (0, 0, 100, 80))

    def test_free_resize_all_eight_handles(self) -> None:
        image_size = (100, 100)
        full = (0, 0, 100, 100)
        cases = {
            "se": ((0, 0, 100, 100), (60, 70), (0, 0, 60, 70)),
            "nw": ((0, 0, 100, 100), (20, 30), (20, 30, 100, 100)),
            "ne": ((0, 0, 100, 100), (70, 20), (0, 20, 70, 100)),
            "sw": ((0, 0, 100, 100), (25, 65), (25, 0, 100, 65)),
            "e": ((0, 0, 100, 100), (50, 13), (0, 0, 50, 100)),
            "w": ((0, 0, 100, 100), (40, 13), (40, 0, 100, 100)),
            "n": ((0, 0, 100, 100), (77, 25), (0, 25, 100, 100)),
            "s": ((0, 0, 100, 100), (77, 80), (0, 0, 100, 80)),
        }
        for handle, (crop, pointer, expected) in cases.items():
            with self.subTest(handle=handle):
                self.assertEqual(
                    resize_crop_box(crop, handle, pointer, image_size, None, 8), expected
                )

    def test_free_resize_clamps_to_image_and_min_size(self) -> None:
        crop = (10, 10, 40, 40)
        self.assertEqual(resize_crop_box(crop, "se", (12, 12), (100, 100), None, 8), (10, 10, 18, 18))
        self.assertEqual(resize_crop_box(crop, "se", (500, 500), (100, 100), None, 8), (10, 10, 100, 100))
        self.assertEqual(resize_crop_box(crop, "nw", (-50, -50), (100, 100), None, 8), (0, 0, 40, 40))
        self.assertEqual(resize_crop_box(crop, "e", (0, 0), (100, 100), None, 8), (10, 10, 18, 40))
        self.assertEqual(resize_crop_box(crop, "n", (0, 999), (100, 100), None, 8), (10, 32, 40, 40))

    def test_locked_resize_corner_uses_dominant_axis(self) -> None:
        full = (0, 0, 400, 300)
        # Mostly horizontal drag -> width drives, square follows.
        self.assertEqual(
            resize_crop_box(full, "se", (150, 20), (400, 300), ratio=1.0, min_size=8),
            (0, 0, 150, 150),
        )
        # Mostly vertical drag -> height drives.
        self.assertEqual(
            resize_crop_box(full, "se", (20, 200), (400, 300), ratio=1.0, min_size=8),
            (0, 0, 200, 200),
        )

    def test_locked_resize_clamps_to_available_space(self) -> None:
        full = (0, 0, 400, 300)
        self.assertEqual(
            resize_crop_box(full, "se", (400, 300), (400, 300), ratio=16 / 9, min_size=8),
            (0, 0, 400, 225),
        )
        # Anchor at 100,100 leaves 300x200 of room.
        crop = (100, 100, 300, 250)
        result = resize_crop_box(
            crop, "se", (999, 999), (400, 300), ratio=16 / 9, min_size=8
        )
        self.assertEqual(result, (100, 100, 400, 269))
        self.assertTrue(all(0 <= v <= limit for v, limit in zip(result, (400, 300, 400, 300))))

    def test_locked_resize_edges_keep_ratio(self) -> None:
        crop = (50, 50, 250, 200)
        east = resize_crop_box(crop, "e", (350, 0), (400, 300), ratio=4 / 3, min_size=8)
        self.assertEqual(east, (50, 50, 350, 275))
        south = resize_crop_box(crop, "s", (0, 250), (400, 300), ratio=4 / 3, min_size=8)
        self.assertEqual(south, (50, 50, 317, 250))
        north = resize_crop_box(crop, "n", (0, 100), (400, 300), ratio=4 / 3, min_size=8)
        self.assertEqual(north[3], 200)
        self.assertEqual(north[1], 200 - (north[3] - north[1]))
        self.assertEqual(north[0], 50)
        self.assertAlmostEqual((north[2] - north[0]) / (north[3] - north[1]), 4 / 3, delta=0.02)
        west = resize_crop_box(crop, "w", (100, 0), (400, 300), ratio=4 / 3, min_size=8)
        self.assertEqual(west[2], 250)
        self.assertAlmostEqual((west[2] - west[0]) / (west[3] - west[1]), 4 / 3, delta=0.02)

    def test_locked_resize_respects_min_size(self) -> None:
        full = (0, 0, 400, 300)
        result = resize_crop_box(full, "se", (2, 2), (400, 300), ratio=16 / 9, min_size=20)
        width, height = crop_dimensions(result)
        self.assertGreaterEqual(width, 20)
        self.assertGreaterEqual(height, 20)
        self.assertLessEqual(width, 400)
        self.assertLessEqual(height, 300)
        self.assertAlmostEqual(width / height, 16 / 9, delta=0.05)

    def test_new_crop_box_free(self) -> None:
        self.assertEqual(new_crop_box((300, 250), (50, 100), (400, 300)), (50, 100, 300, 250))
        self.assertEqual(new_crop_box((50, 100), (300, 250), (400, 300)), (50, 100, 300, 250))
        # A tiny drag still yields the minimum size.
        tiny = new_crop_box((20, 20), (21, 21), (400, 300), min_size=8)
        self.assertEqual(tiny, (20, 20, 28, 28))
        # Near the bottom-right edge the minimum box grows inward.
        edge = new_crop_box((400, 300), (400, 300), (400, 300), min_size=8)
        self.assertEqual(edge, (392, 292, 400, 300))
        # Dragging upwards / leftwards builds the same rectangle.
        self.assertEqual(new_crop_box((300, 250), (50, 100), (400, 300)), (50, 100, 300, 250))

    def test_new_crop_box_locked_ratio(self) -> None:
        square = new_crop_box((50, 50), (150, 80), (400, 300), ratio=1.0, min_size=8)
        self.assertEqual(square, (50, 50, 150, 150))
        tall = new_crop_box((50, 50), (60, 140), (400, 300), ratio=1.0, min_size=8)
        self.assertEqual(tall, (50, 50, 140, 140))
        wide = new_crop_box((50, 50), (50, 140), (400, 300), ratio=16 / 9, min_size=8)
        self.assertEqual(wide[3], 140)
        self.assertAlmostEqual(crop_dimensions(wide)[0] / crop_dimensions(wide)[1], 16 / 9, delta=0.03)
        # Dragging left/up from an anchor on the right half.
        leftwards = new_crop_box((350, 250), (100, 120), (400, 300), ratio=1.0, min_size=8)
        self.assertEqual(leftwards, (100, 250 - 250, 350, 250))
        self.assertEqual(crop_dimensions(leftwards), (250, 250))
        # Dragged beyond the image bounds: stays inside.
        clamped = new_crop_box((300, 200), (999, 999), (400, 300), ratio=1.0, min_size=8)
        self.assertEqual(clamped, (300, 200, 400, 300))

    def test_apply_ratio_to_crop(self) -> None:
        full = (0, 0, 400, 300)
        self.assertEqual(apply_ratio_to_crop(full, (400, 300), 1.0, 8), (50, 0, 350, 300))
        wide = apply_ratio_to_crop(full, (400, 300), 16 / 9, 8)
        self.assertEqual(wide, (0, 38, 400, 263))
        self.assertEqual(crop_dimensions(wide), (400, 225))
        self.assertEqual(apply_ratio_to_crop(full, (400, 300), 4 / 3, 8), full)
        # Portrait image gets a square using the shorter side.
        portrait = apply_ratio_to_crop((0, 0, 300, 400), (300, 400), 1.0, 8)
        self.assertEqual(portrait, (0, 50, 300, 350))
        # A tiny selection is lifted to the minimum size around its centre.
        tiny = apply_ratio_to_crop((10, 10, 20, 20), (400, 300), 16 / 9, 8)
        width, height = crop_dimensions(tiny)
        self.assertGreaterEqual(width, 15)
        self.assertGreaterEqual(height, 8)
        self.assertAlmostEqual(width / height, 16 / 9, delta=0.08)
        self.assertTrue(0 <= tiny[0] < tiny[2] <= 400)
        self.assertTrue(0 <= tiny[1] < tiny[3] <= 300)

    def test_apply_ratio_handles_odd_sizes(self) -> None:
        result = apply_ratio_to_crop((0, 0, 401, 401), (401, 401), 4 / 3, 8)
        width, height = crop_dimensions(result)
        self.assertEqual(width, 401)
        self.assertIn(height, (300, 301))
        self.assertTrue(0 <= result[0] < result[2] <= 401)
        self.assertTrue(0 <= result[1] < result[3] <= 401)


# ===========================================================================
# CropDialog
# ===========================================================================


class CropDialogTests(_DialogTestCase):
    def test_loads_and_defaults_to_full_image(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        self.assertTrue(dialog._is_loaded)
        self.assertEqual(dialog._load_error, "")
        self.assertEqual(dialog.canvas.crop_box(), (0, 0, 320, 240))
        self.assertEqual(dialog._orig_size_value.text(), "320 × 240 px")
        self.assertEqual(dialog._crop_size_value.text(), "320 × 240 px")
        self.assertIn("1.33", dialog._ratio_value.text())
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertTrue(dialog._ratio_buttons["free"].isChecked())
        self.assertFalse(dialog._ratio_buttons["1:1"].isChecked())
        self.assertIn("sample.png", dialog._subtitle_label.text())
        # Default save name follows the contract.
        expected = str(imaging.suggested_copy_path(source, "裁剪", ".png"))
        self.assertIn("sample_裁剪.png", expected)
        # Canvas is not blank.
        pixmap = dialog.grab()
        self.assertFalse(pixmap.isNull())
        self.assertEqual(pixmap.size(), dialog.size())

    def test_chips_blue_ratio_and_reset(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        canvas = dialog.canvas
        minimum = canvas.min_crop_pixels()

        dialog._ratio_buttons["16:9"].click()
        self.app.processEvents()
        self.assertEqual(canvas.crop_box(), (0, 30, 320, 210))
        self.assertTrue(dialog._ratio_buttons["16:9"].isChecked())
        self.assertFalse(dialog._ratio_buttons["free"].isChecked())
        self.assertEqual(dialog._crop_size_value.text(), "320 × 180 px")
        self.assertIn("16:9", dialog._ratio_hint.text())

        dialog._ratio_buttons["1:1"].click()
        self.app.processEvents()
        prev = (0, 30, 320, 210)
        self.assertEqual(
            canvas.crop_box(), apply_ratio_to_crop(prev, (320, 240), 1.0, minimum)
        )
        width, height = crop_dimensions(canvas.crop_box())
        self.assertEqual(width, height)

        dialog._ratio_buttons["4:3"].click()
        self.app.processEvents()
        expected = apply_ratio_to_crop(canvas.crop_box(), (320, 240), 4 / 3, minimum)
        self.assertEqual(canvas.crop_box(), expected)
        self.assertAlmostEqual(
            crop_dimensions(canvas.crop_box())[0] / crop_dimensions(canvas.crop_box())[1],
            4 / 3,
            delta=0.02,
        )

        # "Original ratio" locks to the image's own 4:3.
        dialog._ratio_buttons["original"].click()
        self.app.processEvents()
        self.assertAlmostEqual(canvas.ratio(), 4 / 3, places=5)
        self.assertIn("原图宽高比", dialog._ratio_hint.text())

        # "Free" keeps the selection but removes the constraint.
        before_free = canvas.crop_box()
        dialog._ratio_buttons["free"].click()
        self.app.processEvents()
        self.assertIsNone(canvas.ratio())
        self.assertEqual(canvas.crop_box(), before_free)
        self.assertIn("自由", dialog._ratio_hint.text())

        # Reset goes back to the full image and frees the ratio.
        dialog._ratio_buttons["16:9"].click()
        self.app.processEvents()
        dialog.reset_button.click()
        self.app.processEvents()
        self.assertEqual(canvas.crop_box(), (0, 0, 320, 240))
        self.assertIsNone(canvas.ratio())
        self.assertTrue(dialog._ratio_buttons["free"].isChecked())
        self.assertEqual(dialog._crop_size_value.text(), "320 × 240 px")

    def test_handle_drag_resizes_and_ratio_lock_is_enforced(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        canvas = dialog.canvas
        box = (0, 0, 320, 240)

        start = canvas.img_to_widget(320, 240).toPoint()
        target = canvas.img_to_widget(240, 180).toPoint()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        self.app.processEvents()
        QTest.mouseMove(canvas, target, 5)
        self.app.processEvents()
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
        self.app.processEvents()

        pointer = canvas.widget_to_img(target.x(), target.y())
        expected = resize_crop_box(box, "se", pointer, (320, 240), None, canvas.min_crop_pixels())
        self.assertEqual(canvas.crop_box(), expected)
        self.assertEqual(crop_dimensions(canvas.crop_box()), (240, 180))
        self.assertEqual(dialog._crop_size_value.text(), "240 × 180 px")

        # Now lock 16:9 and drag the south-east handle again.
        dialog._ratio_buttons["16:9"].click()
        self.app.processEvents()
        locked_start_box = canvas.crop_box()
        # 16:9 from the 240x180 crop was normalised around the centre.
        self.assertAlmostEqual(
            crop_dimensions(locked_start_box)[0] / crop_dimensions(locked_start_box)[1],
            16 / 9,
            delta=0.02,
        )
        x0, y0, x1, y1 = locked_start_box
        start = canvas.img_to_widget(x1, y1).toPoint()
        target = canvas.img_to_widget(x0 + 160, y0 + 90).toPoint()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        self.app.processEvents()
        QTest.mouseMove(canvas, target, 5)
        self.app.processEvents()
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
        self.app.processEvents()
        pointer = canvas.widget_to_img(target.x(), target.y())
        expected = resize_crop_box(
            locked_start_box, "se", pointer, (320, 240), 16 / 9, canvas.min_crop_pixels()
        )
        self.assertEqual(canvas.crop_box(), expected)
        width, height = crop_dimensions(canvas.crop_box())
        self.assertGreater(width, 0)
        self.assertGreater(height, 0)
        self.assertAlmostEqual(width / height, 16 / 9, delta=0.03)
        self.assertTrue(0 <= expected[0] < expected[2] <= 320)
        self.assertTrue(0 <= expected[1] < expected[3] <= 240)

    def test_move_inside_then_draw_new_selection_outside(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        canvas = dialog.canvas
        canvas.set_crop_box((40, 40, 160, 140))
        self.app.processEvents()
        self.assertEqual(canvas.crop_box(), (40, 40, 160, 140))

        # Move from the centre of the selection.
        press = canvas.img_to_widget(100, 90).toPoint()
        move = canvas.img_to_widget(140, 110).toPoint()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, press)
        self.app.processEvents()
        QTest.mouseMove(canvas, move, 5)
        self.app.processEvents()
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, move)
        self.app.processEvents()
        start_img = canvas.widget_to_img(press.x(), press.y())
        cur_img = canvas.widget_to_img(move.x(), move.y())
        moved = move_crop_box(
            (40, 40, 160, 140),
            round(cur_img[0] - start_img[0]),
            round(cur_img[1] - start_img[1]),
            (320, 240),
        )
        self.assertEqual(canvas.crop_box(), moved)
        self.assertEqual(crop_dimensions(canvas.crop_box()), (120, 100))
        self.assertGreater(canvas.crop_box()[0], 40)

        # Press outside the (now moved) selection and drag a brand-new box.
        current = canvas.crop_box()
        press = canvas.img_to_widget(20, 215).toPoint()
        target = canvas.img_to_widget(130, 235).toPoint()
        self.assertFalse(canvas._crop_widget_rect().contains(press))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, press)
        self.app.processEvents()
        QTest.mouseMove(canvas, target, 5)
        self.app.processEvents()
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
        self.app.processEvents()
        anchor_img = canvas.widget_to_img(press.x(), press.y())
        target_img = canvas.widget_to_img(target.x(), target.y())
        expected = new_crop_box(
            (round(anchor_img[0]), round(anchor_img[1])),
            target_img,
            (320, 240),
            None,
            canvas.min_crop_pixels(),
        )
        self.assertEqual(canvas.crop_box(), expected)
        self.assertNotEqual(canvas.crop_box(), current)
        width, height = crop_dimensions(canvas.crop_box())
        self.assertGreater(width, 80)
        self.assertLess(height, 60)

    def test_click_on_backdrop_keeps_previous_selection(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        canvas = dialog.canvas
        canvas.set_crop_box((80, 60, 200, 160))
        self.app.processEvents()
        point = canvas.img_to_widget(20, 220).toPoint()
        self.assertFalse(canvas._crop_widget_rect().contains(point))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        self.app.processEvents()
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        self.app.processEvents()
        self.assertEqual(canvas.crop_box(), (80, 60, 200, 160))

    def test_new_selection_with_locked_ratio(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        canvas = dialog.canvas
        dialog._ratio_buttons["1:1"].click()
        self.app.processEvents()
        # Full-height square; shrink it by dragging the south-east handle.
        start = canvas.img_to_widget(280, 240).toPoint()
        mid = canvas.img_to_widget(160, 120).toPoint()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        self.app.processEvents()
        QTest.mouseMove(canvas, mid, 5)
        self.app.processEvents()
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, mid)
        self.app.processEvents()
        self.assertAlmostEqual(
            crop_dimensions(canvas.crop_box())[0] / crop_dimensions(canvas.crop_box())[1],
            1.0,
            delta=0.02,
        )
        small = canvas.crop_box()
        # Now drag a fresh square outside it (bottom-right empty region).
        press = canvas.img_to_widget(small[2] + 20, small[3] + 15).toPoint()
        target = canvas.img_to_widget(small[2] + 140, small[3] + 80).toPoint()
        self.assertFalse(canvas._crop_widget_rect().contains(press))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, press)
        self.app.processEvents()
        QTest.mouseMove(canvas, target, 5)
        self.app.processEvents()
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
        self.app.processEvents()
        width, height = crop_dimensions(canvas.crop_box())
        self.assertGreater(width, 20)
        self.assertEqual(width, height)
        self.assertTrue(0 <= canvas.crop_box()[0] < canvas.crop_box()[2] <= 320)
        self.assertTrue(0 <= canvas.crop_box()[1] < canvas.crop_box()[3] <= 240)

    def test_arrow_keys_nudge_the_selection(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        canvas = dialog.canvas
        canvas.set_crop_box((20, 20, 100, 80))
        canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        QTest.keyClick(canvas, Qt.Key.Key_Right)
        self.assertEqual(canvas.crop_box(), (21, 20, 101, 80))
        QTest.keyClick(canvas, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(canvas.crop_box(), (21, 30, 101, 90))
        QTest.keyClick(canvas, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(canvas.crop_box(), (21, 20, 101, 80))
        # Clamped at the top-left corner.
        canvas.set_crop_box((0, 0, 80, 60))
        QTest.keyClick(canvas, Qt.Key.Key_Left)
        QTest.keyClick(canvas, Qt.Key.Key_Up)
        self.assertEqual(canvas.crop_box(), (0, 0, 80, 60))

    def test_coordinate_mapping_roundtrip_and_adaptive_fit(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        canvas = dialog.canvas
        for size in ((1040, 740), (920, 640), (1200, 830)):
            dialog.resize(*size)
            self._pump(lambda: dialog.size() == type(dialog.size())(*size), 2.0)
            self.app.processEvents()
            fit = canvas._fit_rect()
            self.assertGreater(fit.width(), 100)
            self.assertGreater(fit.height(), 100)
            self.assertAlmostEqual(fit.width() / fit.height(), 320 / 240, places=6)
            self.assertGreaterEqual(fit.left(), 0)
            self.assertGreaterEqual(fit.top(), 0)
            self.assertLessEqual(fit.right(), canvas.width() + 0.01)
            self.assertLessEqual(fit.bottom(), canvas.height() + 0.01)
            for x, y in ((0, 0), (320, 240), (160, 120), (31.5, 199.25), (319.9, 0.1)):
                point = canvas.img_to_widget(x, y)
                back_x, back_y = canvas.widget_to_img(point.x(), point.y())
                self.assertAlmostEqual(back_x, x, places=6)
                self.assertAlmostEqual(back_y, y, places=6)
            # The image rect scales with the window.
        self.assertGreater(canvas._fit_rect().width(), 0)

    def test_portrait_image_fit_uses_height(self) -> None:
        source = self._pattern_file(name="portrait.png", size=(120, 240))
        dialog = self._open_crop(source)
        canvas = dialog.canvas
        fit = canvas._fit_rect()
        self.assertAlmostEqual(fit.width() / fit.height(), 0.5, places=6)
        self.assertLess(fit.width(), fit.height())
        point = canvas.img_to_widget(60, 120)
        self.assertAlmostEqual(point.x(), canvas.width() / 2, delta=0.6)
        self.assertAlmostEqual(point.y(), canvas.height() / 2, delta=0.6)
        self.assertEqual(dialog._crop_size_value.text(), "120 × 240 px")

    def test_window_size_is_resizable_and_has_minimum(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        self.assertEqual(dialog.size().width(), 1040)
        self.assertEqual(dialog.size().height(), 740)
        self.assertGreaterEqual(dialog.minimumWidth(), 900)
        self.assertGreaterEqual(dialog.minimumHeight(), 600)
        dialog.resize(920, 640)
        self._pump(lambda: dialog.width() == 920 and dialog.height() == 640, 2.0)
        self.assertEqual((dialog.width(), dialog.height()), (920, 640))
        dialog.resize(1240, 860)
        self._pump(lambda: dialog.width() == 1240 and dialog.height() == 860, 2.0)
        self.assertEqual((dialog.width(), dialog.height()), (1240, 860))

    def test_save_crop_exact_pixels_and_accepts(self) -> None:
        source = self._pattern_file(size=(320, 240))
        dialog = self._open_crop(source)
        box = (30, 20, 170, 110)
        dialog.canvas.set_crop_box(box)
        self.app.processEvents()
        self.assertEqual(dialog._crop_size_value.text(), "140 × 90 px")
        out = self.tmp / "crop_out.png"
        patches = self._save_patches(out, PNG_FILTER)
        with patches[0], patches[1] as information, patches[2] as critical, patches[3] as question:
            dialog._on_save_clicked()
        self.app.processEvents()
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))
        self.assertEqual(dialog.saved_path, out)
        self.assertTrue(out.exists())
        expected = pattern_image(320, 240).crop(box)
        with Image.open(out) as reopened:
            self.assertEqual(reopened.size, (140, 90))
            self.assertEqual(reopened.convert("RGB").tobytes(), expected.tobytes())
        information.assert_not_called()
        critical.assert_not_called()
        question.assert_not_called()
        self.assertFalse(dialog.isVisible())

    def test_rotation_is_applied_before_cropping(self) -> None:
        base = self.tmp / "rot_src.png"
        pattern_image(120, 80).save(base)
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                dialog = self._open_crop(base, rotation=rotation)
                rotated = imaging.rotate_image(pattern_image(120, 80), rotation // 90)
                width, height = rotated.size
                self.assertEqual(dialog._orig_size_value.text(), f"{width} × {height} px")
                self.assertEqual(dialog.canvas.crop_box(), (0, 0, width, height))
                box = (min(5, width - 20), min(4, height - 20), width - 10, height - 8)
                dialog.canvas.set_crop_box(box)
                self.app.processEvents()
                out = self.tmp / f"rot_{rotation}.png"
                patches = self._save_patches(out, PNG_FILTER)
                with patches[0], patches[1], patches[2], patches[3]:
                    dialog._on_save_clicked()
                self.app.processEvents()
                self.assertEqual(dialog.saved_path, out)
                with Image.open(out) as reopened:
                    self.assertEqual(reopened.size, (box[2] - box[0], box[3] - box[1]))
                    self.assertEqual(
                        reopened.convert("RGB").tobytes(), rotated.crop(box).tobytes()
                    )

    def test_save_dialog_default_path_and_filter(self) -> None:
        source = self._pattern_file(size=(160, 120))
        dialog = self._open_crop(source)
        fake = mock.MagicMock(return_value=("", ""))
        with mock.patch.object(QFileDialog, "getSaveFileName", fake):
            dialog._on_save_clicked()
        fake.assert_called_once()
        args = fake.call_args.args
        self.assertEqual(args[2], str(imaging.suggested_copy_path(source, "裁剪", ".png")))
        self.assertIn("PNG 图片", args[3])
        self.assertTrue(args[4].startswith("PNG 图片"))
        self.assertIsNone(dialog.saved_path)

        # An existing copy pushes the suggestion to _2.
        suggested = imaging.suggested_copy_path(source, "裁剪", ".png")
        suggested.write_bytes(b"existing")
        fake = mock.MagicMock(return_value=("", ""))
        with mock.patch.object(QFileDialog, "getSaveFileName", fake):
            dialog._on_save_clicked()
        self.assertTrue(fake.call_args.args[2].endswith("sample_裁剪_2.png"))

    def test_missing_suffix_is_completed_and_reported(self) -> None:
        source = self._pattern_file(size=(160, 120))
        dialog = self._open_crop(source)
        chosen = self.tmp / "no_suffix"
        patches = self._save_patches(chosen, PNG_FILTER)
        with patches[0], patches[1] as information, patches[2], patches[3]:
            dialog._on_save_clicked()
        self.app.processEvents()
        expected = self.tmp / "no_suffix.png"
        self.assertEqual(dialog.saved_path, expected)
        self.assertTrue(expected.exists())
        self.assertFalse(chosen.exists())
        information.assert_called_once()
        self.assertIn("no_suffix.png", information.call_args.args[2])
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))

    def test_unknown_suffix_gets_image_extension_appended(self) -> None:
        source = self._pattern_file(size=(160, 120))
        dialog = self._open_crop(source)
        chosen = self.tmp / "notes.txt"
        patches = self._save_patches(chosen, PNG_FILTER)
        with patches[0], patches[1] as information, patches[2], patches[3]:
            dialog._on_save_clicked()
        self.app.processEvents()
        expected = self.tmp / "notes.txt.png"
        self.assertEqual(dialog.saved_path, expected)
        self.assertTrue(expected.exists())
        information.assert_called_once()
        self.assertIn("notes.txt.png", information.call_args.args[2])

    def test_suffix_decides_the_format(self) -> None:
        source = self._pattern_file(size=(160, 120))
        dialog = self._open_crop(source)
        out = self.tmp / "as_jpeg.jpg"
        patches = self._save_patches(out, JPG_FILTER)
        with patches[0], patches[1] as information, patches[2], patches[3]:
            dialog._on_save_clicked()
        self.app.processEvents()
        self.assertEqual(dialog.saved_path, out)
        with Image.open(out) as reopened:
            self.assertEqual(reopened.format, "JPEG")
        information.assert_not_called()

    def test_saving_over_source_requires_explicit_confirmation(self) -> None:
        source = self._pattern_file(size=(160, 120))
        original_bytes = source.read_bytes()
        dialog = self._open_crop(source)
        dialog.canvas.set_crop_box((10, 10, 90, 70))
        self.app.processEvents()
        patches = self._save_patches(source, PNG_FILTER)
        with patches[0], patches[1] as information, patches[2] as critical, patches[3] as question:
            question.return_value = QMessageBox.StandardButton.No
            dialog._on_save_clicked()
            self.app.processEvents()
            self.assertEqual(question.call_count, 1)
            self.assertIn("覆盖原图", question.call_args.args[1])
            self.assertEqual(source.read_bytes(), original_bytes)
            self.assertIsNone(dialog.saved_path)
            self.assertNotEqual(dialog.result(), int(QDialog.DialogCode.Accepted))
            self.assertTrue(dialog.isVisible())

            question.return_value = QMessageBox.StandardButton.Yes
            dialog._on_save_clicked()
            self.app.processEvents()
            self.assertEqual(question.call_count, 2)
            self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))
            self.assertEqual(dialog.saved_path, source)
            with Image.open(source) as reopened:
                self.assertEqual(reopened.size, (80, 60))
                self.assertEqual(
                    reopened.convert("RGB").tobytes(),
                    pattern_image(160, 120).crop((10, 10, 90, 70)).tobytes(),
                )
        information.assert_not_called()
        critical.assert_not_called()

    def test_save_failure_stays_open_reports_and_can_retry(self) -> None:
        source = self._pattern_file(size=(160, 120))
        dialog = self._open_crop(source)
        fail_out = self.tmp / "fail.png"
        patches = self._save_patches(fail_out, PNG_FILTER)
        with patches[0], patches[1], patches[2] as critical, patches[3], \
                mock.patch("xingtu.imaging.save_image", side_effect=OSError("磁盘已满")):
            dialog._on_save_clicked()
        self.app.processEvents()
        self.assertIsNone(dialog.saved_path)
        self.assertNotEqual(dialog.result(), int(QDialog.DialogCode.Accepted))
        self.assertTrue(dialog.isVisible())
        critical.assert_called_once()
        self.assertIn("保存失败", critical.call_args.args[1])
        self.assertIn("磁盘已满", critical.call_args.args[2])
        self.assertTrue(dialog._save_error_label.isVisible())
        self.assertIn("磁盘已满", dialog._save_error_label.text())
        self.assertTrue(dialog.save_button.isEnabled())

        retry_out = self.tmp / "retry.png"
        patches = self._save_patches(retry_out, PNG_FILTER)
        with patches[0], patches[1], patches[2] as critical2, patches[3]:
            dialog._on_save_clicked()
        self.app.processEvents()
        critical2.assert_not_called()
        self.assertEqual(dialog.saved_path, retry_out)
        self.assertTrue(retry_out.exists())
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))

    def test_load_failure_via_render_error(self) -> None:
        source = self._pattern_file(size=(160, 120))
        with mock.patch.object(
            rendering, "load_media", side_effect=rendering.MediaRenderError("测试：这个文件已损坏。")
        ):
            dialog = CropDialog(source)
            self._dialogs.append(dialog)
            dialog.resize(1040, 740)
            dialog.show()
            self._wait_loaded(dialog)
        self.assertFalse(dialog._is_loaded)
        self.assertEqual(dialog._load_error, "测试：这个文件已损坏。")
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertTrue(dialog._banner_frame.isVisible())
        self.assertEqual(dialog._banner_label.text(), "测试：这个文件已损坏。")
        self.assertEqual(dialog.canvas._error, "测试：这个文件已损坏。")
        self.assertEqual(dialog._orig_size_value.text(), "—")
        self.assertEqual(dialog._crop_size_value.text(), "—")
        self.assertFalse(dialog._ratio_buttons["1:1"].isEnabled())
        self.assertFalse(dialog.reset_button.isEnabled())

    def test_missing_source_file_is_reported_friendly(self) -> None:
        dialog = CropDialog(self.tmp / "does_not_exist.png")
        self._dialogs.append(dialog)
        dialog.show()
        self._wait_loaded(dialog)
        self.assertIn("找不到这张图片", dialog._load_error)
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertTrue(dialog._banner_frame.isVisible())

    def test_cancel_button_rejects_without_saving(self) -> None:
        source = self._pattern_file(size=(160, 120))
        dialog = self._open_crop(source)
        dialog.cancel_button.click()
        self.app.processEvents()
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Rejected))
        self.assertIsNone(dialog.saved_path)
        self.assertFalse(dialog.isVisible())

    def test_close_button_rejects(self) -> None:
        source = self._pattern_file(size=(160, 120))
        dialog = self._open_crop(source)
        from PySide6.QtWidgets import QToolButton

        close_buttons = [
            b for b in dialog.findChildren(QToolButton) if b.toolTip() == "关闭"
        ]
        self.assertEqual(len(close_buttons), 1)
        close_buttons[0].click()
        self.app.processEvents()
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Rejected))
        self.assertIsNone(dialog.saved_path)


# ===========================================================================
# AdjustDialog
# ===========================================================================


class AdjustDialogTests(_DialogTestCase):
    def test_initial_state_and_async_estimate(self) -> None:
        source = self._pattern_file(name="sample.png", size=(400, 300))
        dialog = self._open_adjust(source)
        self.assertTrue(dialog._is_loaded)
        self.assertEqual(dialog.mode, "adjust")
        self.assertEqual(dialog.windowTitle(), "调整尺寸与压缩 · 星图")
        self.assertEqual(dialog._TITLE, "调整尺寸与压缩")
        self.assertEqual(dialog.save_button.text(), "保存副本")
        self.assertEqual(
            (dialog.width_spin.value(), dialog.height_spin.value()), (400, 300)
        )
        self.assertTrue(dialog._ratio_locked)
        self.assertTrue(dialog.lock_button.isChecked())
        self.assertEqual(dialog.lock_button.text(), "已锁定比例")
        self.assertEqual(
            [pct for pct, b in dialog._percent_buttons.items() if b.isChecked()], [100]
        )
        self.assertEqual(dialog.format_combo.currentData(), "keep")
        self.assertEqual(dialog.format_combo.itemText(0), "保持原格式（PNG）")
        self.assertFalse(dialog.quality_slider.isEnabled())
        self.assertEqual(dialog.quality_value.text(), "无损")
        self.assertIn("PNG 为无损格式", dialog._quality_hint.text())
        self.assertIn("原图 400 × 300 px", dialog._size_hint.text())
        self.assertEqual(dialog._size_hint.property("role"), "hint")
        self.assertIn("sample_调整.png", dialog._copy_hint.text())
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertFalse(dialog._banner_frame.isVisible())

        estimated = self._wait_estimate(dialog)
        self.assertGreater(estimated, 0)
        self.assertEqual(dialog.estimated_bytes, estimated)
        label = dialog._estimate_label.text()
        self.assertTrue(label.startswith("预计 "), label)
        self.assertIn(f" · 原图 {format_size(source.stat().st_size)}", label)
        self.assertNotIn("正在估算", label)
        # Preview is available and keeps the 4:3 proportions.
        self.assertIsNotNone(dialog.preview._pixmap)
        self.assertEqual(dialog.preview._frame_size, (400, 300))
        self.assertAlmostEqual(
            dialog.preview._pixmap.width() / dialog.preview._pixmap.height(),
            4 / 3,
            delta=0.02,
        )

    def test_aspect_lock_links_width_and_height(self) -> None:
        source = self._pattern_file(size=(400, 300))
        dialog = self._open_adjust(source)
        dialog.width_spin.setValue(200)
        self.assertEqual((dialog.width_spin.value(), dialog.height_spin.value()), (200, 150))
        self.assertEqual(
            [pct for pct, b in dialog._percent_buttons.items() if b.isChecked()], [50]
        )
        dialog.height_spin.setValue(90)
        self.assertEqual((dialog.width_spin.value(), dialog.height_spin.value()), (120, 90))
        self.assertEqual(
            [pct for pct, b in dialog._percent_buttons.items() if b.isChecked()], []
        )
        self.assertEqual(dialog._size_hint.property("role"), "hint")
        self.assertIn("原图 400 × 300 px", dialog._size_hint.text())

    def test_locking_limits_keep_the_ratio_inside_bounds(self) -> None:
        source = self._pattern_file(size=(400, 300))
        dialog = self._open_adjust(source)
        dialog.width_spin.setValue(20000)
        self.assertEqual((dialog.width_spin.value(), dialog.height_spin.value()), (20000, 15000))
        dialog.height_spin.setValue(20000)
        self.assertEqual((dialog.width_spin.value(), dialog.height_spin.value()), (20000, 15000))
        self.assertAlmostEqual(
            dialog.width_spin.value() / dialog.height_spin.value(), 4 / 3, places=3
        )
        dialog.height_spin.setValue(3)
        self.assertEqual((dialog.width_spin.value(), dialog.height_spin.value()), (4, 3))
        for spin in (dialog.width_spin, dialog.height_spin):
            self.assertEqual(spin.minimum(), 1)
            self.assertEqual(spin.maximum(), 20000)
            spin.setValue(0)
            self.assertEqual(spin.value(), 1)
            spin.setValue(99999)
            # The box clamps to 20000, then the locked partner is re-derived
            # so the aspect ratio survives the limit.
            self.assertGreaterEqual(spin.value(), 1)
            self.assertLessEqual(spin.value(), 20000)
        self.assertLessEqual(dialog.width_spin.value(), 20000)
        self.assertLessEqual(dialog.height_spin.value(), 20000)
        self.assertAlmostEqual(
            dialog.width_spin.value() / dialog.height_spin.value(), 4 / 3, places=2
        )

    def test_unlock_allows_independent_values_and_relock_aligns(self) -> None:
        source = self._pattern_file(size=(400, 300))
        dialog = self._open_adjust(source)
        dialog.lock_button.click()
        self.assertFalse(dialog._ratio_locked)
        self.assertEqual(dialog.lock_button.text(), "锁定比例")
        self.assertIn("比例未锁定", dialog._size_hint.text())
        dialog.width_spin.setValue(500)
        self.assertEqual(dialog.height_spin.value(), 300)  # untouched
        dialog.height_spin.setValue(500)
        self.assertEqual((dialog.width_spin.value(), dialog.height_spin.value()), (500, 500))
        self.assertIn("比例未锁定", dialog._size_hint.text())
        dialog.lock_button.click()
        self.assertTrue(dialog._ratio_locked)
        self.assertEqual(dialog.lock_button.text(), "已锁定比例")
        self.assertEqual(dialog.width_spin.value(), 500)
        self.assertEqual(dialog.height_spin.value(), 375)
        self.assertIn("已锁定比例", dialog._size_hint.text())
        # Back to locked linkage.
        dialog.width_spin.setValue(800)
        self.assertEqual(dialog.height_spin.value(), 600)

    def test_percentage_quick_buttons(self) -> None:
        source = self._pattern_file(size=(400, 300))
        dialog = self._open_adjust(source)
        for percent, expected in ((75, (300, 225)), (50, (200, 150)), (25, (100, 75)), (100, (400, 300))):
            with self.subTest(percent=percent):
                dialog._percent_buttons[percent].click()
                self.app.processEvents()
                self.assertEqual(
                    (dialog.width_spin.value(), dialog.height_spin.value()), expected
                )
                self.assertEqual(
                    [pct for pct, b in dialog._percent_buttons.items() if b.isChecked()],
                    [percent],
                )
        # With the lock off the percentage still scales both dimensions.
        dialog.lock_button.click()
        dialog._percent_buttons[25].click()
        self.assertEqual((dialog.width_spin.value(), dialog.height_spin.value()), (100, 75))

    def test_upscale_hint_is_shown_and_cleared(self) -> None:
        source = self._pattern_file(size=(400, 300))
        dialog = self._open_adjust(source)
        dialog.width_spin.setValue(800)
        self.assertEqual(dialog.height_spin.value(), 600)
        self.assertIn("放大不会增加细节", dialog._size_hint.text())
        self.assertEqual(dialog._size_hint.property("role"), "warning")
        dialog.width_spin.setValue(300)
        self.assertEqual(dialog.height_spin.value(), 225)
        self.assertNotIn("放大不会增加细节", dialog._size_hint.text())
        self.assertEqual(dialog._size_hint.property("role"), "hint")
        # One dimension larger than the source is enough to warn.
        dialog.lock_button.click()  # unlock
        dialog.width_spin.setValue(500)
        dialog.height_spin.setValue(200)
        self.assertIn("放大不会增加细节", dialog._size_hint.text())
        self.assertEqual(dialog._size_hint.property("role"), "warning")

    def test_png_disables_quality_and_explains_lossless(self) -> None:
        source = self._pattern_file(name="photo.jpg", size=(240, 160))
        dialog = self._open_adjust(source)
        # Source is JPEG, so "keep original" resolves to JPG with the slider live.
        self.assertEqual(dialog.format_combo.itemText(0), "保持原格式（JPG）")
        self.assertTrue(dialog.quality_slider.isEnabled())
        self.assertEqual(dialog.quality_value.text(), "95")
        self.assertIn("JPEG", dialog._quality_hint.text())
        self.assertIn("photo_调整.jpg", dialog._copy_hint.text())

        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("png"))
        self.app.processEvents()
        self.assertFalse(dialog.quality_slider.isEnabled())
        self.assertEqual(dialog.quality_value.text(), "无损")
        self.assertIn("PNG 为无损格式", dialog._quality_hint.text())
        self.assertIn("photo_调整.png", dialog._copy_hint.text())

        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        self.app.processEvents()
        self.assertTrue(dialog.quality_slider.isEnabled())
        self.assertEqual(dialog.quality_value.text(), "95")
        self.assertIn("JPEG 与 WebP", dialog._quality_hint.text())
        self.assertIn("photo_调整.jpg", dialog._copy_hint.text())

        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("webp"))
        self.app.processEvents()
        self.assertTrue(dialog.quality_slider.isEnabled())
        self.assertIn("photo_调整.webp", dialog._copy_hint.text())
        dialog.quality_slider.setValue(63)
        self.assertEqual(dialog.quality_value.text(), "63")

    def test_unknown_source_format_keep_falls_back_to_jpg_with_hint(self) -> None:
        gif_path = self.tmp / "anim.gif"
        pattern_image(120, 80).convert("P").save(gif_path)
        dialog = self._open_adjust(gif_path)
        self.assertEqual(dialog.format_combo.itemText(0), "保持原格式（JPG）")
        self.assertEqual(dialog._effective_format(), "jpg")
        self.assertTrue(dialog._format_hint.isVisible())
        self.assertIn("GIF", dialog._format_hint.text())
        self.assertIn("JPG", dialog._format_hint.text())
        self.assertIn("anim_调整.jpg", dialog._copy_hint.text())
        self.assertTrue(dialog.quality_slider.isEnabled())
        self.assertIn("· 原图 120 × 80 px", dialog._size_hint.text())
        # Choosing a format explicitly hides the "keep original" note; going
        # back to "keep original" brings it back.
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        self.app.processEvents()
        self.assertFalse(dialog._format_hint.isVisible())
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("keep"))
        self.app.processEvents()
        self.assertTrue(dialog._format_hint.isVisible())

        bmp_path = self.tmp / "plain.bmp"
        pattern_image(100, 60).save(bmp_path)
        dialog2 = self._open_adjust(bmp_path)
        self.assertEqual(dialog2.format_combo.itemText(0), "保持原格式（JPG）")
        self.assertTrue(dialog2._format_hint.isVisible())
        self.assertIn("BMP", dialog2._format_hint.text())

        # A PNG source keeps PNG and hides the fallback hint.
        dialog3 = self._open_adjust(self._pattern_file(name="keep.png", size=(100, 60)))
        self.assertEqual(dialog3.format_combo.itemText(0), "保持原格式（PNG）")
        self.assertFalse(dialog3._format_hint.isVisible())
        self.assertEqual(dialog3._effective_format(), "png")

    def test_estimate_is_debounced_async_and_quality_sensitive(self) -> None:
        source = self._noise_file(name="noise.png", size=(240, 160))
        dialog = self._open_adjust(source)
        self._wait_estimate(dialog)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        # Right after the change nothing is estimated yet; the debounce is armed.
        self.assertIsNone(dialog.estimated_bytes)
        self.assertTrue(dialog._estimate_timer.isActive())
        self.assertIn("正在估算", dialog._estimate_label.text())
        self.assertIn("· 原图 ", dialog._estimate_label.text())
        high = self._wait_estimate(dialog)
        self.assertEqual(dialog.quality_value.text(), "95")

        dialog.quality_slider.setValue(30)
        self.assertIsNone(dialog.estimated_bytes)
        self.assertTrue(dialog._estimate_timer.isActive())
        self.assertEqual(dialog.quality_value.text(), "30")
        low = self._wait_estimate(dialog)
        self.assertLess(low, high)
        self.assertGreater(low, 0)
        self.assertTrue(dialog._estimate_label.text().startswith("预计 "))

        # A late result for an older request is ignored.
        token = dialog._estimate_token
        before = dialog._estimate_label.text()
        before_bytes = dialog.estimated_bytes
        dialog._on_estimate_done(token - 1, 1)
        self.assertEqual(dialog._estimate_label.text(), before)
        self.assertEqual(dialog.estimated_bytes, before_bytes)
        dialog._on_estimate_done(token + 999, 123456)
        self.assertEqual(dialog.estimated_bytes, before_bytes)

    def test_estimate_changes_with_size(self) -> None:
        source = self._noise_file(name="noise.png", size=(240, 160))
        dialog = self._open_adjust(source)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        big = self._wait_estimate(dialog)
        dialog._percent_buttons[25].click()
        small = self._wait_estimate(dialog)
        self.assertLess(small, big)
        self.assertEqual(
            (dialog.width_spin.value(), dialog.height_spin.value()), (60, 40)
        )

    def test_huge_target_skips_expensive_estimate(self) -> None:
        source = self._pattern_file(size=(400, 300))
        dialog = self._open_adjust(source)
        self._wait_estimate(dialog)
        dialog.width_spin.setValue(20000)
        self.assertEqual(dialog.height_spin.value(), 15000)
        self.assertIn("放大不会增加细节", dialog._size_hint.text())
        self._pump(lambda: "暂不估算" in dialog._estimate_label.text(), 5.0)
        self.assertIn("暂不估算", dialog._estimate_label.text())
        self.assertIsNone(dialog.estimated_bytes)
        self.assertIn("3000 万", dialog._estimate_note.text())
        # Back to a sensible size: the async estimate resumes.
        dialog.width_spin.setValue(200)
        self.assertGreater(self._wait_estimate(dialog), 0)
        self.assertTrue(dialog._estimate_label.text().startswith("预计 "))

    def test_jpeg_conversion_flattens_transparency_in_saved_copy(self) -> None:
        rgba = Image.new("RGBA", (120, 90), (255, 0, 0, 0))
        rgba.paste((0, 0, 255, 255), (20, 20, 100, 70))
        source = self.tmp / "alpha.png"
        rgba.save(source)
        dialog = self._open_adjust(source)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        dialog.width_spin.setValue(60)
        self.assertEqual(dialog.height_spin.value(), 45)
        self.app.processEvents()
        out = self.tmp / "alpha_flat.jpg"
        patches = self._save_patches(out, JPG_FILTER)
        with patches[0], patches[1], patches[2], patches[3]:
            dialog._on_save_clicked()
        self.app.processEvents()
        self.assertEqual(dialog.saved_path, out)
        with Image.open(out) as reopened:
            self.assertEqual(reopened.format, "JPEG")
            self.assertEqual(reopened.mode, "RGB")
            self.assertEqual(reopened.size, (60, 45))
            corner = reopened.getpixel((58, 43))
            self.assertTrue(all(channel >= 238 for channel in corner), corner)
            centre = reopened.getpixel((30, 22))
            self.assertGreater(centre[2], centre[0] + 80)
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))

    def test_preview_follows_target_proportions(self) -> None:
        source = self._pattern_file(size=(400, 300))
        dialog = self._open_adjust(source)
        self.assertEqual(dialog.preview._frame_size, (400, 300))
        dialog.width_spin.setValue(200)
        self._pump(lambda: dialog.preview._frame_size == (200, 150), 5.0)
        self.assertEqual(dialog.preview._frame_size, (200, 150))
        self.assertAlmostEqual(
            dialog.preview._pixmap.width() / dialog.preview._pixmap.height(),
            4 / 3,
            delta=0.02,
        )
        dialog.lock_button.click()
        dialog.width_spin.setValue(250)
        dialog.height_spin.setValue(250)
        self._pump(lambda: dialog.preview._frame_size == (250, 250), 5.0)
        self.assertEqual(dialog.preview._frame_size, (250, 250))
        self.assertAlmostEqual(
            dialog.preview._pixmap.width() / dialog.preview._pixmap.height(), 1.0, delta=0.02
        )

    def test_compress_mode_wording_and_defaults(self) -> None:
        source = self._pattern_file(name="sample.png", size=(240, 160))
        dialog = self._open_adjust(source, mode="compress")
        self.assertEqual(dialog.mode, "compress")
        self.assertEqual(dialog._TITLE, "压缩图片")
        self.assertEqual(dialog.windowTitle(), "压缩图片 · 星图")
        self.assertEqual(dialog.save_button.text(), "保存压缩副本")
        self.assertIn("压缩", dialog._copy_hint.text())
        self.assertIn("sample_压缩.png", dialog._copy_hint.text())
        self.assertIn("调低质量或缩小尺寸", dialog._subtitle_label.text())
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        self.app.processEvents()
        self.assertIn("sample_压缩.jpg", dialog._copy_hint.text())
        # Unknown modes fall back to "adjust".
        dialog2 = self._open_adjust(source, mode="something-else")
        self.assertEqual(dialog2.mode, "adjust")
        self.assertEqual(dialog2._TITLE, "调整尺寸与压缩")

    def test_rotation_is_applied_to_sizes_preview_and_output(self) -> None:
        source = self.tmp / "rot_src.png"
        pattern_image(120, 80).save(source)
        dialog = self._open_adjust(source, rotation=90)
        self.assertEqual(
            (dialog.width_spin.value(), dialog.height_spin.value()), (80, 120)
        )
        self.assertEqual(dialog.preview._frame_size, (80, 120))
        self.assertIn("原图 80 × 120 px", dialog._size_hint.text())
        dialog.width_spin.setValue(40)
        self.assertEqual(dialog.height_spin.value(), 60)
        self.app.processEvents()
        out = self.tmp / "rotated.png"
        patches = self._save_patches(out, PNG_FILTER)
        with patches[0], patches[1], patches[2], patches[3]:
            dialog._on_save_clicked()
        self.app.processEvents()
        self.assertEqual(dialog.saved_path, out)
        rotated = imaging.rotate_image(pattern_image(120, 80), 1)
        expected = imaging.resize_image(rotated, 40, 60)
        with Image.open(out) as reopened:
            self.assertEqual(reopened.size, (40, 60))
            self.assertEqual(reopened.convert("RGB").tobytes(), expected.tobytes())
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))

    def test_save_resized_jpeg_matches_reference_and_uses_slider_quality(self) -> None:
        source = self._noise_file(name="noise.png", size=(200, 150))
        dialog = self._open_adjust(source)
        self._wait_estimate(dialog)
        dialog.width_spin.setValue(100)
        self.assertEqual(dialog.height_spin.value(), 75)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        dialog.quality_slider.setValue(60)
        self.app.processEvents()
        out = self.tmp / "out.jpg"
        patches = self._save_patches(out, JPG_FILTER)
        with patches[0], patches[1] as information, patches[2] as critical, patches[3] as question:
            dialog._on_save_clicked()
        self.app.processEvents()
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))
        self.assertEqual(dialog.saved_path, out)
        with Image.open(out) as reopened:
            self.assertEqual(reopened.format, "JPEG")
            self.assertEqual(reopened.size, (100, 75))
        base = noise_image(200, 150)
        reference = self.tmp / "reference.jpg"
        imaging.save_image(
            imaging.resize_image(base, 100, 75), reference, fmt="jpg", quality=60
        )
        self.assertEqual(out.read_bytes(), reference.read_bytes())
        information.assert_not_called()
        critical.assert_not_called()
        question.assert_not_called()

    def test_save_png_conversion_and_mismatched_suffix_is_corrected(self) -> None:
        source = self._pattern_file(name="sample.png", size=(200, 150))
        dialog = self._open_adjust(source)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("png"))
        dialog.width_spin.setValue(100)
        self.app.processEvents()
        chosen = self.tmp / "converted.jpg"
        patches = self._save_patches(chosen, PNG_FILTER)
        with patches[0], patches[1] as information, patches[2], patches[3]:
            dialog._on_save_clicked()
        self.app.processEvents()
        expected = self.tmp / "converted.png"
        self.assertEqual(dialog.saved_path, expected)
        self.assertTrue(expected.exists())
        self.assertFalse(chosen.exists())
        with Image.open(expected) as reopened:
            self.assertEqual(reopened.format, "PNG")
            self.assertEqual(reopened.size, (100, 75))
        information.assert_called_once()
        self.assertIn("converted.png", information.call_args.args[2])
        self.assertIn("修正扩展名", information.call_args.args[1] + information.call_args.args[2])
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))

    def test_save_webp_without_extension_appends_it(self) -> None:
        source = self._pattern_file(name="sample.png", size=(120, 90))
        dialog = self._open_adjust(source)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("webp"))
        dialog.quality_slider.setValue(70)
        self.app.processEvents()
        chosen = self.tmp / "tiny"
        patches = self._save_patches(chosen, WEBP_FILTER)
        with patches[0], patches[1] as information, patches[2], patches[3]:
            dialog._on_save_clicked()
        self.app.processEvents()
        expected = self.tmp / "tiny.webp"
        self.assertEqual(dialog.saved_path, expected)
        self.assertTrue(expected.exists())
        with Image.open(expected) as reopened:
            self.assertEqual(reopened.format, "WEBP")
        information.assert_called_once()

    def test_save_default_copy_name_tracks_mode_format_and_conflicts(self) -> None:
        source = self._pattern_file(name="sample.png", size=(120, 90))
        dialog = self._open_adjust(source)
        fake = mock.MagicMock(return_value=("", ""))
        with mock.patch.object(QFileDialog, "getSaveFileName", fake):
            dialog._on_save_clicked()
        self.assertEqual(fake.call_args.args[2], str(imaging.suggested_copy_path(source, "调整", ".png")))
        self.assertIn("PNG 图片", fake.call_args.args[3])

        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        self.app.processEvents()
        fake = mock.MagicMock(return_value=("", ""))
        with mock.patch.object(QFileDialog, "getSaveFileName", fake):
            dialog._on_save_clicked()
        jpg_default = imaging.suggested_copy_path(source, "调整", ".jpg")
        self.assertEqual(fake.call_args.args[2], str(jpg_default))
        self.assertIn("JPG 图片", fake.call_args.args[3])
        self.assertTrue(fake.call_args.args[3].startswith("JPG 图片"))

        jpg_default.write_bytes(b"existing")
        fake = mock.MagicMock(return_value=("", ""))
        with mock.patch.object(QFileDialog, "getSaveFileName", fake):
            dialog._on_save_clicked()
        self.assertEqual(
            fake.call_args.args[2], str(imaging.suggested_copy_path(source, "调整", ".jpg"))
        )
        self.assertTrue(fake.call_args.args[2].endswith("sample_调整_2.jpg"))
        self.assertIsNone(dialog.saved_path)

        compress = self._open_adjust(source, mode="compress")
        fake = mock.MagicMock(return_value=("", ""))
        with mock.patch.object(QFileDialog, "getSaveFileName", fake):
            compress._on_save_clicked()
        self.assertEqual(
            fake.call_args.args[2], str(imaging.suggested_copy_path(source, "压缩", ".png"))
        )
        compress.format_combo.setCurrentIndex(compress.format_combo.findData("webp"))
        self.app.processEvents()
        fake = mock.MagicMock(return_value=("", ""))
        with mock.patch.object(QFileDialog, "getSaveFileName", fake):
            compress._on_save_clicked()
        self.assertTrue(fake.call_args.args[2].endswith("sample_压缩.webp"))

    def test_save_to_source_with_other_format_needs_no_confirmation(self) -> None:
        source = self._pattern_file(name="sample.png", size=(160, 120))
        original_bytes = source.read_bytes()
        dialog = self._open_adjust(source)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        dialog.width_spin.setValue(80)
        self.app.processEvents()
        patches = self._save_patches(source, JPG_FILTER)
        with patches[0], patches[1] as information, patches[2], patches[3] as question:
            dialog._on_save_clicked()
        self.app.processEvents()
        question.assert_not_called()
        expected = self.tmp / "sample.jpg"
        self.assertEqual(dialog.saved_path, expected)
        self.assertTrue(expected.exists())
        with Image.open(expected) as reopened:
            self.assertEqual(reopened.format, "JPEG")
            self.assertEqual(reopened.size, (80, 60))
        self.assertEqual(source.read_bytes(), original_bytes)
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))
        # The chosen path ended in .png while JPG was selected: the suffix is
        # corrected and the user is told about the final name.
        information.assert_called_once()
        self.assertIn("sample.jpg", information.call_args.args[2])

    def test_save_to_source_with_same_format_asks_and_can_be_cancelled(self) -> None:
        source = self._pattern_file(name="sample.png", size=(160, 120))
        original_bytes = source.read_bytes()
        dialog = self._open_adjust(source)
        dialog.width_spin.setValue(80)
        self.assertEqual(dialog.height_spin.value(), 60)
        self.app.processEvents()
        patches = self._save_patches(source, PNG_FILTER)
        with patches[0], patches[1] as information, patches[2] as critical, patches[3] as question:
            question.return_value = QMessageBox.StandardButton.No
            dialog._on_save_clicked()
            self.app.processEvents()
            self.assertEqual(question.call_count, 1)
            self.assertIn("覆盖原图", question.call_args.args[1])
            self.assertIn("无法恢复", question.call_args.args[2])
            self.assertEqual(source.read_bytes(), original_bytes)
            self.assertIsNone(dialog.saved_path)
            self.assertTrue(dialog.isVisible())
            self.assertNotEqual(dialog.result(), int(QDialog.DialogCode.Accepted))

            question.return_value = QMessageBox.StandardButton.Yes
            dialog._on_save_clicked()
            self.app.processEvents()
            self.assertEqual(question.call_count, 2)
            self.assertEqual(dialog.result(), int(QDialog.DialogCode.Accepted))
            self.assertEqual(dialog.saved_path, source)
            with Image.open(source) as reopened:
                self.assertEqual(reopened.size, (80, 60))
                self.assertEqual(
                    reopened.convert("RGB").tobytes(),
                    imaging.resize_image(pattern_image(160, 120), 80, 60).tobytes(),
                )
        information.assert_not_called()
        critical.assert_not_called()

    def test_save_failure_stays_open_and_can_retry(self) -> None:
        source = self._pattern_file(name="sample.png", size=(160, 120))
        dialog = self._open_adjust(source)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("jpg"))
        self.app.processEvents()
        fail_out = self.tmp / "fail.jpg"
        patches = self._save_patches(fail_out, JPG_FILTER)
        with patches[0], patches[1], patches[2] as critical, patches[3], \
                mock.patch("xingtu.imaging.save_image", side_effect=PermissionError("文件被占用")):
            dialog._on_save_clicked()
        self.app.processEvents()
        self.assertIsNone(dialog.saved_path)
        self.assertNotEqual(dialog.result(), int(QDialog.DialogCode.Accepted))
        self.assertTrue(dialog.isVisible())
        critical.assert_called_once()
        self.assertEqual(critical.call_args.args[1], "保存失败")
        self.assertIn("文件被占用", critical.call_args.args[2])
        self.assertTrue(dialog._save_error_label.isVisible())
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertFalse(fail_out.exists())

        retry_out = self.tmp / "retry.jpg"
        patches = self._save_patches(retry_out, JPG_FILTER)
        with patches[0], patches[1], patches[2] as critical2, patches[3]:
            dialog._on_save_clicked()
        self.app.processEvents()
        critical2.assert_not_called()
        self.assertEqual(dialog.saved_path, retry_out)
        self.assertTrue(retry_out.exists())

    def test_load_failure_disables_controls_and_shows_error(self) -> None:
        source = self._pattern_file(name="sample.png", size=(120, 90))
        with mock.patch.object(
            rendering, "load_media", side_effect=rendering.MediaRenderError("测试：无法解码这张图片。")
        ):
            dialog = AdjustDialog(source)
            self._dialogs.append(dialog)
            dialog.resize(1040, 740)
            dialog.show()
            self._wait_loaded(dialog)
        self.assertFalse(dialog._is_loaded)
        self.assertEqual(dialog._load_error, "测试：无法解码这张图片。")
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertTrue(dialog._banner_frame.isVisible())
        self.assertEqual(dialog._banner_label.text(), "测试：无法解码这张图片。")
        self.assertEqual(dialog.preview._error, "测试：无法解码这张图片。")
        self.assertFalse(dialog.width_spin.isEnabled())
        self.assertFalse(dialog.height_spin.isEnabled())
        self.assertFalse(dialog.format_combo.isEnabled())
        self.assertFalse(dialog.quality_slider.isEnabled())
        self.assertFalse(dialog.lock_button.isEnabled())
        self.assertEqual(dialog._estimate_label.text(), "预计 —")
        self.assertEqual(dialog._copy_hint.text(), "")

    def test_missing_source_file_is_reported_friendly(self) -> None:
        dialog = AdjustDialog(self.tmp / "missing.png")
        self._dialogs.append(dialog)
        dialog.show()
        self._wait_loaded(dialog)
        self.assertIn("找不到这张图片", dialog._load_error)
        self.assertFalse(dialog.save_button.isEnabled())

    def test_reject_stops_timers_and_ignores_late_estimate(self) -> None:
        source = self._noise_file(name="noise.png", size=(160, 120))
        dialog = self._open_adjust(source)
        self._wait_estimate(dialog)
        dialog.width_spin.setValue(100)
        self.assertTrue(dialog._estimate_timer.isActive())
        old_token = dialog._estimate_token
        dialog.reject()
        self.app.processEvents()
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Rejected))
        self.assertFalse(dialog._estimate_timer.isActive())
        self.assertFalse(dialog._preview_timer.isActive())
        self.assertEqual(dialog._estimate_token, 0)
        dialog._on_estimate_done(old_token, 4321)
        self.assertIsNone(dialog.estimated_bytes)
        self.assertIsNone(dialog.saved_path)

    def test_window_size_is_resizable_and_has_minimum(self) -> None:
        source = self._pattern_file(size=(240, 160))
        dialog = self._open_adjust(source)
        self.assertEqual((dialog.width(), dialog.height()), (1040, 740))
        self.assertGreaterEqual(dialog.minimumWidth(), 900)
        self.assertGreaterEqual(dialog.minimumHeight(), 600)
        dialog.resize(920, 640)
        self._pump(lambda: dialog.width() == 920 and dialog.height() == 640, 2.0)
        self.assertEqual((dialog.width(), dialog.height()), (920, 640))
        dialog.resize(1240, 860)
        self._pump(lambda: dialog.width() == 1240 and dialog.height() == 860, 2.0)
        self.assertEqual((dialog.width(), dialog.height()), (1240, 860))

    def test_close_button_rejects(self) -> None:
        source = self._pattern_file(size=(120, 90))
        dialog = self._open_adjust(source)
        from PySide6.QtWidgets import QToolButton

        close_buttons = [b for b in dialog.findChildren(QToolButton) if b.toolTip() == "关闭"]
        self.assertEqual(len(close_buttons), 1)
        close_buttons[0].click()
        self.app.processEvents()
        self.assertEqual(dialog.result(), int(QDialog.DialogCode.Rejected))
        self.assertIsNone(dialog.saved_path)


if __name__ == "__main__":
    unittest.main()
