"""A photo's main colour, for sorting into folders like "Blue" or "Black & white".

The picture is shrunk to a few thousand pixels first, so this is quick: JPEGs
decode at a reduced size, and iPhone HEIC files use their built-in preview.
Videos use a frame from a tenth of the way in, like their preview.

How the colour is chosen:
1. Pixels that are nearly grey (little saturation) or nearly black count as neutral.
2. If almost the whole picture is neutral, it's "Black & white".
3. Otherwise each coloured pixel votes for its colour family, louder the more
   vivid it is, and the family with the most votes wins. Dark oranges and
   reds count as "Brown".
"""
from __future__ import annotations

import colorsys
from pathlib import Path
from typing import Optional

from PIL import Image

# Folder names, in rainbow order (the order the folders are listed in).
COLOR_NAMES = ("Red", "Orange", "Yellow", "Green", "Teal", "Blue", "Purple", "Pink", "Brown", "Black & white")

SAMPLE_SIZE = 48          # pixels on the longest side; enough for an overall colour
GREY_SATURATION = 0.18    # below this a pixel is neutral (grey, white)
DARK_VALUE = 0.15         # below this a pixel is neutral (near black)
NEUTRAL_SHARE = 0.85      # this much neutral and the photo is "Black & white"

# Hue (degrees) where each family ends, going round the colour wheel from red.
_HUE_FAMILIES = ((15, "Red"), (45, "Orange"), (70, "Yellow"), (165, "Green"), (195, "Teal"),
                 (255, "Blue"), (290, "Purple"), (345, "Pink"), (360, "Red"))


def hue_family(h: float, s: float, v: float) -> str:
    """The colour family for one pixel (h in degrees 0-360, s and v from 0 to 1)."""
    if 10 <= h < 50 and v < 0.6:   # dim orange or red: wood, skin in shade, coffee
        return "Brown"
    return next(name for limit, name in _HUE_FAMILIES if h < limit)


def dominant_color(img: Image.Image) -> str:
    """The main colour family of a picture, or "Black & white"."""
    small = img.convert("RGB")
    small.thumbnail((SAMPLE_SIZE, SAMPLE_SIZE))
    votes = {}
    neutral = total = 0
    for r, g, b in _pixels(small):
        total += 1
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s < GREY_SATURATION or v < DARK_VALUE:
            neutral += 1
            continue
        family = hue_family(h * 360, s, v)
        votes[family] = votes.get(family, 0.0) + s * v  # vivid, bright pixels count most
    if not votes or neutral >= NEUTRAL_SHARE * total:
        return "Black & white"
    return max(votes, key=votes.get)


def _pixels(img: Image.Image):
    """Every pixel as an (r, g, b) tuple. Newer Pillow renamed getdata()."""
    return (getattr(img, "get_flattened_data", None) or img.getdata)()


def photo_color(path: Path) -> Optional[str]:
    """The main colour of a photo or video file, or None when it can't be read."""
    from .thumbnails import load_small  # also registers the HEIC opener
    try:
        return dominant_color(load_small(Path(path), SAMPLE_SIZE * 2))
    except Exception:
        return None
