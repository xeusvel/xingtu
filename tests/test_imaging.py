"""Unit tests for xingtu.imaging — pure Pillow image editing helpers.

Run from the project root:
    python -m unittest tests.test_imaging -v
or through discovery:
    python -m unittest discover -s tests -p "test_*.py" -v

Temp folders are created under ``tests/fixtures/editor`` with plain
``Path.mkdir`` (on this sandbox ``tempfile.mkdtemp`` produces unreadable
folders), and are removed in ``addCleanup``.
"""

from __future__ import annotations

import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import xingtu  # noqa: E402,F401  (adds .deps to sys.path)

from PIL import Image  # noqa: E402

from xingtu import imaging  # noqa: E402

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "editor"


def pattern_image(width: int, height: int, mode: str = "RGB") -> Image.Image:
    """Deterministic per-pixel pattern so wrong offsets are caught exactly."""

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


def noise_image(width: int, height: int, mode: str = "RGB") -> Image.Image:
    """Noisy image that compresses poorly (quality changes are measurable)."""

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
    if mode != "RGB":
        image = image.convert(mode)
    return image


class ImagingTestCase(unittest.TestCase):
    def setUp(self) -> None:
        FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
        self.tmp = FIXTURE_DIR / f"tmp_imaging_{uuid.uuid4().hex[:10]}"
        self.tmp.mkdir()
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        for _ in range(3):
            try:
                shutil.rmtree(self.tmp)
                return
            except OSError:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)


class RotateTests(ImagingTestCase):
    def test_clockwise_90_pixel_mapping(self) -> None:
        source = pattern_image(4, 3)
        rotated = imaging.rotate_image(source, 1)
        self.assertEqual(rotated.size, (3, 4))
        # clockwise 90°: old(x, y) -> new(H - 1 - y, x)
        for y in range(3):
            for x in range(4):
                self.assertEqual(
                    rotated.getpixel((3 - 1 - y, x)), source.getpixel((x, y))
                )

    def test_quarter_turns_1_2_3_4_and_negatives(self) -> None:
        source = pattern_image(5, 3)
        expected_1 = imaging.rotate_image(source, 1)
        expected_2 = imaging.rotate_image(source, 2)
        expected_3 = imaging.rotate_image(source, 3)
        self.assertEqual(imaging.rotate_image(source, 5).tobytes(), expected_1.tobytes())
        self.assertEqual(imaging.rotate_image(source, -3).tobytes(), expected_1.tobytes())
        self.assertEqual(imaging.rotate_image(source, -2).tobytes(), expected_2.tobytes())
        self.assertEqual(imaging.rotate_image(source, -1).tobytes(), expected_3.tobytes())
        self.assertEqual(imaging.rotate_image(source, 4).tobytes(), source.tobytes())
        self.assertEqual(imaging.rotate_image(source, 0).tobytes(), source.tobytes())
        self.assertEqual(imaging.rotate_image(source, -4).tobytes(), source.tobytes())

    def test_rotations_compose_and_are_reversible(self) -> None:
        source = pattern_image(7, 2)
        once = imaging.rotate_image(source, 1)
        self.assertEqual(imaging.rotate_image(once, 3).tobytes(), source.tobytes())
        self.assertEqual(source.size, (7, 2))
        self.assertEqual(once.size, (2, 7))

    def test_returns_a_copy_and_leaves_input_untouched(self) -> None:
        source = pattern_image(3, 2)
        snapshot = source.copy()
        result = imaging.rotate_image(source, 0)
        self.assertIsNot(result, source)
        result.putpixel((0, 0), (0, 0, 0))
        self.assertEqual(source.tobytes(), snapshot.tobytes())
        self.assertEqual(source.size, (3, 2))


class CropTests(ImagingTestCase):
    def test_exact_pixel_crop(self) -> None:
        source = pattern_image(40, 30)
        box = (5, 7, 25, 19)
        result = imaging.crop_image(source, box)
        self.assertEqual(result.size, (20, 12))
        self.assertEqual(result.tobytes(), source.crop(box).tobytes())

    def test_full_image_crop_is_identical(self) -> None:
        source = pattern_image(17, 9)
        result = imaging.crop_image(source, (0, 0, 17, 9))
        self.assertEqual(result.tobytes(), source.tobytes())

    def test_coordinates_are_rounded_and_clamped(self) -> None:
        source = pattern_image(30, 20)
        result = imaging.crop_image(source, (-5, -7, 100, 100))
        self.assertEqual(result.size, (30, 20))
        self.assertEqual(result.tobytes(), source.tobytes())
        rounded = imaging.crop_image(source, (1.2, 2.8, 10.6, 20.2))
        self.assertEqual(rounded.size, (10, 17))
        self.assertEqual(rounded.tobytes(), source.crop((1, 3, 11, 20)).tobytes())

    def test_empty_or_outside_box_raises(self) -> None:
        source = pattern_image(20, 20)
        for bad in [(5, 5, 5, 10), (10, 10, 5, 20), (50, 50, 100, 100), (0, 0, 0, 0)]:
            with self.subTest(box=bad):
                with self.assertRaises(ValueError):
                    imaging.crop_image(source, bad)
        with self.assertRaises(ValueError):
            imaging.crop_image(source, ("a", 0, 10, 10))  # type: ignore[arg-type]

    def test_crop_after_rotation_matches_rotate_then_crop(self) -> None:
        source = pattern_image(12, 8)
        rotated = imaging.rotate_image(source, 1)
        box = (1, 2, 8, 7)
        self.assertEqual(
            imaging.crop_image(rotated, box).tobytes(),
            imaging.rotate_image(source, 1).crop(box).tobytes(),
        )


class ResizeTests(ImagingTestCase):
    def test_resize_dimensions_and_lanczos_result(self) -> None:
        source = noise_image(40, 24)
        result = imaging.resize_image(source, 20, 12)
        self.assertEqual(result.size, (20, 12))
        self.assertEqual(result.mode, "RGB")
        expected = source.resize((20, 12), Image.Resampling.LANCZOS)
        self.assertEqual(result.tobytes(), expected.tobytes())

    def test_resize_upscale(self) -> None:
        source = pattern_image(10, 8)
        result = imaging.resize_image(source, 30, 24)
        self.assertEqual(result.size, (30, 24))
        self.assertNotEqual(result.tobytes(), source.tobytes())

    def test_resize_rejects_invalid_sizes(self) -> None:
        source = pattern_image(10, 10)
        for width, height in [(0, 10), (10, 0), (-3, 5), (10, -1)]:
            with self.subTest(size=(width, height)):
                with self.assertRaises(ValueError):
                    imaging.resize_image(source, width, height)

    def test_palette_image_is_promoted_for_quality_resampling(self) -> None:
        palette = pattern_image(24, 16).convert("P")
        result = imaging.resize_image(palette, 12, 8)
        self.assertIn(result.mode, ("RGB", "RGBA"))
        self.assertEqual(result.size, (12, 8))

    def test_solid_colour_survives_resize(self) -> None:
        solid = Image.new("RGB", (60, 40), (23, 130, 84))
        result = imaging.resize_image(solid, 15, 10)
        for pixel in result.getdata():
            self.assertEqual(pixel, (23, 130, 84))


class SaveTests(ImagingTestCase):
    def test_png_keeps_alpha(self) -> None:
        source = Image.new("RGBA", (16, 12), (20, 40, 200, 0))
        source.putpixel((1, 1), (255, 0, 0, 255))
        target = self.tmp / "alpha.png"
        written = imaging.save_image(source, target)
        self.assertEqual(written, target)
        with Image.open(written) as reopened:
            self.assertEqual(reopened.format, "PNG")
            self.assertEqual(reopened.mode, "RGBA")
            self.assertEqual(reopened.getpixel((1, 1)), (255, 0, 0, 255))
            self.assertEqual(reopened.getpixel((15, 11))[3], 0)

    def test_jpeg_flattens_transparent_and_palette_images_on_white(self) -> None:
        source = Image.new("RGBA", (32, 32), (255, 0, 0, 0))
        # A solid opaque block so JPEG chroma subsampling cannot wash it out.
        source.paste((0, 0, 255, 255), (0, 0, 16, 16))
        target = self.tmp / "flat.jpg"
        written = imaging.save_image(source, target, quality=95)
        with Image.open(written) as reopened:
            self.assertEqual(reopened.format, "JPEG")
            self.assertEqual(reopened.mode, "RGB")
            corner = reopened.getpixel((28, 28))
            self.assertTrue(all(channel >= 245 for channel in corner), corner)
            blue = reopened.getpixel((8, 8))
            self.assertGreater(blue[2], blue[0] + 80)

        palette = pattern_image(24, 24).convert("P")
        palette.info["transparency"] = 0
        written = imaging.save_image(palette, self.tmp / "pal.jpg", fmt="jpg")
        with Image.open(written) as reopened:
            self.assertEqual(reopened.mode, "RGB")

    def test_luminance_alpha_and_cmyk_convert_for_jpeg(self) -> None:
        la = Image.new("LA", (12, 12), (255, 0))
        written = imaging.save_image(la, self.tmp / "la.jpg", fmt="jpg")
        with Image.open(written) as reopened:
            self.assertEqual(reopened.mode, "RGB")
        cmyk = Image.new("CMYK", (12, 12), (0, 0, 0, 0))
        written = imaging.save_image(cmyk, self.tmp / "cmyk.jpg")
        with Image.open(written) as reopened:
            self.assertEqual(reopened.mode, "RGB")
            self.assertTrue(all(channel >= 245 for channel in reopened.getpixel((3, 3))))
        self.assertEqual(cmyk.mode, "CMYK")  # the caller's image is not mutated

    def test_webp_preserves_alpha(self) -> None:
        source = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
        source.putpixel((5, 5), (250, 10, 10, 255))
        written = imaging.save_image(source, self.tmp / "alpha.webp", fmt="webp", quality=90)
        with Image.open(written) as reopened:
            self.assertEqual(reopened.format, "WEBP")
            self.assertEqual(reopened.mode, "RGBA")
            self.assertEqual(reopened.getpixel((5, 5))[3], 255)
            self.assertEqual(reopened.getpixel((19, 19))[3], 0)

    def test_jpeg_quality_affects_file_size(self) -> None:
        source = noise_image(120, 90)
        low = imaging.save_image(source, self.tmp / "low.jpg", quality=30).stat().st_size
        high = imaging.save_image(source, self.tmp / "high.jpg", quality=95).stat().st_size
        self.assertGreater(high, low)
        self.assertGreater(low, 0)

    def test_webp_quality_affects_file_size(self) -> None:
        source = noise_image(120, 90)
        low = imaging.save_image(source, self.tmp / "low.webp", quality=20).stat().st_size
        high = imaging.save_image(source, self.tmp / "high.webp", quality=95).stat().st_size
        self.assertGreater(high, low)

    def test_out_of_range_quality_is_clamped_not_crashed(self) -> None:
        source = pattern_image(30, 20)
        for value in (0, -5, 101, 999):
            with self.subTest(quality=value):
                written = imaging.save_image(
                    source, self.tmp / f"q{value}.jpg", quality=value
                )
                self.assertTrue(written.exists())

    def test_format_inferred_from_suffix_keeps_jpeg_spelling(self) -> None:
        source = pattern_image(24, 16)
        written = imaging.save_image(source, self.tmp / "photo.jpeg")
        self.assertEqual(written.name, "photo.jpeg")
        with Image.open(written) as reopened:
            self.assertEqual(reopened.format, "JPEG")
        self.assertTrue((self.tmp / "photo.jpeg").exists())

    def test_mismatched_suffix_is_corrected_when_format_is_given(self) -> None:
        source = pattern_image(24, 16)
        written = imaging.save_image(source, self.tmp / "out.png", fmt="jpg")
        self.assertEqual(written.name, "out.jpg")
        self.assertTrue((self.tmp / "out.jpg").exists())
        self.assertFalse((self.tmp / "out.png").exists())
        with Image.open(written) as reopened:
            self.assertEqual(reopened.format, "JPEG")

        written = imaging.save_image(source, self.tmp / "out2.jpg", fmt="png")
        self.assertEqual(written.name, "out2.png")
        with Image.open(written) as reopened:
            self.assertEqual(reopened.format, "PNG")

        # An alias suffix that is already right for JPEG is kept untouched.
        written = imaging.save_image(source, self.tmp / "keep.jpeg", fmt="jpeg")
        self.assertEqual(written.name, "keep.jpeg")

    def test_missing_or_unknown_suffix_gets_format_extension(self) -> None:
        source = pattern_image(24, 16)
        self.assertEqual(
            imaging.save_image(source, self.tmp / "noext", fmt="png").name,
            "noext.png",
        )
        self.assertEqual(
            imaging.save_image(source, self.tmp / "photo.v2", fmt="webp").name,
            "photo.v2.webp",
        )
        self.assertEqual(
            imaging.save_image(source, self.tmp / "trailing.", fmt="jpg").name,
            "trailing.jpg",
        )

    def test_unknown_suffix_without_format_raises(self) -> None:
        source = pattern_image(10, 10)
        with self.assertRaises(ValueError):
            imaging.save_image(source, self.tmp / "file.xyz")
        with self.assertRaises(ValueError):
            imaging.save_image(source, self.tmp / "file")
        with self.assertRaises(ValueError):
            imaging.save_image(source, self.tmp / "file.txt", fmt="pdf")
        with self.assertRaises(ValueError):
            imaging.save_image(source, self.tmp / "file.png", fmt="bmp2")

    def test_save_creates_parent_folders(self) -> None:
        source = pattern_image(20, 10)
        written = imaging.save_image(
            source, self.tmp / "deep" / "nested" / "dir" / "pic.png"
        )
        self.assertTrue(written.exists())
        self.assertEqual(written.parent.name, "dir")

    def test_save_leaves_no_temporary_files_behind(self) -> None:
        source = pattern_image(20, 10)
        imaging.save_image(source, self.tmp / "clean.jpg", fmt="jpg")
        names = sorted(path.name for path in self.tmp.iterdir())
        self.assertEqual(names, ["clean.jpg"])

    def test_failed_save_keeps_existing_file_intact(self) -> None:
        source = pattern_image(20, 10)
        target = self.tmp / "keep.png"
        original_bytes = b"original-content-do-not-touch"
        target.write_bytes(original_bytes)
        with mock.patch.object(
            Image.Image, "save", side_effect=OSError("disk full")
        ):
            with self.assertRaises(OSError):
                imaging.save_image(source, target, fmt="png")
        self.assertEqual(target.read_bytes(), original_bytes)
        leftovers = [p.name for p in self.tmp.iterdir() if p.name != "keep.png"]
        self.assertEqual(leftovers, [])

    def test_extra_still_image_formats_round_trip(self) -> None:
        source = pattern_image(24, 16)
        for fmt, suffix in (("bmp", ".bmp"), ("tiff", ".tiff"), ("gif", ".gif")):
            with self.subTest(fmt=fmt):
                written = imaging.save_image(source, self.tmp / f"extra{suffix}", fmt=fmt)
                self.assertTrue(written.exists())
                with Image.open(written) as reopened:
                    self.assertEqual(reopened.size, (24, 16))


class ExportTests(ImagingTestCase):
    def test_export_resizes_down_to_max_long_edge(self) -> None:
        source = pattern_image(80, 40)
        target = self.tmp / "exports" / "small.png"
        written = imaging.export_image(source, target, fmt="png", max_long_edge=20)
        self.assertEqual(written, target)
        with Image.open(written) as reopened:
            self.assertEqual(reopened.size, (20, 10))

    def test_portrait_resize_uses_long_edge(self) -> None:
        source = pattern_image(30, 90)
        written = imaging.export_image(
            source, self.tmp / "tall.jpg", fmt="jpg", max_long_edge=45
        )
        with Image.open(written) as reopened:
            self.assertEqual(reopened.size, (15, 45))

    def test_export_never_upscales_for_max_long_edge(self) -> None:
        source = pattern_image(40, 20)
        written = imaging.export_image(source, self.tmp / "same.png", fmt="png", max_long_edge=500)
        with Image.open(written) as reopened:
            self.assertEqual(reopened.size, (40, 20))

    def test_export_without_max_long_edge_keeps_size(self) -> None:
        source = pattern_image(40, 20)
        written = imaging.export_image(source, self.tmp / "plain.jpg", fmt="jpg", quality=88)
        with Image.open(written) as reopened:
            self.assertEqual(reopened.size, (40, 20))
            self.assertEqual(reopened.format, "JPEG")

    def test_export_corrects_extension_and_creates_dirs(self) -> None:
        source = pattern_image(30, 20)
        written = imaging.export_image(
            source, self.tmp / "a" / "b" / "converted.png", fmt="webp", quality=80
        )
        self.assertEqual(written.name, "converted.webp")
        self.assertTrue(written.exists())
        self.assertFalse((self.tmp / "a" / "b" / "converted.png").exists())

    def test_export_rejects_bad_long_edge(self) -> None:
        source = pattern_image(30, 20)
        for bad in (0, -10):
            with self.subTest(limit=bad):
                with self.assertRaises(ValueError):
                    imaging.export_image(
                        source, self.tmp / "x.jpg", fmt="jpg", max_long_edge=bad
                    )


class EstimateTests(ImagingTestCase):
    def test_jpeg_and_webp_estimates_match_actual_output(self) -> None:
        source = noise_image(160, 100)
        for fmt, quality in (("jpg", 80), ("webp", 80)):
            with self.subTest(fmt=fmt):
                estimate = imaging.estimate_size_bytes(source, fmt, quality)
                written = imaging.save_image(
                    source, self.tmp / f"e.{fmt}", fmt=fmt, quality=quality
                )
                self.assertEqual(estimate, written.stat().st_size)

    def test_png_estimate_is_close_to_actual(self) -> None:
        source = noise_image(160, 100)
        estimate = imaging.estimate_size_bytes(source, "png")
        written = imaging.save_image(source, self.tmp / "e.png", fmt="png")
        actual = written.stat().st_size
        self.assertGreater(estimate, 0)
        self.assertGreater(actual, 0)
        self.assertLess(abs(actual - estimate) / float(actual), 0.25)

    def test_estimate_with_max_long_edge_matches_export(self) -> None:
        source = noise_image(160, 100)
        estimate = imaging.estimate_size_bytes(
            source, "jpg", 85, max_long_edge=50
        )
        written = imaging.export_image(
            source, self.tmp / "sub" / "x.jpg", fmt="jpg", quality=85, max_long_edge=50
        )
        self.assertEqual(estimate, written.stat().st_size)
        with Image.open(written) as reopened:
            self.assertEqual(reopened.size, (50, 31))

    def test_estimate_differs_by_format_and_quality(self) -> None:
        source = noise_image(120, 90)
        jpeg_low = imaging.estimate_size_bytes(source, "jpg", 30)
        jpeg_high = imaging.estimate_size_bytes(source, "jpg", 95)
        png = imaging.estimate_size_bytes(source, "png")
        self.assertGreater(jpeg_high, jpeg_low)
        self.assertGreater(png, 0)
        # PNG and high-quality JPEG are encoded very differently; no ordering
        # between them is guaranteed for synthetic noise.
        self.assertNotEqual(png, jpeg_high)

    def test_estimate_accepts_aliases_and_writes_nothing(self) -> None:
        source = pattern_image(40, 30)
        before = sorted(p.name for p in self.tmp.iterdir())
        self.assertEqual(
            imaging.estimate_size_bytes(source, "JPEG", 80),
            imaging.estimate_size_bytes(source, "jpg", 80),
        )
        self.assertEqual(
            imaging.estimate_size_bytes(source, ".PNG"), imaging.estimate_size_bytes(source, "png")
        )
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), before)

    def test_estimate_rejects_unknown_format(self) -> None:
        source = pattern_image(10, 10)
        with self.assertRaises(ValueError):
            imaging.estimate_size_bytes(source, "tga")
        with self.assertRaises(ValueError):
            imaging.estimate_size_bytes(source, "png", max_long_edge=0)


class SuggestedCopyPathTests(ImagingTestCase):
    def test_default_name_uses_tag_and_source_extension(self) -> None:
        source = self.tmp / "photo.jpg"
        source.write_bytes(b"x")
        result = imaging.suggested_copy_path(source, "裁剪")
        self.assertEqual(result, self.tmp / "photo_裁剪.jpg")
        self.assertFalse(result.exists())
        self.assertEqual(result.parent, source.parent)

    def test_custom_extension_accepts_with_or_without_dot(self) -> None:
        source = self.tmp / "photo.png"
        source.write_bytes(b"x")
        self.assertEqual(
            imaging.suggested_copy_path(source, "调整", ".jpg").name, "photo_调整.jpg"
        )
        self.assertEqual(
            imaging.suggested_copy_path(source, "调整", "webp").name, "photo_调整.webp"
        )

    def test_existing_candidates_are_skipped_with_numbered_suffix(self) -> None:
        source = self.tmp / "photo.jpg"
        source.write_bytes(b"x")
        self.assertEqual(imaging.suggested_copy_path(source, "裁剪").name, "photo_裁剪.jpg")
        (self.tmp / "photo_裁剪.jpg").write_bytes(b"1")
        self.assertEqual(imaging.suggested_copy_path(source, "裁剪").name, "photo_裁剪_2.jpg")
        (self.tmp / "photo_裁剪_2.jpg").write_bytes(b"2")
        self.assertEqual(imaging.suggested_copy_path(source, "裁剪").name, "photo_裁剪_3.jpg")
        # Nothing was created by the calls themselves.
        self.assertFalse((self.tmp / "photo_裁剪_3.jpg").exists())

    def test_source_without_extension_falls_back_to_png(self) -> None:
        source = self.tmp / "scan"
        source.write_bytes(b"x")
        result = imaging.suggested_copy_path(source, "调整")
        self.assertEqual(result.name, "scan_调整.png")

    def test_empty_tag_and_missing_source_file(self) -> None:
        source = self.tmp / "ghost.png"  # not created on disk
        self.assertEqual(imaging.suggested_copy_path(source, "").name, "ghost.png")
        self.assertEqual(imaging.suggested_copy_path(source, "  ").name, "ghost.png")
        self.assertEqual(imaging.suggested_copy_path(source, "裁剪").name, "ghost_裁剪.png")


class FormatHelperTests(ImagingTestCase):
    def test_format_from_suffix(self) -> None:
        cases = {
            ".jpg": "jpg",
            ".JPG": "jpg",
            ".jpeg": "jpg",
            ".jpe": "jpg",
            ".jfif": "jpg",
            "jpeg": "jpg",
            ".png": "png",
            "png": "png",
            "photo.PNG": "png",
            ".webp": "webp",
            ".bmp": "bmp",
            ".tif": "tiff",
            ".tiff": "tiff",
            ".gif": "gif",
            ".ico": None,
            ".txt": None,
            "": None,
            None: None,
        }
        for raw, expected in cases.items():
            with self.subTest(suffix=raw):
                self.assertEqual(imaging.format_from_suffix(raw), expected)

    def test_normalize_format_aliases(self) -> None:
        for raw, expected in {
            "jpeg": "jpg",
            "JPG": "jpg",
            ".jpe": "jpg",
            "jfif": "jpg",
            "png": "png",
            ".PNG": "png",
            "webp": "webp",
            "tif": "tiff",
            "tiff": "tiff",
            "gif": "gif",
            "bmp": "bmp",
        }.items():
            with self.subTest(raw=raw):
                self.assertEqual(imaging.normalize_format(raw), expected)
        with self.assertRaises(ValueError):
            imaging.normalize_format("heic")
        with self.assertRaises(ValueError):
            imaging.normalize_format(None)

    def test_extension_for_format(self) -> None:
        self.assertEqual(imaging.extension_for_format("jpg"), ".jpg")
        self.assertEqual(imaging.extension_for_format("jpeg"), ".jpg")
        self.assertEqual(imaging.extension_for_format("png"), ".png")
        self.assertEqual(imaging.extension_for_format("webp"), ".webp")

    def test_ensure_extension(self) -> None:
        cases = [
            ("out.png", "png", "out.png"),
            ("out.PNG", "png", "out.PNG"),
            ("out.jpeg", "jpg", "out.jpeg"),
            ("out.png", "jpg", "out.jpg"),
            ("out.jpg", "png", "out.png"),
            ("out", "jpg", "out.jpg"),
            ("out", "webp", "out.webp"),
            ("photo.v2", "png", "photo.v2.png"),
            ("out.", "jpg", "out.jpg"),
            ("out.txt", "png", "out.txt.png"),
        ]
        for raw, fmt, expected in cases:
            with self.subTest(raw=raw, fmt=fmt):
                self.assertEqual(imaging.ensure_extension(self.tmp / raw, fmt).name, expected)
        # Purely lexical: nothing is created.
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_supported_formats_constant(self) -> None:
        for fmt in ("jpg", "png", "webp"):
            self.assertIn(fmt, imaging.SUPPORTED_FORMATS)

    def test_imaging_module_does_not_import_qt(self) -> None:
        source = (ROOT / "xingtu" / "imaging.py").read_text(encoding="utf-8")
        self.assertNotIn("PySide6", source)
        self.assertNotIn("QtCore", source)
        self.assertNotIn("QtGui", source)
        self.assertNotIn("QtWidgets", source)


if __name__ == "__main__":
    unittest.main()
