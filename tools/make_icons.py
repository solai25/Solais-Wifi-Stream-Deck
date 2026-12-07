"""Regenerates assets/ icons from the green dragon-face emoji (U+1F432).
Needs Pillow and a colour emoji font (Noto Color Emoji). The shipped PNG/ICO files are pre-rendered,
so you only run this if you want a different emoji:  python tools/make_icons.py [path-to-NotoColorEmoji.ttf]"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

FONT = sys.argv[1] if len(sys.argv) > 1 else "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"
OUT = Path(__file__).resolve().parent.parent / "assets"
EMOJI = "\U0001F432"

glyph = Image.new("RGBA", (192, 192), (0, 0, 0, 0))
ImageDraw.Draw(glyph).text((20, 20), EMOJI, font=ImageFont.truetype(FONT, 109), embedded_color=True)
glyph = glyph.crop(glyph.getbbox())


def square(size, pad=0.06):
    inner = int(size * (1 - 2 * pad))
    k = inner / max(glyph.size)
    g = glyph.resize((max(1, round(glyph.width * k)), max(1, round(glyph.height * k))), Image.LANCZOS)
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    im.alpha_composite(g, ((size - g.width) // 2, (size - g.height) // 2))
    return im


OUT.mkdir(exist_ok=True)
for name, size in (("dragon-512.png", 512), ("dragon.png", 256), ("dragon-192.png", 192), ("dragon-180.png", 180)):
    square(size).save(OUT / name, optimize=True)
square(256).save(OUT / "dragon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("wrote", sorted(p.name for p in OUT.iterdir()))
