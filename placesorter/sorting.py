"""Grouping photos by a metadata value: date, holiday, camera, file type, orientation, size or colour.

GPS place grouping lives in :mod:`clustering`; this module covers every other
"Sort by" choice. Each choice is a :class:`SortKey` that turns a photo into a
folder label, or ``None`` when the photo doesn't have that information. Those
photos go to one "Unknown ..." folder, listed last.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Any, Dict, Optional, Sequence, Tuple

from .colors import COLOR_NAMES
from .models import Photo, PhotoGroup, Placement, SortPlan
from .occasions import DEFAULT_COUNTRY, HolidayCalendar, Occasion

KeyResult = Tuple[str, Any, Placement]  # (folder label, ordering value, how it was placed)


class SortBy(Enum):
    """The choices in the 'Sort into folders by' menu."""

    PLACE = "place"
    MEDIA = "media"
    DATE = "date"
    OCCASION = "occasion"
    CAMERA = "camera"
    FILE_TYPE = "type"
    ORIENTATION = "orientation"
    SIZE = "size"
    COLOR = "color"

    @property
    def label(self) -> str:
        return _SORT_LABELS[self]

    @classmethod
    def from_label(cls, label: str) -> "SortBy":
        return next(s for s in cls if s.label == label)


_SORT_LABELS = {
    SortBy.PLACE: "Place (GPS distance)",
    SortBy.MEDIA: "Photo or video",
    SortBy.DATE: "Date taken",
    SortBy.OCCASION: "Holiday or occasion",
    SortBy.CAMERA: "Camera / phone",
    SortBy.FILE_TYPE: "File type",
    SortBy.ORIENTATION: "Orientation",
    SortBy.SIZE: "Size (resolution)",
    SortBy.COLOR: "Main color",
}

DATE_GRANULARITIES = ("day", "month", "year")


class SortKey(ABC):
    """Turns a photo into the name of its folder for one kind of sort."""

    unknown_label: str = "Unknown"
    chronological: bool = False  # order folders by value (dates) instead of by size

    @abstractmethod
    def key(self, photo: Photo) -> Optional[KeyResult]:
        """Return (label, order, placement), or None when the photo lacks the field."""


class MediaKey(SortKey):
    """A 'Photos' folder and a 'Videos' folder."""

    unknown_label = "Unknown media"  # never used: every file is one or the other
    chronological = True             # Photos first, then Videos

    def key(self, photo: Photo) -> Optional[KeyResult]:
        return ("Videos", 1, Placement.METADATA) if photo.is_video else ("Photos", 0, Placement.METADATA)


class DateKey(SortKey):
    """One folder per day, month or year taken; optionally falls back to the file's date."""

    unknown_label = "Unknown date"
    chronological = True
    _FORMATS = {"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}

    def __init__(self, granularity: str = "day", use_file_date: bool = True) -> None:
        if granularity not in self._FORMATS:
            raise ValueError(f"granularity must be one of {DATE_GRANULARITIES}")
        self.fmt = self._FORMATS[granularity]
        self.use_file_date = use_file_date

    def key(self, photo: Photo) -> Optional[KeyResult]:
        when, how = photo.taken_at, Placement.METADATA
        if when is None and self.use_file_date and photo.modified_at:
            when, how = photo.modified_at, Placement.ESTIMATED
        if when is None:
            return None
        label = when.strftime(self.fmt)
        return label, label, how


class OccasionKey(SortKey):
    """One folder per holiday or personal occasion, per year: "Christmas Day 2025".

    Your own occasions (birthdays, anniversaries) win over a public holiday on
    the same day. With ``window_days=1`` a photo from the day before or after
    counts too (Christmas Eve, the night before a birthday), though a day that is
    an occasion itself always keeps its own. Dated photos on any other day go to
    "Other days"; only photos with no date at all are "Unknown date".
    """

    unknown_label = "Unknown date"
    chronological = True
    OTHER_DAYS = "Other days"

    def __init__(self, country: str = DEFAULT_COUNTRY, occasions: Sequence[Occasion] = (),
                 window_days: int = 0, use_file_date: bool = True) -> None:
        self.calendar = HolidayCalendar(country)
        self.occasions = list(occasions)
        self.window_days = max(0, int(window_days))
        self.use_file_date = use_file_date

    def occasion_on(self, d: date) -> Optional[Tuple[str, date]]:
        """(name, day) of the occasion nearest to ``d`` within the window, or None."""
        offsets = [0]
        for n in range(1, self.window_days + 1):
            offsets += [n, -n]  # the day after wins a tie: photos run late into the night
        for offset in offsets:
            day = d + timedelta(days=offset)
            mine = next((o.name for o in self.occasions if o.falls_on(day)), None)
            name = mine or self.calendar.name_on(day)
            if name:
                return name, day
        return None

    def key(self, photo: Photo) -> Optional[KeyResult]:
        when, how = photo.taken_at, Placement.METADATA
        if when is None and self.use_file_date and photo.modified_at:
            when, how = photo.modified_at, Placement.ESTIMATED
        if when is None:
            return None
        found = self.occasion_on(when.date())
        if found is None:
            return self.OTHER_DAYS, (date.max, ""), how
        name, day = found
        return f"{name} {day.year}", (day, name), how


class CameraKey(SortKey):
    """One folder per camera or phone model."""

    unknown_label = "Unknown camera"

    def key(self, photo: Photo) -> Optional[KeyResult]:
        cam = (photo.camera or "").strip()
        return (cam, cam.lower(), Placement.METADATA) if cam else None


class FileTypeKey(SortKey):
    """One folder per image format (JPEG, HEIC, PNG ...)."""

    unknown_label = "Unknown file type"

    def key(self, photo: Photo) -> Optional[KeyResult]:
        t = photo.file_type or photo.path.suffix.lstrip(".").upper()
        return (t, t, Placement.METADATA) if t else None


class OrientationKey(SortKey):
    """Landscape, Portrait or Square, as the photo is displayed."""

    unknown_label = "Unknown orientation"

    def key(self, photo: Photo) -> Optional[KeyResult]:
        w, h = photo.width, photo.height
        if not w or not h:
            return None
        if abs(w - h) <= 0.02 * max(w, h):
            label = "Square"
        else:
            label = "Landscape" if w > h else "Portrait"
        return label, label, Placement.METADATA


class SizeKey(SortKey):
    """Resolution buckets, from Small to Very large."""

    unknown_label = "Unknown size"
    chronological = True  # small to large reads better than by count
    BUCKETS = ((2.0, "Small (under 2 MP)"), (8.0, "Medium (2-8 MP)"),
               (20.0, "Large (8-20 MP)"), (float("inf"), "Very large (20+ MP)"))

    def key(self, photo: Photo) -> Optional[KeyResult]:
        if not photo.width or not photo.height:
            return None
        mp = photo.width * photo.height / 1_000_000
        for n, (limit, label) in enumerate(self.BUCKETS):
            if mp < limit:
                return label, n, Placement.METADATA
        return None  # pragma: no cover - last bucket is unbounded


class ColorKey(SortKey):
    """One folder per main colour (Red ... Pink, Brown, Black & white), in rainbow order.

    The colours are read separately and only when needed (see
    ``PhotoSortSession.ensure_colors``), because it means decoding every picture.
    """

    unknown_label = "Unknown color"
    chronological = True  # rainbow order

    def key(self, photo: Photo) -> Optional[KeyResult]:
        if not photo.color:
            return None
        return photo.color, COLOR_NAMES.index(photo.color), Placement.METADATA


def make_key(sort_by: SortBy, date_granularity: str = "day", use_file_date: bool = True, *,
             country: str = DEFAULT_COUNTRY, occasions: Sequence[Occasion] = (),
             occasion_window_days: int = 0) -> SortKey:
    """The :class:`SortKey` for a non-place sort."""
    if sort_by is SortBy.DATE:
        return DateKey(date_granularity, use_file_date)
    if sort_by is SortBy.OCCASION:
        return OccasionKey(country, occasions, occasion_window_days, use_file_date)
    keys = {SortBy.MEDIA: MediaKey, SortBy.CAMERA: CameraKey, SortBy.FILE_TYPE: FileTypeKey,
            SortBy.ORIENTATION: OrientationKey, SortBy.SIZE: SizeKey, SortBy.COLOR: ColorKey}
    if sort_by not in keys:
        raise ValueError(f"no metadata key for {sort_by}")
    return keys[sort_by]()


class KeyGrouper:
    """Builds a :class:`SortPlan` with one folder per key value. Touches no files."""

    def __init__(self, key: SortKey, sort_by: str = "") -> None:
        self.key = key
        self.sort_by = sort_by or "metadata"

    def plan(self, photos: Sequence[Photo]) -> SortPlan:
        """One group per label; photos without the value go to the 'Unknown ...' group, last."""
        unreadable = [p for p in photos if p.error]
        buckets: Dict[str, PhotoGroup] = {}
        order: Dict[str, Any] = {}
        unknown = PhotoGroup(is_no_location=True, label=self.key.unknown_label)
        for p in photos:
            if p.error:
                continue
            k = self.key.key(p)
            if k is None:
                unknown.add(p, Placement.UNKNOWN)
                continue
            label, value, how = k
            if label not in buckets:
                buckets[label] = PhotoGroup(label=label)
                order[label] = value
            buckets[label].add(p, how)

        if self.key.chronological:
            groups = sorted(buckets.values(), key=lambda g: order[g.label])
        else:
            groups = sorted(buckets.values(), key=lambda g: (-len(g.photos), str(order[g.label])))
        far_future = datetime.max
        for n, g in enumerate(groups, 1):
            g.index = n
        if unknown.photos:
            groups.append(unknown)
        for g in groups:
            g.photos.sort(key=lambda p: (p.taken_at or far_future, p.name.lower()))
        return SortPlan(groups=groups, unreadable=unreadable, radius_m=0.0, sort_by=self.sort_by)


# ---------------------------------------------------------------- two levels

def _combined_placement(outer: Placement, inner: Placement) -> Placement:
    """How a file is placed when sorted by two things: the more telling of the two.

    "Read from metadata" says little, so a matched-by-time, estimated, no-GPS or
    unknown placement from either level wins, the outer level first.
    """
    for how in (outer, inner):
        if how is not Placement.METADATA:
            return how
    return Placement.METADATA


def nest_plans(outer: SortPlan, inner: SortPlan) -> SortPlan:
    """Sort by two things: split each of ``outer``'s folders by ``inner``'s folders.

    Both plans were made from all the files, so the inner folders mean the same
    thing everywhere: "Photos/Place 03" and "Videos/Place 03" are the same place,
    and a video without GPS can still join a place through a photo taken at
    the same time. Inside each outer folder, subfolders keep the inner plan's
    order (for places: first visited first, "No GPS location" last), and only
    those that receive files are created.
    """
    inner_of = {}  # path -> (inner group, how the inner sort placed it)
    for g2 in inner.groups:
        for p in g2.photos:
            inner_of[p.path] = (g2, g2.placements[p.path])
    rank = {id(g2): n for n, g2 in enumerate(inner.groups)}

    for g1 in outer.groups:
        children: Dict[int, PhotoGroup] = {}
        for p in g1.photos:  # already in time order
            g2, how2 = inner_of[p.path]
            child = children.get(id(g2))
            if child is None:
                child = children[id(g2)] = PhotoGroup(
                    label=g2.folder_name(), is_no_location=g2.is_no_location,
                    index=g2.index, max_spread_m=g2.max_spread_m,
                    place_center=g2.center if inner.sort_by == "place" else None)
            child.add(p, _combined_placement(g1.placements[p.path], how2))
        g1.children = [children[k] for k in sorted(children, key=rank.__getitem__)]
    outer.then_by = inner.sort_by
    if inner.sort_by == "place":  # keep the grouping distance, whichever level used it
        outer.radius_m = inner.radius_m
    return outer
