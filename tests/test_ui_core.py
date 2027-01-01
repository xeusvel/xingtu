"""End-to-end-ish tests for the gallery, viewer and main-window flows.

Run offscreen. These tests intentionally use only generated files inside the
workspace, so they never touch the real user's Pictures folder or app data.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_FONTS = ROOT / "artifacts" / "fonts"
if not (_FONTS / "Deng.ttf").is_file():
    _FONTS = Path(r"C:\Windows\Fonts")
for _extra in (ROOT, ROOT / ".deps"):
    if _extra.is_dir() and str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if (_FONTS / "Deng.ttf").is_file():
    os.environ.setdefault("QT_QPA_FONTDIR", str(_FONTS))
    os.environ.setdefault("XINGTU_UI_FONT", "DengXian")

from PIL import Image, ImageDraw  # noqa: E402
from PySide6.QtCore import QMimeData, QPointF, QSize, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton  # noqa: E402

from xingtu.media import scan_folder  # noqa: E402
from xingtu.settings import SettingsStore  # noqa: E402
from xingtu.ui import theme  # noqa: E402
from xingtu.ui.gallery import GalleryView, MediaListModel  # noqa: E402
from xingtu.ui.main_window import MainWindow  # noqa: E402
from xingtu.ui.viewer import ViewerPage  # noqa: E402

TMP_ROOT = ROOT / "tests" / f"_tmp_ui_{uuid.uuid4().hex[:8]}"
ASSETS_DIR = TMP_ROOT / "assets"
APP: QApplication | None = None


def _gradient(path: Path, size: tuple[int, int], start: tuple[int, int, int], end: tuple[int, int, int], *, alpha: bool = False) -> None:
    width, height = size
    mode = "RGBA" if alpha else "RGB"
    image = Image.new(mode, size, start + ((255,) if alpha else ()))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        ratio = y / max(1, height - 1)
        color = tuple(int(a + (b - a) * ratio) for a, b in zip(start, end))
        draw.line([(0, y), (width, y)], fill=color + ((255,) if alpha else ()))
    draw.ellipse(
        (width * 0.55, height * 0.15, width * 0.85, height * 0.55),
        fill=(255, 238, 200, 255) if alpha else (255, 238, 200),
    )
    draw.polygon(
        [(0, height), (width * 0.35, height * 0.55), (width * 0.62, height), ],
        fill=(20, 80, 72, 255) if alpha else (20, 80, 72),
    )
    image.save(path)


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


def setUpModule() -> None:  # noqa: N802
    global APP
    _FONTS.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    _gradient(ASSETS_DIR / "alpha.jpg", (1600, 1000), (224, 160, 96), (55, 103, 130))
    _gradient(ASSETS_DIR / "beta.jpg", (1000, 1500), (70, 120, 160), (235, 150, 130))
    _gradient(ASSETS_DIR / "gamma.png", (420, 300), (40, 140, 120), (20, 60, 110), alpha=True)
    _gradient(ASSETS_DIR / "delta.jpg", (500, 500), (160, 110, 170), (40, 100, 110))
    fixtures = ROOT / "tests" / "fixtures"
    for name in ("sample.pdf", "layers.psd", "broken.jpg"):
        source = fixtures / name
        if source.is_file():
            shutil.copy2(source, ASSETS_DIR / name)
    APP = QApplication.instance() or QApplication([])
    theme.apply_theme(APP)


def tearDownModule() -> None:  # noqa: N802
    app = QApplication.instance()
    if app is not None:
        for widget in list(app.topLevelWidgets()):
            try:
                widget.close()
                widget.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        pump(0.05)
    shutil.rmtree(TMP_ROOT, ignore_errors=True)


class UITestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.app = QApplication.instance() or QApplication([])
        self._previous_data_dir = os.environ.get("XINGTU_DATA_DIR")
        self.data_dir = TMP_ROOT / f"data_{uuid.uuid4().hex[:8]}"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        os.environ["XINGTU_DATA_DIR"] = str(self.data_dir)

    def tearDown(self) -> None:
        for widget in list(self.app.topLevelWidgets()):
            try:
                widget.close()
                widget.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        pump(0.05)
        if self._previous_data_dir is None:
            os.environ.pop("XINGTU_DATA_DIR", None)
        else:
            os.environ["XINGTU_DATA_DIR"] = self._previous_data_dir
        shutil.rmtree(self.data_dir, ignore_errors=True)

    def fresh_folder(self) -> Path:
        folder = TMP_ROOT / f"folder_{uuid.uuid4().hex[:8]}"
        shutil.copytree(ASSETS_DIR, folder)
        self.addCleanup(lambda: shutil.rmtree(folder, ignore_errors=True))
        return folder


class GalleryTests(UITestCase):
    def _states(self, gallery: GalleryView) -> list[str]:
        model = gallery.model()
        return [
            model.data(model.index(row), MediaListModel.StateRole)
            for row in range(model.rowCount())
        ]

    def test_thumbnails_load_and_grid_is_responsive(self) -> None:
        items = [item for item in scan_folder(ASSETS_DIR) if item.name != "broken.jpg"]
        self.assertGreaterEqual(len(items), 5)
        gallery = GalleryView()
        gallery.resize(1040, 760)
        gallery.show()
        gallery.set_items(items)
        self.assertTrue(
            wait_until(lambda: all(state in ("ready", "error") for state in self._states(gallery)), 20),
            self._states(gallery),
        )
        self.assertTrue(all(state == "ready" for state in self._states(gallery)), self._states(gallery))
        model = gallery.model()
        first_thumb = model.data(model.index(0), MediaListModel.ThumbRole)
        self.assertIsNotNone(first_thumb)
        self.assertFalse(first_thumb.isNull())

        rects = [gallery.visualRect(model.index(row)) for row in range(model.rowCount())]
        first_row_count = sum(1 for rect in rects if rect.top() == rects[0].top())
        self.assertGreaterEqual(first_row_count, 3)
        self.assertGreater(rects[0].width(), 120)

    def test_selection_and_activation(self) -> None:
        items = [item for item in scan_folder(ASSETS_DIR) if item.kind == "image"]
        gallery = GalleryView()
        gallery.resize(1040, 760)
        gallery.show()
        gallery.set_items(items)
        changed: list[int] = []
        gallery.selection_changed.connect(lambda: changed.append(1))
        self.assertTrue(gallery.select_path(items[1].path))
        self.assertEqual([item.name for item in gallery.selected_items()], [items[1].name])
        self.assertTrue(changed)
        gallery.selectAll()
        self.assertEqual(len(gallery.selected_items()), len(items))

        activated: list[object] = []
        gallery.item_activated.connect(activated.append)
        gallery._on_double_clicked(gallery.model().index(0))
        self.assertEqual(len(activated), 1)
        self.assertEqual(activated[0].name, items[0].name)

    def test_scrolling_loads_every_visible_thumbnail_in_a_large_folder(self) -> None:
        # A folder-browsing app has to stay responsive with hundreds of files:
        # thumbnails are loaded lazily, but every card the user can actually see
        # must eventually leave the placeholder state.
        many = TMP_ROOT / f"many_{uuid.uuid4().hex[:8]}"
        many.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(many, ignore_errors=True))
        source = ASSETS_DIR / "delta.jpg"
        for index in range(160):
            shutil.copy2(source, many / f"many_{index + 1:03d}.jpg")
        items = scan_folder(many)
        self.assertEqual(len(items), 160)

        gallery = GalleryView()
        gallery.resize(1040, 760)
        gallery.show()
        gallery.set_items(items)
        model = gallery.model()

        def state(row: int) -> str:
            return model.data(model.index(row), MediaListModel.StateRole)

        def visible_rows() -> list[int]:
            viewport_rect = gallery.viewport().rect()
            return [
                row
                for row in range(model.rowCount())
                if gallery.visualRect(model.index(row)).intersects(viewport_rect)
            ]

        def visible_ready() -> bool:
            rows = visible_rows()
            return bool(rows) and all(state(row) in ("ready", "error") for row in rows)

        self.assertTrue(wait_until(visible_ready, 20))
        scrollbar = gallery.verticalScrollBar()
        for fraction in (0.25, 0.5, 0.75, 1.0):
            scrollbar.setValue(int(scrollbar.maximum() * fraction))
            self.assertTrue(wait_until(visible_ready, 15), f"thumbnail placeholders at scroll {fraction}")
        self.assertTrue(visible_ready())
        visible = visible_rows()
        self.assertGreater(len(visible), 0)
        self.assertTrue(all(state(row) == "ready" for row in visible))
        loaded = sum(1 for row in range(model.rowCount()) if state(row) == "ready")
        self.assertGreater(loaded, 10)
        # Off-screen cards may legitimately still be unloaded.
        self.assertLessEqual(loaded, len(items))


class ViewerTests(UITestCase):
    def _items(self) -> list:
        return scan_folder(ASSETS_DIR)

    def _open(self, viewer: ViewerPage, items: list, wanted_name: str) -> None:
        index = next(i for i, item in enumerate(items) if item.name == wanted_name)
        viewer.set_items(items, index)
        self.assertTrue(wait_until(lambda: not viewer.is_loading(), 20), "viewer stayed in loading state")
        pump(0.05)

    def test_open_zoom_fit_and_actual_size(self) -> None:
        items = self._items()
        viewer = ViewerPage()
        viewer.resize(1200, 800)
        viewer.show()
        pump(0.1)
        self._open(viewer, items, "alpha.jpg")
        self.assertEqual(viewer.current_item().name, "alpha.jpg")
        self.assertEqual(viewer._title_label.full_text(), "alpha.jpg")
        self.assertIn("1600 × 1000", viewer._subtitle_label.text())
        self.assertTrue(viewer._canvas.has_image())
        self.assertTrue(viewer._canvas.fit_mode())
        self.assertTrue(viewer._crop_btn.isVisible())
        self.assertFalse(viewer._overlay.isVisible())

        fit_scale = viewer._canvas.scale()
        viewer._zoom_in()
        pump(0.03)
        self.assertFalse(viewer._canvas.fit_mode())
        self.assertGreater(viewer._canvas.scale(), fit_scale)
        self.assertTrue(viewer._zoom_label.text().endswith("%"))
        viewer._fit_image()
        self.assertTrue(viewer._canvas.fit_mode())
        self.assertEqual(viewer._zoom_label.text(), "适合")
        viewer._actual_size()
        self.assertAlmostEqual(viewer._canvas.scale(), 1.0, places=3)
        self.assertFalse(viewer._canvas.fit_mode())

    def test_rotate_dirty_state_and_save_copy(self) -> None:
        items = self._items()
        viewer = ViewerPage()
        viewer.resize(1200, 800)
        viewer.show()
        pump(0.1)
        self._open(viewer, items, "alpha.jpg")
        viewer._rotate(True)
        self.assertEqual(viewer.rotation, 90)
        self.assertTrue(viewer._dirty_wrap.isVisible())
        self.assertIn("90°", viewer._dirty_label.text())
        self.assertEqual(viewer._canvas.image().size(), QSize(1000, 1600))

        target = self.data_dir / "alpha_旋转.jpg"
        saved: list[str] = []
        viewer.copy_saved.connect(saved.append)
        original_ask = QFileDialog.getSaveFileName
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(target), ""))
        try:
            self.assertTrue(viewer._save_rotation_copy())
        finally:
            QFileDialog.getSaveFileName = original_ask
        self.assertTrue(target.is_file())
        self.assertEqual(saved, [str(target)])
        self.assertEqual(viewer.rotation, 0)
        self.assertFalse(viewer._dirty_wrap.isVisible())
        with Image.open(target) as image:
            self.assertEqual(image.size, (1000, 1600))

    def test_rotate_can_be_reversed_and_navigation_can_cancel(self) -> None:
        items = self._items()
        viewer = ViewerPage()
        viewer.resize(1200, 800)
        viewer.show()
        pump(0.1)
        self._open(viewer, items, "alpha.jpg")
        viewer._rotate(True)
        viewer._rotate(False)
        self.assertEqual(viewer.rotation, 0)
        self.assertFalse(viewer._dirty_wrap.isVisible())
        viewer._rotate(True)
        start_index = viewer.current_index()
        confirm = viewer._confirm_discard_rotation
        viewer._confirm_discard_rotation = lambda: False
        try:
            viewer._go_next()
        finally:
            viewer._confirm_discard_rotation = confirm
        self.assertEqual(viewer.current_index(), start_index)
        self.assertEqual(viewer.rotation, 90)

    def test_pdf_paging(self) -> None:
        items = self._items()
        self.assertTrue(any(item.kind == "pdf" for item in items))
        viewer = ViewerPage()
        viewer.resize(1200, 800)
        viewer.show()
        pump(0.1)
        self._open(viewer, items, "sample.pdf")
        self.assertGreaterEqual(viewer._page_count, 2)
        self.assertTrue(viewer._pdf_page_bar.isVisible())
        self.assertTrue(viewer._pdf_slider.isVisible())
        self.assertEqual(viewer._pdf_slider.maximum(), viewer._page_count - 1)
        self.assertEqual(viewer._pdf_slider.value(), 0)
        self.assertEqual(viewer._pdf_page_input.text(), "1")
        self.assertEqual(viewer._page_label.text(), f"/ {viewer._page_count} 页")
        self.assertFalse(viewer._crop_btn.isVisible())
        self.assertFalse(viewer._rotate_left_btn.isVisible())
        viewer._go_page(1)
        self.assertTrue(wait_until(lambda: not viewer.is_loading(), 20))
        self.assertEqual(viewer._page_index, 1)
        self.assertEqual(viewer._pdf_slider.value(), 1)
        self.assertEqual(viewer._pdf_page_input.text(), "2")
        self.assertIn("第 2 /", viewer._subtitle_label.text())

        # Slider: choose a later page, wait for the debounced render.
        target = viewer._page_count - 1
        viewer._pdf_slider.setValue(target)
        self.assertTrue(
            wait_until(
                lambda: viewer._page_index == target and not viewer.is_loading(), 20
            )
        )
        self.assertEqual(viewer._pdf_page_input.text(), str(target + 1))
        self.assertIn(f"第 {target + 1} /", viewer._subtitle_label.text())

        # Manual page input: type "1" + Enter jumps back to the first page.
        viewer.activateWindow()
        viewer._pdf_page_input.setFocus(Qt.FocusReason.OtherFocusReason)
        pump(0.05)
        viewer._pdf_page_input.setText("1")
        QTest.keyClick(viewer._pdf_page_input, Qt.Key.Key_Return)
        self.assertTrue(
            wait_until(
                lambda: viewer._page_index == 0 and not viewer.is_loading(), 20
            )
        )
        self.assertEqual(viewer._pdf_page_input.text(), "1")
        self.assertEqual(viewer._pdf_slider.value(), 0)

        # Out-of-range input is clamped to the last page, not rejected silently.
        viewer._pdf_page_input.setText("999")
        QTest.keyClick(viewer._pdf_page_input, Qt.Key.Key_Return)
        self.assertTrue(
            wait_until(
                lambda: viewer._page_index == target and not viewer.is_loading(), 20
            )
        )
        self.assertEqual(viewer._pdf_page_input.text(), str(target + 1))

        # Prev / next arrow buttons still page through as before.
        viewer._page_prev_btn.click()
        self.assertTrue(
            wait_until(
                lambda: viewer._page_index == target - 1
                and not viewer.is_loading(),
                20,
            )
        )
        self.assertEqual(viewer._pdf_page_input.text(), str(target))

        # Releasing the slider commits the chosen page immediately.
        viewer._pdf_slider.setValue(target)
        viewer._on_pdf_slider_released()
        self.assertTrue(
            wait_until(
                lambda: viewer._page_index == target and not viewer.is_loading(), 20
            )
        )

        # Empty input restores the current page number instead of navigating.
        viewer._pdf_page_input.setText("")
        viewer._on_pdf_page_input_committed()
        self.assertEqual(viewer._page_index, target)
        self.assertEqual(viewer._pdf_page_input.text(), str(target + 1))

    def test_pdf_pager_is_hidden_for_images(self) -> None:
        items = self._items()
        viewer = ViewerPage()
        viewer.resize(1200, 800)
        viewer.show()
        pump(0.1)
        self._open(viewer, items, "alpha.jpg")
        self.assertFalse(viewer._pdf_page_bar.isVisible())

    def test_broken_image_shows_friendly_error(self) -> None:
        items = self._items()
        if not any(item.name == "broken.jpg" for item in items):
            self.skipTest("broken.jpg fixture is missing")
        viewer = ViewerPage()
        viewer.resize(1200, 800)
        viewer.show()
        pump(0.1)
        self._open(viewer, items, "broken.jpg")
        self.assertTrue(viewer._overlay.isVisible())
        self.assertIn("无法预览", viewer._overlay._error_title.text())
        self.assertTrue(len(viewer._overlay._error_detail.text()) > 10)
        self.assertFalse(viewer._crop_btn.isVisible())

    def test_next_previous(self) -> None:
        items = [item for item in self._items() if item.name != "broken.jpg"]
        viewer = ViewerPage()
        viewer.resize(1200, 800)
        viewer.show()
        pump(0.1)
        self._open(viewer, items, "alpha.jpg")
        start = viewer.current_index()
        viewer._go_next()
        self.assertTrue(wait_until(lambda: not viewer.is_loading(), 20))
        self.assertEqual(viewer.current_index(), start + 1)
        self.assertEqual(viewer._title_label.full_text(), items[start + 1].name)
        viewer._go_previous()
        self.assertTrue(wait_until(lambda: not viewer.is_loading(), 20))
        self.assertEqual(viewer.current_index(), start)


class MainWindowTests(UITestCase):
    def _new_window(self) -> MainWindow:
        window = MainWindow()
        window.resize(1320, 860)
        window.show()
        pump(0.25)
        return window

    def test_first_run_welcome_then_open_folder_filter_sort_and_select(self) -> None:
        window = self._new_window()
        self.assertIs(window._root_stack.currentWidget(), window._shell)
        self.assertIs(window._content_stack.currentWidget(), window._welcome_page)
        self.assertIsNotNone(window._toast)

        folder = self.fresh_folder()
        self.assertTrue(window.open_folder(folder))
        self.assertTrue(wait_until(lambda: window._gallery.model().rowCount() == 7, 5))
        self.assertIs(window._content_stack.currentWidget(), window._folder_page)
        self.assertEqual(window._folder_title.full_text(), folder.name)
        self.assertEqual(window._path_label.full_text(), str(folder))
        self.assertIn(folder.name, window.windowTitle())
        self.assertEqual(window._settings.recent_folders[0], str(folder))
        self.assertIn("共 7 项", window._summary_label.text())

        # Filter: one match, then no match, then clear via the empty-state action.
        window._search.setText("alpha")
        self.assertTrue(wait_until(lambda: len(window._visible_items) == 1, 3))
        self.assertIn("找到 1 项", window._summary_label.text())
        self.assertIs(window._gallery_stack.currentWidget(), window._gallery)
        window._search.setText("zzzz-no-such-name")
        self.assertTrue(wait_until(lambda: len(window._visible_items) == 0, 3))
        self.assertIs(window._gallery_stack.currentWidget(), window._empty_page)
        self.assertIn("没有找到", window._empty_title.text())
        window._on_empty_action()
        self.assertTrue(wait_until(lambda: len(window._visible_items) == 7, 3))
        self.assertEqual(window._search.text(), "")
        self.assertIs(window._gallery_stack.currentWidget(), window._gallery)

        # Sort ascending/descending by size, then back to name.
        window._set_sort("size")
        pump(0.1)
        sizes = [item.size for item in window._visible_items]
        self.assertEqual(sizes, sorted(sizes))
        self.assertTrue(window._sort_actions["size"].isChecked())
        window._on_sort_desc_triggered(True)
        pump(0.1)
        sizes = [item.size for item in window._visible_items]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertIn("倒序", window._sort_btn.toolTip())
        window._set_sort("name")
        window._on_sort_desc_triggered(False)
        pump(0.1)
        self.assertEqual(window._sort_btn.text(), "按名称")

        # Selection is reflected in the summary and batch button.
        alpha = next(item for item in window._visible_items if item.name == "alpha.jpg")
        self.assertTrue(window._gallery.select_path(alpha.path))
        pump(0.1)
        self.assertIn("已选 1 项", window._summary_label.text())
        self.assertTrue(window._batch_btn.isEnabled())

    def test_empty_folder_state(self) -> None:
        window = self._new_window()
        empty = TMP_ROOT / f"empty_{uuid.uuid4().hex[:8]}"
        empty.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(empty, ignore_errors=True))
        self.assertTrue(window.open_folder(empty))
        pump(0.2)
        self.assertIs(window._gallery_stack.currentWidget(), window._empty_page)
        self.assertIn("还没有可看的图片", window._empty_title.text())
        self.assertEqual(window._gallery.model().rowCount(), 0)
        self.assertFalse(window._batch_btn.isEnabled())

    def test_gallery_viewer_back_rotate_save_refreshes(self) -> None:
        window = self._new_window()
        folder = self.fresh_folder()
        self.assertTrue(window.open_folder(folder))
        pump(0.3)
        alpha = next(item for item in window._visible_items if item.name == "alpha.jpg")
        window._open_viewer_for_item(alpha)
        self.assertTrue(wait_until(lambda: not window._viewer.is_loading(), 20))
        self.assertIs(window._root_stack.currentWidget(), window._viewer)
        self.assertEqual(window._viewer.current_item().name, "alpha.jpg")
        self.assertEqual(window.windowTitle(), "alpha.jpg — 星图")
        self.assertFalse(window._single_file_mode)
        self.assertEqual(window._viewer._back_btn.text(), "返回")

        # Rotate and save a copy through the viewer; the main window rescans and
        # displays the new copy, selected in the gallery when we go back.
        window._viewer._rotate(True)
        target = folder / "alpha_旋转.jpg"
        saved_dialog = QFileDialog.getSaveFileName
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(target), ""))
        try:
            self.assertTrue(window._viewer._save_rotation_copy())
        finally:
            QFileDialog.getSaveFileName = saved_dialog
        self.assertTrue(
            wait_until(
                lambda: not window._viewer.is_loading()
                and window._viewer.current_item() is not None
                and window._viewer.current_item().name == target.name,
                20,
            )
        )
        self.assertTrue(target.is_file())
        self.assertIs(window._root_stack.currentWidget(), window._viewer)
        self.assertEqual(window._viewer.rotation, 0)
        self.assertEqual(window._gallery.model().rowCount(), 8)
        window._on_viewer_back()
        pump(0.15)
        self.assertIs(window._root_stack.currentWidget(), window._shell)
        self.assertEqual(
            [item.name for item in window._gallery.selected_items()],
            [target.name],
        )

    def test_last_folder_is_remembered_for_next_window(self) -> None:
        folder = self.fresh_folder()
        window = self._new_window()
        self.assertTrue(window.open_folder(folder))
        pump(0.3)
        window.close()
        window.deleteLater()
        pump(0.15)
        self.assertEqual(SettingsStore().load().last_folder, str(folder))

        second = self._new_window()
        self.assertTrue(wait_until(lambda: second._folder == folder.resolve(), 5))
        self.assertIs(second._root_stack.currentWidget(), second._shell)
        self.assertIs(second._content_stack.currentWidget(), second._folder_page)
        self.assertEqual(second._gallery.model().rowCount(), 7)

    def test_viewer_shortcuts_and_drop_open(self) -> None:
        window = self._new_window()
        folder = self.fresh_folder()
        self.assertTrue(window.open_folder(folder))
        pump(0.4)
        alpha = next(item for item in window._visible_items if item.name == "alpha.jpg")
        window._open_viewer_for_item(alpha)
        self.assertTrue(wait_until(lambda: not window._viewer.is_loading(), 20))
        pump(0.2)
        viewer = window._viewer
        start = viewer.current_index()
        window.activateWindow()
        viewer.activateWindow()
        viewer._canvas.setFocus()
        pump(0.1)
        QTest.keyClick(viewer._canvas, Qt.Key.Key_Right)
        self.assertTrue(wait_until(lambda: not viewer.is_loading(), 20))
        self.assertEqual(viewer.current_index(), start + 1)
        QTest.keyClick(viewer._canvas, Qt.Key.Key_R)
        pump(0.15)
        self.assertEqual(viewer.rotation, 90)
        self.assertTrue(viewer._dirty_wrap.isVisible())
        viewer._restore_rotation()
        self.assertTrue(wait_until(lambda: not viewer.is_loading(), 20))
        window._on_viewer_back()
        pump(0.2)
        self.assertIs(window._root_stack.currentWidget(), window._shell)

        # Dropping a supported file on the window opens its folder and the viewer.
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(folder / "alpha.jpg"))])
        event = QDropEvent(
            QPointF(400, 300),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        window.dropEvent(event)
        self.assertTrue(wait_until(lambda: not window._viewer.is_loading(), 20))
        pump(0.15)
        self.assertIs(window._root_stack.currentWidget(), window._viewer)
        self.assertEqual(window._viewer.current_item().name, "alpha.jpg")
        self.assertTrue(window._single_file_mode)

    def test_single_file_back_exits_instead_of_returning_to_library(self) -> None:
        window = self._new_window()
        folder = self.fresh_folder()
        self.assertTrue(window._open_single_file(folder / "alpha.jpg"))
        self.assertTrue(wait_until(lambda: not window._viewer.is_loading(), 20))
        pump(0.2)
        self.assertTrue(window._single_file_mode)
        self.assertEqual(window._viewer._back_btn.text(), "退出")
        self.assertIn("退出星图", window._viewer._back_btn.toolTip())
        window._on_viewer_back()
        pump(0.25)
        self.assertFalse(window.isVisible(), "single-file back should close the app")

    def test_single_file_back_with_unsaved_rotation_prompts_once(self) -> None:
        window = self._new_window()
        folder = self.fresh_folder()
        self.assertTrue(window._open_single_file(folder / "alpha.jpg"))
        self.assertTrue(wait_until(lambda: not window._viewer.is_loading(), 20))
        pump(0.2)
        viewer = window._viewer
        viewer._rotate(True)
        asked: list[int] = []
        viewer._confirm_discard_rotation = lambda: (asked.append(1), True)[1]
        viewer._request_back()
        pump(0.25)
        self.assertEqual(asked, [1], "closing after confirming discard must not ask again")
        self.assertFalse(window.isVisible())

    def test_closing_with_unsaved_rotation_asks_first(self) -> None:
        window = self._new_window()
        folder = self.fresh_folder()
        self.assertTrue(window.open_folder(folder))
        pump(0.3)
        self.assertTrue(window._open_single_file(folder / "alpha.jpg"))
        self.assertTrue(wait_until(lambda: not window._viewer.is_loading(), 20))
        pump(0.2)
        viewer = window._viewer
        viewer._rotate(True)
        self.assertEqual(viewer.rotation, 90)

        asked: list[int] = []
        viewer._confirm_discard_rotation = lambda: (asked.append(1), False)[1]
        window.close()
        pump(0.1)
        self.assertEqual(len(asked), 1)
        self.assertTrue(window.isVisible(), "window should stay open when the user cancels closing")
        self.assertIs(window._root_stack.currentWidget(), viewer)

        viewer._confirm_discard_rotation = lambda: True
        window.close()
        pump(0.15)
        self.assertFalse(window.isVisible())


if __name__ == "__main__":
    unittest.main()
