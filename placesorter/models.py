"""Plain data objects shared by the reader, the clusterer, the organizer and the UI."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Iterable, List, Optional

EARTH_RADIUS_M = 6_371_008.8  # mean Earth radius (IUGG), metres


@dataclass(frozen=True)
class GeoPoint:
    """A latitude/longitude pair in decimal degrees (WGS84)."""

    latitude: float
    longitude: float

    def __post_init__(self) -> None:
        if not (math.isfinite(self.latitude) and math.isfinite(self.longitude)):
            raise ValueError("coordinates must be finite numbers")
        if not -90.0 <= self.latitude <= 90.0:
            raise ValueError(f"latitude out of range: {self.latitude}")
        if not -180.0 <= self.longitude <= 180.0:
            raise ValueError(f"longitude out of range: {self.longitude}")

    def distance_to(self, other: "GeoPoint") -> float:
        """Great-circle (haversine) distance in metres."""
        phi1, phi2 = math.radians(self.latitude), math.radians(other.latitude)
        dphi = phi2 - phi1
        dlmb = math.radians(other.longitude - self.longitude)
        a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
        return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))

    @staticmethod
    def centroid(points: List["GeoPoint"]) -> "GeoPoint":
        """Mean position on the sphere (safe across the 180° meridian)."""
        if not points:
            raise ValueError("no points")
        x = y = z = 0.0
        for p in points:
            phi, lmb = math.radians(p.latitude), math.radians(p.longitude)
            x += math.cos(phi) * math.cos(lmb)
            y += math.cos(phi) * math.sin(lmb)
            z += math.sin(phi)
        n = len(points)
        x, y, z = x / n, y / n, z / n
        lon = math.degrees(math.atan2(y, x))
        lat = math.degrees(math.atan2(z, math.hypot(x, y)))
        return GeoPoint(round(lat, 7), round(lon, 7))

    def __str__(self) -> str:
        return f"{self.latitude:.5f}, {self.longitude:.5f}"


class Placement(Enum):
    """How a photo ended up in its group."""

    GPS = "gps"                    # the photo's own GPS position
    TIME_MATCH = "time_match"      # no GPS; matched to a GPS photo taken close in time
    NO_LOCATION = "no_location"    # no GPS and nothing to match it to
    METADATA = "metadata"          # sorted by a value read from the photo itself
    ESTIMATED = "estimated"        # date taken from the file's modified time
    UNKNOWN = "unknown"            # the photo doesn't have the field being sorted by


@dataclass
class Photo:
    """One photo or video file and the facts we read from it.

    Videos use the same class (``kind == "video"``) so that every grouping and
    sorting rule works on both without special cases.
    """

    path: Path
    location: Optional[GeoPoint] = None
    taken_at: Optional[datetime] = None
    camera: str = ""
    error: Optional[str] = None  # set when the file couldn't be read at all
    file_type: str = ""                   # JPEG, HEIC, PNG, ...
    width: Optional[int] = None           # as displayed (EXIF rotation applied)
    height: Optional[int] = None
    modified_at: Optional[datetime] = None  # file system modified time
    date_source: str = ""                 # "exif" (photo) or "metadata" (video) when taken_at was recorded
    kind: str = "photo"                   # "photo" or "video"
    duration: Optional[float] = None      # videos: length in seconds

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def has_gps(self) -> bool:
        return self.location is not None

    @property
    def is_video(self) -> bool:
        return self.kind == "video"


def count_items(items: Iterable[Photo]) -> str:
    """'28 photos', '1 video', or '28 photos and 3 videos'."""
    items = list(items)
    videos = sum(1 for p in items if p.is_video)
    photos = len(items) - videos
    parts = []
    if photos or not videos:
        parts.append(f"{photos} photo{'' if photos == 1 else 's'}")
    if videos:
        parts.append(f"{videos} video{'' if videos == 1 else 's'}")
    return " and ".join(parts)


@dataclass
class PhotoGroup:
    """A set of photos taken at (roughly) the same place."""

    photos: List[Photo] = field(default_factory=list)
    placements: dict = field(default_factory=dict)  # Path -> Placement
    is_no_location: bool = False
    index: int = 0
    max_spread_m: float = 0.0
    label: str = ""  # folder name for non-place sorts (date, camera, ...)

    def add(self, photo: Photo, placement: Placement) -> None:
        self.photos.append(photo)
        self.placements[photo.path] = placement

    @property
    def gps_points(self) -> List[GeoPoint]:
        return [p.location for p in self.photos if p.location is not None]

    @property
    def center(self) -> Optional[GeoPoint]:
        pts = self.gps_points
        return GeoPoint.centroid(pts) if pts else None

    @property
    def first_taken(self) -> Optional[datetime]:
        times = [p.taken_at for p in self.photos if p.taken_at]
        return min(times) if times else None

    @property
    def last_taken(self) -> Optional[datetime]:
        times = [p.taken_at for p in self.photos if p.taken_at]
        return max(times) if times else None

    def date_label(self) -> str:
        first, last = self.first_taken, self.last_taken
        if not first:
            return "undated"
        a, b = first.strftime("%Y-%m-%d"), last.strftime("%Y-%m-%d")
        return a if a == b else f"{a} to {b}"

    def folder_name(self) -> str:
        """A folder name that is valid on macOS and Windows."""
        if self.label:
            return self.label
        if self.is_no_location:
            return "No GPS location"
        c = self.center
        return f"Place {self.index:02d} - {self.date_label()} - {c.latitude:.5f}, {c.longitude:.5f}"

    def count(self, placement: Placement) -> int:
        return sum(1 for v in self.placements.values() if v is placement)


@dataclass
class SortPlan:
    """The full result of grouping: what goes where, before any file is touched."""

    groups: List[PhotoGroup]
    unreadable: List[Photo]
    radius_m: float
    sort_by: str = "place"

    @property
    def place_groups(self) -> List[PhotoGroup]:
        return [g for g in self.groups if not g.is_no_location]

    @property
    def no_location_group(self) -> Optional[PhotoGroup]:
        return next((g for g in self.groups if g.is_no_location), None)

    @property
    def photo_count(self) -> int:
        return sum(len(g.photos) for g in self.groups)

    def item_count_text(self) -> str:
        """'28 photos', or '28 photos and 3 videos' when there are videos."""
        return count_items(p for g in self.groups for p in g.photos)

    def summary(self) -> str:
        """One line for the status bar, e.g. '29 photos in 6 places, 6 placed by time'."""
        nl = self.no_location_group
        if self.sort_by != "place":
            n = len(self.place_groups)
            parts = [f"{self.item_count_text()} in {n} folder{'' if n == 1 else 's'}"]
            estimated = sum(g.count(Placement.ESTIMATED) for g in self.groups)
            if estimated:
                parts.append(f"{estimated} dated from file (estimated)")
            if nl:
                parts.append(f"{len(nl.photos)} in “{nl.folder_name()}”")
            if self.unreadable:
                parts.append(f"{len(self.unreadable)} unreadable")
            return ", ".join(parts)
        matched = sum(g.count(Placement.TIME_MATCH) for g in self.groups)
        n = len(self.place_groups)
        parts = [f"{self.item_count_text()} in {n} place{'' if n == 1 else 's'}"]
        if matched:
            parts.append(f"{matched} placed by time")
        if nl:
            parts.append(f"{len(nl.photos)} with no location")
        if self.unreadable:
            parts.append(f"{len(self.unreadable)} unreadable")
        return ", ".join(parts)
