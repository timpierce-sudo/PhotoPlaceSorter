import csv
import json
import os
import random
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PIL import ExifTags, Image

from placesorter.clustering import (DistanceClusterer, KeepSeparatePolicy, PhotoGrouper,
                                    TimeMatchPolicy)
from placesorter.exif_reader import ExifReader, PhotoScanner
from placesorter.models import GeoPoint, Photo, Placement
from placesorter.organizer import MANIFEST_CSV, MANIFEST_GEOJSON, FileOrganizer, TransferMode
from placesorter.service import PhotoSortSession, SortSettings


def _dms(value):
    value = abs(value)
    d = int(value)
    m = int((value - d) * 60)
    s = round((value - d - m / 60) * 3600, 4)
    return (float(d), float(m), s)


def make_photo(path: Path, lat=None, lon=None, taken=None, fmt="JPEG"):
    img = Image.new("RGB", (16, 12), (120, 160, 200))
    exif = Image.Exif()
    exif[271] = "TestCam"
    exif[272] = "TestCam X1"
    if lat is not None:
        exif[ExifTags.Base.GPSInfo] = {
            1: "N" if lat >= 0 else "S", 2: _dms(lat),
            3: "E" if lon >= 0 else "W", 4: _dms(lon),
        }
    if taken is not None:
        exif.get_ifd(ExifTags.IFD.Exif)[ExifTags.Base.DateTimeOriginal] = taken.strftime("%Y:%m:%d %H:%M:%S")
    img.save(path, fmt, exif=exif)
    return path


def P(lat, lon, t=None, name="x.jpg"):
    return Photo(path=Path(name), location=GeoPoint(lat, lon) if lat is not None else None, taken_at=t)


# ---------- GeoPoint ----------

def test_haversine_known_distance():
    paris, london = GeoPoint(48.8566, 2.3522), GeoPoint(51.5074, -0.1278)
    assert paris.distance_to(london) == pytest.approx(343_500, rel=0.01)


def test_centroid_across_antimeridian():
    c = GeoPoint.centroid([GeoPoint(0, 179.9), GeoPoint(0, -179.9)])
    assert abs(abs(c.longitude) - 180) < 1e-6


def test_invalid_coordinates_rejected():
    with pytest.raises(ValueError):
        GeoPoint(95, 0)
    with pytest.raises(ValueError):
        GeoPoint(float("nan"), 0)


# ---------- EXIF reading ----------

def test_reads_gps_and_time(tmp_path):
    t = datetime(2026, 5, 14, 10, 11, 12)
    photo = ExifReader().read(make_photo(tmp_path / "a.jpg", 37.774929, -122.419416, t))
    assert photo.location.latitude == pytest.approx(37.774929, abs=1e-5)
    assert photo.location.longitude == pytest.approx(-122.419416, abs=1e-5)
    assert photo.taken_at == t
    assert photo.camera == "TestCam X1"


def test_southern_eastern_hemisphere(tmp_path):
    photo = ExifReader().read(make_photo(tmp_path / "s.jpg", -33.8688, 151.2093))
    assert photo.location.latitude == pytest.approx(-33.8688, abs=1e-5)
    assert photo.location.longitude == pytest.approx(151.2093, abs=1e-5)


def test_no_gps_and_zero_zero_treated_as_missing(tmp_path):
    assert ExifReader().read(make_photo(tmp_path / "n.jpg")).location is None
    assert ExifReader().read(make_photo(tmp_path / "z.jpg", 0.0, 0.0)).location is None


def test_png_without_exif_and_corrupt_file(tmp_path):
    Image.new("RGB", (4, 4)).save(tmp_path / "plain.png")
    (tmp_path / "broken.jpg").write_bytes(b"not an image")
    ok = ExifReader().read(tmp_path / "plain.png")
    bad = ExifReader().read(tmp_path / "broken.jpg")
    assert ok.error is None and ok.location is None
    assert bad.error


def test_scanner_finds_nested_skips_hidden_and_output(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "out").mkdir()
    make_photo(tmp_path / "a.JPG")
    make_photo(tmp_path / "sub" / "b.jpeg")
    make_photo(tmp_path / ".hidden" / "c.jpg")
    make_photo(tmp_path / "out" / "d.jpg")
    (tmp_path / "notes.txt").write_text("hi")
    s = PhotoScanner()
    names = [p.name for p in s.find_images(tmp_path, True, exclude=tmp_path / "out")]
    assert names == ["a.JPG", "b.jpeg"]
    assert [p.name for p in s.find_images(tmp_path, False)] == ["a.JPG"]


# ---------- clustering ----------

def _brute_force(points, radius):
    n = len(points)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for i in range(n):
        for j in range(i + 1, n):
            if points[i].location.distance_to(points[j].location) <= radius:
                parent[find(j)] = find(i)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), set()).add(i)
    return sorted(sorted(g) for g in groups.values())


@pytest.mark.parametrize("center", [(37.77, -122.42), (89.99, 10.0), (0.0, 179.999), (-60.0, -45.0)])
def test_grid_clustering_matches_brute_force(center):
    rng = random.Random(42)
    pts = []
    for i in range(300):
        lat = max(-90, min(90, center[0] + rng.uniform(-0.02, 0.02)))
        lon = center[1] + rng.uniform(-0.05, 0.05)
        lon = (lon + 180) % 360 - 180
        pts.append(Photo(path=Path(f"{i}.jpg"), location=GeoPoint(lat, lon)))
    for radius in (50, 300, 1500):
        got = DistanceClusterer(radius).cluster(pts)
        index = {id(p): i for i, p in enumerate(pts)}
        got_sets = sorted(sorted(index[id(p)] for p in g) for g in got)
        assert got_sets == _brute_force(pts, radius)


def test_two_sites_kept_apart_and_chain_joined():
    site_a = [P(40.0, -75.0), P(40.0003, -75.0)]   # ~33 m apart
    site_b = [P(40.01, -75.0)]                     # ~1.1 km away
    groups = DistanceClusterer(100).cluster(site_a + site_b)
    assert sorted(len(g) for g in groups) == [1, 2]
    chain = [P(40.0 + i * 0.0008, -75.0) for i in range(5)]  # 89 m steps
    assert len(DistanceClusterer(100).cluster(chain)) == 1


# ---------- grouping + no-GPS handling ----------

def test_plan_orders_by_time_and_matches_no_gps_by_time():
    t0 = datetime(2026, 3, 1, 9, 0)
    photos = [
        P(51.5, -0.12, t0 + timedelta(hours=3), "later.jpg"),
        P(48.85, 2.35, t0, "first.jpg"),
        P(None, None, t0 + timedelta(minutes=10), "indoor.jpg"),
        P(None, None, t0 + timedelta(days=2), "far.jpg"),
        P(None, None, None, "undated.jpg"),
    ]
    plan = PhotoGrouper(DistanceClusterer(200), TimeMatchPolicy(timedelta(minutes=30))).plan(photos)
    first, second, nogps = plan.groups
    assert [p.name for p in first.photos] == ["first.jpg", "indoor.jpg"]
    assert first.placements[Path("indoor.jpg")] is Placement.TIME_MATCH
    assert first.index == 1 and second.index == 2
    assert nogps.is_no_location and sorted(p.name for p in nogps.photos) == ["far.jpg", "undated.jpg"]
    assert first.folder_name() == "Place 01 - 2026-03-01 - 48.85000, 2.35000"
    assert "1 placed by time" in plan.summary()


def test_keep_separate_policy():
    photos = [P(10, 10, datetime(2026, 1, 1)), P(None, None, datetime(2026, 1, 1), "n.jpg")]
    plan = PhotoGrouper(DistanceClusterer(100), KeepSeparatePolicy()).plan(photos)
    assert plan.no_location_group.photos[0].name == "n.jpg"


def test_all_photos_without_gps():
    plan = PhotoGrouper(DistanceClusterer(100)).plan([P(None, None, name="a.jpg")])
    assert len(plan.groups) == 1 and plan.groups[0].folder_name() == "No GPS location"


# ---------- organizer / end to end ----------

def _library(tmp_path):
    src = tmp_path / "src"
    (src / "card2").mkdir(parents=True)
    t = datetime(2026, 6, 2, 14, 0)
    make_photo(src / "IMG_1.jpg", 34.05220, -118.24370, t)
    make_photo(src / "IMG_2.jpg", 34.05230, -118.24360, t + timedelta(minutes=2))
    make_photo(src / "card2" / "IMG_1.jpg", 34.05225, -118.24365, t + timedelta(minutes=3))  # same name!
    make_photo(src / "IMG_3.jpg", 34.10000, -118.30000, t + timedelta(hours=2))
    make_photo(src / "no_gps_same_visit.jpg", taken=t + timedelta(minutes=5))
    make_photo(src / "no_gps_alone.jpg")
    (src / "IMG_1.xmp").write_text("<xmp/>")
    (src / "bad.jpg").write_bytes(b"garbage")
    return src


def test_copy_end_to_end(tmp_path):
    src, out = _library(tmp_path), tmp_path / "out"
    s = PhotoSortSession()
    settings = SortSettings(radius_m=100)
    s.scan(src, settings)
    plan = s.build_plan(settings)
    result = s.apply(out, settings)
    assert result.copied == 6 and not result.errors
    folders = sorted(p.name for p in out.iterdir() if p.is_dir())
    assert len(folders) == 3 and folders[0] == "No GPS location"
    assert [p.name for p in (out / "No GPS location").iterdir()] == ["no_gps_alone.jpg"]
    place1 = out / folders[1]
    assert sorted(p.name for p in place1.iterdir()) == [
        "IMG_1 (2).jpg", "IMG_1.jpg", "IMG_1.xmp", "IMG_2.jpg", "no_gps_same_visit.jpg"]
    assert (src / "IMG_1.jpg").exists()  # copy leaves originals
    rows = list(csv.DictReader(open(out / MANIFEST_CSV)))
    assert len(rows) == 6
    assert {r["placed_by"] for r in rows} == {"gps", "time_match", "no_location"}
    geo = json.load(open(out / MANIFEST_GEOJSON))
    assert len(geo["features"]) == 4
    assert [p.name for p in plan.unreadable] == ["bad.jpg"]


def test_move_and_rerun_never_overwrites(tmp_path):
    src, out = _library(tmp_path), tmp_path / "out"
    settings = SortSettings(radius_m=100, mode=TransferMode.MOVE)
    s = PhotoSortSession()
    s.scan(src, settings)
    s.apply(out, settings)
    assert not (src / "IMG_2.jpg").exists()
    # sort a second batch with a clashing name into the same output
    src2 = tmp_path / "src2"
    src2.mkdir()
    make_photo(src2 / "IMG_2.jpg", 34.05230, -118.24360, datetime(2026, 6, 2, 14, 2))
    s2 = PhotoSortSession()
    s2.scan(src2, SortSettings())
    s2.apply(out, SortSettings())
    assert len(list(out.rglob("IMG_2*.jpg"))) == 2  # both kept, nothing overwritten


def test_folder_name_is_windows_safe():
    assert FileOrganizer._safe_name('a:b*c?"d') == "a_b_c__d"


def test_cli_dry_run(tmp_path, capsys):
    from placesorter.cli import main
    src = _library(tmp_path)
    assert main([str(src), str(tmp_path / "out"), "--dry-run"]) == 0
    assert "places" in capsys.readouterr().out
    assert not (tmp_path / "out").exists()


# ---------- sort by metadata ----------

from placesorter.sorting import (CameraKey, DateKey, FileTypeKey, KeyGrouper, OrientationKey,
                                 SizeKey, SortBy)


def M(name, taken=None, modified=None, camera="", ftype="JPEG", w=4000, h=3000, error=None):
    return Photo(path=Path(name), taken_at=taken, modified_at=modified, camera=camera,
                 file_type=ftype, width=w, height=h, error=error,
                 date_source="exif" if taken else "")


def test_reader_fills_type_size_and_file_date(tmp_path):
    Image.new("RGB", (40, 10)).save(tmp_path / "plain.png")
    os.utime(tmp_path / "plain.png", (1_700_000_000, 1_700_000_000))
    p = ExifReader().read(tmp_path / "plain.png")
    assert (p.file_type, p.width, p.height) == ("PNG", 40, 10)
    assert p.modified_at == datetime.fromtimestamp(1_700_000_000)
    assert p.taken_at is None and p.date_source == ""


def test_reader_swaps_size_for_rotated_photo(tmp_path):
    exif = Image.Exif()
    exif[274] = 6  # rotate 90° when displayed
    Image.new("RGB", (40, 10)).save(tmp_path / "r.jpg", exif=exif)
    p = ExifReader().read(tmp_path / "r.jpg")
    assert (p.file_type, p.width, p.height) == ("JPEG", 10, 40)


def test_date_key_granularity_and_fallbacks():
    t = datetime(2026, 6, 2, 14, 0)
    photos = [M("a.jpg", t), M("b.jpg", t + timedelta(days=40)),
              M("shot.png", modified=datetime(2025, 1, 5)), M("none.png")]
    by_day = KeyGrouper(DateKey("day"), "date").plan(photos)
    assert [g.folder_name() for g in by_day.groups] == ["2025-01-05", "2026-06-02", "2026-07-12", "Unknown date"]
    assert by_day.groups[0].placements[Path("shot.png")] is Placement.ESTIMATED
    assert by_day.groups[-1].placements[Path("none.png")] is Placement.UNKNOWN
    assert "1 dated from file (estimated)" in by_day.summary()
    by_year = KeyGrouper(DateKey("year"), "date").plan(photos)
    assert [g.folder_name() for g in by_year.groups] == ["2025", "2026", "Unknown date"]
    strict = KeyGrouper(DateKey("month", use_file_date=False), "date").plan(photos)
    assert [g.folder_name() for g in strict.groups] == ["2026-06", "2026-07", "Unknown date"]
    assert len(strict.no_location_group.photos) == 2


def test_camera_type_orientation_size_keys():
    photos = [M("a.jpg", camera="Apple iPhone 15"), M("b.jpg", camera="Apple iPhone 15", w=3000, h=4000),
              M("c.heic", ftype="HEIC", w=1000, h=1000), M("d.png", ftype="PNG", w=None, h=None),
              M("bad.jpg", error="broken")]
    cam = KeyGrouper(CameraKey()).plan(photos)
    assert [g.folder_name() for g in cam.groups] == ["Apple iPhone 15", "Unknown camera"]
    assert [p.name for p in cam.unreadable] == ["bad.jpg"]
    types = KeyGrouper(FileTypeKey()).plan(photos)
    assert [g.folder_name() for g in types.groups] == ["JPEG", "HEIC", "PNG"]
    orient = KeyGrouper(OrientationKey()).plan(photos)
    assert {g.folder_name(): len(g.photos) for g in orient.groups} == {
        "Landscape": 1, "Portrait": 1, "Square": 1, "Unknown orientation": 1}
    assert orient.groups[-1].folder_name() == "Unknown orientation"
    size = KeyGrouper(SizeKey()).plan(photos)
    assert [g.folder_name() for g in size.groups] == ["Small (under 2 MP)", "Large (8-20 MP)", "Unknown size"]


def test_sort_by_date_end_to_end(tmp_path):
    src, out = _library(tmp_path), tmp_path / "out"
    os.utime(src / "no_gps_alone.jpg", (datetime(2024, 2, 3, 12).timestamp(),) * 2)
    settings = SortSettings(sort_by=SortBy.DATE)
    s = PhotoSortSession()
    s.scan(src, settings)
    plan = s.build_plan(settings)
    assert plan.sort_by == "date"
    result = s.apply(out, settings)
    assert result.copied == 6 and not result.errors
    folders = sorted(p.name for p in out.iterdir() if p.is_dir())
    assert folders == ["2024-02-03", "2026-06-02"]
    rows = {r["file"]: r for r in csv.DictReader(open(out / MANIFEST_CSV))}
    assert rows["no_gps_alone.jpg"]["date_source"] == "file modified"
    assert rows["no_gps_alone.jpg"]["placed_by"] == "estimated"
    assert rows["IMG_2.jpg"]["date_source"] == "exif"
    assert rows["IMG_2.jpg"]["file_type"] == "JPEG"
    geo = json.load(open(out / MANIFEST_GEOJSON))
    assert geo["properties"]["sort_by"] == "date" and "radius_m" not in geo["properties"]


def test_cli_sort_by_camera(tmp_path, capsys):
    from placesorter.cli import main
    src = _library(tmp_path)
    Image.new("RGB", (4, 4)).save(src / "screenshot.png")
    assert main([str(src), str(tmp_path / "out"), "--sort-by", "camera", "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("TestCam X1") and lines[1].startswith("Unknown camera")


# ---------- choosing files as well as folders ----------

def test_scanner_accepts_files_and_folders_without_duplicates(tmp_path):
    (tmp_path / "trip").mkdir()
    a = make_photo(tmp_path / "trip" / "a.jpg")
    make_photo(tmp_path / "trip" / "b.jpg")
    c = make_photo(tmp_path / "c.jpg")
    (tmp_path / "notes.txt").write_text("hi")
    s = PhotoScanner()
    got = s.find_in([tmp_path / "trip", c, a, tmp_path / "notes.txt", tmp_path / "missing.jpg"])
    assert sorted(p.name for p in got) == ["a.jpg", "b.jpg", "c.jpg"]  # a.jpg only once
    assert [p.name for p in s.find_in(c)] == ["c.jpg"]                # a single file


def test_session_sorts_chosen_files_only(tmp_path):
    src, out = _library(tmp_path), tmp_path / "out"
    picked = [src / "IMG_1.jpg", src / "IMG_3.jpg"]
    s = PhotoSortSession()
    s.scan(picked, SortSettings())
    assert sorted(p.name for p in s.photos) == ["IMG_1.jpg", "IMG_3.jpg"]
    result = s.apply(out, SortSettings())
    assert result.copied == 2
    assert sorted(p.name for p in out.rglob("*.jpg")) == ["IMG_1.jpg", "IMG_3.jpg"]


def test_cli_accepts_several_sources(tmp_path, capsys):
    from placesorter.cli import main
    src = _library(tmp_path)
    assert main([str(src / "IMG_1.jpg"), str(src / "card2"), str(tmp_path / "out"), "--dry-run"]) == 0
    assert capsys.readouterr().out.strip().endswith("2 photos in 1 places")
    with pytest.raises(SystemExit):
        main([str(tmp_path / "nope.jpg"), str(tmp_path / "out"), "--dry-run"])


# ---------- previews ----------

from placesorter.thumbnails import ThumbnailCache, ThumbnailLoader, make_thumbnail


def test_thumbnail_fits_box_and_is_upright(tmp_path):
    exif = Image.Exif()
    exif[274] = 6  # stored sideways
    Image.new("RGB", (400, 100), (200, 30, 30)).save(tmp_path / "side.jpg", exif=exif)
    t = make_thumbnail(tmp_path / "side.jpg", 80)
    assert t.size == (20, 80)  # turned upright, longest side 80
    Image.new("P", (50, 25)).save(tmp_path / "pal.png")
    assert make_thumbnail(tmp_path / "pal.png", 80).mode == "RGB"


def test_thumbnail_cache_drops_oldest():
    c = ThumbnailCache(capacity=2)
    img = Image.new("RGB", (1, 1))
    c.put(("a", 1), img); c.put(("b", 1), img)
    c.get(("a", 1))            # a is now the most recent
    c.put(("c", 1), img)
    assert c.get(("b", 1)) is None and c.get(("a", 1)) is not None and len(c) == 2


def test_thumbnail_loader_background_and_bad_file(tmp_path):
    good = make_photo(tmp_path / "g.jpg")
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"nope")
    loader = ThumbnailLoader()
    ticket = loader.request([(good, 40), (bad, 40)])
    got = {}
    for _ in range(2):
        t, path, size, img = loader.results.get(timeout=10)
        assert t == ticket
        got[path.name] = img
    assert got["g.jpg"].size == (16, 12) and got["bad.jpg"] is None  # never enlarged; bad -> None
    assert loader.cached(good, 40) is not None


def test_photo_details_text():
    from placesorter.gui import photo_details
    p = Photo(path=Path("/x/IMG_9.jpg"), location=GeoPoint(41.0, -87.5), camera="Apple iPhone 15",
              taken_at=datetime(2026, 6, 2, 14, 5), file_type="JPEG", width=4000, height=3000)
    text = photo_details(p, None, Placement.GPS)
    assert "Taken:  2026-06-02 14:05" in text and "41.00000, -87.50000" in text
    assert "4000 × 3000 (12.0 MP)" in text and "its own GPS position" in text
    q = Photo(path=Path("/x/shot.png"), modified_at=datetime(2025, 1, 5, 9, 0))
    assert "unknown (file date 2025-01-05 09:00)" in photo_details(q) and "no GPS" in photo_details(q)


# ---------- demo library ----------

def test_demo_library_covers_every_case(tmp_path):
    from placesorter.demo import make_demo_library
    folder = make_demo_library(tmp_path / "Chicago weekend")
    s = PhotoSortSession()
    s.scan(folder, SortSettings())
    by_place = s.build_plan(SortSettings())
    assert len(by_place.place_groups) == 6
    assert sum(g.count(Placement.TIME_MATCH) for g in by_place.groups) == 6   # camera + indoor shots
    assert len(by_place.no_location_group.photos) == 3
    assert [p.name for p in by_place.unreadable] == ["IMG_4199.jpg"]
    assert len(s.build_plan(SortSettings(radius_m=500)).place_groups) == 5     # museum joins the park
    by_date = s.build_plan(SortSettings(sort_by=SortBy.DATE))
    assert [g.folder_name() for g in by_date.groups] == ["2026-06-13", "2026-06-14"]
    assert sum(g.count(Placement.ESTIMATED) for g in by_date.groups) == 2       # screenshot + scan
    cams = s.build_plan(SortSettings(sort_by=SortBy.CAMERA))
    assert [g.folder_name() for g in cams.groups] == ["Apple iPhone 15 Pro", "Canon EOS R6", "Unknown camera"]
    orient = {g.folder_name() for g in s.build_plan(SortSettings(sort_by=SortBy.ORIENTATION)).groups}
    assert orient == {"Landscape", "Portrait"}


def test_display_path_uses_tilde_for_home():
    from placesorter.gui import display_path
    assert display_path(Path.home() / "Pictures" / "Trip") == "~/Pictures/Trip"
    assert display_path("/Volumes/Card/DCIM") == "/Volumes/Card/DCIM"


# ---------- fixes from the code review ----------

def test_second_sort_keeps_first_manifest(tmp_path):
    """Sorting into the same output twice must not overwrite the first record."""
    src, out = _library(tmp_path), tmp_path / "out"
    settings = SortSettings(radius_m=100)
    for _ in range(2):
        s = PhotoSortSession()
        s.scan(src, settings, exclude=out)
        result = s.apply(out, settings)
    assert result.manifest == out / "photo_locations (2).csv"
    assert (out / MANIFEST_CSV).exists() and (out / MANIFEST_GEOJSON).exists()
    assert (out / "photo_locations (2).geojson").exists()
    assert len(list(csv.DictReader(open(out / MANIFEST_CSV)))) == 6  # first run untouched


def test_failed_sidecar_still_counts_photo(tmp_path, monkeypatch):
    """A sidecar (.xmp) that fails to copy is a warning; the photo itself was sorted."""
    src, out = _library(tmp_path), tmp_path / "out"
    real = FileOrganizer._transfer

    def flaky(self, s, d):
        if Path(s).suffix == ".xmp":
            raise OSError("disk full")
        real(self, s, d)

    monkeypatch.setattr(FileOrganizer, "_transfer", flaky)
    s = PhotoSortSession()
    settings = SortSettings(radius_m=100)
    s.scan(src, settings)
    result = s.apply(out, settings)
    assert result.copied == 6 and not result.errors
    assert len(result.warnings) == 1 and "sidecar" in result.warnings[0]
    assert len(list(csv.DictReader(open(out / MANIFEST_CSV)))) == 6


def test_cancel_before_first_photo_writes_no_manifest(tmp_path):
    src, out = _library(tmp_path), tmp_path / "out"
    s = PhotoSortSession()
    settings = SortSettings()
    s.scan(src, settings)
    result = s.apply(out, settings, cancelled=lambda: True)
    assert result.cancelled and result.done == 0 and result.manifest is None
    assert not (out / MANIFEST_CSV).exists() and not (out / MANIFEST_GEOJSON).exists()


@pytest.mark.parametrize("extra", [["--radius", "0"], ["--radius", "-5"], ["--time-window", "-1"]])
def test_cli_rejects_bad_numbers(tmp_path, extra):
    from placesorter.cli import main
    src = _library(tmp_path)
    with pytest.raises(SystemExit) as e:
        main([str(src), str(tmp_path / "out"), "--dry-run", *extra])
    assert e.value.code == 2


def test_cli_rejects_file_as_output(tmp_path, capsys):
    from placesorter.cli import main
    src = _library(tmp_path)
    not_a_folder = tmp_path / "notes.txt"
    not_a_folder.write_text("hi")
    with pytest.raises(SystemExit) as e:
        main([str(src), str(not_a_folder)])
    assert e.value.code == 2 and "must be a folder" in capsys.readouterr().err


def test_demo_library_complete_detects_missing_files(tmp_path):
    from placesorter import demo
    folder = demo.make_demo_library(tmp_path / "demo")
    assert demo.demo_library_complete(folder)
    (folder / "IMG_4101.jpg").unlink()  # e.g. moved away by an earlier "Move" sort
    assert not demo.demo_library_complete(folder)
    assert not demo.demo_library_complete(tmp_path / "nowhere")


def test_wheel_units_per_platform_and_tk_version():
    from placesorter.gui import wheel_units
    assert wheel_units(2, "darwin", 8.6) == -2          # Tk 8.6 on a Mac: small steps
    assert wheel_units(-1, "darwin", 8.6) == 1
    assert wheel_units(120, "darwin", 9.0) == -1        # Tk 9: 120 per notch everywhere
    assert wheel_units(-240, "win32", 8.6) == 2
    assert wheel_units(30, "win32", 8.6) == -1          # high-resolution wheels: still move
    assert wheel_units(0, "darwin", 9.0) == 0


def test_plural():
    from placesorter.gui import plural
    assert plural(1, "photo") == "1 photo" and plural(0, "folder") == "0 folders"


def test_time_window_box_survives_bad_text():
    """An empty or non-numeric minutes box must not break the app's settings."""
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    try:
        from placesorter.gui import PlaceSorterApp
        app = PlaceSorterApp(root)
        for typed, expected in (("", 30), ("abc", 30), ("0", 1), ("5000", 720), ("45", 45)):
            root.globalsetvar(app.time_window_var._name, typed)
            assert app.settings().time_window_min == expected
            assert app.time_window_var.get() == expected  # the box shows what is used
    finally:
        root.destroy()
