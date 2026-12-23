"""Unit tests for xingtu.batch — batch conversion and batch rename logic.

Pure logic tests: no Qt, no real user data.  Every test works inside a unique
folder below ``tests/_tmp_batch`` and the history file is redirected with
``XINGTU_DATA_DIR``.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
import uuid
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TMP_ROOT = ROOT / "tests" / "_tmp_batch"
DATA_DIR = TMP_ROOT / "data"

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", str(ROOT / "artifacts" / "fonts"))
os.environ.setdefault("XINGTU_UI_FONT", "DengXian")
os.environ.setdefault("XINGTU_DATA_DIR", str(DATA_DIR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import xingtu  # noqa: E402,F401  (adds the bundled .deps directory to sys.path)
from PIL import Image  # noqa: E402

from xingtu import batch  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"


class BatchTestCase(unittest.TestCase):
    """Shared temp-folder + data-dir isolation."""

    def setUp(self):
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.work = TMP_ROOT / f"t_{uuid.uuid4().hex[:12]}"
        self.work.mkdir(parents=True)
        self._old_data = os.environ.get("XINGTU_DATA_DIR")
        os.environ["XINGTU_DATA_DIR"] = str(DATA_DIR)
        try:
            (DATA_DIR / "rename_history.json").unlink()
        except FileNotFoundError:
            pass

    def tearDown(self):
        if self._old_data is None:
            os.environ.pop("XINGTU_DATA_DIR", None)
        else:
            os.environ["XINGTU_DATA_DIR"] = self._old_data
        shutil.rmtree(self.work, ignore_errors=True)

    # -- helpers ---------------------------------------------------------
    def folder(self, name: str) -> Path:
        path = self.work / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def make_image(
        self,
        folder: Path,
        name: str,
        size: tuple[int, int] = (64, 48),
        color: tuple[int, ...] = (200, 90, 60),
        mode: str = "RGB",
    ) -> Path:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        fmt = {
            ".jpg": "JPEG",
            ".jpeg": "JPEG",
            ".png": "PNG",
            ".webp": "WEBP",
            ".bmp": "BMP",
            ".gif": "GIF",
        }.get(path.suffix.lower(), "PNG")
        image = Image.new(mode, size, color)
        try:
            image.save(path, format=fmt)
        finally:
            image.close()
        return path

    def write_marker(self, folder: Path, name: str, text: str | None = None) -> Path:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text(text if text is not None else f"content of {name}", encoding="utf-8")
        return path

    @staticmethod
    def marker(path: Path) -> str:
        return Path(path).read_text(encoding="utf-8")

    @staticmethod
    def no_temp_left(folder: Path) -> bool:
        return not any(p.name.startswith(".xingtu-rename-") for p in Path(folder).iterdir())

    def assert_plan_has_error(self, plan: batch.RenamePlan, keyword: str) -> None:
        self.assertFalse(plan.ok, msg=f"plan unexpectedly ok: {plan}")
        self.assertTrue(
            any(keyword in entry.error for entry in plan.entries if entry.error),
            msg=f"entry errors did not mention {keyword!r}: "
            f"{[e.error for e in plan.entries]} / {plan.errors}",
        )


# ===========================================================================
# batch_convert
# ===========================================================================


class BatchConvertTest(BatchTestCase):
    def test_options_and_result_defaults(self):
        options = batch.BatchConvertOptions()
        self.assertEqual(options.fmt, "jpg")
        self.assertEqual(options.quality, 88)
        self.assertIsNone(options.max_long_edge)
        self.assertIsNone(options.output_dir)
        self.assertFalse(options.overwrite)

        first = batch.BatchConvertResult()
        second = batch.BatchConvertResult()
        first.succeeded.append((Path("a"), Path("b")))
        first.failed.append(batch.BatchFailure(Path("a"), "x"))
        self.assertEqual(second.succeeded, [])
        self.assertEqual(second.failed, [])
        self.assertFalse(second.cancelled)
        self.assertIsNone(second.output_dir)

    def test_convert_images_to_png_in_default_output_dir(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg", (64, 48), (200, 80, 40))
        b = self.make_image(src, "b.png", (50, 70), (20, 120, 200, 128), "RGBA")
        c = self.make_image(src, "c.webp", (40, 40), (10, 180, 90))
        progress: list[tuple[int, int, str]] = []

        result = batch.batch_convert(
            [a, b, c],
            batch.BatchConvertOptions(fmt="png"),
            progress=lambda i, total, p: progress.append((i, total, Path(p).name)),
        )

        out_dir = src / "转换结果"
        self.assertFalse(result.cancelled)
        self.assertEqual(result.failed, [])
        self.assertEqual(result.output_dir, out_dir)
        self.assertEqual(
            [(s.name, o.name) for s, o in result.succeeded],
            [("a.jpg", "a.png"), ("b.png", "b.png"), ("c.webp", "c.png")],
        )
        for _source, output in result.succeeded:
            self.assertTrue(output.is_file())
            self.assertEqual(output.parent, out_dir)
            with Image.open(output) as image:
                self.assertEqual(image.format, "PNG")
        with Image.open(out_dir / "a.png") as image:
            self.assertEqual(image.size, (64, 48))
        with Image.open(out_dir / "b.png") as image:
            self.assertEqual(image.mode, "RGBA")
            self.assertEqual(image.size, (50, 70))
        self.assertEqual(progress, [(1, 3, "a.jpg"), (2, 3, "b.png"), (3, 3, "c.webp")])
        # Sources are untouched.
        self.assertEqual(sorted(p.name for p in src.iterdir() if p.is_file()), ["a.jpg", "b.png", "c.webp"])

    def test_jpg_and_webp_outputs_and_max_long_edge(self):
        src = self.folder("src")
        big = self.make_image(src, "big.png", (400, 200), (30, 60, 90))
        out_root = self.work / "out"

        jpg = batch.batch_convert(
            [big],
            batch.BatchConvertOptions(fmt="jpg", quality=60, max_long_edge=100, output_dir=out_root / "jpg"),
        )
        self.assertEqual(len(jpg.succeeded), 1, msg=jpg.failed)
        jpg_path = jpg.succeeded[0][1]
        self.assertEqual(jpg_path.name, "big.jpg")
        with Image.open(jpg_path) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (100, 50))
            self.assertEqual(image.mode, "RGB")

        webp = batch.batch_convert(
            [big],
            batch.BatchConvertOptions(fmt="webp", quality=70, max_long_edge=120, output_dir=out_root / "webp"),
        )
        self.assertEqual(len(webp.succeeded), 1, msg=webp.failed)
        webp_path = webp.succeeded[0][1]
        self.assertEqual(webp_path.name, "big.webp")
        with Image.open(webp_path) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (120, 60))
        # The source was not resized.
        with Image.open(big) as image:
            self.assertEqual(image.size, (400, 200))

    def test_max_long_edge_never_upscales(self):
        src = self.folder("src")
        small = self.make_image(src, "small.png", (40, 30))
        result = batch.batch_convert(
            [small],
            batch.BatchConvertOptions(fmt="png", max_long_edge=500, output_dir=self.work / "out"),
        )
        self.assertEqual(len(result.succeeded), 1, msg=result.failed)
        with Image.open(result.succeeded[0][1]) as image:
            self.assertEqual(image.size, (40, 30))

    def test_jpeg_flattens_alpha_on_white(self):
        src = self.folder("src")
        png = self.make_image(src, "alpha.png", (20, 20), (255, 0, 0, 0), "RGBA")
        result = batch.batch_convert(
            [png], batch.BatchConvertOptions(fmt="jpg", output_dir=self.work / "out")
        )
        self.assertEqual(len(result.succeeded), 1, msg=result.failed)
        with Image.open(result.succeeded[0][1]) as image:
            self.assertEqual(image.mode, "RGB")
            pixel = image.convert("RGB").getpixel((5, 5))
        self.assertTrue(all(channel >= 245 for channel in pixel), msg=pixel)

    def test_existing_output_gets_numbered_suffix(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg", (32, 24), (10, 10, 10))
        out = src / "转换结果"
        out.mkdir()
        existing = out / "a.png"
        existing.write_bytes(b"keep me")

        first = batch.batch_convert([a], batch.BatchConvertOptions(fmt="png"))
        self.assertEqual(len(first.succeeded), 1, msg=first.failed)
        self.assertEqual(first.succeeded[0][1].name, "a_2.png")
        self.assertEqual(existing.read_bytes(), b"keep me")

        second = batch.batch_convert([a], batch.BatchConvertOptions(fmt="png"))
        self.assertEqual(second.succeeded[0][1].name, "a_3.png")
        self.assertEqual(existing.read_bytes(), b"keep me")
        self.assertEqual(
            sorted(p.name for p in out.iterdir()), ["a.png", "a_2.png", "a_3.png"]
        )

    def test_existing_output_is_case_insensitive(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg", (32, 24))
        out = self.work / "out"
        out.mkdir()
        (out / "A.PNG").write_bytes(b"old")
        result = batch.batch_convert(
            [a], batch.BatchConvertOptions(fmt="png", output_dir=out)
        )
        self.assertEqual(len(result.succeeded), 1, msg=result.failed)
        self.assertEqual(result.succeeded[0][1].name, "a_2.png")
        self.assertEqual((out / "A.PNG").read_bytes(), b"old")

    def test_source_is_never_overwritten_even_with_overwrite(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg", (32, 24), (220, 10, 10))
        a_2 = self.make_image(src, "a_2.jpg", (48, 36), (10, 220, 10))
        a_bytes = a.read_bytes()
        a_2_bytes = a_2.read_bytes()

        default = batch.batch_convert(
            [a], batch.BatchConvertOptions(fmt="jpg", output_dir=src)
        )
        self.assertEqual(default.succeeded[0][1].name, "a_3.jpg")

        forced = batch.batch_convert(
            [a], batch.BatchConvertOptions(fmt="jpg", output_dir=src, overwrite=True)
        )
        self.assertEqual(len(forced.succeeded), 1, msg=forced.failed)
        chosen = forced.succeeded[0][1]
        self.assertIn(chosen.name, ("a_2.jpg", "a_3.jpg"))
        self.assertNotIn(chosen.name, ("a.jpg",))
        self.assertEqual(a.read_bytes(), a_bytes)
        # a_2.jpg is also a source in the batch-protection set only when listed;
        # the chosen target must not be the first source.
        self.assertNotEqual(chosen, a)

    def test_overwrite_true_replaces_existing_output(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg", (80, 60), (200, 10, 10))
        out = self.work / "out"
        out.mkdir()
        existing = out / "a.png"
        existing.write_bytes(b"old bytes")

        result = batch.batch_convert(
            [a], batch.BatchConvertOptions(fmt="png", output_dir=out, overwrite=True)
        )
        self.assertEqual(len(result.succeeded), 1, msg=result.failed)
        self.assertEqual(result.succeeded[0][1], existing)
        with Image.open(existing) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (80, 60))

    def test_overwrite_true_keeps_outputs_of_one_batch_unique(self):
        d1 = self.folder("one")
        d2 = self.folder("two")
        a1 = self.make_image(d1, "same.jpg", (40, 30), (200, 0, 0))
        a2 = self.make_image(d2, "same.jpg", (90, 70), (0, 0, 200))
        out = self.work / "out"
        result = batch.batch_convert(
            [a1, a2],
            batch.BatchConvertOptions(fmt="png", output_dir=out, overwrite=True),
        )
        self.assertEqual(len(result.succeeded), 2, msg=result.failed)
        names = [path.name for _source, path in result.succeeded]
        self.assertEqual(names, ["same.png", "same_2.png"])
        self.assertEqual([p.name for p in out.iterdir() if p.is_file()][0], "same.png")
        with Image.open(out / "same.png") as image:
            self.assertEqual(image.size, (40, 30))
        with Image.open(out / "same_2.png") as image:
            self.assertEqual(image.size, (90, 70))

    def test_nested_output_dir_is_created(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg")
        out = self.work / "new" / "nested" / "输出"
        result = batch.batch_convert(
            [a], batch.BatchConvertOptions(fmt="webp", output_dir=out)
        )
        self.assertEqual(len(result.succeeded), 1, msg=result.failed)
        self.assertTrue(out.is_dir())
        self.assertTrue((out / "a.webp").is_file())
        self.assertEqual(result.output_dir, out)

    def test_single_failure_does_not_stop_other_files(self):
        src = self.folder("src")
        good1 = self.make_image(src, "good1.jpg", (32, 24))
        bad = src / "broken.png"
        bad.write_bytes(b"this is definitely not a png")
        good2 = self.make_image(src, "good2.png", (32, 24))
        missing = src / "missing.jpg"
        unsupported = src / "notes.txt"
        unsupported.write_text("hello", encoding="utf-8")
        progress: list[int] = []

        result = batch.batch_convert(
            [bad, good1, missing, unsupported, good2],
            batch.BatchConvertOptions(fmt="png", output_dir=self.work / "out"),
            progress=lambda i, _t, _p: progress.append(i),
        )

        self.assertFalse(result.cancelled)
        self.assertEqual([s.name for s, _o in result.succeeded], ["good1.jpg", "good2.png"])
        self.assertEqual(
            [f.source.name for f in result.failed], ["broken.png", "missing.jpg", "notes.txt"]
        )
        for failure in result.failed:
            self.assertTrue(failure.message.strip(), msg=failure)
        self.assertIn("不支持", result.failed[2].message)
        self.assertEqual(progress, [1, 2, 3, 4, 5])
        self.assertTrue((self.work / "out" / "good1.png").is_file())
        self.assertTrue((self.work / "out" / "good2.png").is_file())

    def test_all_failed_does_not_raise(self):
        src = self.folder("src")
        bad = src / "bad.png"
        bad.write_bytes(b"not an image")
        result = batch.batch_convert(
            [bad], batch.BatchConvertOptions(fmt="jpg", output_dir=self.work / "out")
        )
        self.assertEqual(result.succeeded, [])
        self.assertEqual(len(result.failed), 1)
        self.assertFalse(result.cancelled)
        self.assertTrue(result.failed[0].message)
        self.assertEqual(result.output_dir, self.work / "out")

    def test_output_dir_is_a_file_fails_every_source_without_crashing(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg")
        blocker = self.work / "i am a file"
        blocker.write_text("x", encoding="utf-8")
        result = batch.batch_convert(
            [a], batch.BatchConvertOptions(fmt="png", output_dir=blocker)
        )
        self.assertEqual(result.succeeded, [])
        self.assertEqual(len(result.failed), 1)
        self.assertIn("输出", result.failed[0].message)

    def test_pdf_only_converts_first_page_and_psd_uses_composite(self):
        src = self.folder("src")
        pdf = src / "sample.pdf"
        psd = src / "sample.psd"
        shutil.copy(FIXTURES / "sample.pdf", pdf)
        shutil.copy(FIXTURES / "sample.psd", psd)

        result = batch.batch_convert(
            [pdf, psd],
            batch.BatchConvertOptions(fmt="jpg", quality=85, output_dir=self.work / "out"),
        )
        self.assertEqual(result.failed, [])
        self.assertEqual(
            [(s.name, o.name) for s, o in result.succeeded],
            [("sample.pdf", "sample.jpg"), ("sample.psd", "sample_2.jpg")],
        ), result.failed
        # Same stem -> the second output gets a _2 suffix.
        self.assertEqual(
            [o.name for _s, o in result.succeeded], ["sample.jpg", "sample_2.jpg"]
        )
        with Image.open(result.succeeded[0][1]) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.size, (600, 400))  # 2x the 300x200 first page
        with Image.open(result.succeeded[1][1]) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (400, 300))  # PSD composite

    def test_progress_raising_does_not_break_conversion(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg")

        def broken_progress(_i, _t, _p):
            raise RuntimeError("progress callback exploded")

        result = batch.batch_convert(
            [a],
            batch.BatchConvertOptions(fmt="png", output_dir=self.work / "out"),
            progress=broken_progress,
        )
        self.assertEqual(len(result.succeeded), 1, msg=result.failed)

    def test_cancel_before_start(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg")
        calls: list[int] = []
        result = batch.batch_convert(
            [a],
            batch.BatchConvertOptions(fmt="png", output_dir=self.work / "out"),
            progress=lambda i, _t, _p: calls.append(i),
            should_cancel=lambda: True,
        )
        self.assertTrue(result.cancelled)
        self.assertEqual(result.succeeded, [])
        self.assertEqual(result.failed, [])
        self.assertEqual(calls, [])
        self.assertEqual(list((self.work / "out").iterdir()), [])

    def test_cancel_midway_keeps_finished_results(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg", (32, 24), (200, 0, 0))
        b = self.make_image(src, "b.jpg", (32, 24), (0, 200, 0))
        c = self.make_image(src, "c.jpg", (32, 24), (0, 0, 200))
        started: list[int] = []
        first_output = self.work / "out" / "a.png"

        def on_progress(index, _total, _source):
            started.append(index)

        # Once the first result exists, the loop stops before the next file.
        result = batch.batch_convert(
            [a, b, c],
            batch.BatchConvertOptions(fmt="png", output_dir=self.work / "out"),
            progress=on_progress,
            should_cancel=first_output.exists,
        )
        self.assertTrue(result.cancelled)
        self.assertEqual([s.name for s, _o in result.succeeded], ["a.jpg"])
        self.assertEqual(result.failed, [])
        self.assertEqual(started, [1])
        out = self.work / "out"
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["a.png"])
        self.assertTrue(b.exists() and c.exists())

    def test_cancel_after_decode_before_export_leaves_no_file(self):
        src = self.folder("src")
        a = self.make_image(src, "a.jpg")
        checks = {"count": 0}

        def should_cancel() -> bool:
            checks["count"] += 1
            # 1st call: before the file starts; 2nd call: after decoding.
            return checks["count"] >= 2

        result = batch.batch_convert(
            [a],
            batch.BatchConvertOptions(fmt="png", output_dir=self.work / "out"),
            should_cancel=should_cancel,
        )
        self.assertTrue(result.cancelled)
        self.assertEqual(result.succeeded, [])
        self.assertEqual(result.failed, [])
        self.assertEqual(list((self.work / "out").iterdir()), [])
        self.assertGreaterEqual(checks["count"], 2)

    def test_empty_sources(self):
        result = batch.batch_convert([], batch.BatchConvertOptions(fmt="png"))
        self.assertEqual(result.succeeded, [])
        self.assertEqual(result.failed, [])
        self.assertFalse(result.cancelled)
        self.assertIsNone(result.output_dir)

        explicit = self.work / "out"
        with_output = batch.batch_convert(
            [], batch.BatchConvertOptions(fmt="png", output_dir=explicit)
        )
        self.assertEqual(with_output.output_dir, explicit)
        self.assertFalse(with_output.cancelled)

    def test_invalid_options_raise_value_error(self):
        with self.assertRaises(ValueError):
            batch.batch_convert([], batch.BatchConvertOptions(fmt="gif"))
        with self.assertRaises(ValueError):
            batch.batch_convert([], batch.BatchConvertOptions(fmt="bmp"))
        with self.assertRaises(ValueError):
            batch.batch_convert([], batch.BatchConvertOptions(fmt="jpg", quality="high"))
        with self.assertRaises(ValueError):
            batch.batch_convert([], batch.BatchConvertOptions(fmt="jpg", max_long_edge=0))
        with self.assertRaises(ValueError):
            batch.batch_convert([], batch.BatchConvertOptions(fmt="jpg", max_long_edge="abc"))

    def test_jpeg_alias_and_clamped_quality(self):
        src = self.folder("src")
        a = self.make_image(src, "a.png", (32, 24))
        result = batch.batch_convert(
            [a],
            batch.BatchConvertOptions(fmt="JPEG", quality=999, output_dir=self.work / "out"),
        )
        self.assertEqual(len(result.succeeded), 1, msg=result.failed)
        output = result.succeeded[0][1]
        self.assertEqual(output.name, "a.jpg")
        with Image.open(output) as image:
            self.assertEqual(image.format, "JPEG")


# ===========================================================================
# plan_rename
# ===========================================================================


class PlanRenameTest(BatchTestCase):
    def test_basic_numbered_template(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        b = self.write_marker(folder, "b.png")
        c = self.write_marker(folder, "c.webp")
        plan = batch.plan_rename([a, b, c], "{name}_{n:03d}", start=1)

        self.assertTrue(plan.ok)
        self.assertEqual(plan.errors, [])
        self.assertEqual(plan.template, "{name}_{n:03d}")
        self.assertEqual(
            plan.preview(),
            [("a.jpg", "a_001.jpg"), ("b.png", "b_002.png"), ("c.webp", "c_003.webp")],
        )
        self.assertEqual(
            [entry.target for entry in plan.entries],
            [folder / "a_001.jpg", folder / "b_002.png", folder / "c_003.webp"],
        )
        self.assertTrue(all(entry.error is None for entry in plan.entries))
        # Dry run: nothing changed on disk.
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.jpg", "b.png", "c.webp"])

    def test_start_number_and_number_formats(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        b = self.write_marker(folder, "b.jpg")

        plan = batch.plan_rename([a, b], "{n}", start=7)
        self.assertEqual([t for _s, t in plan.preview()], ["7.jpg", "8.jpg"])

        plan = batch.plan_rename([a, b], "img_{n:04d}", start=5)
        self.assertEqual([t for _s, t in plan.preview()], ["img_0005.jpg", "img_0006.jpg"])

        plan = batch.plan_rename([a], "x_{n:03d}", start=0)
        self.assertEqual(plan.preview(), [("a.jpg", "x_000.jpg")])

        plan = batch.plan_rename([a], "x_{n:d}", start=12)
        self.assertEqual(plan.preview(), [("a.jpg", "x_12.jpg")])

        plan = batch.plan_rename([a], "x_{n:03}", start=4)
        self.assertEqual(plan.preview(), [("a.jpg", "x_004.jpg")])

    def test_name_date_and_escaped_braces(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "my.trip.01.jpg")
        b = self.write_marker(folder, "hello.png")
        chosen = date(2026, 12, 21)

        plan = batch.plan_rename([a, b], "{date}_{name}", date=chosen)
        self.assertTrue(plan.ok)
        self.assertEqual(
            plan.preview(),
            [("my.trip.01.jpg", "2026-12-21_my.trip.01.jpg"), ("hello.png", "2026-12-21_hello.png")],
        )

        plan = batch.plan_rename([a], "{date}_{name}", date="2026-01-02")
        self.assertEqual(plan.preview()[0][1], "2026-01-02_my.trip.01.jpg")

        plan = batch.plan_rename([a], "{{keep}}_{name}", date=chosen)
        self.assertTrue(plan.ok, msg=plan.errors)
        self.assertEqual(plan.preview()[0][1], "{keep}_my.trip.01.jpg")

        plan = batch.plan_rename([b], "{name}_{date}")
        self.assertEqual(plan.preview()[0][1], f"hello_{date.today().isoformat()}.png")

    def test_date_accepts_datetime_and_relative_dates(self):
        import datetime as dt

        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        value = dt.datetime(2025, 3, 4, 15, 30)
        plan = batch.plan_rename([a], "{date}", date=value)
        self.assertEqual(plan.preview(), [("a.jpg", "2025-03-04.jpg")])

        tomorrow = date.today() + timedelta(days=1)
        plan = batch.plan_rename([a], "{date}", date=tomorrow)
        self.assertEqual(plan.preview()[0][1], f"{tomorrow.isoformat()}.jpg")

    def test_template_errors_are_reported_in_chinese(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        cases = [
            ("", "不能为空"),
            ("   ", "不能为空"),
            ("{bogus}", "未知占位符"),
            ("{ext}", "未知占位符"),
            ("{}", "未知占位符"),
            ("{name", "花括号"),
            ("name}", "花括号"),
            ("{n:03x}", "序号格式"),
            ("{n:.2f}", "序号格式"),
            ("{name!r}", "格式转换"),
            ("{date:xx}", "不支持格式说明"),
            ("{name.upper}", "未知占位符"),
        ]
        for template, keyword in cases:
            with self.subTest(template=template):
                plan = batch.plan_rename([a], template)
                self.assertFalse(plan.ok)
                self.assertTrue(plan.errors, msg=f"no template errors for {template!r}")
                self.assertTrue(
                    any(keyword in message for message in plan.errors),
                    msg=f"{keyword!r} not in {plan.errors}",
                )
                self.assertEqual(len(plan.entries), 1)
                self.assertIsNotNone(plan.entries[0].error)
                self.assertIn(keyword, plan.entries[0].error)
                self.assertEqual(plan.preview(), [("a.jpg", "")])
                self.assertEqual(a.read_text(encoding="utf-8"), "content of a.jpg")

    def test_template_error_suppresses_entry_specific_checks(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        plan = batch.plan_rename([a, a], "{bogus}")
        self.assertFalse(plan.ok)
        self.assertTrue(plan.errors)
        self.assertEqual(len(plan.entries), 2)

    def test_illegal_windows_names(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        cases = [
            ("a?b", "不允许的字符"),
            ("a*b", "不允许的字符"),
            ("a:b", "不允许的字符"),
            ("a<b", "不允许的字符"),
            ("a>b", "不允许的字符"),
            ('a"b', "不允许的字符"),
            ("a|b", "不允许的字符"),
            ("a/b", "不允许的字符"),
            ("a\\b", "不允许的字符"),
            ("CON", "保留名"),
            ("con", "保留名"),
            ("PRN", "保留名"),
            ("AUX", "保留名"),
            ("NUL", "保留名"),
            ("COM1", "保留名"),
            ("com9", "保留名"),
            ("LPT1", "保留名"),
            ("LPT9", "保留名"),
            ("CON.txt", "保留名"),
            ("x.", "首尾不能是点"),
            (".x", "首尾不能是点"),
            (" x", "首尾不能有空格"),
            ("x ", "首尾不能有空格"),
        ]
        for template, keyword in cases:
            with self.subTest(template=template):
                plan = batch.plan_rename([a], template)
                self.assertFalse(plan.ok, msg=f"plan ok for {template!r}")
                self.assertEqual(plan.errors, [])
                self.assertIn(keyword, plan.entries[0].error or "")
                # Never renames anything.
                self.assertEqual(a.read_text(encoding="utf-8"), "content of a.jpg")

    def test_reserved_like_names_that_are_allowed(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        for template in ("COM0", "LPT10", "CONS", "console", "a b", "v1.2", "中文 名称"):
            with self.subTest(template=template):
                plan = batch.plan_rename([a], template)
                self.assertTrue(plan.ok, msg=f"{template!r}: {[e.error for e in plan.entries]} {plan.errors}")
                self.assertEqual(plan.entries[0].target.name, template + ".jpg")

    def test_name_too_long(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        ok_plan = batch.plan_rename([a], "a" * 250)
        self.assertTrue(ok_plan.ok, msg=[e.error for e in ok_plan.entries])

        long_plan = batch.plan_rename([a], "a" * 256)
        self.assertFalse(long_plan.ok)
        self.assertIn("过长", long_plan.entries[0].error or "")

    def test_target_exists_outside_batch(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        b = self.write_marker(folder, "b.jpg")
        taken = self.write_marker(folder, "a_001.jpg", "already here")
        plan = batch.plan_rename([a, b], "{name}_{n:03d}", start=1)
        self.assertFalse(plan.ok)
        self.assertIsNotNone(plan.entries[0].error)
        self.assertIn("已存在", plan.entries[0].error or "")
        self.assertIn("a_001.jpg", plan.entries[0].error or "")
        self.assertIsNone(plan.entries[1].error)  # b_001.jpg is free
        self.assertEqual(taken.read_text(encoding="utf-8"), "already here")

        # execute refuses the whole plan: nothing renamed, no history written.
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertTrue(failures)
        self.assertEqual(
            sorted(p.name for p in folder.iterdir()), ["a.jpg", "a_001.jpg", "b.jpg"]
        )
        self.assertFalse((DATA_DIR / "rename_history.json").exists())

    def test_existing_target_conflict_is_case_insensitive(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.png")
        self.write_marker(folder, "TAKEN.PNG")
        plan = batch.plan_rename([a], "taken")
        self.assertFalse(plan.ok)
        self.assertIn("已存在", plan.entries[0].error or "")

    def test_duplicate_targets_in_batch(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        b = self.write_marker(folder, "b.jpg")
        plan = batch.plan_rename([a, b], "same")
        self.assertFalse(plan.ok)
        self.assertEqual(len(plan.entries), 2)
        for entry in plan.entries:
            self.assertIn("重名", entry.error or "")
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertTrue(failures)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.jpg", "b.jpg"])

    def test_noop_entries_are_not_errors(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        b = self.write_marker(folder, "b.jpg")
        plan = batch.plan_rename([a, b], "{name}")
        self.assertTrue(plan.ok)
        self.assertEqual(plan.preview(), [("a.jpg", "a.jpg"), ("b.jpg", "b.jpg")])
        self.assertEqual(list(plan.preview(1)), [("a.jpg", "a.jpg")])
        self.assertEqual(plan.preview(0), [])

        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertEqual(failures, [])
        self.assertFalse((DATA_DIR / "rename_history.json").exists())
        self.assertEqual(a.read_text(encoding="utf-8"), "content of a.jpg")
        self.assertEqual(b.read_text(encoding="utf-8"), "content of b.jpg")

    def test_noop_source_blocks_another_target(self):
        # 1.jpg would stay as 1.jpg while 2.jpg tries to take the same name.
        folder = self.folder("pics")
        one = self.write_marker(folder, "1.jpg", "one")
        two = self.write_marker(folder, "2.jpg", "two")
        plan = batch.plan_rename([one, two], "1")
        self.assertFalse(plan.ok)
        for entry in plan.entries:
            self.assertIn("重名", entry.error or "")
        succeeded, _failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertEqual(self.marker(one), "one")
        self.assertEqual(self.marker(two), "two")

    def test_duplicate_sources_are_flagged(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        plan = batch.plan_rename([a, a], "{n:03d}", start=1)
        self.assertFalse(plan.ok)
        self.assertIsNotNone(plan.entries[1].error)
        self.assertIn("多次", plan.entries[1].error or "")
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertTrue(failures)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.jpg"])

    def test_swap_plan_is_allowed(self):
        folder = self.folder("swap")
        one = self.write_marker(folder, "1.jpg", "one")
        two = self.write_marker(folder, "2.jpg", "two")
        # 2.jpg -> 1.jpg and 1.jpg -> 2.jpg: a full swap expressed via {n}.
        plan = batch.plan_rename([two, one], "{n}", start=1)
        self.assertTrue(plan.ok, msg=[e.error for e in plan.entries])
        self.assertEqual(plan.preview(), [("2.jpg", "1.jpg"), ("1.jpg", "2.jpg")])
        self.assertEqual(plan.entries[0].target, one)
        self.assertEqual(plan.entries[1].target, two)

    def test_chain_plan_is_allowed(self):
        folder = self.folder("chain")
        one = self.write_marker(folder, "1.jpg", "one")
        two = self.write_marker(folder, "2.jpg", "two")
        three = self.write_marker(folder, "3.jpg", "three")
        plan = batch.plan_rename([three, one, two], "{n}", start=1)
        self.assertTrue(plan.ok, msg=[e.error for e in plan.entries])
        self.assertEqual(
            plan.preview(), [("3.jpg", "1.jpg"), ("1.jpg", "2.jpg"), ("2.jpg", "3.jpg")]
        )

    def test_case_only_rename_is_allowed(self):
        folder = self.folder("case")
        source = self.write_marker(folder, "Photo.JPG", "photo")
        plan = batch.plan_rename([source], "photo")
        self.assertTrue(plan.ok, msg=[e.error for e in plan.entries])
        # The extension keeps its original spelling; only the base changes.
        self.assertEqual(plan.entries[0].target.name, "photo.JPG")
        self.assertNotEqual(str(plan.entries[0].source), str(plan.entries[0].target))

    def test_empty_sources_plan(self):
        plan = batch.plan_rename([], "{name}")
        self.assertEqual(plan.entries, [])
        self.assertEqual(plan.errors, [])
        self.assertFalse(plan.ok)
        self.assertEqual(plan.preview(), [])
        self.assertEqual(plan.preview(10), [])
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertEqual(failures, [])

    def test_invalid_start_and_date_raise(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        for bad_start in (-1, "abc", None):
            with self.subTest(start=bad_start):
                with self.assertRaises(ValueError):
                    batch.plan_rename([a], "{n}", start=bad_start)
        with self.assertRaises(ValueError):
            batch.plan_rename([a], "{date}", date="21/12/2026")
        with self.assertRaises(ValueError):
            batch.plan_rename([a], "{date}", date=12345)

    def test_template_is_stored_and_preview_limit(self):
        folder = self.folder("pics")
        paths = [self.write_marker(folder, f"f{i:02d}.jpg") for i in range(5)]
        plan = batch.plan_rename(paths, "x_{n:02d}", start=1)
        self.assertEqual(plan.template, "x_{n:02d}")
        self.assertEqual(plan.preview(2), [("f00.jpg", "x_01.jpg"), ("f01.jpg", "x_02.jpg")])
        self.assertEqual(len(plan.preview(999)), 5)

    def test_template_date_shadowing(self):
        # ``date`` the parameter shadows nothing in the module-level helpers.
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        plan = batch.plan_rename([a], "{date}", date=date(2024, 2, 29))
        self.assertTrue(plan.ok)
        self.assertEqual(plan.preview(), [("a.jpg", "2024-02-29.jpg")])


# ===========================================================================
# execute_rename / undo_last_rename
# ===========================================================================


class ExecuteRenameTest(BatchTestCase):
    def test_execute_success_writes_history(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        b = self.write_marker(folder, "b.jpg", "B")
        c = self.write_marker(folder, "c.jpg", "C")
        plan = batch.plan_rename([a, b, c], "{name}_{n:03d}", start=1)
        self.assertTrue(plan.ok)

        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(failures, [])
        self.assertEqual(
            succeeded,
            [(a, folder / "a_001.jpg"), (b, folder / "b_002.jpg"), (c, folder / "c_003.jpg")],
        )
        self.assertEqual(
            sorted(p.name for p in folder.iterdir()),
            ["a_001.jpg", "b_002.jpg", "c_003.jpg"],
        )
        self.assertEqual(self.marker(folder / "a_001.jpg"), "A")
        self.assertEqual(self.marker(folder / "b_002.jpg"), "B")
        self.assertEqual(self.marker(folder / "c_003.jpg"), "C")
        self.assertTrue(self.no_temp_left(folder))
        self.assertEqual(batch.rename_history_path(), DATA_DIR / "rename_history.json")

        history = json.loads((DATA_DIR / "rename_history.json").read_text(encoding="utf-8"))
        self.assertFalse(history["undone"])
        self.assertEqual(len(history["entries"]), 3)
        self.assertEqual(history["entries"][0]["source"], str(a))
        self.assertEqual(history["entries"][0]["target"], str(folder / "a_001.jpg"))
        self.assertTrue(history.get("created_at"))

    def test_execute_with_custom_history_path(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        history_path = self.work / "custom" / "history.json"
        plan = batch.plan_rename([a], "renamed")
        succeeded, failures = batch.execute_rename(plan, history_path=history_path)
        self.assertEqual(len(succeeded), 1)
        self.assertEqual(failures, [])
        self.assertTrue(history_path.is_file())
        self.assertFalse((DATA_DIR / "rename_history.json").exists())

    def test_execute_skips_noops_without_history(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        b = self.write_marker(folder, "b.jpg")
        plan = batch.plan_rename([a, b], "{name}")
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertEqual(failures, [])
        self.assertFalse((DATA_DIR / "rename_history.json").exists())

    def test_execute_refuses_template_error_plan(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        plan = batch.plan_rename([a], "{bogus}")
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertTrue(failures)
        self.assertTrue(any("未知占位符" in f.message for f in failures))
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.jpg"])

    def test_execute_refuses_when_source_disappeared(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        b = self.write_marker(folder, "b.jpg", "B")
        plan = batch.plan_rename([a, b], "{name}_{n:03d}", start=1)
        self.assertTrue(plan.ok)
        a.unlink()
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertTrue(any("找不到源文件" in f.message for f in failures))
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["b.jpg"])
        self.assertEqual(self.marker(b), "B")
        self.assertFalse((DATA_DIR / "rename_history.json").exists())

    def test_execute_refuses_when_target_appeared_after_planning(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        b = self.write_marker(folder, "b.jpg", "B")
        plan = batch.plan_rename([a, b], "{name}_{n:03d}", start=1)
        self.assertTrue(plan.ok)
        late = self.write_marker(folder, "b_002.jpg", "LATE")
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertTrue(any("目标文件已存在" in f.message for f in failures))
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.jpg", "b.jpg", "b_002.jpg"])
        self.assertEqual(self.marker(late), "LATE")
        self.assertEqual(self.marker(a), "A")
        self.assertFalse((DATA_DIR / "rename_history.json").exists())

    def test_swap_executes_and_undo_restores(self):
        folder = self.folder("swap")
        one = self.write_marker(folder, "1.jpg", "one")
        two = self.write_marker(folder, "2.jpg", "two")
        plan = batch.plan_rename([two, one], "{n}", start=1)
        self.assertTrue(plan.ok, msg=[e.error for e in plan.entries])

        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(failures, [])
        self.assertEqual(succeeded, [(two, one), (one, two)])
        self.assertEqual(self.marker(one), "two")
        self.assertEqual(self.marker(two), "one")
        self.assertTrue(self.no_temp_left(folder))

        restored, undo_failures = batch.undo_last_rename()
        self.assertEqual(undo_failures, [])
        self.assertEqual(restored, [(one, two), (two, one)])  # (current, restored)
        self.assertEqual(self.marker(one), "one")
        self.assertEqual(self.marker(two), "two")
        self.assertTrue(self.no_temp_left(folder))

    def test_chain_executes_and_undo_restores(self):
        folder = self.folder("chain")
        one = self.write_marker(folder, "1.jpg", "one")
        two = self.write_marker(folder, "2.jpg", "two")
        three = self.write_marker(folder, "3.jpg", "three")
        plan = batch.plan_rename([three, one, two], "{n}", start=1)
        self.assertTrue(plan.ok, msg=[e.error for e in plan.entries])

        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(failures, [])
        self.assertEqual(len(succeeded), 3)
        self.assertEqual(self.marker(one), "three")
        self.assertEqual(self.marker(two), "one")
        self.assertEqual(self.marker(three), "two")

        restored, undo_failures = batch.undo_last_rename()
        self.assertEqual(undo_failures, [])
        self.assertEqual(len(restored), 3)
        self.assertEqual(self.marker(one), "one")
        self.assertEqual(self.marker(two), "two")
        self.assertEqual(self.marker(three), "three")

    def test_case_only_rename_executes_and_undoes(self):
        folder = self.folder("case")
        source = self.write_marker(folder, "Photo.JPG", "photo")
        plan = batch.plan_rename([source], "photo")
        self.assertTrue(plan.ok, msg=[e.error for e in plan.entries])
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(failures, [])
        self.assertEqual(len(succeeded), 1)
        self.assertEqual(succeeded[0][1].name, "photo.JPG")
        names = [p.name for p in folder.iterdir()]
        self.assertEqual(names, ["photo.JPG"])
        self.assertEqual(self.marker(folder / "photo.JPG"), "photo")

        restored, undo_failures = batch.undo_last_rename()
        self.assertEqual(undo_failures, [])
        self.assertEqual([p.name for p in folder.iterdir()], ["Photo.JPG"])
        self.assertEqual(self.marker(folder / "Photo.JPG"), "photo")

    def test_undo_restores_and_second_undo_is_protected(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        b = self.write_marker(folder, "b.jpg", "B")
        plan = batch.plan_rename([a, b], "new_{n}", start=1)
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(failures, [])

        restored, undo_failures = batch.undo_last_rename()
        self.assertEqual(undo_failures, [])
        self.assertEqual(restored, [(folder / "new_1.jpg", a), (folder / "new_2.jpg", b)])
        self.assertEqual(self.marker(a), "A")
        self.assertEqual(self.marker(b), "B")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.jpg", "b.jpg"])
        self.assertTrue(self.no_temp_left(folder))

        history = json.loads((DATA_DIR / "rename_history.json").read_text(encoding="utf-8"))
        self.assertTrue(history["undone"])

        again, again_failures = batch.undo_last_rename()
        self.assertEqual(again, [])
        self.assertTrue(again_failures)
        self.assertIn("已经撤销", again_failures[0].message)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.jpg", "b.jpg"])

    def test_history_only_keeps_latest_rename(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        first = batch.plan_rename([a], "middle")
        self.assertEqual(batch.execute_rename(first)[1], [])
        middle = folder / "middle.jpg"
        self.assertEqual(self.marker(middle), "A")
        second = batch.plan_rename([middle], "final")
        self.assertEqual(batch.execute_rename(second)[1], [])
        final = folder / "final.jpg"
        self.assertEqual(self.marker(final), "A")

        restored, failures = batch.undo_last_rename()
        self.assertEqual(failures, [])
        self.assertEqual(restored, [(final, middle)])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["middle.jpg"])

    def test_undo_without_history_and_with_corrupt_history(self):
        restored, failures = batch.undo_last_rename()
        self.assertEqual(restored, [])
        self.assertTrue(failures)
        self.assertIn("没有可撤销", failures[0].message)

        history = DATA_DIR / "rename_history.json"
        history.parent.mkdir(parents=True, exist_ok=True)
        history.write_text("{not valid json", encoding="utf-8")
        restored, failures = batch.undo_last_rename()
        self.assertEqual(restored, [])
        self.assertIn("损坏", failures[0].message)

        history.write_text(json.dumps({"entries": "nope"}), encoding="utf-8")
        restored, failures = batch.undo_last_rename()
        self.assertEqual(restored, [])
        self.assertIn("损坏", failures[0].message)

        history.write_text(json.dumps({"entries": [{"source": 1, "target": None}]}), encoding="utf-8")
        restored, failures = batch.undo_last_rename()
        self.assertEqual(restored, [])
        self.assertIn("损坏", failures[0].message)

    def test_undo_refuses_when_original_name_is_taken(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        plan = batch.plan_rename([a], "a_001")
        self.assertEqual(batch.execute_rename(plan)[1], [])
        renamed = folder / "a_001.jpg"
        self.assertEqual(self.marker(renamed), "A")

        newcomer = self.write_marker(folder, "a.jpg", "NEW")
        restored, failures = batch.undo_last_rename()
        self.assertEqual(restored, [])
        self.assertTrue(any("已被其他文件占用" in f.message for f in failures))
        self.assertEqual(self.marker(newcomer), "NEW")
        self.assertEqual(self.marker(renamed), "A")
        self.assertTrue(self.no_temp_left(folder))
        # History is still usable after the blocker is removed.
        newcomer.unlink()
        restored, failures = batch.undo_last_rename()
        self.assertEqual(failures, [])
        self.assertEqual(restored, [(renamed, a)])
        self.assertEqual(self.marker(a), "A")

    def test_undo_refuses_when_renamed_file_is_missing(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        b = self.write_marker(folder, "b.jpg", "B")
        plan = batch.plan_rename([a, b], "x_{n}", start=1)
        self.assertEqual(batch.execute_rename(plan)[1], [])
        (folder / "x_1.jpg").unlink()
        restored, failures = batch.undo_last_rename()
        self.assertEqual(restored, [])
        self.assertTrue(any("找不到" in f.message for f in failures))
        # Nothing was touched: x_2.jpg still exists, b.jpg is still gone.
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["x_2.jpg"])
        self.assertEqual(self.marker(folder / "x_2.jpg"), "B")

    def test_undo_with_custom_history_path(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        history_path = self.work / "h" / "hist.json"
        plan = batch.plan_rename([a], "renamed")
        self.assertEqual(batch.execute_rename(plan, history_path=history_path)[1], [])
        restored, failures = batch.undo_last_rename(history_path=history_path)
        self.assertEqual(failures, [])
        self.assertEqual(restored, [(folder / "renamed.jpg", a)])
        self.assertEqual(self.marker(a), "A")

    def test_rollback_on_any_failure(self):
        # With n = 3 files the two phases use rename calls 1..3 and 4..6.
        for fail_at in range(1, 7):
            with self.subTest(fail_at=fail_at):
                folder = self.work / f"rollback_{fail_at}"
                a = self.write_marker(folder, "a.jpg", "A")
                b = self.write_marker(folder, "b.jpg", "B")
                c = self.write_marker(folder, "c.jpg", "C")
                plan = batch.plan_rename([a, b, c], "旅行_{n:03d}", start=1)
                self.assertTrue(plan.ok)
                real_rename = os.rename
                calls = {"n": 0}

                def flaky(src, dst, _fail_at=fail_at):
                    calls["n"] += 1
                    if calls["n"] == _fail_at:
                        raise PermissionError(f"simulated failure at rename #{_fail_at}")
                    return real_rename(src, dst)

                with mock.patch.object(batch.os, "rename", side_effect=flaky):
                    succeeded, failures = batch.execute_rename(plan)

                self.assertEqual(succeeded, [], msg=f"fail_at={fail_at}")
                self.assertTrue(failures, msg=f"fail_at={fail_at}")
                self.assertTrue(
                    any("simulated failure" in f.message for f in failures),
                    msg=[f.message for f in failures],
                )
                self.assertEqual(
                    sorted(p.name for p in folder.iterdir()), ["a.jpg", "b.jpg", "c.jpg"]
                )
                self.assertEqual(self.marker(a), "A")
                self.assertEqual(self.marker(b), "B")
                self.assertEqual(self.marker(c), "C")
                self.assertTrue(self.no_temp_left(folder))
                self.assertFalse((DATA_DIR / "rename_history.json").exists())

    def test_rollback_on_failed_swap(self):
        folder = self.folder("swapfail")
        one = self.write_marker(folder, "1.jpg", "one")
        two = self.write_marker(folder, "2.jpg", "two")
        plan = batch.plan_rename([two, one], "{n}", start=1)
        self.assertTrue(plan.ok)

        real_rename = os.rename
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] == 4:  # second phase, second move
                raise PermissionError("swap rollback simulation")
            return real_rename(src, dst)

        with mock.patch.object(batch.os, "rename", side_effect=flaky):
            succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertTrue(any("swap rollback simulation" in f.message for f in failures))
        self.assertEqual(self.marker(one), "one")
        self.assertEqual(self.marker(two), "two")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["1.jpg", "2.jpg"])
        self.assertTrue(self.no_temp_left(folder))
        self.assertFalse((DATA_DIR / "rename_history.json").exists())

    def test_history_write_failure_is_reported_but_rename_stays(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        history_dir = self.work / "history-is-a-directory"
        history_dir.mkdir()
        plan = batch.plan_rename([a], "renamed")
        succeeded, failures = batch.execute_rename(plan, history_path=history_dir)
        self.assertEqual(len(succeeded), 1)
        self.assertEqual(self.marker(folder / "renamed.jpg"), "A")
        self.assertTrue(failures)
        self.assertIn("撤销记录保存失败", failures[0].message)
        # No stray temp file next to the history directory.
        self.assertEqual(
            [p.name for p in self.work.iterdir() if p.name.startswith(".history-is-a-directory")],
            [],
        )

    def test_execute_accepts_tampered_plan_entries_safely(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg", "A")
        b = self.write_marker(folder, "b.jpg", "B")
        plan = batch.plan_rename([a, b], "{name}_{n}", start=1)
        self.assertTrue(plan.ok)
        # Someone changes two entries to the same target after planning.
        plan.entries[1].target = plan.entries[0].target
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertTrue(any("目标名相同" in f.message for f in failures))
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.jpg", "b.jpg"])

    def test_plan_ok_false_after_entry_error_mutation(self):
        folder = self.folder("pics")
        a = self.write_marker(folder, "a.jpg")
        plan = batch.plan_rename([a], "renamed")
        self.assertTrue(plan.ok)
        plan.entries[0].error = "手动标记"
        self.assertFalse(plan.ok)
        succeeded, failures = batch.execute_rename(plan)
        self.assertEqual(succeeded, [])
        self.assertIn("手动标记", [f.message for f in failures])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.jpg"])


if __name__ == "__main__":
    unittest.main()
