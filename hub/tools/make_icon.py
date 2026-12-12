"""Draws Thor Hub's icon: the Thor's two screens on a blue tile, with a Wi-Fi mark."""
from pathlib import Path

from PIL import Image, ImageDraw

BIG = 1024  # drawn large, then shrunk, for smooth edges
S = BIG / 256

image = Image.new("RGBA", (BIG, BIG), (0, 0, 0, 0))
# The tile: a top-to-bottom blue gradient inside a rounded square.
tile = Image.new("RGBA", (BIG, BIG))
for y in range(BIG):
    t = y / BIG
    tile.paste((int(92 - 40 * t), int(150 - 60 * t), int(255 - 50 * t), 255), (0, y, BIG, y + 1))
mask = Image.new("L", (BIG, BIG), 0)
ImageDraw.Draw(mask).rounded_rectangle((8 * S, 8 * S, 248 * S, 248 * S), radius=56 * S, fill=255)
image.paste(tile, (0, 0), mask)

draw = ImageDraw.Draw(image)
white, ink = (255, 255, 255, 255), (32, 64, 150, 255)
# Top screen (wide) and bottom screen, like the Thor.
draw.rounded_rectangle((52 * S, 46 * S, 204 * S, 128 * S), radius=14 * S, fill=white)
draw.rounded_rectangle((64 * S, 140 * S, 192 * S, 212 * S), radius=14 * S, fill=(255, 255, 255, 215))
# Wi-Fi arcs on the top screen.
cx, cy = 128 * S, 112 * S
for r, w in ((44, 9), (27, 9)):
    draw.arc((cx - r * S, cy - r * S, cx + r * S, cy + r * S), 225, 315, fill=ink, width=int(w * S))
draw.ellipse((cx - 7 * S, cy - 7 * S, cx + 7 * S, cy + 7 * S), fill=ink)

out = Path(__file__).resolve().parents[1] / "thor_hub.ico"
image.resize((256, 256), Image.LANCZOS).save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
image.resize((128, 128), Image.LANCZOS).save(out.with_suffix(".png"))  # for the hub's own page
print(f"{out} written")
