"""Command-line use:  python -m placesorter.cli SOURCE [SOURCE ...] OUTPUT [--sort-by date] [--move]

Sorting by holiday or occasion uses the country and occasions saved in the app,
unless ``--country`` or ``--occasions FILE.json`` is given.

Prints the plan (one line per folder), then copies or moves the photos unless
``--dry-run`` is given. Exit code 0 on success, 1 if any photo failed, 2 for
bad arguments.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .models import count_items
from .occasions import (HOLIDAYS_SUPPORTED, country_choices, guess_country, load_occasions,
                        load_occasions_file, load_settings)
from .organizer import TransferMode
from .service import PhotoSortSession, SortSettings
from .sorting import DATE_GRANULARITIES, SortBy


def _build_parser() -> argparse.ArgumentParser:
    """All the command-line options, with their help text."""
    ap = argparse.ArgumentParser(description="Group photos and videos into folders by place, date, camera "
                                             "and more (offline).")
    ap.add_argument("sources", type=Path, nargs="+", metavar="SOURCE",
                    help="folders and/or individual photo and video files to sort")
    ap.add_argument("output", type=Path, help="folder to create the sorted folders in")
    ap.add_argument("--sort-by", choices=[s.value for s in SortBy], default="place",
                    help="what to make folders by (default place = GPS distance)")
    ap.add_argument("--then-by", choices=[s.value for s in SortBy], default=None,
                    help="also make subfolders inside each folder, by this (e.g. --sort-by media --then-by place)")
    ap.add_argument("--date-by", choices=DATE_GRANULARITIES, default="day",
                    help="with --sort-by date: one folder per day, month or year (default day)")
    ap.add_argument("--no-file-date", action="store_true",
                    help="with --sort-by date: don't use the file's modified date for photos without one")
    ap.add_argument("--country", default=None, metavar="CODE",
                    help="with --sort-by occasion: whose public holidays, as a 2-letter code like US or GB "
                         "(default: the one chosen in the app, else your computer's region)")
    ap.add_argument("--occasions", type=Path, default=None, metavar="FILE.json",
                    help="with --sort-by occasion: birthdays and other days from this JSON file, e.g. "
                         '[{"name": "Mom\'s birthday", "month": 6, "day": 14}] '
                         "(default: the ones saved in the app)")
    ap.add_argument("--holiday-window", type=int, default=0, choices=range(0, 4), metavar="DAYS",
                    help="with --sort-by occasion: also count photos this many days before or after (0-3, default 0)")
    ap.add_argument("--radius", type=float, default=100.0, help="metres; photos this close are grouped (default 100)")
    ap.add_argument("--no-time-match", action="store_true", help="always put photos without GPS in 'No GPS location'")
    ap.add_argument("--time-window", type=float, default=30.0, help="minutes for matching no-GPS photos by time (default 30)")
    ap.add_argument("--no-subfolders", action="store_true", help="don't look inside subfolders")
    ap.add_argument("--move", action="store_true", help="move files instead of copying them")
    ap.add_argument("--dry-run", action="store_true", help="only show the plan")
    return ap


def main(argv=None) -> int:
    """Run the command line; returns the exit code."""
    ap = _build_parser()
    a = ap.parse_args(argv)

    # Check the arguments up front, so mistakes get a one-line message
    # instead of a traceback halfway through.
    missing = [str(s) for s in a.sources if not s.exists()]
    if missing:
        ap.error("not found: " + ", ".join(missing))
    if a.output.exists() and not a.output.is_dir():
        ap.error(f"output must be a folder, but this is a file: {a.output}")
    if not a.radius > 0:  # also rejects NaN
        ap.error("--radius must be more than 0 metres")
    if not a.time_window >= 0:
        ap.error("--time-window can't be negative")
    if a.then_by and a.then_by == a.sort_by:
        ap.error("--then-by must be different from --sort-by")
    saved = load_settings()
    country = (a.country or saved.get("country") or guess_country()).upper()
    if a.country and HOLIDAYS_SUPPORTED and country not in {c for c, _ in country_choices()}:
        ap.error(f"unknown --country {a.country}; use a 2-letter code such as US, GB or CA")
    try:
        occasions = load_occasions_file(a.occasions) if a.occasions else load_occasions()
    except ValueError as exc:
        ap.error(str(exc))

    settings = SortSettings(radius_m=a.radius, match_no_gps_by_time=not a.no_time_match,
                            time_window_min=a.time_window, recursive=not a.no_subfolders,
                            mode=TransferMode.MOVE if a.move else TransferMode.COPY,
                            sort_by=SortBy(a.sort_by),
                            then_by=SortBy(a.then_by) if a.then_by else None,
                            date_granularity=a.date_by,
                            use_file_date=not a.no_file_date,
                            country=country, occasions=occasions,
                            occasion_window_days=a.holiday_window)
    session = PhotoSortSession()
    session.scan(a.sources, settings, exclude=a.output)  # never re-sort an earlier output
    if session.needs_colors(settings):
        print("Reading colors…", file=sys.stderr)
        session.ensure_colors()
    plan = session.build_plan(settings)
    for g in plan.groups:
        print(f"{g.folder_name()}  ({count_items(g.photos)})")
        for child in g.children:  # sorting by two things: subfolders, indented
            print(f"    {child.folder_name()}  ({count_items(child.photos)})")
    for p in plan.unreadable:
        print(f"  skipped (unreadable): {p.path}  [{p.error}]")
    print(plan.summary())
    if a.dry_run:
        return 0

    result = session.apply(a.output, settings)
    print(f"{'Moved' if a.move else 'Copied'} {result.done} files to {result.output_folder}")
    if result.manifest:
        print(f"List of every photo: {result.manifest}")
    for w in result.warnings:
        print("  warning:", w, file=sys.stderr)
    for e in result.errors:
        print("  error:", e, file=sys.stderr)
    return 1 if result.errors else 0


if __name__ == "__main__":
    sys.exit(main())
