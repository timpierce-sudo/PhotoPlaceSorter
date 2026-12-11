"""One object the UI and the command line both drive.

Scanning (slow, reads every file) is kept separate from grouping (fast), so the
distance can be changed and re-previewed instantly without re-reading photos.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Union

from .clustering import DistanceClusterer, KeepSeparatePolicy, PhotoGrouper, TimeMatchPolicy
from .exif_reader import PhotoScanner
from .models import Photo, SortPlan
from .organizer import FileOrganizer, SortResult, TransferMode
from .sorting import KeyGrouper, SortBy, make_key


@dataclass
class SortSettings:
    """Every choice that affects grouping or sorting, with the app's defaults."""

    radius_m: float = 100.0
    match_no_gps_by_time: bool = True
    time_window_min: float = 30.0
    recursive: bool = True
    mode: TransferMode = TransferMode.COPY
    sort_by: SortBy = SortBy.PLACE
    date_granularity: str = "day"   # day, month or year (Date sort only)
    use_file_date: bool = True      # Date sort: fall back to the file's modified date


class PhotoSortSession:
    """Holds the scanned photos and the current plan between steps."""

    def __init__(self, scanner: Optional[PhotoScanner] = None) -> None:
        self.scanner = scanner or PhotoScanner()
        self.sources: List[Path] = []
        self.photos: List[Photo] = []
        self.plan: Optional[SortPlan] = None

    def scan(self, sources: Union[Path, Sequence[Path]], settings: SortSettings,
             exclude: Optional[Path] = None,
             progress: Optional[Callable[[int, int], None]] = None,
             cancelled: Optional[Callable[[], bool]] = None) -> List[Photo]:
        """Read photos from a folder, a file, or any list of folders and files."""
        if isinstance(sources, (str, Path)):
            sources = [sources]
        self.sources = [Path(s) for s in sources]
        self.photos = list(self.scanner.scan(self.sources, settings.recursive, exclude,
                                             progress, cancelled))
        self.plan = None
        return self.photos

    def build_plan(self, settings: SortSettings) -> SortPlan:
        """Group the scanned photos with ``settings``. Fast; touches no files."""
        if settings.sort_by is not SortBy.PLACE:
            key = make_key(settings.sort_by, settings.date_granularity, settings.use_file_date)
            self.plan = KeyGrouper(key, settings.sort_by.value).plan(self.photos)
            return self.plan
        policy = (TimeMatchPolicy(timedelta(minutes=settings.time_window_min))
                  if settings.match_no_gps_by_time else KeepSeparatePolicy())
        grouper = PhotoGrouper(DistanceClusterer(settings.radius_m), policy)
        self.plan = grouper.plan(self.photos)
        return self.plan

    def apply(self, output: Path, settings: SortSettings,
              progress: Optional[Callable[[int, int], None]] = None,
              cancelled: Optional[Callable[[], bool]] = None) -> SortResult:
        if self.plan is None:
            self.build_plan(settings)
        return FileOrganizer(settings.mode).apply(self.plan, output, progress, cancelled)
