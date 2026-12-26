# Photo Place Sorter

Sort a pile of photos and videos into folders by **where** they were taken,
or by date, holiday or birthday, main color, camera, photo-or-video, file
type, orientation or size. It's a small desktop app for macOS, Windows and
Linux, and it works completely offline: no map service and no account, and
your files never leave your computer.

![Photo Place Sorter sorting a weekend of photos and videos by place, then into Photos and Videos folders with places inside, then by date](docs/images/demo.gif)

## Try it in a minute

> [!IMPORTANT]
> **You need a Python that includes Tkinter**, or the window won't open.
> Check first: `python3 -c "import tkinter"` should print nothing.
> If it prints `No module named '_tkinter'`:
> - **macOS:** install Python from [python.org](https://www.python.org/downloads/)
>   and use `/Library/Frameworks/Python.framework/Versions/3.13/bin/python3`
>   (or your version) in the `venv` step below, or with Homebrew run
>   `brew install python-tk`. Pythons from pyenv are often built without Tkinter.
> - **Linux:** install your distro's package, e.g. `sudo apt install python3-tk`.
> - **Windows:** the python.org installer includes it; keep "tcl/tk and IDLE" ticked.

```bash
git clone https://github.com/timpierce-sudo/PhotoPlaceSorter.git
cd PhotoPlaceSorter
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python run.py --demo
```

`--demo` opens the app on a made-up "weekend in Chicago": about 30 drawn
pictures and 3 short videos with realistic metadata. It includes iPhone photos
and videos with GPS, a camera without GPS, indoor shots with no GPS fix,
screenshots with no metadata, a black-and-white shot, a sunset and one
damaged file. Without `--demo`, press **Try demo photos** in the empty window.
Nothing is copied until you press **Sort photos into folders**.

On Windows use `py -m venv .venv` and `.venv\Scripts\python run.py --demo`.

## What it does

- **Groups photos by place, offline.** Photos taken within a distance you
  choose end up in the same folder. A chain of nearby photos stays together,
  so walking around a park or a property keeps it as one place. Drag the
  slider or press a preset (room, building, block, neighborhood, town) and the
  preview regroups instantly.
- **Copes with missing GPS.** A photo without GPS, such as one from a second
  camera, a shot indoors or a screenshot, joins the GPS photo taken closest
  in time, within a window you choose (30 minutes by default). Anything left
  over goes to `No GPS location`.
- **Sorts videos too.** MP4, MOV and M4V files are read like photos: when
  and where they were filmed (iPhone and Android GPS), the camera, the length
  and the resolution. They sort alongside your photos, and a video without
  GPS joins the photo taken closest in time, just like a photo would.
- **Sorts by other metadata too:** date taken (per day, month or year),
  camera or phone, photo or video, file type, orientation and size. See
  [Sort options](#sort-options).
- **Sorts by two things at once,** with folders inside folders: for example
  `Videos/Place 03` or `2026-06-13/Apple iPhone 15 Pro`.
- **Lets you look before anything moves.** Click a folder to see thumbnails
  of what will go in it. Click a photo to see it large, with its date,
  location, camera, size and why it was put there. Videos show a frame with
  a play button and their length. Double-click to open or play it.
- **Takes a folder or just the photos you pick.** Use **Choose folder…** or
  **Choose files…** (hold ⌘ or Shift to select several).
- **Is careful with your files.** It copies by default (or moves, if you
  choose), never overwrites anything (`IMG_0001 (2).jpg`), and keeps `.xmp`
  and `.aae` edit files with their photo.
- **Leaves a record.** `photo_locations.csv` lists every file, its folder,
  coordinates, date and how it was placed, and `photo_locations.geojson`
  opens in QGIS, Google Earth or geojson.io.
- Reads JPEG, HEIC (iPhone), PNG, TIFF and WebP photos, and MP4, MOV and M4V
  videos. Videos are read with [PyAV](https://pyav.basswood-io.com/), which
  brings its own copy of FFmpeg, so there is nothing else to install.

| Click a photo or video to see it and its details | Sort by two things: photo or video, then place |
|---|---|
| ![A video filmed upright on an iPhone, with a frame from it, its length, location and camera](docs/images/04-video.png) | ![Videos folder with place subfolders; a camera video without GPS placed by time](docs/images/06-photo-or-video-then-place.png) |

## Sort options

Pick one in **Sort into folders by** (or `--sort-by` on the command line).
To sort by two things, also pick one in **then by** (`--then-by`): see
[Sorting by two things](#sorting-by-two-things).

| Choice | `--sort-by` | Folders | Files missing that information |
|---|---|---|---|
| Place (GPS distance) | `place` (default) | `Place 01 - 2026-06-13 - 41.88277, -87.62256` | matched by time, otherwise `No GPS location` |
| Photo or video | `media` | `Photos`, `Videos` | always known |
| Date taken | `date` | `2026-06-13`, or `2026-06` / `2026` with `--date-by month\|year` | dated by the file's modified date and marked *estimated*; with that turned off (`--no-file-date`) they go to `Unknown date` |
| Holiday or occasion | `occasion` | `Christmas Day 2025`, `Mom's birthday 2026`; every other day goes to `Other days` | dated by the file's modified date like *Date taken*; no date at all: `Unknown date` |
| Camera / phone | `camera` | `Apple iPhone 15 Pro` | `Unknown camera` |
| File type | `type` | `JPEG`, `HEIC`, `PNG`, `MOV`, `MP4` … | always known, read from the file |
| Orientation | `orientation` | `Landscape`, `Portrait`, `Square` | always known; sideways photos and videos count the way they're shown |
| Size (resolution) | `size` | `Small (under 2 MP)` … `Very large (20+ MP)` | always known; a 1080p video is about 2 MP, 4K about 8 MP |
| Main color | `color` | `Red`, `Orange`, `Yellow`, `Green`, `Teal`, `Blue`, `Purple`, `Pink`, `Brown`, `Black & white` | always known, read from the picture; files that can't be decoded go to `Unknown color` |

Place folders are numbered in the order the places were first visited. The
date comes from EXIF DateTimeOriginal, then DateTimeDigitized, then DateTime.
In the preview, orange means estimated or matched by time, and red means the
information is missing.

### Main color

**Main color** looks at each picture (videos: a frame a tenth of the way in)
and files it by its strongest color. Nearly grey or black pixels count as
neutral, and a picture that's almost all neutral goes to `Black & white`.
Every other pixel votes for its color family, vivid and bright pixels a
little louder than pale ones, so the color covering most of the picture
usually wins: a beach photo with a big sky is `Blue`. Dark oranges and reds
count as `Brown`. Colors are read the first time you choose this sort, from a
small copy of each picture, several at a time, with a progress bar and
**Cancel**: a few seconds for a few hundred JPEGs, longer for large HEIC files
that have no built-in preview. They're kept, so changing other options stays
instant.

### Holidays, birthdays and other occasions

**Holiday or occasion** gives each holiday and special day its own folder,
one per year, in calendar order. Choose whose holidays under **Holidays for**.
It knows about 250 countries through the
[holidays](https://pypi.org/project/holidays/) package, including days that
move every year such as Easter, Mother's Day and Thanksgiving. Where a
country lists them, popular days that aren't days off count too (in the US:
Valentine's Day, Halloween, Christmas Eve and more).

Add your own days with **Birthdays & occasions…**: a name and a date that
repeats every year (a birthday) or happened once (a wedding). Yours come
before a public holiday on the same day, and a February 29 birthday is
celebrated on February 28 in other years. **Also count the day before and
after** catches the night-before photos, but a day that's an occasion
itself always keeps its own folder.

Your occasions, country and that choice are remembered in a small settings
file (`~/Library/Application Support/Photo Place Sorter/settings.json` on
macOS, `%APPDATA%\Photo Place Sorter\settings.json` on Windows,
`~/.config/photo-place-sorter/settings.json` on Linux). The command line uses
them too, or takes `--country GB`, `--occasions days.json` and
`--holiday-window 1`, where `days.json` looks like
`[{"name": "Mom's birthday", "month": 6, "day": 14}]` (add `"year": 2025`
for a one-time day).

### Sorting by two things

The first choice makes the folders and the second makes folders inside each
one. Photo or video, then place:

```
Sorted/
  Photos/
    Place 01 - 2026-06-13 - 41.88276, -87.62255/
    Place 02 - 2026-06-13 - 41.87955, -87.62348/
    No GPS location/
  Videos/
    Place 01 - 2026-06-13 - 41.88276, -87.62255/
    Place 05 - 2026-06-14 - 41.96364, -87.63857/
```

Each sort looks at all your files at once, so a place has the same number and
name in every folder: `Photos/Place 01` and `Videos/Place 01` are the same
spot. A video without GPS still joins a place through a photo taken at the
same time. Only subfolders that get files are made. Any two sorts work
together, such as place then date, or date then camera.

## Command line

The same sorting without the window. Give one or more folders and/or photo and
video files, then the output folder last:

```bash
.venv/bin/python -m placesorter.cli ~/Pictures/Trip ~/Pictures/Trip-sorted --radius 50 --dry-run
.venv/bin/python -m placesorter.cli ~/Pictures/Trip ~/Pictures/By-month --sort-by date --date-by month
.venv/bin/python -m placesorter.cli ~/Pictures/Trip ~/Pictures/Sorted --sort-by media --then-by place
.venv/bin/python -m placesorter.cli ~/Pictures/All ~/Pictures/Holidays --sort-by occasion --country US
.venv/bin/python -m placesorter.cli ~/Pictures/All ~/Pictures/By-color --sort-by color --then-by date
.venv/bin/python -m placesorter.cli IMG_0012.HEIC IMG_0013.HEIC ~/Desktop/More ~/Pictures/Sorted --move
```

`--dry-run` only prints the plan. Run with `--help` for every option.
`python -m placesorter.demo FOLDER` writes the demo photos to a folder of your
choice.

## Build a double-clickable app

Mac: `./build_app.sh` makes `dist/Photo Place Sorter.app`. On first launch,
right-click it and choose **Open**, because it isn't notarized by Apple.

### Windows, without installing Python

Download **PhotoPlaceSorter-Windows.zip** from the
[latest release](https://github.com/timpierce-sudo/PhotoPlaceSorter/releases/latest),
unzip it anywhere and double-click **Photo Place Sorter.exe** inside the
folder. Keep the `_internal` folder next to it; the app needs it.

> [!NOTE]
> The app isn't code-signed, so on first launch Windows may say
> **"Windows protected your PC"**. Click **More info**, then **Run anyway**.

The zip is built by [a GitHub Actions workflow](.github/workflows/windows.yml)
on GitHub's Windows machines for every version tag. It runs the tests, builds
the app, and starts the built app with `--self-test`, which loads the demo,
reads its videos, HEIC photos, holidays and colors, and fails the build if
anything is missing.

To build it yourself, in PowerShell from this folder:

```powershell
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt pyinstaller pyinstaller-hooks-contrib
.venv\Scripts\pyinstaller --noconfirm --windowed --name "Photo Place Sorter" --icon assets/icon.ico --collect-all pillow_heif --collect-all av --collect-all holidays run.py
```

The app is in `dist\Photo Place Sorter`. PyInstaller can't build a Windows
app on a Mac or Linux, which is why the workflow exists.

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests          # run the tests
.venv/bin/python tools/capture_demo.py       # macOS: redo the screenshots and GIF above
.venv/bin/python tools/make_icon.py          # redraw assets/icon.ico and icon.png
```

`tools/capture_demo.py` drives the app through the demo and captures only
its own window. macOS asks once for Screen Recording permission for your
terminal or editor.

| File | Class(es) | Job |
|---|---|---|
| `placesorter/models.py` | `GeoPoint`, `Photo`, `PhotoGroup`, `SortPlan` | data, haversine distance, folder names |
| `placesorter/exif_reader.py` | `ExifReader`, `PhotoScanner` | read GPS, date, camera and size from photos; find photo and video files |
| `placesorter/video_reader.py` | `VideoReader`, `video_frame` | read date, GPS, camera, size and length from videos; grab preview frames |
| `placesorter/clustering.py` | `DistanceClusterer`, `TimeMatchPolicy`, `KeepSeparatePolicy`, `PhotoGrouper` | group by distance, place no-GPS photos |
| `placesorter/sorting.py` | `SortBy`, `MediaKey`, `DateKey`, `OccasionKey`, `CameraKey`, `FileTypeKey`, `OrientationKey`, `SizeKey`, `ColorKey`, `KeyGrouper` | group by photo/video, date, holiday, camera, type, orientation, size or color |
| `placesorter/colors.py` | `dominant_color`, `photo_color` | a picture's main color |
| `placesorter/occasions.py` | `Occasion`, `HolidayCalendar`, `load_settings` | public holidays per country, your own occasions, the remembered settings file |
| `placesorter/organizer.py` | `FileOrganizer` | copy/move files, write CSV + GeoJSON |
| `placesorter/service.py` | `PhotoSortSession`, `SortSettings` | ties it together for the window and the command line |
| `placesorter/thumbnails.py` | `ThumbnailLoader`, `ThumbnailCache`, `add_play_badge` | preview images (and video frames), made in the background |
| `placesorter/gui.py` | `PlaceSorterApp`, `PreviewPanel`, `self_test` | the window, and the built app's self-check |
| `placesorter/icon.py` | `draw_icon`, `save_ico` | the app icon (a white pin on terracotta) |
| `placesorter/theme.py` | `apply`, `card` | the warm, soft look: colours, fonts, rounded cards, buttons and fields, drawn checkboxes and slider |
| `placesorter/demo.py` | `make_demo_library` | the made-up demo photos and videos |
| `placesorter/cli.py` | `main` | the command line |

## License

MIT. See [LICENSE](LICENSE).
