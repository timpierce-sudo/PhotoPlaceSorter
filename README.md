# Photo Place Sorter

Groups photos into one folder per place, using the GPS position stored in each
photo. It works completely offline: no map service, no place names, just the
distance between where photos were taken.

## What it does

- Reads GPS and capture time from JPEG, HEIC (iPhone), PNG, TIFF and WebP files.
- Sort a whole folder (**Choose folder…**) or just the photos you pick
  (**Choose files…**, hold ⌘ or Shift to select several).
- Puts photos taken within a chosen distance of each other into the same group.
  A chain of nearby photos stays together, so walking around a property or a
  site keeps it as one place.
- Photos without GPS (indoor shots, screenshots, a second camera) are placed
  with the GPS photo taken closest in time, within a window you choose
  (30 minutes by default). Anything left goes to a `No GPS location` folder.
- Shows a preview first. Moving the distance slider regroups instantly.
- Click a photo in the preview to see it large with its date, location,
  camera and size; click a folder to see thumbnails of what will go in it.
  Double-click a photo (or press **Open photo**) to open it.
- Copies (default) or moves files. Never overwrites: name clashes become
  `IMG_0001 (2).jpg`. `.xmp` / `.aae` sidecar files travel with their photo.
- Writes `photo_locations.csv` (every photo, its folder, coordinates, time and
  how it was placed) and `photo_locations.geojson` (opens in QGIS, Google
  Earth, geojson.io) into the output folder.

Folders are named `Place 01 - 2026-11-03 - 41.88280, -87.62322`, numbered in
the order the places were first visited.

## Sort by something other than place

The **Sort into folders by** menu (or `--sort-by` on the command line) picks
what the folders are made from. Changing it regroups the preview instantly.

| Choice | `--sort-by` | Folders | When a photo doesn't have it |
|---|---|---|---|
| Place (GPS distance) | `place` (default) | `Place 01 - …` | time match, then `No GPS location` |
| Date taken | `date` | `2026-06-02`, or `2026-06` / `2026` with `--date-by month\|year` | the file's modified date is used and marked *estimated*; with `--no-file-date` (or the checkbox off) it goes to `Unknown date` |
| Camera / phone | `camera` | `Apple iPhone 15 Pro` | `Unknown camera` |
| File type | `type` | `JPEG`, `HEIC`, `PNG` … | read from the file itself, so it always works |
| Orientation | `orientation` | `Landscape`, `Portrait`, `Square` | read from the image (EXIF rotation respected) |
| Image size | `size` | `Small (under 2 MP)` … `Very large (20+ MP)` | read from the image |

The date comes from EXIF DateTimeOriginal, then DateTimeDigitized, then
DateTime. Estimated photos show in orange in the preview, and
`photo_locations.csv` has a `date_source` column (`exif` or `file modified`).

```bash
.venv/bin/python -m placesorter.cli "~/Pictures/Trip" "~/Pictures/By month" --sort-by date --date-by month --dry-run
```

## Run it

```bash
cd ~/Desktop/PythonProject/PhotoPlaceSorter
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python run.py
```

Command line, without the window. Give one or more folders and/or photo
files, then the output folder last:

```bash
.venv/bin/python -m placesorter.cli "~/Pictures/Site visit" "~/Pictures/Sorted" --radius 50 --dry-run
.venv/bin/python -m placesorter.cli ~/Pictures/IMG_0012.HEIC ~/Pictures/IMG_0013.HEIC ~/Desktop/More "~/Pictures/Sorted"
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
| `placesorter/sorting.py` | `SortBy`, `DateKey`, `CameraKey`, `FileTypeKey`, `OrientationKey`, `SizeKey`, `KeyGrouper` | group by date, camera, type, orientation or size |
| `placesorter/organizer.py` | `FileOrganizer` | copy/move files, write CSV + GeoJSON |
| `placesorter/service.py` | `PhotoSortSession`, `SortSettings` | ties it together for the UI and CLI |
| `placesorter/thumbnails.py` | `ThumbnailLoader`, `ThumbnailCache` | preview images, made in the background |
| `placesorter/gui.py` | `PlaceSorterApp`, `PreviewPanel` | the Tkinter window |
| `placesorter/theme.py` | `apply`, `card` | the light look: colours, fonts, drawn checkboxes and slider |

Tests: `.venv/bin/pip install pytest && .venv/bin/python -m pytest -q tests`
