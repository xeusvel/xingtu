"""Build a deterministic, non-private demo folder for screenshots and smoke tests."""

from __future__ import annotations

import math
import random
import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "artifacts" / "demo_gallery"


def _gradient(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    width, height = size
    image = Image.new("RGB", size, top)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        draw.line([(0, y), (width, y)], fill=color)
    return image


def _sunset() -> Image.Image:
    image = _gradient((1200, 800), (255, 206, 154), (94, 120, 143))
    draw = ImageDraw.Draw(image)
    draw.ellipse((760, 310, 940, 490), fill=(255, 241, 202))
    for i, (base, color) in enumerate(
        ((540, (123, 83, 96)), (610, (85, 70, 88)), (690, (48, 55, 75)))
    ):
        points = [(0, 800), (0, base)]
        for x in range(0, 1201, 80):
            y = base - int(50 * math.sin(x / 160 + i * 1.2) + 25 * math.sin(x / 55 + i))
            points.append((x, y))
        points += [(1200, 800)]
        draw.polygon(points, fill=color)
    for y in range(480, 760, 22):
        draw.line((0, y, 1200, y), fill=(146, 142, 154), width=2)
    return image.filter(ImageFilter.GaussianBlur(0.4))


def _misty_hills() -> Image.Image:
    image = _gradient((1200, 800), (251, 242, 224), (197, 222, 214))
    draw = ImageDraw.Draw(image)
    for i, (base, color) in enumerate(
        ((470, (204, 219, 207)), (560, (154, 186, 174)), (660, (100, 146, 132)), (760, (50, 101, 89)))
    ):
        points = [(0, 800), (0, base)]
        for x in range(0, 1201, 60):
            points.append((x, base - int(70 * math.sin(x / 230 + i * 1.7))))
        points += [(1200, 800)]
        draw.polygon(points, fill=color)
    for x, y in ((360, 130), (430, 110), (490, 150)):
        draw.arc((x, y, x + 36, y + 16), 195, 345, fill=(70, 89, 85), width=3)
    return image.filter(ImageFilter.GaussianBlur(0.5))


def _night_city() -> Image.Image:
    image = _gradient((1200, 800), (22, 27, 51), (43, 43, 72))
    draw = ImageDraw.Draw(image)
    rnd = random.Random(7)
    for x in range(20, 1200, 26):
        for y in range(16, 260, 30):
            if rnd.random() < 0.55:
                draw.ellipse((x, y, x + 2, y + 2), fill=(255, 232, 196))
    for i, (x, w, top) in enumerate(((70, 110, 440), (210, 90, 360), (330, 150, 470), (510, 120, 310), (660, 140, 430), (830, 100, 380), (970, 170, 490))):
        color = (36 + i * 5, 42 + i * 6, 65 + i * 5)
        draw.rectangle((x, top, x + w, 800), fill=color)
        for wy in range(top + 24, 770, 32):
            for wx in range(x + 14, x + w - 16, 24):
                if rnd.random() < 0.55:
                    draw.rectangle((wx, wy, wx + 10, wy + 15), fill=(255, 201, 126))
    return image


def _constellation() -> Image.Image:
    image = _gradient((1200, 800), (74, 36, 29), (32, 22, 35))
    draw = ImageDraw.Draw(image)
    points = [(210, 560), (340, 300), (540, 390), (720, 210), (880, 450), (1010, 300)]
    draw.line(points, fill=(255, 202, 142), width=3)
    for x, y in points:
        draw.ellipse((x - 7, y - 7, x + 7, y + 7), fill=(255, 236, 205))
    star = [(930, 180), (950, 250), (1015, 270), (950, 290), (930, 360), (910, 290), (845, 270), (910, 250)]
    draw.polygon(star, fill=(255, 231, 177))
    for x, y in ((140, 190), (410, 140), (690, 520), (1090, 620), (160, 690)):
        draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=(255, 226, 186))
    return image.filter(ImageFilter.GaussianBlur(0.25))


def _bloom() -> Image.Image:
    image = _gradient((1200, 800), (255, 247, 232), (243, 217, 193))
    draw = ImageDraw.Draw(image)
    rnd = random.Random(11)
    for i in range(14):
        cx, cy = rnd.randint(100, 1100), rnd.randint(140, 680)
        r = rnd.randint(34, 68)
        color = rnd.choice([(236, 157, 118), (241, 187, 143), (214, 131, 99), (247, 206, 169)])
        for k in range(6):
            ang = k * math.pi / 3
            px, py = cx + math.cos(ang) * r * 0.65, cy + math.sin(ang) * r * 0.65
            draw.ellipse((px - r * 0.6, py - r * 0.6, px + r * 0.6, py + r * 0.6), fill=color)
        draw.ellipse((cx - r * 0.25, cy - r * 0.25, cx + r * 0.25, cy + r * 0.25), fill=(180, 115, 74))
    for i in range(11):
        x = 90 + i * 100
        draw.line((x, 800, x + 90, 480), fill=(104, 130, 102), width=5)
    return image.filter(ImageFilter.GaussianBlur(0.35))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    art = {
        "海边日落.jpg": _sunset(),
        "山间晨雾.jpg": _misty_hills(),
        "城市夜色.png": _night_city(),
        "星图插画.png": _constellation(),
        "春日花束.jpg": _bloom(),
    }
    for name, image in art.items():
        image.save(OUT / name, quality=92)
    fixtures = ROOT / "tests" / "fixtures"
    anim = fixtures / "animation"
    shutil.copyfile(fixtures / "sample.psd", OUT / "作品集.psd")
    shutil.copyfile(fixtures / "sample.pdf", OUT / "设计稿.pdf")
    shutil.copyfile(fixtures / "ai_compatible.ai", OUT / "海报源文件.ai")
    shutil.copyfile(anim / "anim.gif", OUT / "星轨动画.gif")
    shutil.copyfile(anim / "anim.png", OUT / "星光闪烁.png")
    shutil.copyfile(anim / "anim.webp", OUT / "气泡动态.webp")
    shutil.copyfile(fixtures / "photo.jpg", OUT / "静物摄影.jpg")
    print("demo gallery:", OUT, "files:", len(list(OUT.iterdir())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
