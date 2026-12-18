"""Reads GPS position and capture time from photos (and, via video_reader, videos), fully offline."""
from __future__ import annotations

import math
import os
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Iterator, List, Optional, Sequence, Union

from PIL import ExifTags, Image

from .models import GeoPoint, Photo
from .video_reader import VIDEO_EXTENSIONS, VideoReader

try:  # optional HEIC/HEIF (iPhone) support
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
    HEIF_SUPPORTED = True
except Exception:  # pragma: no cover - depends on install
    HEIF_SUPPORTED = False

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".tif", ".tiff", ".webp"}
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS  # everything the scanner picks up

_GPS_LAT_REF, _GPS_LAT, _GPS_LON_REF, _GPS_LON = 1, 2, 3, 4
_TAG_DATETIME = 306            # IFD0 DateTime (last modified, fallback)
_TAG_DATETIME_ORIGINAL = 36867  # Exif DateTimeOriginal
_TAG_DATETIME_DIGITIZED = 36868  # Exif DateTimeDigitized
_TAG_MAKE, _TAG_MODEL = 271, 272
_TAG_ORIENTATION = 274
_FORMAT_NAMES = {"HEIF": "HEIC", "MPO": "JPEG"}  # Pillow format -> what people call it


def _rational_to_float(value) -> float:
    """EXIF rational (tuple or IFDRational) -> float; 0/0 becomes NaN instead of raising."""
    try:
        if isinstance(value, tuple) and len(value) == 2:
            num, den = float(value[0]), float(value[1])
        elif hasattr(value, "numerator") and hasattr(value, "denominator"):
            num, den = float(value.numerator), float(value.denominator)
        else:
            return float(value)
        return num / den if den else float("nan")
    except Exception:
        return float("nan")


def _dms_to_decimal(dms, ref) -> Optional[float]:
    """EXIF degrees/minutes/seconds plus N/S/E/W -> signed decimal degrees, or None."""
    try:
        parts = [_rational_to_float(v) for v in dms]
        while len(parts) < 3:
            parts.append(0.0)
        d, m, s = parts[:3]
        if not math.isfinite(s):
            s = 0.0  # some phones write seconds as 0/0
        dec = d + m / 60.0 + s / 3600.0
        if isinstance(ref, bytes):
            ref = ref.decode(errors="ignore")
        if str(ref).strip().upper()[:1] in ("S", "W"):
            dec = -dec
        return dec if math.isfinite(dec) else None
    except Exception:
        return None


def _parse_exif_datetime(raw) -> Optional[datetime]:
    """EXIF date text ('2026:06:13 09:12:00', with small variations) -> datetime, or None."""
    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode(errors="ignore")
    raw = str(raw).strip().rstrip("\x00")
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M"):
        try:
            return datetime.strptime(raw[:19], fmt)
        except ValueError:
            continue
    return None


class ExifReader:
    """Turns an image path into a :class:`Photo`. Never raises for a bad file."""

    def read(self, path: Path) -> Photo:
        """Read one file. Problems end up in ``photo.error`` instead of raising."""
        photo = Photo(path=Path(path))
        try:
            photo.modified_at = datetime.fromtimestamp(photo.path.stat().st_mtime)
        except OSError:
            pass
        try:
            with Image.open(path) as img:
                exif = img.getexif()
                fmt = (img.format or "").upper()
                photo.width, photo.height = img.size
        except Exception as exc:
            photo.error = f"{type(exc).__name__}: {exc}"
            return photo
        photo.file_type = _FORMAT_NAMES.get(fmt, fmt) or photo.path.suffix.lstrip(".").upper()
        if not exif:
            return photo
        if exif.get(_TAG_ORIENTATION) in (5, 6, 7, 8):  # stored sideways, shown rotated 90°
            photo.width, photo.height = photo.height, photo.width
        photo.location = self._location(exif)
        photo.taken_at = self._taken_at(exif)
        if photo.taken_at:
            photo.date_source = "exif"
        make = str(exif.get(_TAG_MAKE, "") or "").strip("\x00 ")
        model = str(exif.get(_TAG_MODEL, "") or "").strip("\x00 ")
        photo.camera = model if model.startswith(make) else f"{make} {model}".strip()
        return photo

    @staticmethod
    def _location(exif) -> Optional[GeoPoint]:
        """The GPS position, or None when missing, broken or the (0, 0) 'no fix' value."""
        try:
            gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
        except Exception:
            return None
        if not gps or _GPS_LAT not in gps or _GPS_LON not in gps:
            return None
        lat = _dms_to_decimal(gps[_GPS_LAT], gps.get(_GPS_LAT_REF, "N"))
        lon = _dms_to_decimal(gps[_GPS_LON], gps.get(_GPS_LON_REF, "E"))
        if lat is None or lon is None:
            return None
        # (0, 0) is what many cameras write when they never got a fix.
        if abs(lat) < 1e-9 and abs(lon) < 1e-9:
            return None
        try:
            return GeoPoint(lat, lon)
        except ValueError:
            return None

    @staticmethod
    def _taken_at(exif) -> Optional[datetime]:
        """When the photo was taken: the original time, else digitized, else file's EXIF time."""
        try:
            sub = exif.get_ifd(ExifTags.IFD.Exif)
        except Exception:
            sub = {}
        return (_parse_exif_datetime(sub.get(_TAG_DATETIME_ORIGINAL))
                or _parse_exif_datetime(sub.get(_TAG_DATETIME_DIGITIZED))
                or _parse_exif_datetime(exif.get(_TAG_DATETIME)))


class PhotoScanner:
    """Finds photo and video files in a folder and reads each one."""

    def __init__(self, reader: Optional[ExifReader] = None, extensions: Iterable[str] = MEDIA_EXTENSIONS,
                 video_reader: Optional[VideoReader] = None):
        self.reader = reader or ExifReader()
        self.video_reader = video_reader or VideoReader()
        self.extensions = {e.lower() for e in extensions}

    def read(self, path: Path) -> Photo:
        """Read one file with the reader that suits it (video or photo)."""
        if Path(path).suffix.lower() in VIDEO_EXTENSIONS:
            return self.video_reader.read(path)
        return self.reader.read(path)

    def find_images(self, folder: Path, recursive: bool = True,
                    exclude: Optional[Path] = None) -> List[Path]:
        """Photo and video files in ``folder`` (and subfolders), skipping hidden ones and ``exclude``."""
        folder = Path(folder)
        exclude = Path(exclude).resolve() if exclude else None
        found: List[Path] = []
        if recursive:
            for root, dirs, files in os.walk(folder):
                rootp = Path(root)
                # don't descend into hidden folders or the output folder
                dirs[:] = [d for d in dirs if not d.startswith(".")
                           and not (exclude and (rootp / d).resolve() == exclude)]
                found.extend(rootp / f for f in files if self._wanted(f))
        else:
            found = [p for p in folder.iterdir() if p.is_file() and self._wanted(p.name)]
        return sorted(found)

    def find_in(self, sources: Union[Path, Sequence[Path]], recursive: bool = True,
                exclude: Optional[Path] = None) -> List[Path]:
        """Photos and videos in any mix of folders and individual files, without duplicates."""
        if isinstance(sources, (str, Path)):
            sources = [sources]
        seen, found = set(), []
        for src in sources:
            src = Path(src)
            if src.is_dir():
                candidates = self.find_images(src, recursive, exclude)
            elif src.is_file() and self._wanted(src.name):
                candidates = [src]
            else:
                candidates = []
            for c in candidates:
                key = os.path.normcase(str(c.resolve()))
                if key not in seen:
                    seen.add(key)
                    found.append(c)
        return sorted(found)

    def _wanted(self, name: str) -> bool:
        return not name.startswith(".") and Path(name).suffix.lower() in self.extensions

    def scan(self, sources: Union[Path, Sequence[Path]], recursive: bool = True,
             exclude: Optional[Path] = None,
             progress: Optional[Callable[[int, int], None]] = None,
             cancelled: Optional[Callable[[], bool]] = None) -> Iterator[Photo]:
        """Read every image in ``sources``: a folder, a file, or a list of both."""
        paths = self.find_in(sources, recursive, exclude)
        total = len(paths)
        for i, p in enumerate(paths, 1):
            if cancelled and cancelled():
                return
            yield self.read(p)
            if progress:
                progress(i, total)
