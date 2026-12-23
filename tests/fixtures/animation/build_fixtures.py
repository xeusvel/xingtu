"""Regenerate the tiny animation fixtures used by the animation tests.

Run from the project root:

    python tests/fixtures/animation/build_fixtures.py

Everything is generated from scratch with Pillow, is deterministic and only a
few kilobytes large.  The generated files are committed as fixtures; tests do
not need to run this script.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent

PRIMARY = [(220, 50, 45), (45, 160, 85), (45, 95, 210)]
WARM = [(230, 130, 40), (40, 150, 200), (150, 80, 200)]
SOFT_RED = (220, 30, 30, 255)
SOFT_BLUE = (30, 30, 220, 255)
SOFT_GREEN = (30, 200, 30, 255)


def _dot_frame(width: int, height: int, color: tuple[int, int, int], step: int, total: int) -> Image.Image:
    """Solid background plus a dark dot so every frame is visibly different."""

    frame = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(frame)
    x = int(width * (0.22 + 0.56 * (step / max(1, total - 1))))
    y = height // 2
    radius = max(4, min(width, height) // 8)
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(32, 32, 32))
    return frame


def _dot_frames(width: int, height: int, colors: list[tuple[int, int, int]]) -> list[Image.Image]:
    return [_dot_frame(width, height, color, i, len(colors)) for i, color in enumerate(colors)]


def _rect_frame(width: int, height: int, color: tuple[int, int, int, int] | None, box=None) -> Image.Image:
    frame = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    if box is None:
        draw.rectangle((0, 0, width - 1, height - 1), fill=color)
    else:
        draw.rectangle(box, fill=color)
    return frame


def build() -> None:
    # --- full-frame animations (distinct frames, easy pixel assertions) ----
    gif_frames = _dot_frames(96, 64, PRIMARY)
    gif_frames[0].save(
        HERE / "anim.gif",
        format="GIF",
        save_all=True,
        append_images=gif_frames[1:],
        duration=[80, 100, 120],
        loop=0,
        disposal=2,
    )

    once_frames = _dot_frames(96, 64, WARM)
    once_frames[0].save(
        HERE / "anim_once.gif",
        format="GIF",
        save_all=True,
        append_images=once_frames[1:],
        duration=[60, 60, 60],
        disposal=2,
    )

    loop_frames = _dot_frames(96, 64, PRIMARY)
    loop_frames[0].save(
        HERE / "anim_loop.gif",
        format="GIF",
        save_all=True,
        append_images=loop_frames[1:],
        duration=[50, 50, 50],
        loop=1,  # GIF: one extra repeat -> two total plays
        disposal=2,
    )

    apng_frames = _dot_frames(96, 64, PRIMARY)
    apng_frames[0].save(
        HERE / "anim.png",
        format="PNG",
        save_all=True,
        append_images=apng_frames[1:],
        duration=[90, 110, 130],
        loop=0,
        disposal=0,
        blend=0,
    )

    webp_frames = _dot_frames(96, 64, PRIMARY)
    webp_frames[0].save(
        HERE / "anim.webp",
        format="WEBP",
        save_all=True,
        append_images=webp_frames[1:],
        duration=[70, 80, 90],
        loop=0,
        lossless=True,
        method=0,
    )

    # --- compositing / disposal fixtures (48 x 36) -------------------------
    # Frame 0: solid red.  Frame 1: blue square top-left.  Frame 2: green
    # square bottom-right.  Each later frame only stores its changed rectangle,
    # so a viewer that ignores disposal/compositing would show a transparent
    # (or black) background instead of the red canvas.
    base = _rect_frame(48, 36, SOFT_RED)
    blue = _rect_frame(48, 36, SOFT_BLUE, (0, 0, 20, 18))
    green = _rect_frame(48, 36, SOFT_GREEN, (24, 16, 47, 35))

    base.save(
        HERE / "comp.gif",
        format="GIF",
        save_all=True,
        append_images=[blue, green],
        duration=[100, 100, 100],
        loop=0,
        disposal=1,  # GIF: do not dispose -> keep the previous canvas
    )

    base.save(
        HERE / "comp.png",
        format="PNG",
        save_all=True,
        append_images=[blue, green],
        duration=[100, 100, 100],
        loop=0,
        disposal=[0, 0, 0],
        blend=[0, 1, 1],
    )

    # --- limited-size helpers ---------------------------------------------
    wide_frames = [
        Image.new("RGB", (240, 120), (200, 80, 50)),
        Image.new("RGB", (240, 120), (50, 120, 200)),
    ]
    wide_frames[0].save(
        HERE / "wide.gif",
        format="GIF",
        save_all=True,
        append_images=wide_frames[1:],
        duration=[100, 100],
        loop=0,
    )

    many_colors = [(210, 60, 60), (60, 170, 90), (60, 100, 210), (220, 170, 40), (150, 70, 180), (60, 170, 170)]
    many_frames = [Image.new("RGB", (48, 32), color) for color in many_colors]
    many_frames[0].save(
        HERE / "many.gif",
        format="GIF",
        save_all=True,
        append_images=many_frames[1:],
        duration=[50] * len(many_frames),
        loop=0,
    )

    # --- static pictures ---------------------------------------------------
    static = Image.new("RGB", (80, 60), (90, 130, 120))
    ImageDraw.Draw(static).ellipse((18, 10, 62, 50), fill=(245, 230, 200))
    static.save(HERE / "static.png")

    static.save(HERE / "static.gif", format="GIF")

    print("animation fixtures written to", HERE)


if __name__ == "__main__":
    build()
