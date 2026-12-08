"""One object the UI and the command line both drive.

Scanning (slow, reads every file) is kept separate from grouping (fast), so the
distance can be changed and re-previewed instantly without re-reading photos.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Callable, List, Optional

from .clustering import DistanceClusterer, KeepSeparatePolicy, PhotoGrouper, TimeMatchPolicy
from .exif_reader import PhotoScanner
from .models import Photo, SortPlan
from .organizer import FileOrganizer, SortResult, TransferMode


@dataclass
class SortSettings:
    radius_m: float = 100.0
    match_no_gps_by_time: bool = True
    time_window_min: float = 30.0
    recursive: bool = True
    mode: TransferMode = TransferMode.COPY


class PhotoSortSession:
    def __init__(self, scanner: Optional[PhotoScanner] = None) -> None:
        self.scanner = scanner or PhotoScanner()
        self.source: Optional[Path] = None
        self.photos: List[Photo] = []
        self.plan: Optional[SortPlan] = None

    def scan(self, source: Path, settings: SortSettings, exclude: Optional[Path] = None,
             progress: Optional[Callable[[int, int], None]] = None,
             cancelled: Optional[Callable[[], bool]] = None) -> List[Photo]:
        self.source = Path(source)
        self.photos = list(self.scanner.scan(self.source, settings.recursive, exclude,
                                             progress, cancelled))
        self.plan = None
        return self.photos

    def build_plan(self, settings: SortSettings) -> SortPlan:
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
