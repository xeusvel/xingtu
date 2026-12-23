"""Offscreen tests for PSB, CAD, HEIF/AVIF, SVG, RAW and PDF output."""

from __future__ import annotations

import gzip
import os
import struct
import sys
import unittest
import uuid
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _extra in (ROOT, ROOT / ".deps"):
    if _extra.is_dir() and str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from PIL import Image  # noqa: E402

from xingtu import config, imaging, media, rendering  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "extra"
TMP_ROOT = ROOT / "tests" / f"_tmp_extra_formats_{uuid.uuid4().hex[:8]}"
RAW_SAMPLE = ROOT / "artifacts" / "fmt_probe" / "sample_canon_400d1.cr2"

SIMPLE_DXF = """0
SECTION
2
HEADER
9
$ACADVER
1
AC1015
0
ENDSEC
0
SECTION
2
ENTITIES
0
LINE
8
0
10
0.0
20
0.0
30
0.0
11
200.0
21
100.0
31
0.0
0
CIRCLE
8
0
10
150.0
20
120.0
30
0.0
40
60.0
0
ENDSEC
0
EOF
"""

SIMPLE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">
<rect width="400" height="300" fill="#ffffff"/>
<circle cx="200" cy="150" r="90" fill="#333333"/>
<text x="200" y="160" text-anchor="middle" fill="#ffffff" font-size="28">星图</text>
</svg>"""


def setUpModule() -> None:  # noqa: N802
    TMP_ROOT.mkdir(parents=True, exist_ok=True)


def tearDownModule() -> None:  # noqa: N802
    import shutil

    shutil.rmtree(TMP_ROOT, ignore_errors=True)


class ExtraFormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base = Image.new("RGB", (320, 220))
        pixels = cls.base.load()
        for y in range(220):
            for x in range(320):
                pixels[x, y] = (x % 256, y % 256, (x + y) % 256)
        cls.base_path = TMP_ROOT / "base.png"
        cls.base.save(cls.base_path)

    def _check_decodes(self, path: Path, kind: str, *, thumb_side: int = 160, load_side: int = 120) -> None:
        info = rendering.probe_media(path, kind)
        self.assertGreater(info.width, 0)
        self.assertGreater(info.height, 0)
        thumb = rendering.render_thumbnail(path, kind, max_side=thumb_side)
        self.assertLessEqual(max(thumb.size), thumb_side)
        image = rendering.load_media(path, kind, max_side=load_side)
        self.assertLessEqual(max(image.size), load_side)
        self.assertIn(image.mode, ("RGB", "RGBA"))
        extrema = image.convert("RGB").getextrema()
        self.assertTrue(any(low < high for low, high in extrema), "decoded image is blank")

    def test_heic(self) -> None:
        try:
            import pillow_heif  # noqa: F401
            pillow_heif.register_heif_opener()
        except Exception as exc:  # pragma: no cover - optional dependency
            self.skipTest(f"pillow-heif unavailable: {exc}")
        path = TMP_ROOT / "sample.heic"
        self.base.save(path)
        self._check_decodes(path, config.KIND_IMAGE)
        self.assertEqual(rendering.probe_media(path).width, 320)

    def test_avif(self) -> None:
        path = TMP_ROOT / "sample.avif"
        try:
            self.base.save(path, format="AVIF")
        except Exception as exc:  # pragma: no cover - optional codec
            self.skipTest(f"AVIF encoding unavailable: {exc}")
        self._check_decodes(path, config.KIND_IMAGE)

    def test_jp2_tga_dds(self) -> None:
        for suffix, fmt in ((".jp2", "JPEG2000"), (".tga", "TGA"), (".dds", "DDS")):
            with self.subTest(suffix=suffix):
                path = TMP_ROOT / f"sample{suffix}"
                try:
                    self.base.save(path, format=fmt)
                except Exception as exc:  # pragma: no cover - optional codec
                    self.skipTest(f"{fmt} encoding unavailable: {exc}")
                self._check_decodes(path, config.KIND_IMAGE)

    def test_svg_and_svgz(self) -> None:
        path = TMP_ROOT / "sample.svg"
        path.write_text(SIMPLE_SVG, encoding="utf-8")
        info = rendering.probe_media(path, config.KIND_IMAGE)
        self.assertEqual((info.width, info.height), (400, 300))
        self.assertTrue(info.has_alpha)
        thumb = rendering.render_thumbnail(path, config.KIND_IMAGE, max_side=200)
        self.assertEqual(thumb.size, (200, 150))
        image = rendering.load_media(path, config.KIND_IMAGE, max_side=200)
        self.assertEqual(image.size, (200, 150))
        # The circle is dark; the transparent fallback still paints pixels.
        self.assertLess(min(image.convert("RGB").getextrema()[0]), 120)

        gz_path = TMP_ROOT / "sample.svgz"
        with gzip.open(gz_path, "wb") as handle:
            handle.write(SIMPLE_SVG.encode("utf-8"))
        gz_info = rendering.probe_media(gz_path, config.KIND_IMAGE)
        self.assertEqual((gz_info.width, gz_info.height), (400, 300))
        self.assertEqual(
            rendering.render_thumbnail(gz_path, config.KIND_IMAGE, max_side=100).size,
            (100, 75),
        )

    def test_dxf(self) -> None:
        path = TMP_ROOT / "sample.dxf"
        path.write_text(SIMPLE_DXF, encoding="ascii")
        info = rendering.probe_media(path, config.KIND_IMAGE)
        self.assertGreaterEqual(info.width, 200)
        self.assertEqual(info.page_count, 1)
        self.assertFalse(info.has_alpha)
        thumb = rendering.render_thumbnail(path, config.KIND_IMAGE, max_side=160)
        self.assertLessEqual(max(thumb.size), 160)
        image = rendering.load_media(path, config.KIND_IMAGE, max_side=320)
        self.assertEqual(max(image.size), 320)
        low, high = image.convert("RGB").getextrema()[0]
        self.assertLess(low, 180, "DXF geometry missing from rendered image")

    def test_dwg(self) -> None:
        path = FIXTURES / "sample_line.dwg"
        info = rendering.probe_media(path, config.KIND_IMAGE)
        self.assertEqual(info.width, 1200)
        self.assertGreater(info.height, 1000)
        image = rendering.load_media(path, config.KIND_IMAGE, max_side=400)
        self.assertEqual(max(image.size), 400)
        self.assertLess(image.convert("RGB").getextrema()[0][0], 180)

    def test_psb(self) -> None:
        path = FIXTURES / "sample.psb"
        self.assertEqual(media.kind_for_path(path), config.KIND_PSD)
        info = rendering.probe_media(path, config.KIND_PSD)
        self.assertEqual((info.width, info.height), (101, 55))
        thumb = rendering.render_thumbnail(path, config.KIND_PSD, max_side=80)
        self.assertEqual(thumb.size, (80, 44))
        image = rendering.load_media(path, config.KIND_PSD)
        self.assertEqual(image.size, (101, 55))
        self.assertIn(image.mode, ("RGB", "RGBA"))
        self.assertTrue(any(low < high for low, high in image.convert("RGB").getextrema()))
        # PSB uses 8-byte section lengths; the quick probe must still read it.
        self.assertEqual(rendering.probe_media(path, config.KIND_PSD).width, 101)

    def test_raw_when_sample_available(self) -> None:
        if not RAW_SAMPLE.is_file():
            self.skipTest("public RAW validation sample is not present")
        info = rendering.probe_media(RAW_SAMPLE, config.KIND_IMAGE)
        self.assertEqual((info.width, info.height), (3906, 2602))
        thumb = rendering.render_thumbnail(RAW_SAMPLE, config.KIND_IMAGE, max_side=220)
        self.assertEqual(thumb.size, (220, 147))
        image = rendering.load_media(RAW_SAMPLE, config.KIND_IMAGE, max_side=320)
        self.assertEqual(max(image.size), 320)
        self.assertTrue(any(low < high for low, high in image.convert("RGB").getextrema()))

    def test_new_extensions_are_recognised(self) -> None:
        for ext in (".psb", ".dwg", ".dxf", ".heic", ".heif", ".avif", ".jp2", ".svg", ".svgz", ".cr2", ".tga", ".dds"):
            with self.subTest(ext=ext):
                self.assertIsNotNone(media.kind_for_suffix(ext))
        self.assertEqual(media.kind_for_suffix(".psb"), config.KIND_PSD)
        self.assertEqual(media.kind_for_suffix(".dwg"), config.KIND_IMAGE)
        self.assertEqual(media.kind_for_suffix(".cr2"), config.KIND_IMAGE)
        self.assertEqual(len(config.ALL_EXTENSIONS), len(set(config.ALL_EXTENSIONS)))

    def test_broken_special_files_raise_friendly_errors(self) -> None:
        for suffix in (".svg", ".dwg", ".cr2", ".psb"):
            with self.subTest(suffix=suffix):
                path = TMP_ROOT / f"broken{suffix}"
                path.write_bytes(b"not a real file at all")
                with self.assertRaises(rendering.MediaRenderError) as caught:
                    rendering.probe_media(path)
                message = str(caught.exception)
                self.assertTrue(
                    any(part in message for part in ("无法打开", "缺少", "损坏", "不受支持")),
                    message,
                )


class PdfSaveTests(unittest.TestCase):
    def test_rgba_is_flattened_and_pdf_is_valid(self) -> None:
        source = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
        for x in range(40, 120):
            for y in range(40, 120):
                source.putpixel((x, y), (200, 30, 30, 255))
        target = TMP_ROOT / "converted.pdf"
        written = imaging.save_pdf(source, target, quality=90)
        self.assertEqual(written, target)
        self.assertTrue(target.is_file())
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        self.assertFalse(list(TMP_ROOT.glob(".xingtu-tmp-*")))
        try:
            import pypdfium2 as pdfium
        except Exception as exc:  # pragma: no cover - optional dependency
            self.skipTest(f"pypdfium2 unavailable: {exc}")
        pdf = pdfium.PdfDocument(str(target))
        try:
            self.assertEqual(len(pdf), 1)
            page = pdf[0]
            bitmap = page.render(scale=1.0)
            image = bitmap.to_pil().convert("RGB")
            self.assertGreater(image.width, 0)
            self.assertGreater(image.height, 0)
            # Transparent corners are flattened onto white, not black.
            self.assertGreaterEqual(min(image.getpixel((2, 2))), 238)
            self.assertGreater(image.getpixel((image.width // 4, image.height // 4))[0], 140)
        finally:
            pdf.close()

    def test_pdf_target_gets_pdf_suffix(self) -> None:
        source = Image.new("RGB", (80, 60), (20, 30, 40))
        written = imaging.save_pdf(source, TMP_ROOT / "wrong.png")
        self.assertEqual(written.suffix.lower(), ".pdf")
        self.assertTrue(written.is_file())


if __name__ == "__main__":
    unittest.main()
