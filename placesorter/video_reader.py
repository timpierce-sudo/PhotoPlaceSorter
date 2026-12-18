"""Reads date, GPS, camera, size and length from video files, and grabs preview frames.

Uses PyAV (the ``av`` package), which brings its own copy of FFmpeg, so nothing
else has to be installed. If PyAV is missing, videos are still found but listed
as unreadable, with a message saying what to install.

Where the facts come from in a phone or camera video (MP4 / MOV):

* **Date** - iPhones store the local time with its time zone in
  ``com.apple.quicktime.creationdate``; we keep the local wall-clock time, to
  match photos, whose EXIF time is local too. Otherwise ``creation_time``,
  which is UTC, is converted to this computer's time zone.
* **GPS** - an ISO 6709 string such as ``+41.8826-087.6226+004.000/`` in
  ``com.apple.quicktime.location.ISO6709`` (iPhone) or ``location`` (Android
  and most cameras).
* **Rotation** - phones record portrait video sideways and store how to turn
  it. That is read from the first frame, so width and height are reported the
  way the video is shown, like photos.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from PIL import Image

from .models import GeoPoint, Photo

try:
    import av  # PyAV
    VIDEO_SUPPORTED = True
except Exception:  # pragma: no cover - depends on install
    av = None
    VIDEO_SUPPORTED = False

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
_TYPE_NAMES = {".mp4": "MP4", ".mov": "MOV", ".m4v": "M4V"}

# Metadata keys, most specific first.
_DATE_LOCAL_KEYS = ("com.apple.quicktime.creationdate",)
_DATE_UTC_KEYS = ("creation_time",)
_LOCATION_KEYS = ("com.apple.quicktime.location.ISO6709", "location", "location-eng")
_MAKE_KEYS = ("com.apple.quicktime.make", "make", "com.android.manufacturer")
_MODEL_KEYS = ("com.apple.quicktime.model", "model", "com.android.model")

# "+41.8826-087.6226+004.000/" -> latitude, longitude (altitude ignored)
_ISO6709 = re.compile(r"^\s*([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)")


def is_video(path: Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def _first(meta: dict, keys) -> str:
    """The first non-empty value among ``keys`` in the metadata."""
    for k in keys:
        value = str(meta.get(k) or "").strip()
        if value:
            return value
    return ""


def parse_iso6709(text: str) -> Optional[GeoPoint]:
    """'+41.8826-087.6226+004.000/' -> GeoPoint, or None if missing or impossible."""
    m = _ISO6709.match(text or "")
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if abs(lat) < 1e-9 and abs(lon) < 1e-9:  # (0, 0): no GPS fix, like in photos
        return None
    try:
        return GeoPoint(lat, lon)
    except ValueError:
        return None


def parse_video_date(local_text: str, utc_text: str) -> Optional[datetime]:
    """When the video was recorded, as local wall-clock time without a time zone."""
    if local_text:  # "2026-06-14T15:12:00-0500": the clock time where it was filmed
        try:
            return datetime.strptime(local_text[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            pass
    if utc_text:  # "2026-06-14T20:12:00.000000Z" (sometimes repeated, joined by ';')
        text = utc_text.split(";")[0].strip()
        try:
            when = datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
        if when.year < 1971:  # cameras without a clock write 1904 or 1970: no real date
            return None
        return when.astimezone().replace(tzinfo=None)  # this computer's time zone
    return None


class VideoReader:
    """Turns a video file into a :class:`Photo` (``kind="video"``). Never raises."""

    def read(self, path: Path) -> Photo:
        photo = Photo(path=Path(path), kind="video",
                      file_type=_TYPE_NAMES.get(Path(path).suffix.lower(), ""))
        try:
            photo.modified_at = datetime.fromtimestamp(photo.path.stat().st_mtime)
        except OSError:
            pass
        if not VIDEO_SUPPORTED:
            photo.error = "Reading videos needs PyAV: pip install av"
            return photo
        try:
            with av.open(str(path)) as container:
                if not container.streams.video:
                    raise ValueError("no video track")
                meta = {k: v for k, v in container.metadata.items()}
                stream = container.streams.video[0]
                if container.duration:
                    photo.duration = container.duration / av.time_base
                width, height = stream.codec_context.width, stream.codec_context.height
                rotation = self._rotation(container)
        except Exception as exc:
            photo.error = f"{type(exc).__name__}: {exc}"
            return photo
        if rotation % 180:  # filmed sideways (portrait on a phone): shown turned 90°
            width, height = height, width
        photo.width, photo.height = (width or None), (height or None)
        photo.location = parse_iso6709(_first(meta, _LOCATION_KEYS))
        photo.taken_at = parse_video_date(_first(meta, _DATE_LOCAL_KEYS), _first(meta, _DATE_UTC_KEYS))
        if photo.taken_at:
            photo.date_source = "metadata"
        make, model = _first(meta, _MAKE_KEYS), _first(meta, _MODEL_KEYS)
        photo.camera = model if model.startswith(make) else f"{make} {model}".strip()
        return photo

    @staticmethod
    def _rotation(container) -> int:
        """Degrees the first frame should be turned to show upright (0 if unknown)."""
        try:
            stream = container.streams.video[0]
            stream.codec_context.skip_frame = "NONKEY"  # decode as little as possible
            frame = next(container.decode(stream))
            return int(round(getattr(frame, "rotation", 0) or 0))
        except Exception:
            return 0


def video_frame(path: Path, max_size: int, at: float = 0.1) -> Image.Image:
    """A frame from ``at`` (fraction of the length) into the video, upright, fitted to ``max_size``.

    A tenth of the way in skips black or blurry first frames. Seeking lands on
    the nearest keyframe, which is fast and close enough for a preview.
    """
    if not VIDEO_SUPPORTED:
        raise RuntimeError("Reading videos needs PyAV: pip install av")
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.codec_context.skip_frame = "NONKEY"
        frame = None
        if container.duration:
            try:
                container.seek(int(container.duration * at), any_frame=False)
                frame = next(container.decode(stream))
            except Exception:
                frame = None
        if frame is None:  # very short or unseekable: start from the beginning
            container.seek(0)
            frame = next(container.decode(stream))
        img = frame.to_image()  # RGB
        rotation = int(round(getattr(frame, "rotation", 0) or 0))
    if rotation % 360:
        img = img.rotate(rotation, expand=True)  # PIL turns counter-clockwise, like the stored value
    img.thumbnail((max_size, max_size), Image.LANCZOS)
    return img


def video_duration(path: Path) -> Optional[float]:
    """Length in seconds, or None when it can't be read."""
    if not VIDEO_SUPPORTED:
        return None
    try:
        with av.open(str(path)) as container:
            return container.duration / av.time_base if container.duration else None
    except Exception:
        return None


def format_duration(seconds: Optional[float]) -> str:
    """75.4 -> '1:15', 3725 -> '1:02:05'."""
    if seconds is None:
        return ""
    total = int(round(seconds))
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def video_size_label(width: Optional[int], height: Optional[int]) -> str:
    """Common names for video sizes: '4K', '1080p', '720p', or 'W×H'."""
    if not width or not height:
        return ""
    short = min(width, height)
    for limit, name in ((2160, "4K"), (1080, "1080p"), (720, "720p")):
        if short >= limit:
            return name
    return f"{width}×{height}"

