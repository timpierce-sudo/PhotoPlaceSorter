"""Command-line use:  python -m placesorter.cli SOURCE OUTPUT [--radius 100] [--move]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .organizer import TransferMode
from .service import PhotoSortSession, SortSettings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Group photos into folders by GPS distance (offline).")
    ap.add_argument("source", type=Path, help="folder with photos")
    ap.add_argument("output", type=Path, help="folder to create the place folders in")
    ap.add_argument("--radius", type=float, default=100.0, help="metres; photos this close are grouped (default 100)")
    ap.add_argument("--no-time-match", action="store_true", help="always put photos without GPS in 'No GPS location'")
    ap.add_argument("--time-window", type=float, default=30.0, help="minutes for matching no-GPS photos by time (default 30)")
    ap.add_argument("--no-subfolders", action="store_true", help="don't look inside subfolders")
    ap.add_argument("--move", action="store_true", help="move files instead of copying them")
    ap.add_argument("--dry-run", action="store_true", help="only show the plan")
    a = ap.parse_args(argv)

    if not a.source.is_dir():
        ap.error(f"not a folder: {a.source}")
    settings = SortSettings(radius_m=a.radius, match_no_gps_by_time=not a.no_time_match,
                            time_window_min=a.time_window, recursive=not a.no_subfolders,
                            mode=TransferMode.MOVE if a.move else TransferMode.COPY)
    session = PhotoSortSession()
    session.scan(a.source, settings, exclude=a.output)
    plan = session.build_plan(settings)
    for g in plan.groups:
        print(f"{g.folder_name()}  ({len(g.photos)} photos)")
    for p in plan.unreadable:
        print(f"  skipped (unreadable): {p.path}")
    print(plan.summary())
    if a.dry_run:
        return 0
    result = session.apply(a.output, settings)
    print(f"{'Moved' if a.move else 'Copied'} {result.done} files to {result.output_folder}")
    for e in result.errors:
        print("  error:", e, file=sys.stderr)
    return 1 if result.errors else 0


if __name__ == "__main__":
    sys.exit(main())
