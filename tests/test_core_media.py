"""Pure-logic tests for media scanning, sorting, formats and settings."""

from __future__ import annotations

import unittest
import uuid
from pathlib import Path

from PIL import Image

from xingtu import config
from xingtu.media import (
    FolderScanError,
    filter_items,
    format_size,
    kind_for_suffix,
    scan_folder,
    sort_items,
    summary_text,
)
from xingtu.settings import AppSettings, SettingsStore

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "tests" / "_tmp_core"


class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.case = BASE / f"case_{uuid.uuid4().hex[:8]}"
        cls.case.mkdir(parents=True, exist_ok=True)
        for name, color in (
            ("img2.jpg", "#cc7755"),
            ("img10.jpg", "#5577cc"),
            ("Photo.PNG", "#66aa88"),
            (".hidden.jpg", "#000000"),
        ):
            Image.new("RGB", (24, 18), color).save(cls.case / name)
        (cls.case / "notes.txt").write_text("not an image", encoding="utf-8")
        (cls.case / "subdir").mkdir()
        Image.new("RGB", (24, 18), "#000000").save(cls.case / "subdir" / "inside.jpg")

    @classmethod
    def tearDownClass(cls) -> None:
        import shutil

        shutil.rmtree(BASE, ignore_errors=True)

    def test_kind_for_suffix(self) -> None:
        self.assertEqual(kind_for_suffix(".JPG"), config.KIND_IMAGE)
        self.assertEqual(kind_for_suffix("jpeg"), config.KIND_IMAGE)
        self.assertEqual(kind_for_suffix(".psd"), config.KIND_PSD)
        self.assertEqual(kind_for_suffix(".PDF"), config.KIND_PDF)
        self.assertEqual(kind_for_suffix(".ai"), config.KIND_AI)
        self.assertIsNone(kind_for_suffix(".txt"))
        self.assertIsNone(kind_for_suffix(""))

    def test_scan_folder_filters_and_reports(self) -> None:
        items = scan_folder(self.case)
        names = sorted(item.name for item in items)
        self.assertEqual(names, ["Photo.PNG", "img10.jpg", "img2.jpg"])
        for item in items:
            self.assertEqual(item.kind, config.KIND_IMAGE)
            self.assertTrue(item.path.is_file())
            self.assertGreater(item.size, 0)
            self.assertEqual(item.format_label in ("JPG", "PNG"), True)
        self.assertEqual(items[0].ext, ".png" if items[0].name == "Photo.PNG" else ".jpg")

    def test_scan_missing_or_file_raises_friendly_error(self) -> None:
        with self.assertRaises(FolderScanError) as ctx:
            scan_folder(self.case / "does-not-exist")
        self.assertIn("找不到", str(ctx.exception))
        with self.assertRaises(FolderScanError) as ctx:
            scan_folder(self.case / "img2.jpg")
        self.assertIn("不是", str(ctx.exception))

    def test_natural_sort_and_filters(self) -> None:
        items = scan_folder(self.case)
        ordered = sort_items(items, "name")
        self.assertEqual(
            [item.name for item in ordered],
            ["img2.jpg", "img10.jpg", "Photo.PNG"],
        )
        descending = sort_items(items, "name", descending=True)
        self.assertEqual(descending[0].name, "Photo.PNG")

        filtered = filter_items(items, "IMG 2")
        self.assertEqual([item.name for item in filtered], ["img2.jpg"])
        png = filter_items(items, "png")
        self.assertEqual([item.name for item in png], ["Photo.PNG"])
        self.assertEqual(len(filter_items(items, "   ")), len(items))
        self.assertEqual(filter_items(items, "no-such-name"), [])

    def test_sort_by_size_and_kind(self) -> None:
        items = scan_folder(self.case)
        by_size = sort_items(items, "size")
        sizes = [item.size for item in by_size]
        self.assertEqual(sizes, sorted(sizes))
        by_kind = sort_items(items, "kind")
        self.assertEqual(by_kind[0].format_label, "JPG")
        self.assertIn("JPG", [item.format_label for item in by_kind])

    def test_format_size_and_summary(self) -> None:
        self.assertEqual(format_size(0), "0 B")
        self.assertEqual(format_size(999), "999 B")
        self.assertEqual(format_size(1024), "1.0 KB")
        self.assertEqual(format_size(1024 * 1024), "1.0 MB")
        self.assertEqual(format_size(12 * 1024 * 1024), "12 MB")
        self.assertEqual(format_size(int(1.2 * 1024 * 1024)), "1.2 MB")
        items = scan_folder(self.case)
        text = summary_text(items)
        self.assertIn("共 3 项", text)
        self.assertIn("3 张图片", text)
        self.assertIn("这里还没有", summary_text([]))


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = BASE / f"settings_{uuid.uuid4().hex[:8]}"
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = SettingsStore(self.base / "settings.json")

    @classmethod
    def tearDownClass(cls) -> None:
        import shutil

        shutil.rmtree(BASE, ignore_errors=True)

    def test_roundtrip_and_recent_folders(self) -> None:
        settings = self.store.load()
        self.assertEqual(settings.sort_key, "name")
        self.assertFalse(settings.sort_desc)
        settings.sort_key = "size"
        settings.sort_desc = True
        settings.tile_size = 220
        settings.add_recent(r"C:\Pictures\Trip")
        settings.add_recent(r"C:\Pictures\Trip")  # dedupe
        settings.add_recent(r"C:\Pictures\Family")
        settings.add_recent(r"C:\Pictures\Trip")
        self.assertEqual(
            settings.recent_folders,
            [r"C:\Pictures\Trip", r"C:\Pictures\Family"],
        )
        self.assertTrue(self.store.save(settings))
        loaded = self.store.load()
        self.assertEqual(loaded.sort_key, "size")
        self.assertTrue(loaded.sort_desc)
        self.assertEqual(loaded.tile_size, 220)
        self.assertEqual(loaded.recent_folders[0], r"C:\Pictures\Trip")
        loaded.remove_recent(r"C:\Pictures\Trip")
        self.assertEqual(loaded.recent_folders, [r"C:\Pictures\Family"])

    def test_corrupt_settings_fall_back_to_defaults(self) -> None:
        (self.base / "settings.json").write_text("{not json", encoding="utf-8")
        settings = self.store.load()
        self.assertEqual(settings.sort_key, "name")
        self.assertEqual(settings.recent_folders, [])
        self.assertTrue(settings.window_geometry == "")

    def test_out_of_range_values_are_clamped(self) -> None:
        (self.base / "settings.json").write_text(
            '{"tile_size": 9999, "sort_key": "bogus", "sort_desc": "yes"}',
            encoding="utf-8",
        )
        loaded = self.store.load()
        self.assertEqual(loaded.tile_size, 300)
        self.assertEqual(loaded.sort_key, "name")
        self.assertFalse(loaded.sort_desc)


if __name__ == "__main__":
    unittest.main()
