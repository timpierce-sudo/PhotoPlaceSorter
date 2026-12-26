"""One object the UI and the command line both drive.

Scanning (slow, reads every file) is kept separate from grouping (fast), so the
distance can be changed and re-previewed instantly without re-reading photos.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Union

from .colors import photo_color
from .clustering import DistanceClusterer, KeepSeparatePolicy, PhotoGrouper, TimeMatchPolicy
from .exif_reader import PhotoScanner
from .models import Photo, SortPlan
from .occasions import DEFAULT_COUNTRY, Occasion
from .organizer import FileOrganizer, SortResult, TransferMode
from .sorting import KeyGrouper, SortBy, make_key, nest_plans


@dataclass
class SortSettings:
    """Every choice that affects grouping or sorting, with the app's defaults."""

    radius_m: float = 100.0
    match_no_gps_by_time: bool = True
    time_window_min: float = 30.0
    recursive: bool = True
    mode: TransferMode = TransferMode.COPY
    sort_by: SortBy = SortBy.PLACE
    then_by: Optional[SortBy] = None  # sort by two things: folders by sort_by, subfolders by this
    date_granularity: str = "day"   # day, month or year (Date sort only)
    use_file_date: bool = True      # Date sort: fall back to the file's modified date
    country: str = DEFAULT_COUNTRY  # Holiday sort: whose public holidays
    occasions: List[Occasion] = field(default_factory=list)  # Holiday sort: your own days
    occasion_window_days: int = 0   # Holiday sort: also count this many days either side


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

    def needs_colors(self, settings: SortSettings) -> bool:
        """True when a colour sort is chosen and some files' colours haven't been read yet."""
        if SortBy.COLOR not in (settings.sort_by, settings.then_by):
            return False
        return any(p.color is None and not p.error for p in self.photos)

    def ensure_colors(self, progress: Optional[Callable[[int, int], None]] = None,
                      cancelled: Optional[Callable[[], bool]] = None) -> int:
        """Read the main colour of every file that doesn't have one yet. Returns how many were read.

        Slower than grouping (each picture is decoded, though at a small size),
        so it runs only for colour sorts, a few files at a time, and only once
        per file: later regrouping is instant. Files that can't be read get ""
        so they aren't tried again; they go to "Unknown color".
        """
        todo = [p for p in self.photos if p.color is None and not p.error]
        if not todo:
            return 0
        done = 0
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
            futures = {pool.submit(photo_color, p.path): p for p in todo}
            try:
                for future, photo in futures.items():
                    if cancelled and cancelled():
                        break
                    photo.color = future.result() or ""
                    done += 1
                    if progress:
                        progress(done, len(todo))
            finally:
                for future in futures:
                    future.cancel()  # don't start the rest after a cancel
        return done

    def build_plan(self, settings: SortSettings) -> SortPlan:
        """Group the scanned photos with ``settings``. Fast; touches no files.

        With ``then_by`` set (and different from ``sort_by``), each folder gets
        subfolders: both sorts run over all the files, then are crossed.
        """
        plan = self._plan_by(settings.sort_by, settings)
        if settings.then_by is not None and settings.then_by is not settings.sort_by:
            plan = nest_plans(plan, self._plan_by(settings.then_by, settings))
        self.plan = plan
        return plan

    def _plan_by(self, sort_by: SortBy, settings: SortSettings) -> SortPlan:
        """One level of grouping, by place or by a metadata value."""
        if sort_by is not SortBy.PLACE:
            key = make_key(sort_by, settings.date_granularity, settings.use_file_date,
                           country=settings.country, occasions=settings.occasions,
                           occasion_window_days=settings.occasion_window_days)
            return KeyGrouper(key, sort_by.value).plan(self.photos)
        policy = (TimeMatchPolicy(timedelta(minutes=settings.time_window_min))
                  if settings.match_no_gps_by_time else KeepSeparatePolicy())
        return PhotoGrouper(DistanceClusterer(settings.radius_m), policy).plan(self.photos)

    def apply(self, output: Path, settings: SortSettings,
              progress: Optional[Callable[[int, int], None]] = None,
              cancelled: Optional[Callable[[], bool]] = None) -> SortResult:
        if self.plan is None:
            self.build_plan(settings)
        return FileOrganizer(settings.mode).apply(self.plan, output, progress, cancelled)
