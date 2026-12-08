# Photo Place Sorter

Groups photos into one folder per place, using the GPS position stored in each
photo. It works completely offline: no map service, no place names, just the
distance between where photos were taken.

## What it does

- Reads GPS and capture time from JPEG, HEIC (iPhone), PNG, TIFF and WebP files.
- Puts photos taken within a chosen distance of each other into the same group.
  A chain of nearby photos stays together, so walking around a property or a
  site keeps it as one place.
- Photos without GPS (indoor shots, screenshots, a second camera) are placed
  with the GPS photo taken closest in time, within a window you choose
  (30 minutes by default). Anything left goes to a `No GPS location` folder.
- Shows a preview first. Moving the distance slider regroups instantly.
- Copies (default) or moves files. Never overwrites: name clashes become
  `IMG_0001 (2).jpg`. `.xmp` / `.aae` sidecar files travel with their photo.
- Writes `photo_locations.csv` (every photo, its folder, coordinates, time and
  how it was placed) and `photo_locations.geojson` (opens in QGIS, Google
  Earth, geojson.io) into the output folder.

Folders are named `Place 01 - 2026-11-03 - 41.88280, -87.62322`, numbered in
the order the places were first visited.

## Run it

```bash
cd ~/Desktop/PythonProject/PhotoPlaceSorter
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python run.py
```

Command line, without the window:

```bash
.venv/bin/python -m placesorter.cli "~/Pictures/Site visit" "~/Pictures/Sorted" --radius 50 --dry-run
```

## Build a double-clickable app

Mac: `./build_app.sh` makes `dist/Photo Place Sorter.app`.

Windows (in PowerShell, from this folder):

```powershell
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt pyinstaller pyinstaller-hooks-contrib
.venv\Scripts\pyinstaller --noconfirm --windowed --name "Photo Place Sorter" --collect-all pillow_heif run.py
```

## Code layout

| File | Class(es) | Job |
|---|---|---|
| `placesorter/models.py` | `GeoPoint`, `Photo`, `PhotoGroup`, `SortPlan` | data, haversine distance, folder names |
| `placesorter/exif_reader.py` | `ExifReader`, `PhotoScanner` | read GPS/time, find image files |
| `placesorter/clustering.py` | `DistanceClusterer`, `TimeMatchPolicy`, `KeepSeparatePolicy`, `PhotoGrouper` | group by distance, place no-GPS photos |
| `placesorter/organizer.py` | `FileOrganizer` | copy/move files, write CSV + GeoJSON |
| `placesorter/service.py` | `PhotoSortSession`, `SortSettings` | ties it together for the UI and CLI |
| `placesorter/gui.py` | `PlaceSorterApp` | the Tkinter window |

Tests: `.venv/bin/pip install pytest && .venv/bin/python -m pytest -q tests`
