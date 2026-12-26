"""The app's icon: a map pin on a terracotta circle, drawn with Pillow.

Drawn in code so the window, the Windows .exe and any other size all come
from one picture (``tools/make_icon.py`` saves it as ``assets/icon.ico``).
"""
from __future__ import annotations

from PIL import Image, ImageDraw

from . import theme

ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def draw_icon(size: int = 256) -> Image.Image:
    """The icon as a square RGBA image, ``size`` pixels across."""
    k = 1024 / 100  # drawn on a 1024-pixel canvas in 0-100 units, then scaled down smoothly
    big = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)

    def box(x0, y0, x1, y1):
        return [x0 * k, y0 * k, x1 * k, y1 * k]

    d.ellipse(box(2, 2, 98, 98), fill=theme.ACCENT)
    # The pin: a round head over a point, in white, with a terracotta dot.
    cx, cy, r, tip = 50, 39, 21, 84
    d.ellipse(box(cx - r, cy - r, cx + r, cy + r), fill="#ffffff")
    # The point's sides meet the head where they just touch it, so the outline is smooth.
    lean = r / (tip - cy)
    side_y = cy + r * lean
    side_x = r * (1 - lean * lean) ** 0.5
    d.polygon([((cx - side_x) * k, side_y * k), ((cx + side_x) * k, side_y * k), (cx * k, tip * k)],
              fill="#ffffff")
    d.ellipse(box(41, 30, 59, 48), fill=theme.ACCENT)
    return big.resize((size, size), Image.LANCZOS)


def save_ico(path) -> None:
    """Write a Windows .ico holding every usual size."""
    draw_icon(256).save(path, format="ICO", sizes=[(s, s) for s in ICO_SIZES])
