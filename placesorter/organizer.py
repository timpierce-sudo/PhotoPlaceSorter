"""Copies or moves photos into one folder per place and writes a manifest."""
from __future__ import annotations

import csv
import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable, List, Optional

from .models import PhotoGroup, Placement, SortPlan

MANIFEST_CSV = "photo_locations.csv"
MANIFEST_GEOJSON = "photo_locations.geojson"
SIDECAR_EXTENSIONS = (".xmp", ".aae")  # edit/metadata files that belong with a photo


class TransferMode(Enum):
    COPY = "copy"
    MOVE = "move"


@dataclass
class SortResult:
    output_folder: Path
    copied: int = 0
    moved: int = 0
    errors: List[str] = field(default_factory=list)
    cancelled: bool = False

    @property
    def done(self) -> int:
        return self.copied + self.moved


class FileOrganizer:
    """Carries out a :class:`SortPlan`. Never overwrites an existing file."""

    def __init__(self, mode: TransferMode = TransferMode.COPY, include_sidecars: bool = True):
        self.mode = mode
        self.include_sidecars = include_sidecars

    def apply(self, plan: SortPlan, output_folder: Path,
              progress: Optional[Callable[[int, int], None]] = None,
              cancelled: Optional[Callable[[], bool]] = None) -> SortResult:
        output_folder = Path(output_folder)
        output_folder.mkdir(parents=True, exist_ok=True)
        result = SortResult(output_folder=output_folder)
        rows = []
        total, i = plan.photo_count, 0
        for group in plan.groups:
            folder = output_folder / self._safe_name(group.folder_name())
            folder.mkdir(exist_ok=True)
            for photo in group.photos:
                if cancelled and cancelled():
                    result.cancelled = True
                    self._write_manifests(plan, output_folder, rows)
                    return result
                i += 1
                try:
                    dest = self._unique(folder / photo.name)
                    self._transfer(photo.path, dest)
                    if self.mode is TransferMode.MOVE:
                        result.moved += 1
                    else:
                        result.copied += 1
                    if self.include_sidecars:
                        self._transfer_sidecars(photo.path, dest)
                    rows.append(self._row(group, photo, dest))
                except Exception as exc:
                    result.errors.append(f"{photo.path}: {exc}")
                if progress:
                    progress(i, total)
        self._write_manifests(plan, output_folder, rows)
        return result

    # ---- file helpers ----

    def _transfer(self, src: Path, dest: Path) -> None:
        if self.mode is TransferMode.MOVE:
            shutil.move(str(src), str(dest))
        else:
            shutil.copy2(src, dest)  # keeps file dates

    def _transfer_sidecars(self, src: Path, dest: Path) -> None:
        for ext in SIDECAR_EXTENSIONS:
            for candidate in (src.with_suffix(ext), src.with_suffix(ext.upper()),
                              src.with_name(src.name + ext)):
                if candidate.exists() and candidate != src:
                    if candidate.name.startswith(src.name):  # IMG_1.jpg.xmp
                        target = dest.with_name(dest.name + candidate.name[len(src.name):])
                    else:                                       # IMG_1.xmp
                        target = dest.with_suffix(candidate.suffix)
                    if not target.exists():
                        self._transfer(candidate, target)

    @staticmethod
    def _unique(path: Path) -> Path:
        if not path.exists():
            return path
        n = 2
        while True:
            candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
            if not candidate.exists():
                return candidate
            n += 1

    @staticmethod
    def _safe_name(name: str) -> str:
        bad = '<>:"/\\|?*'
        cleaned = "".join("_" if ch in bad or ord(ch) < 32 else ch for ch in name)
        return cleaned.strip(" .") or "Photos"

    # ---- manifests ----

    @staticmethod
    def _row(group: PhotoGroup, photo, dest: Path) -> dict:
        loc = photo.location
        center = group.center
        return {
            "file": dest.name,
            "folder": dest.parent.name,
            "original_path": str(photo.path),
            "latitude": f"{loc.latitude:.7f}" if loc else "",
            "longitude": f"{loc.longitude:.7f}" if loc else "",
            "taken_at": photo.taken_at.isoformat(sep=" ") if photo.taken_at else "",
            "camera": photo.camera,
            "placed_by": group.placements[photo.path].value,
            "group": group.folder_name(),
            "file_type": photo.file_type,
            "width": photo.width or "",
            "height": photo.height or "",
            "date_source": ("exif" if photo.date_source == "exif" else
                            "file modified" if group.placements[photo.path] is Placement.ESTIMATED else ""),
            "place_center_lat": f"{center.latitude:.7f}" if center else "",
            "place_center_lon": f"{center.longitude:.7f}" if center else "",
        }

    def _write_manifests(self, plan: SortPlan, output_folder: Path, rows: List[dict]) -> None:
        if rows:
            with open(output_folder / MANIFEST_CSV, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
        features = []
        for r in rows:
            if r["latitude"]:
                features.append({
                    "type": "Feature",
                    "geometry": {"type": "Point",
                                 "coordinates": [float(r["longitude"]), float(r["latitude"])]},
                    "properties": {k: r[k] for k in ("file", "folder", "taken_at", "camera")},
                })
        props = {"sort_by": plan.sort_by, "created": datetime.now().isoformat(timespec="seconds")}
        if plan.sort_by == "place":
            props["radius_m"] = plan.radius_m
        geo = {"type": "FeatureCollection", "features": features, "properties": props}
        with open(output_folder / MANIFEST_GEOJSON, "w", encoding="utf-8") as f:
            json.dump(geo, f, indent=1)
