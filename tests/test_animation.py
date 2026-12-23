"""Pure-logic tests for animated image probing / frame decoding.

Run with the standard library unittest runner (offscreen Qt not required here):

    python -m unittest tests.test_animation -v
"""

from __future__ import annotations

import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
for _extra in (ROOT, ROOT / ".deps"):
    if _extra.is_dir() and str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from xingtu import animation  # noqa: E402
from xingtu.animation import (  # noqa: E402
    AnimationError,
    AnimationFrames,
    AnimationInfo,
    load_animation_frames,
    probe_animation,
    sniff_animation_format,
)

FIXTURES = ROOT / "tests" / "fixtures" / "animation"
TMP_ROOT = ROOT / "tests" / f"_tmp_animation_{uuid.uuid4().hex[:8]}"

PRIMARY = [(220, 50, 45), (45, 160, 85), (45, 95, 210)]
RED = (220, 30, 30, 255)
BLUE = (30, 30, 220, 255)
GREEN = (30, 200, 30, 255)


def setUpModule() -> None:  # noqa: N802
    TMP_ROOT.mkdir(parents=True, exist_ok=True)


def tearDownModule() -> None:  # noqa: N802
    shutil.rmtree(TMP_ROOT, ignore_errors=True)


def is_chinese(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def color_close(actual, expected, tolerance: int = 12) -> bool:
    """GIF quantization may shift a channel by a step or two."""

    if len(actual) == 3 and len(expected) == 4:
        actual = (*actual, 255)
    if len(actual) == 4 and len(expected) == 3:
        actual = actual[:3]
    return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(actual, expected))


def make_temp_frames(width: int, height: int, colors) -> list[Image.Image]:
    return [Image.new("RGB", (width, height), color) for color in colors]


class ProbeTests(unittest.TestCase):
    def test_probe_gif_apng_webp(self) -> None:
        expectations = {
            "anim.gif": ("GIF", 96, 64, 3, (80, 100, 120), 0),
            "anim.png": ("PNG", 96, 64, 3, (90, 110, 130), 0),
            "anim.webp": ("WEBP", 96, 64, 3, (70, 80, 90), 0),
        }
        for name, (fmt, width, height, count, durations, loop) in expectations.items():
            with self.subTest(name=name):
                info = probe_animation(FIXTURES / name)
                self.assertIsInstance(info, AnimationInfo)
                self.assertEqual(info.format, fmt)
                self.assertEqual((info.width, info.height), (width, height))
                self.assertEqual(info.frame_count, count)
                self.assertEqual(info.durations, durations)
                self.assertEqual(len(info.durations), count)
                self.assertEqual(info.loop, loop)
                self.assertTrue(info.is_infinite)
                self.assertEqual(info.total_duration_ms, sum(durations))

    def test_probe_loop_semantics(self) -> None:
        # GIF without a NETSCAPE extension plays exactly once.
        once = probe_animation(FIXTURES / "anim_once.gif")
        self.assertIsNotNone(once)
        self.assertEqual(once.loop, 1)
        self.assertIsNone(once.raw_loop)
        self.assertFalse(once.is_infinite)

        # GIF loop=1 means "one extra repeat" -> two total plays.
        extra = probe_animation(FIXTURES / "anim_loop.gif")
        self.assertIsNotNone(extra)
        self.assertEqual(extra.raw_loop, 1)
        self.assertEqual(extra.loop, 2)

        # APNG num_plays is already the total number of plays.
        frames = make_temp_frames(24, 16, [(200, 40, 40), (40, 200, 40)])
        apng = TMP_ROOT / "loop2.png"
        frames[0].save(
            apng, save_all=True, append_images=frames[1:], duration=[40, 40], loop=2
        )
        info = probe_animation(apng)
        self.assertEqual((info.raw_loop, info.loop), (2, 2))

        # WebP follows the GIF convention (additional repeats).
        webp = TMP_ROOT / "loop2.webp"
        frames[0].save(
            webp,
            save_all=True,
            append_images=frames[1:],
            duration=[40, 40],
            loop=2,
            lossless=True,
        )
        info = probe_animation(webp)
        self.assertEqual((info.raw_loop, info.loop), (2, 3))

    def test_probe_static_images_return_none(self) -> None:
        self.assertIsNone(probe_animation(FIXTURES / "static.png"))
        # A GIF container with a single frame is not an animation.
        self.assertIsNone(probe_animation(FIXTURES / "static.gif"))
        self.assertIsNone(probe_animation(ROOT / "tests" / "fixtures" / "photo.jpg"))

    def test_probe_missing_and_broken_files_raise_chinese_errors(self) -> None:
        with self.assertRaises(AnimationError) as missing:
            probe_animation(FIXTURES / "does-not-exist.gif")
        self.assertTrue(is_chinese(str(missing.exception)))
        self.assertIn("does-not-exist.gif", str(missing.exception))

        broken = TMP_ROOT / "not-an-image.gif"
        broken.write_bytes(b"this is definitely not a GIF file")
        with self.assertRaises(AnimationError) as bad:
            probe_animation(broken)
        self.assertTrue(is_chinese(str(bad.exception)))
        self.assertIn("not-an-image.gif", str(bad.exception))

        # Directories are reported cleanly instead of leaking a raw OSError.
        with self.assertRaises(AnimationError) as directory:
            probe_animation(TMP_ROOT)
        self.assertTrue(is_chinese(str(directory.exception)))

    def test_duration_normalisation(self) -> None:
        self.assertEqual(animation._normalize_duration(None), animation.DEFAULT_FRAME_MS)
        self.assertEqual(animation._normalize_duration(0), animation.DEFAULT_FRAME_MS)
        self.assertEqual(animation._normalize_duration(-50), animation.DEFAULT_FRAME_MS)
        self.assertEqual(animation._normalize_duration(1), animation.MIN_FRAME_MS)
        self.assertEqual(animation._normalize_duration(999_999), animation.MAX_FRAME_MS)
        self.assertEqual(animation._normalize_duration(33.6), 34)


class LoadFramesTests(unittest.TestCase):
    def _assert_primary_frames(self, result: AnimationFrames, durations, loop: int) -> None:
        self.assertEqual(len(result.frames), 3)
        self.assertEqual(result.durations, list(durations))
        self.assertEqual(result.loop, loop)
        self.assertEqual(result.frame_count, 3)
        self.assertFalse(result.truncated)
        self.assertEqual(result.loaded_count, 3)
        self.assertEqual((result.width, result.height), (96, 64))
        self.assertEqual(result.total_duration_ms, sum(durations))
        sizes = {frame.size for frame in result.frames}
        self.assertEqual(sizes, {(96, 64)})
        modes = {frame.mode for frame in result.frames}
        self.assertEqual(modes, {"RGBA"})
        byte_views = [frame.tobytes() for frame in result.frames]
        self.assertEqual(len(set(byte_views)), 3, "frames must not be identical")
        # Frames are independent copies, not views over one shared buffer.
        self.assertEqual(len({id(frame) for frame in result.frames}), 3)
        for index, color in enumerate(PRIMARY):
            sample = result.frames[index].getpixel((4, 4))
            self.assertTrue(
                color_close(sample, color),
                f"frame {index}: {sample} != {color}",
            )

    def test_load_gif(self) -> None:
        result = load_animation_frames(FIXTURES / "anim.gif")
        self.assertIsInstance(result, AnimationFrames)
        self._assert_primary_frames(result, (80, 100, 120), 0)
        # The marker dot sits in the middle of frame 1 but not frame 0.
        self.assertTrue(color_close(result.frames[0].getpixel((48, 32)), PRIMARY[0]))
        self.assertTrue(
            color_close(result.frames[1].getpixel((48, 32)), (32, 32, 32)), "dot missing"
        )

    def test_load_apng(self) -> None:
        result = load_animation_frames(FIXTURES / "anim.png")
        self.assertIsInstance(result, AnimationFrames)
        self._assert_primary_frames(result, (90, 110, 130), 0)
        for index, color in enumerate(PRIMARY):
            self.assertTrue(color_close(result.frames[index].getpixel((4, 4)), color, 2))

    def test_load_webp(self) -> None:
        result = load_animation_frames(FIXTURES / "anim.webp")
        self.assertIsInstance(result, AnimationFrames)
        self._assert_primary_frames(result, (70, 80, 90), 0)
        for index, color in enumerate(PRIMARY):
            self.assertTrue(color_close(result.frames[index].getpixel((4, 4)), color, 2))

    def test_gif_disposal_compositing(self) -> None:
        result = load_animation_frames(FIXTURES / "comp.gif")
        self.assertEqual([frame.size for frame in result.frames], [(48, 36)] * 3)
        frames = result.frames
        # frame 0: solid red.
        for point in ((2, 2), (30, 5), (42, 30)):
            self.assertTrue(color_close(frames[0].getpixel(point), RED), point)
        # frame 1: blue square top-left, the rest is still the red canvas.
        self.assertTrue(color_close(frames[1].getpixel((2, 2)), BLUE))
        self.assertTrue(color_close(frames[1].getpixel((30, 5)), RED))
        self.assertTrue(color_close(frames[1].getpixel((42, 30)), RED))
        # frame 2: blue square stays (disposal=keep), green square bottom-right.
        self.assertTrue(color_close(frames[2].getpixel((2, 2)), BLUE))
        self.assertTrue(color_close(frames[2].getpixel((30, 5)), RED))
        self.assertTrue(color_close(frames[2].getpixel((42, 30)), GREEN))

    def test_apng_disposal_and_blend_compositing(self) -> None:
        result = load_animation_frames(FIXTURES / "comp.png")
        self.assertEqual([frame.size for frame in result.frames], [(48, 36)] * 3)
        frames = result.frames
        self.assertEqual(frames[0].getpixel((2, 2)), RED)
        self.assertEqual(frames[0].getpixel((42, 30)), RED)
        self.assertEqual(frames[1].getpixel((2, 2)), BLUE)
        self.assertEqual(frames[1].getpixel((30, 5)), RED)
        self.assertEqual(frames[1].getpixel((42, 30)), RED)
        self.assertEqual(frames[2].getpixel((2, 2)), BLUE)
        self.assertEqual(frames[2].getpixel((30, 5)), RED)
        self.assertEqual(frames[2].getpixel((42, 30)), GREEN)

    def test_max_side_downscales_and_never_upscales(self) -> None:
        small = load_animation_frames(FIXTURES / "wide.gif", max_side=80)
        self.assertEqual([frame.size for frame in small.frames], [(80, 40), (80, 40)])
        # Metadata still reports the original canvas size.
        self.assertEqual((small.width, small.height), (240, 120))
        self.assertTrue(color_close(small.frames[0].getpixel((3, 3)), (200, 80, 50)))
        self.assertTrue(color_close(small.frames[1].getpixel((3, 3)), (50, 120, 200)))

        original = load_animation_frames(FIXTURES / "wide.gif", max_side=1000)
        self.assertEqual([frame.size for frame in original.frames], [(240, 120)] * 2)

    def test_max_frames_truncates_from_the_start(self) -> None:
        result = load_animation_frames(FIXTURES / "many.gif", max_frames=3)
        self.assertEqual(len(result.frames), 3)
        self.assertEqual(result.durations, [50, 50, 50])
        self.assertEqual(result.frame_count, 6)
        self.assertTrue(result.truncated)
        expected = [(210, 60, 60), (60, 170, 90), (60, 100, 210)]
        for index, color in enumerate(expected):
            self.assertTrue(color_close(result.frames[index].getpixel((2, 2)), color))

        every = load_animation_frames(FIXTURES / "many.gif", max_frames=600)
        self.assertEqual(len(every.frames), 6)
        self.assertFalse(every.truncated)

        single = load_animation_frames(FIXTURES / "wide.gif", max_frames=1)
        self.assertEqual(len(single.frames), 1)
        self.assertTrue(single.truncated)
        self.assertEqual(single.durations, [100])
        self.assertEqual(single.loop, 0)

    def test_memory_budget_limits_frame_count(self) -> None:
        bytes_per_frame = 96 * 64 * 4
        with mock.patch.object(animation, "MAX_MEMORY_BYTES", bytes_per_frame * 2 + 8):
            result = load_animation_frames(FIXTURES / "anim.gif")
        self.assertEqual(len(result.frames), 2)
        self.assertEqual(result.durations, [80, 100])
        self.assertEqual(result.frame_count, 3)
        self.assertTrue(result.truncated)
        self.assertEqual(result.loop, 0)  # loop information survives truncation

    def test_load_static_or_missing_raises_chinese_error(self) -> None:
        with self.assertRaises(AnimationError) as static:
            load_animation_frames(FIXTURES / "static.png")
        self.assertTrue(is_chinese(str(static.exception)))
        self.assertIn("1 帧", str(static.exception))

        with self.assertRaises(AnimationError) as single_gif:
            load_animation_frames(FIXTURES / "static.gif")
        self.assertTrue(is_chinese(str(single_gif.exception)))

        with self.assertRaises(AnimationError) as missing:
            load_animation_frames(FIXTURES / "missing.webp")
        self.assertTrue(is_chinese(str(missing.exception)))
        self.assertIn("missing.webp", str(missing.exception))

        broken = TMP_ROOT / "broken.webp"
        broken.write_bytes(b"RIFF\x10\x00\x00\x00WEBPnot-really")
        with self.assertRaises(AnimationError) as bad:
            load_animation_frames(broken)
        self.assertTrue(is_chinese(str(bad.exception)))


class SniffTests(unittest.TestCase):
    def test_sniff_animation_formats(self) -> None:
        expected = {
            "anim.gif": "GIF",
            "static.gif": "GIF",  # every GIF gets a format badge
            "anim.png": "APNG",
            "comp.png": "APNG",
            "static.png": None,
            "anim.webp": "WEBP",
        }
        for name, want in expected.items():
            with self.subTest(name=name):
                self.assertEqual(sniff_animation_format(FIXTURES / name), want)
        self.assertIsNone(
            sniff_animation_format(ROOT / "tests" / "fixtures" / "photo.webp")
        )
        self.assertIsNone(sniff_animation_format(FIXTURES / "missing.png"))
        self.assertIsNone(sniff_animation_format(FIXTURES / "build_fixtures.py"))

    def test_summary_text(self) -> None:
        info = probe_animation(FIXTURES / "anim.gif")
        text = animation.animation_summary(info)
        self.assertIn("GIF", text)
        self.assertIn("3 帧", text)
        self.assertIn("循环", text)
        once = probe_animation(FIXTURES / "anim_once.gif")
        self.assertIn("播放 1 次", animation.animation_summary(once))


if __name__ == "__main__":
    unittest.main()
