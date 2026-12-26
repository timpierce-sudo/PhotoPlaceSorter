"""Small preview images for the window, made off the UI thread.

Nothing here touches Tk: the loader hands back plain PIL images and the window
turns them into Tk images on its own thread (Tk is not thread-safe).
"""
from __future__ import annotations

import queue
import threading
from collections import OrderedDict
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageOps

# Importing exif_reader registers Pillow's HEIC opener (when pillow-heif is
# installed), so iPhone photos get previews too. Re-exported via __all__.
from .exif_reader import HEIF_SUPPORTED
from .video_reader import format_duration, is_video, video_duration, video_frame

__all__ = ["HEIF_SUPPORTED", "ThumbnailCache", "ThumbnailLoader", "load_small", "make_thumbnail"]

Key = Tuple[str, int]


def make_thumbnail(path: Path, max_size: int) -> Image.Image:
    """The photo (or a frame of the video) shrunk to fit a ``max_size`` square, upright, as RGB.

    Videos get a play button and their length drawn on top.
    """
    img = load_small(path, max_size)
    if is_video(path):
        return add_play_badge(img.convert("RGB"), format_duration(video_duration(path)))
    return img


def load_small(path: Path, max_size: int) -> Image.Image:
    """The photo, or a frame of the video, fitted to a ``max_size`` square and upright. Nothing drawn on it."""
    if is_video(path):
        return video_frame(path, max_size).convert("RGB")
    with Image.open(path) as img:
        # Ask the decoder for no more than the box we fill. JPEG then decodes at a
        # reduced scale, and HEIC uses the small preview iPhones embed in the file
        # (if it is big enough) instead of decoding all 12+ megapixels.
        w, h = img.size
        scale = max_size / max(w, h, 1)
        if scale < 1:
            try:
                img.draft(img.mode if img.format == "HEIF" else "RGB",
                          (max(1, round(w * scale)), max(1, round(h * scale))))
            except Exception:
                pass
        img = ImageOps.exif_transpose(img)
        img.thumbnail((max_size, max_size), Image.LANCZOS)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        return img.copy()


def add_play_badge(img: Image.Image, text: str = "") -> Image.Image:
    """Mark a video frame as a video: a round play button, and its length in the corner."""
    img = img.copy()
    w, h = img.size
    draw = ImageDraw.Draw(img, "RGBA")
    r = max(8, min(w, h) // 6)                       # play button scales with the picture
    cx, cy = w // 2, h // 2
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(0, 0, 0, 120))
    t = r * 0.45                                     # the triangle, nudged right to look centred
    draw.polygon([(cx - t * 0.7, cy - t), (cx - t * 0.7, cy + t), (cx + t, cy)], fill=(255, 255, 255, 235))
    if text:
        left, top, right, bottom = draw.textbbox((0, 0), text)
        tw, th = right - left, bottom - top
        pad = 3
        box = [w - tw - 2 * pad - 4, h - th - 2 * pad - 4, w - 4, h - 4]
        draw.rounded_rectangle(box, radius=3, fill=(0, 0, 0, 150))
        draw.text((box[0] + pad - left, box[1] + pad - top), text, fill=(255, 255, 255, 255))
    return img


class ThumbnailCache:
    """Least-recently-used cache of thumbnails, safe to use from two threads."""

    def __init__(self, capacity: int = 400) -> None:
        self.capacity = capacity
        self._items: "OrderedDict[Key, Image.Image]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Key) -> Optional[Image.Image]:
        with self._lock:
            img = self._items.get(key)
            if img is not None:
                self._items.move_to_end(key)
            return img

    def put(self, key: Key, img: Image.Image) -> None:
        with self._lock:
            self._items[key] = img
            self._items.move_to_end(key)
            while len(self._items) > self.capacity:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)


class ThumbnailLoader:
    """Makes thumbnails on one background thread.

    ``request`` replaces whatever was still waiting, so clicking quickly
    through photos only loads the ones still on screen. Finished images come
    back through ``results`` as ``(ticket, path, size, image_or_None)``; the
    window drops any whose ticket is older than its latest request.
    """

    def __init__(self, cache: Optional[ThumbnailCache] = None) -> None:
        self.cache = cache or ThumbnailCache()
        self.results: "queue.Queue[tuple]" = queue.Queue()
        self._pending: List[Tuple[int, Path, int]] = []
        self._cond = threading.Condition()
        self._ticket = 0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def request(self, items: List[Tuple[Path, int]]) -> int:
        """Ask for (path, size) thumbnails; returns this request's ticket."""
        with self._cond:
            self._ticket += 1
            self._pending = [(self._ticket, Path(p), s) for p, s in items]
            self._cond.notify()
            return self._ticket

    def cached(self, path: Path, size: int) -> Optional[Image.Image]:
        return self.cache.get((str(path), size))

    def _run(self) -> None:
        """The worker thread: make thumbnails one at a time, newest request only."""
        while True:
            with self._cond:
                while not self._pending:
                    self._cond.wait()
                ticket, path, size = self._pending.pop(0)
            key = (str(path), size)
            img = self.cache.get(key)
            if img is None:
                try:
                    img = make_thumbnail(path, size)
                    self.cache.put(key, img)
                except Exception:
                    img = None
            self.results.put((ticket, path, size, img))
