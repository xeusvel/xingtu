"""Generate small, reproducible sample files for the rendering tests.

The fixtures live in ``tests/fixtures/`` and are recreated from scratch on
every run (running this module twice produces the same set of files):

    python tests/make_samples.py

Everything is generated locally with Pillow / psd-tools / plain Python; no
network access and no external sample assets are needed.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import xingtu  # noqa: F401,E402  (puts the local .deps folder on sys.path)
from PIL import Image, ImageDraw  # noqa: E402
from psd_tools import PSDImage  # noqa: E402
from psd_tools.constants import Resource  # noqa: E402
from psd_tools.psd.image_resources import (  # noqa: E402
    ImageResource,
    ThumbnailResource,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"


# ---------------------------------------------------------------------------
# Images (all modes the renderer must cope with)
# ---------------------------------------------------------------------------


def _make_images(directory: Path) -> None:
    # Ordinary baseline JPEG: three flat colour blocks, robust against lossy
    # compression so tests can sample pixels with a tolerance.
    photo = Image.new("RGB", (320, 240), (240, 80, 60))
    draw = ImageDraw.Draw(photo)
    draw.rectangle((40, 30, 159, 119), fill=(40, 160, 90))
    draw.rectangle((220, 150, 290, 210), fill=(40, 80, 200))
    photo.save(directory / "photo.jpg", "JPEG", quality=92)

    # RGBA PNG: fully transparent, opaque and semi-transparent areas.
    rgba = Image.new("RGBA", (240, 180), (0, 0, 0, 0))
    draw = ImageDraw.Draw(rgba)
    draw.rectangle((20, 20, 99, 79), fill=(220, 40, 40, 255))
    draw.rectangle((140, 20, 219, 99), fill=(0, 0, 255, 128))
    draw.rectangle((20, 110, 99, 159), fill=(30, 160, 90, 255))
    rgba.save(directory / "photo_rgba.png", "PNG")

    # LA (greyscale + alpha).
    la = Image.new("LA", (200, 150), (200, 255))
    la.paste((80, 255), (20, 20, 100, 80))
    la.paste((120, 0), (120, 20, 180, 100))
    la.save(directory / "photo_la.png", "PNG")

    # P (palette) with a transparent palette index.
    palette = Image.new("P", (160, 120), 0)
    palette.putpalette([255, 255, 255, 220, 40, 40, 30, 80, 220] + [0] * (768 - 9))
    palette.paste(1, (10, 10, 80, 60))
    palette.paste(2, (90, 10, 150, 60))
    palette.save(directory / "photo_palette.png", "PNG", transparency=0)

    # Plain 8-bit greyscale.
    gray = Image.new("L", (160, 120), 180)
    gray.paste(60, (20, 20, 80, 60))
    gray.save(directory / "photo_gray.png", "PNG")

    # CMYK JPEG: red background with a cyan block.
    cmyk = Image.new("CMYK", (200, 150), (0, 255, 255, 0))  # -> RGB red
    cmyk.paste((255, 0, 0, 0), (20, 20, 80, 60))  # -> RGB cyan
    cmyk.save(directory / "photo_cmyk.jpg", "JPEG", quality=95)

    # 16-bit greyscale PNG: column x holds the value x * 257, i.e. x*257/65535
    # of full brightness.  A naive convert("RGB") would clip almost all of it.
    gradient = Image.new("I;16", (256, 64))
    gradient.putdata([x * 257 for _y in range(64) for x in range(256)])
    gradient.save(directory / "photo_16bit.png", "PNG")

    # Animated GIF: the first frame is red, the second blue.  Only frame 0
    # should ever be shown.
    frame0 = Image.new("RGB", (120, 80), (230, 30, 30))
    frame1 = Image.new("RGB", (120, 80), (30, 60, 230))
    frame0.save(
        directory / "anim.gif",
        format="GIF",
        save_all=True,
        append_images=[frame1],
        duration=120,
        loop=0,
    )

    # RGB and RGBA WebP (lossless keeps the alpha values exact).
    webp = Image.new("RGBA", (240, 160), (0, 0, 0, 0))
    webp.paste((30, 180, 90, 255), (20, 20, 120, 80))
    webp.paste((0, 0, 255, 128), (140, 20, 220, 120))
    webp.save(directory / "photo.webp", "WEBP", lossless=True)

    bmp = Image.new("RGB", (160, 120), (90, 140, 200))
    bmp.paste((200, 90, 40), (20, 20, 80, 70))
    bmp.save(directory / "photo.bmp", "BMP")

    tiff = Image.new("RGB", (200, 140), (60, 130, 210))
    tiff.paste((230, 180, 40), (20, 20, 80, 70))
    tiff.save(directory / "photo.tiff", "TIFF")

    ico = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ico)
    draw.rectangle((12, 12, 51, 51), fill=(240, 140, 30, 255))
    ico.save(directory / "photo.ico", format="ICO", sizes=[(64, 64), (32, 32)])

    # A landscape JPEG tagged EXIF orientation 6 (rotate 90° CW to display).
    # Raw left half is red, right half blue -> displayed top half red, bottom blue.
    rotated = Image.new("RGB", (240, 120), (230, 30, 30))
    rotated.paste((30, 60, 230), (120, 0, 240, 120))
    exif = Image.Exif()
    exif[0x0112] = 6
    rotated.save(directory / "exif_rotated.jpg", "JPEG", quality=95, exif=exif)


# ---------------------------------------------------------------------------
# A minimal, valid multi-page PDF writer (no external dependencies)
# ---------------------------------------------------------------------------


def _pdf_rect(x: float, y: float, width: float, height: float, rgb: tuple[int, int, int]) -> str:
    r, g, b = (channel / 255.0 for channel in rgb)
    return f"{r:.5f} {g:.5f} {b:.5f} rg {x} {y} {width} {height} re f\n"


def _pdf_text(
    x: float,
    y: float,
    text: str,
    size: int = 20,
    rgb: tuple[int, int, int] = (0, 0, 0),
) -> str:
    r, g, b = (channel / 255.0 for channel in rgb)
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return (
        f"BT /F1 {size} Tf {r:.5f} {g:.5f} {b:.5f} rg "
        f"1 0 0 1 {x} {y} Tm ({escaped}) Tj ET\n"
    )


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_pdf(
    pages: list[tuple[int, int, int, str]],
    *,
    title: str,
    creator: str,
) -> bytes:
    """Build a small PDF from ``(width_pt, height_pt, rotate, content)`` tuples."""

    count = len(pages)
    font_number = 3 + 2 * count
    info_number = font_number + 1
    objects: dict[int, bytes] = {}

    kids = " ".join(f"{3 + 2 * index} 0 R" for index in range(count))
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode("ascii")

    for index, (width, height, rotate, content) in enumerate(pages):
        page_number = 3 + 2 * index
        content_number = page_number + 1
        body = content.encode("latin-1")
        objects[page_number] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
            f"/Rotate {rotate} "
            f"/Resources << /Font << /F1 {font_number} 0 R >> >> "
            f"/Contents {content_number} 0 R >>"
        ).encode("ascii")
        objects[content_number] = (
            b"<< /Length " + str(len(body)).encode("ascii") + b" >>\nstream\n" + body + b"endstream"
        )

    objects[font_number] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    objects[info_number] = (
        f"<< /Title ({_pdf_escape(title)}) /Creator ({_pdf_escape(creator)}) "
        f"/Producer (XingTu test fixture generator) >>"
    ).encode("latin-1")

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(output)
        output += f"{number} 0 obj\n".encode("ascii") + objects[number] + b"\nendobj\n"

    xref_position = len(output)
    size = info_number + 1
    output += f"xref\n0 {size}\n".encode("ascii")
    output += b"0000000000 65535 f \n"
    for number in range(1, size):
        output += f"{offsets[number]:010d} 00000 n \n".encode("ascii")
    output += (
        f"trailer\n<< /Size {size} /Root 1 0 R /Info {info_number} 0 R >>\n"
        f"startxref\n{xref_position}\n%%EOF\n"
    ).encode("ascii")
    return bytes(output)


def _make_documents(directory: Path) -> None:
    pdf_pages = [
        # Page 0: solid red + text.
        (
            300,
            200,
            0,
            _pdf_rect(0, 0, 300, 200, (220, 40, 40))
            + _pdf_text(20, 170, "Page 1"),
        ),
        # Page 1: portrait, solid green + text.
        (
            210,
            297,
            0,
            _pdf_rect(0, 0, 210, 297, (30, 150, 80))
            + _pdf_text(15, 265, "Page 2"),
        ),
        # Page 2: white page with a blue block in the top-left corner + text.
        (
            400,
            300,
            0,
            _pdf_rect(0, 240, 100, 60, (40, 80, 200))
            + _pdf_text(20, 20, "Page 3"),
        ),
        # Page 3: /Rotate 90; 320x180 pt becomes 180x320 on display.  The
        # left half (orange) ends up on top, the right half (purple) below.
        (
            320,
            180,
            90,
            _pdf_rect(0, 0, 160, 180, (240, 120, 20))
            + _pdf_rect(160, 0, 160, 180, (120, 40, 200)),
        ),
    ]
    (directory / "sample.pdf").write_bytes(
        _build_pdf(pdf_pages, title="XingTu PDF fixture", creator="XingTu tests")
    )

    # A PDF-compatible AI file is, by definition, a PDF with an .ai suffix
    # (plus private Illustrator data).  Its body is a normal PDF here.
    ai_pages = [
        (
            300,
            200,
            0,
            _pdf_rect(0, 0, 300, 200, (20, 150, 150))
            + _pdf_text(20, 170, "AI PDF compatible"),
        )
    ]
    ai_bytes = _build_pdf(
        ai_pages,
        title="PDF-compatible AI fixture",
        creator="Adobe Illustrator 29.0 (PDF compatible test fixture)",
    )
    (directory / "ai_compatible.ai").write_bytes(ai_bytes)

    # An AI file saved WITHOUT "Create PDF Compatible File": PostScript only.
    postscript = (
        "%!PS-Adobe-3.0\n"
        "%%Creator: Adobe Illustrator(R) 29.0\n"
        "%%Title: Not PDF compatible fixture\n"
        "%%BoundingBox: 0 0 300 200\n"
        "%%Pages: 1\n"
        "%%EndComments\n"
        "%%Page: 1 1\n"
        "0 0.7 0.5 setrgbcolor\n"
        "0 0 300 200 rectfill\n"
        "showpage\n"
        "%%EOF\n"
    )
    (directory / "ai_not_compatible.ai").write_bytes(postscript.encode("ascii"))


# ---------------------------------------------------------------------------
# PSD files (generated with psd-tools; verified to work without extras)
# ---------------------------------------------------------------------------


def _make_psds(directory: Path) -> None:
    # sample.psd: two-colour canvas with a red patch layer, saved with a
    # full-size merged preview and NO embedded thumbnail.
    sample_path = directory / "sample.psd"
    psd = PSDImage.new("RGB", (400, 300), color=(30, 120, 200))
    psd.create_pixel_layer(
        Image.new("RGBA", (120, 80), (220, 60, 60, 255)), "Patch", top=50, left=40
    )
    psd.save(str(sample_path))

    # thumb.psd: same construction but with an embedded 160x120 JPEG
    # thumbnail that is deliberately GREEN while the canvas is blue.  This
    # lets a test prove that render_thumbnail used the embedded thumbnail.
    thumb_path = directory / "thumb.psd"
    psd = PSDImage.new("RGB", (480, 360), color=(30, 120, 200))
    psd.create_pixel_layer(
        Image.new("RGBA", (120, 80), (220, 60, 60, 255)), "Patch", top=50, left=40
    )
    psd.save(str(thumb_path))

    reopened = PSDImage.open(str(thumb_path))
    thumbnail_image = Image.new("RGB", (160, 120), (0, 180, 90))
    buffer = io.BytesIO()
    thumbnail_image.save(buffer, "JPEG", quality=92)
    thumbnail = ThumbnailResource(
        fmt=1,  # kJpegRGB
        width=160,
        height=120,
        row=0,
        total_size=160 * 120 * 4,
        bits=24,
        planes=3,
        data=buffer.getvalue(),
    )
    reopened.image_resources[Resource.THUMBNAIL_RESOURCE] = ImageResource(
        key=Resource.THUMBNAIL_RESOURCE, data=thumbnail
    )
    reopened.save(str(thumb_path))

    # layers.psd: no merged preview (VERSION_INFO.has_composite = False), so
    # viewing it requires compositing the two pixel layers with psd-tools.
    layers_path = directory / "layers.psd"
    psd = PSDImage.new("RGB", (360, 270), color=(30, 120, 200))
    psd.create_pixel_layer(Image.new("RGB", (360, 270), (30, 120, 200)), "Background")
    psd.create_pixel_layer(
        Image.new("RGBA", (120, 80), (220, 60, 60, 255)), "Patch", top=50, left=40
    )
    version_info = psd.image_resources.get_data(Resource.VERSION_INFO)
    version_info.has_composite = False
    psd.save(str(layers_path))


# ---------------------------------------------------------------------------
# Broken / unsupported files
# ---------------------------------------------------------------------------


def _make_broken(directory: Path) -> None:
    (directory / "broken.jpg").write_bytes(b"this is not a JPEG file.\n" * 2)

    # A real PNG truncated in the middle: the header is intact but the pixel
    # data cannot be decoded.
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (1, 2, 3)).save(buffer, "PNG")
    png_bytes = buffer.getvalue()
    (directory / "broken.png").write_bytes(png_bytes[: len(png_bytes) // 2])

    (directory / "empty.png").write_bytes(b"")
    (directory / "broken.psd").write_bytes(b"8BPS" + bytes(range(64)))
    (directory / "broken.pdf").write_bytes(b"%PDF-1.4\nthis is not a real pdf\n%%EOF\n")
    (directory / "broken.ai").write_bytes(b"%PDF-1.4\nnot really a PDF either\n%%EOF\n")
    (directory / "notes.txt").write_text("plain text fixture, not an image\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def generate_samples(target_dir: Path | str = FIXTURE_DIR) -> Path:
    """(Re)create every fixture in *target_dir* and return that directory."""

    directory = Path(target_dir)
    directory.mkdir(parents=True, exist_ok=True)
    _make_images(directory)
    _make_documents(directory)
    _make_psds(directory)
    _make_broken(directory)
    return directory


def main() -> None:
    directory = generate_samples()
    files = sorted(p.name for p in directory.iterdir() if p.is_file() and not p.name.startswith("_"))
    print(f"Generated {len(files)} fixtures in {directory}:")
    for name in files:
        print(f"  {name}")


if __name__ == "__main__":
    main()
