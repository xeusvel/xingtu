"""Offscreen tests for HDR (Radiance RGBE) and EXR viewing support."""

from __future__ import annotations

import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for _extra in (ROOT, ROOT / ".deps"):
    if _extra.is_dir() and str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from xingtu import config, hdr_formats, media, rendering  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "extra"
TMP_ROOT = ROOT / "tests" / f"_tmp_hdr_formats_{uuid.uuid4().hex[:8]}"


def _write_oiio(path: Path, pixels: np.ndarray, channels: int) -> None:
    import OpenImageIO as oiio

    height, width = pixels.shape[:2]
    output = oiio.ImageOutput.create(str(path))
    spec = oiio.ImageSpec(width, height, channels, oiio.FLOAT)
    if not output.open(str(path), spec):
        raise RuntimeError(output.geterror())
    try:
        if not output.write_image(np.ascontiguousarray(pixels, dtype=np.float32)):
            raise RuntimeError(output.geterror())
    finally:
        output.close()


def setUpModule() -> None:  # noqa: N802
    TMP_ROOT.mkdir(parents=True, exist_ok=True)


def tearDownModule() -> None:  # noqa: N802
    import shutil

    shutil.rmtree(TMP_ROOT, ignore_errors=True)


class HdrFormatTests(unittest.TestCase):
    def test_recognised_as_image_and_read_only(self) -> None:
        self.assertEqual(media.kind_for_suffix(".hdr"), config.KIND_IMAGE)
        self.assertEqual(media.kind_for_suffix(".exr"), config.KIND_IMAGE)
        self.assertIn(".hdr", config.HDR_EXTENSIONS)
        self.assertIn(".exr", config.HDR_EXTENSIONS)
        self.assertEqual(config.EXT_BADGES[".hdr"], "HDR")
        self.assertEqual(config.EXT_BADGES[".exr"], "EXR")
        hdr = media.media_item_for_path(FIXTURES / "sample.hdr")
        self.assertIsNotNone(hdr)
        self.assertTrue(hdr.is_hdr)
        self.assertFalse(hdr.editable)
        photo = media.media_item_for_path(ROOT / "tests" / "fixtures" / "photo.jpg")
        self.assertIsNotNone(photo)
        self.assertFalse(photo.is_hdr)
        self.assertTrue(photo.editable)

    def test_probe_hdr_and_exr(self) -> None:
        info = rendering.probe_media(FIXTURES / "sample.hdr", config.KIND_IMAGE)
        self.assertEqual((info.width, info.height), (320, 160))
        self.assertTrue(info.is_hdr)
        self.assertFalse(info.has_alpha)
        info2 = rendering.probe_media(FIXTURES / "sample.exr", config.KIND_IMAGE)
        self.assertEqual((info2.width, info2.height), (512, 512))
        self.assertTrue(info2.is_hdr)
        self.assertFalse(info2.has_alpha)

    def test_hdr_gradient_tonemaps_highlights_and_dimensions(self) -> None:
        image = rendering.load_media(FIXTURES / "sample.hdr", max_side=160)
        self.assertEqual(image.size, (160, 80))
        self.assertEqual(image.mode, "RGB")
        arr = np.asarray(image.convert("RGB"), dtype=np.int16)
        # Left is dark, right is the bright (linear 20.0) end: both ends must be visible.
        self.assertLess(int(arr[:, :20, 0].mean()), 110)
        self.assertGreater(int(arr[:, -20:, 0].mean()), 130)
        self.assertGreater(int(arr[:, -20:, 0].max()), 200)
        thumb = rendering.render_thumbnail(
            FIXTURES / "sample.hdr", config.KIND_IMAGE, max_side=80
        )
        self.assertEqual(thumb.size, (80, 40))
        self.assertGreater(max(thumb.size), 0)

    def test_real_tiled_exr_decodes(self) -> None:
        image = rendering.load_media(FIXTURES / "sample.exr", max_side=256)
        self.assertEqual(image.size, (256, 256))
        self.assertIn(image.mode, ("RGB", "RGBA"))
        extrema = image.convert("RGB").getextrema()
        self.assertTrue(any(low < high for low, high in extrema))
        thumb = rendering.render_thumbnail(
            FIXTURES / "sample.exr", config.KIND_IMAGE, max_side=120
        )
        self.assertEqual(max(thumb.size), 120)

    def test_rgba_and_grayscale_exr(self) -> None:
        rgba = np.zeros((24, 32, 4), dtype=np.float32)
        rgba[:, :, 0] = np.linspace(0.01, 8.0, 32, dtype=np.float32)[None, :]
        rgba[:, :, 1] = 0.2
        rgba[:, :, 2] = 0.05
        rgba[:, :, 3] = np.linspace(0.0, 1.0, 32, dtype=np.float32)[None, :]
        rgba_path = TMP_ROOT / "rgba.exr"
        _write_oiio(rgba_path, rgba, 4)
        info = rendering.probe_media(rgba_path, config.KIND_IMAGE)
        self.assertTrue(info.is_hdr)
        self.assertTrue(info.has_alpha)
        image = rendering.load_media(rgba_path, config.KIND_IMAGE, max_side=32)
        self.assertEqual(image.size, (32, 24))
        self.assertEqual(image.mode, "RGBA")
        alpha = np.asarray(image)[:, :, 3]
        self.assertLess(int(alpha[0, 0]), 20)
        self.assertGreater(int(alpha[0, -1]), 235)

        gray = np.linspace(0.01, 4.0, 32, dtype=np.float32)[None, :]
        gray = np.repeat(gray, 24, axis=0)[:, :, None]
        gray_path = TMP_ROOT / "gray.exr"
        _write_oiio(gray_path, gray, 1)
        gray_info = rendering.probe_media(gray_path, config.KIND_IMAGE)
        self.assertFalse(gray_info.has_alpha)
        gray_image = rendering.load_media(gray_path, config.KIND_IMAGE)
        self.assertEqual(gray_image.mode, "RGB")
        self.assertEqual(gray_image.size, (32, 24))

    def test_tonemap_is_monotonic_and_compresses_highlights(self) -> None:
        levels = np.array([0.005, 0.05, 0.18, 0.5, 1.0, 2.0, 20.0], dtype=np.float32)
        rgb = np.repeat(levels[None, :, None], 3, axis=2).repeat(2, axis=0)
        out = hdr_formats.tonemap_to_display(rgb)
        self.assertTrue(np.isfinite(out).all())
        self.assertGreaterEqual(float(out.min()), 0.0)
        self.assertLessEqual(float(out.max()), 1.0)
        row = out[0, :, 0]
        self.assertTrue(np.all(np.diff(row) >= -1e-6), row)
        # Highlight separation survives: 20.0 maps higher than 2.0, and the
        # brightest level rolls off at (not beyond) display white.
        self.assertGreater(float(row[5]), float(row[4]))
        self.assertGreater(float(row[6]), float(row[5]))
        self.assertLessEqual(float(row[6]), 1.0)
        # Automatic exposure must be positive and finite for both dark and bright scenes.
        dark = np.full((8, 8, 3), 0.01, dtype=np.float32)
        bright = np.full((8, 8, 3), 10.0, dtype=np.float32)
        self.assertGreater(hdr_formats.auto_exposure(dark), hdr_formats.auto_exposure(bright))
        self.assertTrue(np.isfinite(out).all())

    def test_nan_inf_and_negative_values_are_sanitised(self) -> None:
        rgb = np.array([[[np.nan, np.inf, -0.4], [2.0, 0.1, 0.2]]], dtype=np.float32)
        clean, alpha = hdr_formats._sanitize(rgb, np.array([[np.nan, 1.5]], dtype=np.float32))
        self.assertTrue(np.isfinite(clean).all())
        self.assertTrue(np.isfinite(alpha).all())
        self.assertGreaterEqual(float(clean.min()), 0.0)
        self.assertLessEqual(float(clean.max()), hdr_formats._MAX_LINEAR)
        self.assertTrue(np.all((alpha >= 0.0) & (alpha <= 1.0)))
        display = hdr_formats.tonemap_to_display(clean)
        self.assertTrue(np.isfinite(display).all())

    def test_huge_hdr_is_rejected_with_a_friendly_message(self) -> None:
        with mock.patch.object(hdr_formats, "HDR_MAX_PIXELS", 1000):
            with self.assertRaises(rendering.MediaRenderError) as caught:
                rendering.probe_media(FIXTURES / "sample.hdr", config.KIND_IMAGE)
        self.assertIn("太大", str(caught.exception))
        with mock.patch.object(hdr_formats, "HDR_MAX_PIXELS", 1000):
            with self.assertRaises(rendering.MediaRenderError) as caught2:
                rendering.load_media(FIXTURES / "sample.exr", config.KIND_IMAGE)
        self.assertIn("太大", str(caught2.exception))

    def test_corrupt_hdr_and_exr_raise_friendly_errors(self) -> None:
        for name in ("broken.hdr", "broken.exr"):
            path = TMP_ROOT / name
            path.write_bytes(b"this is not a real HDR or EXR file")
            with self.subTest(name=name):
                with self.assertRaises(rendering.MediaRenderError) as caught:
                    rendering.probe_media(path, config.KIND_IMAGE)
                message = str(caught.exception)
                self.assertTrue(any(part in message for part in ("无法打开", "缺少", "不支持")), message)

    def test_hdr_saveable_as_sdr_png(self) -> None:
        # The viewer's conversion path operates on the tone-mapped _current_pil;
        # this checks the rendered PIL image can be saved by the existing saver.
        from xingtu import imaging

        image = rendering.load_media(FIXTURES / "sample.exr", max_side=128)
        target = TMP_ROOT / "from_exr.png"
        written = imaging.save_image(image, target, fmt="png")
        self.assertTrue(written.is_file())
        with Image.open(written) as saved:
            self.assertEqual(saved.size, (128, 128))


if __name__ == "__main__":
    unittest.main()
