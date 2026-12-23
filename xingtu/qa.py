"""Hidden headless QA driver for the frozen bundle.

Activated only when the ``XINGTU_QA_DIR`` environment variable is set. It
drives the real MainWindow through welcome → folder → viewer → dialogs and
writes screenshots plus a JSON report to that directory, then exits. This lets
the packaged executable be validated without touching the desktop session.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import traceback
from datetime import datetime
from pathlib import Path

from PIL import Image as PILImage
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog


def _pump(app: QApplication, seconds: float = 0.1) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.012)


def _wait_until(app: QApplication, predicate, timeout: float = 20.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        try:
            if predicate():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.02)
    return bool(predicate())


def schedule_qa(window, app: QApplication, outdir: Path) -> None:
    """Called from app.main only when XINGTU_QA_DIR is present."""

    def start() -> None:
        code = 0
        try:
            code = run_qa(window, app, Path(outdir))
        except Exception:  # noqa: BLE001
            try:
                Path(outdir).mkdir(parents=True, exist_ok=True)
                (Path(outdir) / "qa_error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
            code = 1
        app.exit(code)

    QTimer.singleShot(350, start)


def run_qa(window, app: QApplication, outdir: Path) -> int:
    from .ui.adjust_dialog import AdjustDialog
    from .ui.batch_dialog import BatchDialog
    from .ui.crop_dialog import CropDialog

    outdir.mkdir(parents=True, exist_ok=True)
    result: dict = {
        "started": datetime.now().isoformat(timespec="seconds"),
        "checks": {},
        "failures": [],
        "errors": [],
        "screenshots": [],
    }
    def check(name: str, condition: bool, detail: str = "") -> None:
        ok = bool(condition)
        result["checks"][name] = {"ok": ok, "detail": str(detail)}
        if not ok:
            result["failures"].append(name)

    def shot(widget, filename: str) -> None:
        path = outdir / filename
        ok = bool(widget.grab().save(str(path)))
        result["screenshots"].append({"file": filename, "ok": ok})
        check(f"screenshot:{filename}", ok)

    def guarded(name: str, fn) -> None:
        try:
            fn()
        except Exception:  # noqa: BLE001
            result["errors"].append({"step": name, "trace": traceback.format_exc()})

    source_folder = os.environ.get("XINGTU_QA_FOLDER")
    if not source_folder or not Path(source_folder).is_dir():
        result["errors"].append({"step": "setup", "trace": "XINGTU_QA_FOLDER is missing or not a directory"})
        (outdir / "qa_report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return 1
    work = outdir / "qa_work"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(source_folder, work)
    result["qa_folder"] = str(work)
    try:
        _pump(app, 0.6)
        check("welcome_shown", window._content_stack.currentWidget() is window._welcome_page)
        check("welcome_title", bool(window.windowTitle()))
        shot(window, "01_welcome.png")

        opened = window.open_folder(work)
        check("folder_open", opened)
        _pump(app, 0.4)

        def states() -> list[str]:
            model = window._gallery.model()
            from .ui.gallery import MediaListModel

            return [
                model.data(model.index(row), MediaListModel.StateRole)
                for row in range(model.rowCount())
            ]

        _wait_until(app, lambda: any(s in ("ready", "error") for s in states()), 25)
        _pump(app, 0.4)
        total = len(states())
        check("folder_title", window._folder_title.full_text() == work.name)
        shot(window, "02_folder.png")
        # The grid loads lazily; scroll to the end to exercise and verify the
        # remaining rows, then return to the top for the rest of the run.
        scrollbar = window._gallery.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        _pump(app, 0.5)
        _wait_until(app, lambda: all(s in ("ready", "error") for s in states()), 25)
        _pump(app, 0.3)
        ready = sum(1 for s in states() if s == "ready")
        result["gallery"] = {"rows": total, "ready": ready, "states": states()}
        check("folder_rows", total >= 8, f"rows={total}")
        check("thumbnails_ready", ready >= max(1, total - 2), f"{ready}/{total}")
        scrollbar.setValue(0)
        _pump(app, 0.4)

        # Search and clear
        window._search.setText("海")
        _pump(app, 0.5)
        filtered = len(window._visible_items)
        result["filter"] = {"query": "海", "matches": filtered}
        check("search_filters", filtered < total or "海" in work.name)
        window._clear_search()
        _pump(app, 0.4)
        check("search_clears", len(window._visible_items) == total)

        # Viewer on a landscape photo
        item = next(
            (i for i in window._visible_items if i.name == "桌面一角.jpg"),
            next((i for i in window._visible_items if i.kind == "image"), None),
        )
        check("has_viewable_image", item is not None)
        if item is not None:
            check("open_viewer", window._open_viewer_by_path(item.path))
            _wait_until(app, lambda: not window._viewer.is_loading(), 25)
            _pump(app, 0.4)
            viewer = window._viewer
            check("viewer_root", window._root_stack.currentWidget() is viewer)
            check("viewer_loaded", viewer._canvas.has_image() and not viewer._overlay.isVisible())
            check("viewer_edit_buttons", viewer._crop_btn.isVisible() and viewer._rotate_left_btn.isVisible())
            shot(window, "03_viewer.png")

            viewer._zoom_in()
            _pump(app, 0.15)
            check("zoom_changes_scale", not viewer._canvas.fit_mode())
            viewer._fit_image()
            _pump(app, 0.1)
            check("fit_restores", viewer._canvas.fit_mode())
            viewer._rotate(True)
            _pump(app, 0.25)
            check("rotate_marks_dirty", viewer.rotation == 90 and viewer._dirty_wrap.isVisible())
            shot(window, "04_viewer_dirty.png")
            viewer._restore_rotation()
            _wait_until(app, lambda: not viewer.is_loading(), 25)
            _pump(app, 0.2)
            check("rotate_restores", viewer.rotation == 0)

        # PDF paging
        pdf_item = next((i for i in window._visible_items if i.kind == "pdf"), None)
        check("has_pdf", pdf_item is not None)
        if pdf_item is not None:
            check("open_pdf", window._open_viewer_by_path(pdf_item.path))
            _wait_until(app, lambda: not window._viewer.is_loading(), 25)
            _pump(app, 0.4)
            viewer = window._viewer
            result["pdf"] = {"pages": viewer._page_count, "page": viewer._page_index + 1}
            check("pdf_loaded", viewer._overlay.isVisible() is False and viewer._canvas.has_image())
            check("pdf_pages", viewer._page_count >= 1)
            check("pdf_not_editable", not viewer._crop_btn.isVisible())
            shot(window, "05_pdf.png")
            if viewer._page_count > 1:
                viewer._go_page(1)
                _wait_until(app, lambda: not window._viewer.is_loading(), 25)
                _pump(app, 0.3)
                check("pdf_next_page", viewer._page_index == 1)
                shot(window, "06_pdf_page2.png")
            result["pdf"]["page_after"] = viewer._page_index + 1

        window._on_viewer_back()
        _pump(app, 0.3)
        check("back_to_library", window._root_stack.currentWidget() is window._shell)

        # Crop dialog (real load + real save through the dialog)
        image_path = item.path if item is not None else next(iter(work.iterdir()))
        crop_target = work / "qa_crop.jpg"
        crop_dialog = None

        def crop_step() -> None:
            nonlocal crop_dialog
            crop_dialog = CropDialog(image_path, rotation=0, parent=window)
            crop_dialog.resize(1040, 740)
            crop_dialog.show()
            _wait_until(app, lambda: crop_dialog._is_loaded, 20)
            _pump(app, 0.5)
            check("crop_dialog_loaded", bool(crop_dialog._is_loaded and crop_dialog._image is not None))
            shot(crop_dialog, "07_crop_dialog.png")
            original_ask = QFileDialog.getSaveFileName
            QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(crop_target), ""))
            try:
                crop_dialog.canvas.set_crop_box((10, 10, 610, 410))
                _pump(app, 0.1)
                crop_dialog._on_save_clicked()
            finally:
                QFileDialog.getSaveFileName = original_ask
            _pump(app, 0.3)
            check("crop_saved", crop_target.is_file())
            if crop_target.is_file():
                with PILImage.open(crop_target) as im:
                    result["crop_output"] = list(im.size)
                    check("crop_output_size", im.size == (600, 400), str(result.get("crop_output")))
            if crop_dialog.isVisible():
                crop_dialog.reject()
            crop_dialog.deleteLater()
            _pump(app, 0.2)

        guarded("crop_dialog", crop_step)

        adjust_target = work / "qa_adjust.jpg"
        adjust_dialog = None

        def adjust_step() -> None:
            nonlocal adjust_dialog
            adjust_source = crop_target if crop_target.is_file() else image_path
            adjust_dialog = AdjustDialog(adjust_source, rotation=0, parent=window, mode="adjust")
            adjust_dialog.resize(1040, 740)
            adjust_dialog.show()
            _wait_until(app, lambda: adjust_dialog._is_loaded, 20)
            _pump(app, 0.6)
            check("adjust_dialog_loaded", bool(adjust_dialog._is_loaded))
            shot(adjust_dialog, "08_adjust_dialog.png")
            original_ask = QFileDialog.getSaveFileName
            QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(adjust_target), ""))
            try:
                adjust_dialog.width_spin.setValue(300)
                adjust_dialog.quality_slider.setValue(78)
                _pump(app, 0.2)
                adjust_dialog._on_save_clicked()
            finally:
                QFileDialog.getSaveFileName = original_ask
            _pump(app, 0.3)
            check("adjust_saved", adjust_target.is_file())
            if adjust_target.is_file():
                with PILImage.open(adjust_target) as im:
                    result["adjust_output"] = list(im.size)
                    check("adjust_output_size", im.size[0] == 300, str(result.get("adjust_output")))
            if adjust_dialog.isVisible():
                adjust_dialog.reject()
            adjust_dialog.deleteLater()
            _pump(app, 0.2)

        guarded("adjust_dialog", adjust_step)

        batch_dialog = None

        def batch_step() -> None:
            nonlocal batch_dialog
            from xingtu.media import scan_folder

            items = scan_folder(work)
            batch_dialog = BatchDialog(work, items, items[:2], parent=window, initial_tab="convert")
            batch_dialog.resize(940, 700)
            batch_dialog.show()
            _pump(app, 0.6)
            check("batch_dialog_open", batch_dialog.isVisible())
            shot(batch_dialog, "09_batch_convert.png")
            batch_dialog._set_tab("rename")
            _pump(app, 0.6)
            shot(batch_dialog, "10_batch_rename.png")
            check("batch_changed_flag", hasattr(batch_dialog, "changed") and batch_dialog.changed is False)
            batch_dialog.reject()
            batch_dialog.deleteLater()
            _pump(app, 0.2)

        guarded("batch_dialog", batch_step)

        # Settings persistence smoke
        window._show_toast("自测完成", kind="success", duration=1600)
        _pump(app, 0.15)

    except Exception:  # noqa: BLE001
        result["errors"].append({"step": "run", "trace": traceback.format_exc()})
    finally:
        result["finished"] = datetime.now().isoformat(timespec="seconds")
        known_errors = bool(result["errors"]) or bool(result["failures"])
        result["ok"] = not known_errors
        (outdir / "qa_report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            window.close()
        except Exception:  # noqa: BLE001
            pass
        _pump(app, 0.15)
    return 0 if result.get("ok") else 1
