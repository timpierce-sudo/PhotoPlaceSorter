"""Copies or moves photos and videos into one folder per group and writes a manifest.

The organizer only carries out a finished :class:`SortPlan`; it never decides
where a photo belongs. It never overwrites anything: a photo whose name is
already taken in the destination gets " (2)", " (3)" ... added, and so do the
manifest files when an earlier sort left some in the same output folder.
"""
from __future__ import annotations

import csv
import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .models import Photo, PhotoGroup, Placement, SortPlan

MANIFEST_CSV = "photo_locations.csv"
MANIFEST_GEOJSON = "photo_locations.geojson"
SIDECAR_EXTENSIONS = (".xmp", ".aae")  # edit/metadata files that belong with a photo


class TransferMode(Enum):
    COPY = "copy"  # originals stay where they are
    MOVE = "move"  # originals are moved into the sorted folders


@dataclass
class SortResult:
    """What happened when a plan was carried out."""

    output_folder: Path
    copied: int = 0
    moved: int = 0
    errors: List[str] = field(default_factory=list)   # one line per photo that failed
    warnings: List[str] = field(default_factory=list)  # photo sorted, but a sidecar file wasn't
    cancelled: bool = False
    manifest: Optional[Path] = None  # the CSV written for this sort, if any photo was sorted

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
        """Copy or move every photo in ``plan`` into ``output_folder``.

        ``progress(done, total)`` is called after each photo; ``cancelled()`` is
        checked before each one. A cancelled sort still writes the manifest for
        the photos that were already handled.
        """
        output_folder = Path(output_folder)
        output_folder.mkdir(parents=True, exist_ok=True)
        result = SortResult(output_folder=output_folder)
        rows: List[dict] = []
        total, i = plan.photo_count, 0
        # One entry per folder that receives files: "Place 01 - ..." or, when
        # sorting by two things, ("Videos", "Place 01 - ...") for a subfolder.
        for names, group in plan.folders():
            folder = output_folder.joinpath(*(self._safe_name(n) for n in names))
            folder.mkdir(parents=True, exist_ok=True)
            label = "/".join(names)
            for photo in group.photos:
                if cancelled and cancelled():
                    result.cancelled = True
                    result.manifest = self._write_manifests(plan, output_folder, rows)
                    return result
                i += 1
                try:
                    dest = self._unique(folder / photo.name)
                    self._transfer(photo.path, dest)
                except Exception as exc:
                    result.errors.append(f"{photo.path}: {exc}")
                else:
                    # The photo itself made it, so count it and list it in the
                    # manifest even if one of its sidecar files fails below.
                    if self.mode is TransferMode.MOVE:
                        result.moved += 1
                    else:
                        result.copied += 1
                    rows.append(self._row(group, photo, dest, output_folder, label))
                    if self.include_sidecars:
                        try:
                            self._transfer_sidecars(photo.path, dest)
                        except Exception as exc:
                            result.warnings.append(f"{photo.path} (sidecar file): {exc}")
                if progress:
                    progress(i, total)
        result.manifest = self._write_manifests(plan, output_folder, rows)
        return result

    # ---- file helpers ----

    def _transfer(self, src: Path, dest: Path) -> None:
        if self.mode is TransferMode.MOVE:
            shutil.move(str(src), str(dest))
        else:
            shutil.copy2(src, dest)  # keeps file dates

    def _transfer_sidecars(self, src: Path, dest: Path) -> None:
        """Bring along IMG_1.xmp / IMG_1.XMP / IMG_1.jpg.xmp (and .aae) next to ``src``."""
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
        """``path`` itself if it is free, otherwise 'name (2).ext', 'name (3).ext', ..."""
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
        """Make a folder name valid on macOS, Windows and Linux.

        Folder names come from photo metadata (a camera model can contain '/'),
        so characters that are not allowed in file names become '_'.
        """
        bad = '<>:"/\\|?*'
        cleaned = "".join("_" if ch in bad or ord(ch) < 32 else ch for ch in name)
        return cleaned.strip(" .") or "Photos"

    # ---- manifests ----

    @staticmethod
    def _row(group: PhotoGroup, photo: Photo, dest: Path, output_folder: Path, label: str) -> dict:
        """One line of the CSV manifest: where a photo or video went and why."""
        loc = photo.location
        center = group.center
        how = group.placements[photo.path]
        if photo.date_source:            # "exif" for photos, "metadata" for videos
            date_source = photo.date_source
        elif how is Placement.ESTIMATED:
            date_source = "file modified"
        else:
            date_source = ""
        return {
            "file": dest.name,
            "folder": dest.parent.relative_to(output_folder).as_posix(),  # "Videos/Place 01 - ..."
            "original_path": str(photo.path),
            "latitude": f"{loc.latitude:.7f}" if loc else "",
            "longitude": f"{loc.longitude:.7f}" if loc else "",
            "taken_at": photo.taken_at.isoformat(sep=" ") if photo.taken_at else "",
            "camera": photo.camera,
            "placed_by": how.value,
            "group": label,
            "kind": photo.kind,
            "file_type": photo.file_type,
            "width": photo.width or "",
            "height": photo.height or "",
            "duration_s": f"{photo.duration:.1f}" if photo.duration is not None else "",
            "date_source": date_source,
            "place_center_lat": f"{center.latitude:.7f}" if center else "",
            "place_center_lon": f"{center.longitude:.7f}" if center else "",
        }

    @staticmethod
    def _manifest_paths(output_folder: Path) -> Tuple[Path, Path]:
        """Free names for the CSV and GeoJSON pair, numbered together.

        Sorting into the same output folder twice keeps the first sort's record:
        the second one becomes 'photo_locations (2).csv' / '.geojson'.
        """
        csv_path, geo_path = output_folder / MANIFEST_CSV, output_folder / MANIFEST_GEOJSON
        n = 2
        while csv_path.exists() or geo_path.exists():
            csv_path = output_folder / f"{Path(MANIFEST_CSV).stem} ({n}).csv"
            geo_path = output_folder / f"{Path(MANIFEST_GEOJSON).stem} ({n}).geojson"
            n += 1
        return csv_path, geo_path

    def _write_manifests(self, plan: SortPlan, output_folder: Path,
                         rows: List[dict]) -> Optional[Path]:
        """Write the CSV and GeoJSON for the photos in ``rows``; returns the CSV path.

        Nothing is written when no photo was sorted (for example, cancelled
        before the first one), so an empty run leaves no clutter behind.
        """
        if not rows:
            return None
        csv_path, geo_path = self._manifest_paths(output_folder)
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

        # GeoJSON holds only photos with their own GPS position, for map apps.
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
        if plan.then_by:
            props["then_by"] = plan.then_by
        if "place" in (plan.sort_by, plan.then_by):
            props["radius_m"] = plan.radius_m
        geo = {"type": "FeatureCollection", "features": features, "properties": props}
        with open(geo_path, "w", encoding="utf-8") as f:
            json.dump(geo, f, indent=1)
        return csv_path
