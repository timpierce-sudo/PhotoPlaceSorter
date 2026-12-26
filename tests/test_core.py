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
    assert capsys.readouterr().out.strip().endswith("2 photos in 1 place")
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
    assert sum(g.count(Placement.TIME_MATCH) for g in by_place.groups) == 7   # camera (+ its video) + indoor
    assert sum(1 for g in by_place.groups for p in g.photos if p.is_video) == 3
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
    assert display_path(Path.home() / "Pictures" / "Trip") == str(Path("~", "Pictures", "Trip"))
    assert display_path(Path.home()) == "~"
    assert display_path("/Volumes/Card/DCIM") == str(Path("/Volumes/Card/DCIM"))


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


def test_demo_library_from_an_older_version_is_rebuilt(tmp_path):
    from placesorter import demo
    folder = demo.make_demo_library(tmp_path / "demo")
    (folder / ".demo-version").write_text("1")      # made before the pictures changed
    assert not demo.demo_library_complete(folder)
    (folder / ".demo-version").unlink()             # made before versions were recorded
    assert not demo.demo_library_complete(folder)
    s = PhotoSortSession()                          # the stamp is hidden: never sorted
    assert ".demo-version" not in {p.name for p in s.scan(demo.make_demo_library(folder), SortSettings())}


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


# ---------- videos ----------

from placesorter import video_reader as vr  # noqa: E402

needs_av = pytest.mark.skipif(not vr.VIDEO_SUPPORTED, reason="PyAV not installed")


def make_video(path: Path, meta=None, size=(64, 48), rotation=0, seconds=1, fmt=None):
    """A tiny real video file with the given container metadata."""
    import av
    fps = 8
    with av.open(str(path), "w", format=fmt or ("mov" if path.suffix.lower() == ".mov" else "mp4"),
                 options={"movflags": "use_metadata_tags"}) as out:
        out.metadata.update(meta or {})
        stream = out.add_stream("libx264" if "libx264" in av.codecs_available else "mpeg4", rate=fps)
        stream.codec_context.width, stream.codec_context.height = size
        stream.codec_context.pix_fmt = "yuv420p"
        if rotation:
            stream.set_display_rotation(rotation)
        for i in range(seconds * fps):
            for packet in stream.encode(av.VideoFrame.from_image(Image.new("RGB", size, (i * 20 % 255, 90, 160)))):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    return path


def test_parse_iso6709_and_dates():
    assert vr.parse_iso6709("+41.8826-087.6226+004.000/") == GeoPoint(41.8826, -87.6226)
    assert vr.parse_iso6709("-33.8568+151.2153/") == GeoPoint(-33.8568, 151.2153)
    assert vr.parse_iso6709("+00.0000+000.0000/") is None      # no fix
    assert vr.parse_iso6709("garbage") is None and vr.parse_iso6709("") is None
    # Apple's local time wins, and keeps the wall-clock time where it was filmed
    assert vr.parse_video_date("2026-06-14T15:12:00-0500", "2026-06-14T20:12:00.000000Z") == \
        datetime(2026, 6, 14, 15, 12)
    # UTC only: converted to this computer's time zone
    utc = "2026-06-14T20:12:00.000000Z;2026-06-14T20:12:00.000000Z"
    expected = datetime(2026, 6, 14, 20, 12, tzinfo=__import__("datetime").timezone.utc).astimezone()
    assert vr.parse_video_date("", utc) == expected.replace(tzinfo=None)
    assert vr.parse_video_date("", "1904-01-01T00:00:00.000000Z") is None   # camera without a clock
    assert vr.parse_video_date("", "") is None


def test_duration_and_size_labels():
    assert vr.format_duration(75.4) == "1:15" and vr.format_duration(3725) == "1:02:05"
    assert vr.format_duration(None) == ""
    assert vr.video_size_label(3840, 2160) == "4K" and vr.video_size_label(1080, 1920) == "1080p"
    assert vr.video_size_label(1280, 720) == "720p" and vr.video_size_label(640, 480) == "640×480"


@needs_av
def test_reads_iphone_video_with_rotation(tmp_path):
    path = make_video(tmp_path / "IMG_1.MOV", {
        "com.apple.quicktime.creationdate": "2026-06-14T15:12:00-0500",
        "com.apple.quicktime.location.ISO6709": "+41.9636-087.6385+004.000/",
        "com.apple.quicktime.make": "Apple", "com.apple.quicktime.model": "iPhone 15 Pro",
    }, size=(64, 48), rotation=-90, seconds=2)
    v = PhotoScanner().read(path)
    assert v.error is None and v.is_video and v.file_type == "MOV"
    assert v.taken_at == datetime(2026, 6, 14, 15, 12) and v.date_source == "metadata"
    assert v.location == GeoPoint(41.9636, -87.6385)
    assert v.camera == "Apple iPhone 15 Pro"
    assert (v.width, v.height) == (48, 64)          # filmed upright: shown portrait
    assert v.duration == pytest.approx(2.0, abs=0.2)


@needs_av
def test_video_without_metadata_and_broken_video(tmp_path):
    plain = make_video(tmp_path / "clip.mp4")
    v = PhotoScanner().read(plain)
    assert v.error is None and v.taken_at is None and v.location is None and v.camera == ""
    assert v.modified_at is not None                 # so a date sort can still estimate
    broken = tmp_path / "broken.mov"
    broken.write_bytes(b"\x00\x00\x00\x18ftypqt  not really a video")
    assert PhotoScanner().read(broken).error


def test_video_listed_as_unreadable_without_pyav(tmp_path, monkeypatch):
    monkeypatch.setattr(vr, "VIDEO_SUPPORTED", False)
    (tmp_path / "a.mp4").write_bytes(b"whatever")
    v = vr.VideoReader().read(tmp_path / "a.mp4")
    assert v.is_video and "PyAV" in v.error


@needs_av
def test_videos_sort_with_photos(tmp_path):
    src, out = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    t = datetime(2026, 6, 2, 14, 0)
    make_photo(src / "IMG_1.jpg", 34.05220, -118.24370, t)
    # a camera video with no GPS, filmed 5 minutes later: joins the photo's place by time
    utc = t.astimezone().astimezone(__import__("datetime").timezone.utc)
    make_video(src / "MVI_1.MP4", {"creation_time": utc.strftime("%Y-%m-%dT%H:%M:%S.000000Z"),
                                   "make": "Canon", "model": "Canon EOS R6"})
    s = PhotoSortSession()
    s.scan(src, SortSettings())
    plan = s.build_plan(SortSettings())
    assert len(plan.place_groups) == 1 and plan.groups[0].count(Placement.TIME_MATCH) == 1
    assert plan.summary().startswith("1 photo and 1 video in 1 place")
    media = s.build_plan(SortSettings(sort_by=SortBy.MEDIA))
    assert [(g.folder_name(), len(g.photos)) for g in media.groups] == [("Photos", 1), ("Videos", 1)]
    s.apply(out, SortSettings(sort_by=SortBy.MEDIA))
    assert (out / "Videos" / "MVI_1.MP4").exists()
    row = next(r for r in csv.DictReader(open(out / MANIFEST_CSV)) if r["file"] == "MVI_1.MP4")
    assert row["kind"] == "video" and row["date_source"] == "metadata" and float(row["duration_s"]) > 0


@needs_av
def test_video_thumbnail_is_upright_frame_with_badge(tmp_path):
    from placesorter.thumbnails import make_thumbnail
    path = make_video(tmp_path / "v.mov", size=(64, 48), rotation=-90)
    thumb = make_thumbnail(path, 40)
    assert thumb.mode == "RGB" and thumb.size == (30, 40)     # portrait, fitted to the box
    centre = thumb.getpixel((15, 20))
    assert centre[0] > 200 and centre[1] > 200 and centre[2] > 200  # the white play triangle


def test_count_items_wording():
    from placesorter.models import count_items
    photo, video = Photo(path=Path("a.jpg")), Photo(path=Path("b.mov"), kind="video")
    assert count_items([photo]) == "1 photo" and count_items([video]) == "1 video"
    assert count_items([photo, photo, video]) == "2 photos and 1 video" and count_items([]) == "0 photos"


def test_scanner_finds_videos_any_case(tmp_path):
    for name in ("a.MOV", "b.mp4", "c.M4V", "d.avi", "e.jpg"):
        (tmp_path / name).write_bytes(b"x")
    found = [p.name for p in PhotoScanner().find_in(tmp_path)]
    assert found == ["a.MOV", "b.mp4", "c.M4V", "e.jpg"]


# ---------- sorting by two things ----------

@pytest.fixture(scope="module")
def demo_session(tmp_path_factory):
    """The demo library, scanned once for the tests below."""
    from placesorter.demo import make_demo_library
    folder = make_demo_library(tmp_path_factory.mktemp("demo") / "Chicago weekend")
    s = PhotoSortSession()
    s.scan(folder, SortSettings())
    return s


def _tree(plan):
    return [(g.folder_name(), [(c.folder_name()[:8], len(c.photos)) for c in g.children]) for g in plan.groups]


@needs_av
def test_media_then_place_shares_place_numbers(demo_session):
    plan = demo_session.build_plan(SortSettings(sort_by=SortBy.MEDIA, then_by=SortBy.PLACE))
    assert plan.nested and plan.then_by == "place"
    (photos, photo_places), (videos, video_places) = _tree(plan)
    assert (photos, videos) == ("Photos", "Videos")
    assert photo_places[-1][0].startswith("No GPS") and photo_places[-1][1] == 3
    assert [n for n, _ in video_places] == ["Place 01", "Place 03", "Place 05"]
    # the same place has the same folder name under Photos and under Videos
    photo_names = {c.folder_name() for c in plan.groups[0].children}
    assert all(c.folder_name() in photo_names for c in plan.groups[1].children)
    # the camera video has no GPS, but joins Place 05 through a photo taken at the same time
    place05 = plan.groups[1].children[2]
    camera_video = next(p for p in place05.photos if p.name == "MVI_0252.MP4")
    assert place05.placements[camera_video.path] is Placement.TIME_MATCH
    assert place05.center is not None              # shows the place's centre, not "no GPS"
    assert plan.summary().startswith("28 photos and 3 videos in 2 folders with 10 subfolders, 7 placed by time")
    assert sum(len(g.photos) for g in plan.leaf_groups()) == plan.photo_count == 31


def test_place_then_date_and_same_sort_twice(demo_session):
    plan = demo_session.build_plan(SortSettings(sort_by=SortBy.PLACE, then_by=SortBy.DATE))
    assert [c.folder_name() for c in plan.groups[0].children] == ["2026-06-13"]
    assert plan.groups[-1].folder_name() == "No GPS location"
    # sorting by the same thing twice is the same as sorting once
    once = demo_session.build_plan(SortSettings(sort_by=SortBy.CAMERA))
    twice = demo_session.build_plan(SortSettings(sort_by=SortBy.CAMERA, then_by=SortBy.CAMERA))
    assert not twice.nested and _tree(twice) == _tree(once)


def test_combined_placement_prefers_the_telling_one():
    from placesorter.sorting import _combined_placement as combine
    M, G, T, E, U = (Placement.METADATA, Placement.GPS, Placement.TIME_MATCH,
                     Placement.ESTIMATED, Placement.UNKNOWN)
    assert combine(M, T) is T and combine(T, M) is T and combine(M, M) is M
    assert combine(E, G) is E and combine(M, U) is U


def test_nested_sort_writes_subfolders_and_manifest(tmp_path):
    src, out = _library(tmp_path), tmp_path / "out"
    settings = SortSettings(radius_m=100, sort_by=SortBy.DATE, then_by=SortBy.PLACE)
    s = PhotoSortSession()
    s.scan(src, settings)
    result = s.apply(out, settings)
    assert result.copied == 6 and not result.errors
    day = out / "2026-06-02"
    assert sorted(p.name for p in day.iterdir())[0].startswith("Place 01")
    assert (out / "Unknown date").exists() is False   # the undated photo gets its file date
    rows = list(csv.DictReader(open(out / MANIFEST_CSV)))
    assert all("/" in r["folder"] and r["folder"] == r["group"] for r in rows)
    assert {r["folder"].split("/")[0] for r in rows} <= {"2026-06-02", datetime.now().strftime("%Y-%m-%d")}
    geo = json.load(open(out / MANIFEST_GEOJSON))
    assert geo["properties"]["then_by"] == "place" and geo["properties"]["radius_m"] == 100


def test_cli_then_by(tmp_path, capsys):
    from placesorter.cli import main
    src = _library(tmp_path)
    assert main([str(src), str(tmp_path / "out"), "--dry-run", "--sort-by", "camera", "--then-by", "place"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("TestCam X1") and lines[1].startswith("    Place 01")
    with pytest.raises(SystemExit) as e:
        main([str(src), str(tmp_path / "out"), "--sort-by", "date", "--then-by", "date"])
    assert e.value.code == 2


def test_then_by_menu_skips_the_first_choice():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    try:
        from placesorter.gui import NO_SUBFOLDERS, PlaceSorterApp
        app = PlaceSorterApp(root)
        assert app.settings().then_by is None
        assert SortBy.PLACE.label not in app.then_box.cget("values")
        app.then_by_var.set(SortBy.DATE.label)
        app._on_sort_by_changed()
        assert app.settings().then_by is SortBy.DATE
        app.sort_by_var.set(SortBy.DATE.label)        # first now equals second
        app._on_sort_by_changed()
        assert app.then_by_var.get() == NO_SUBFOLDERS and app.settings().then_by is None
    finally:
        root.destroy()


# ---------------------------------------------------------------- holidays and occasions

from placesorter.occasions import (HOLIDAYS_SUPPORTED, Occasion, load_occasions, load_occasions_file,  # noqa: E402
                                   load_settings, save_occasions, save_settings)
from placesorter.sorting import OccasionKey  # noqa: E402

needs_holidays = pytest.mark.skipif(not HOLIDAYS_SUPPORTED, reason="the holidays package isn't installed")


def _occasion_folders(photos, **kw):
    plan = KeyGrouper(OccasionKey(**kw), "occasion").plan(photos)
    return {g.folder_name(): sorted(p.name for p in g.photos) for g in plan.groups}


@needs_holidays
def test_holiday_folders_by_country_and_year():
    photos = [M("xmas.jpg", datetime(2025, 12, 25, 10)), M("boxing.jpg", datetime(2025, 12, 26, 9)),
              M("ween.jpg", datetime(2024, 10, 31, 19)), M("tue.jpg", datetime(2025, 6, 3, 12))]
    us = _occasion_folders(photos, country="US")
    assert us == {"Christmas Day 2025": ["xmas.jpg"], "Halloween 2024": ["ween.jpg"],
                  "Other days": ["boxing.jpg", "tue.jpg"]}
    gb = _occasion_folders(photos, country="GB")
    assert gb["Boxing Day 2025"] == ["boxing.jpg"] and "Halloween 2024" not in gb
    plan = KeyGrouper(OccasionKey(country="US"), "occasion").plan(photos)
    assert [g.folder_name() for g in plan.groups] == ["Halloween 2024", "Christmas Day 2025", "Other days"]


@needs_holidays
def test_holiday_window_counts_neighbouring_days_but_not_over_a_real_holiday():
    photos = [M("eve.jpg", datetime(2025, 12, 24, 21)), M("after.jpg", datetime(2025, 12, 26, 9)),
              M("far.jpg", datetime(2025, 12, 28, 9))]
    folders = _occasion_folders(photos, country="US", window_days=1)
    # Christmas Eve is a holiday of its own, so it keeps its own folder.
    assert folders == {"Christmas Eve 2025": ["eve.jpg"], "Christmas Day 2025": ["after.jpg"],
                       "Other days": ["far.jpg"]}


def test_own_occasions_beat_holidays_and_handle_years_and_leap_days():
    occasions = [Occasion("Sam's birthday", 12, 25), Occasion("Wedding", 5, 3, 2025),
                 Occasion("Leap baby", 2, 29)]
    photos = [M("bday.jpg", datetime(2025, 12, 25, 10)), M("wed.jpg", datetime(2025, 5, 3, 15)),
              M("wed_other_year.jpg", datetime(2024, 5, 3, 15)), M("leap.jpg", datetime(2025, 2, 28, 12)),
              M("undated.jpg")]
    folders = _occasion_folders(photos, country="US", occasions=occasions)
    assert folders["Sam's birthday 2025"] == ["bday.jpg"]
    assert folders["Wedding 2025"] == ["wed.jpg"] and "Wedding 2024" not in folders
    assert folders["Leap baby 2025"] == ["leap.jpg"]
    assert folders["Unknown date"] == ["undated.jpg"]


def test_occasion_uses_file_date_marked_estimated():
    photo = M("scan.jpg", modified=datetime(2025, 7, 4, 12))
    assert OccasionKey(country="US").key(photo)[2] is Placement.ESTIMATED
    assert OccasionKey(country="US", use_file_date=False).key(photo) is None


def test_occasion_validation_and_wording():
    assert Occasion("", 1, 1).validate() == "Give the occasion a name."
    assert "doesn't have a day 30" in Occasion("x", 2, 30).validate()
    assert Occasion("x", 2, 29).validate() is None              # repeating: fine
    assert "in 2025" in Occasion("x", 2, 29, 2025).validate()   # 2025 isn't a leap year
    assert Occasion("Mom", 6, 14).describe() == "June 14, every year"
    assert Occasion("Wedding", 5, 3, 2025).describe() == "May 3, 2025"


def test_settings_file_round_trip_and_damage(tmp_path):
    path = tmp_path / "s" / "settings.json"
    save_occasions([Occasion("Mom", 6, 14), Occasion("Wedding", 5, 3, 2025)], path)
    save_settings({"country": "GB"}, path)          # merged, not replaced
    assert load_settings(path)["country"] == "GB"
    assert [o.name for o in load_occasions(path)] == ["Mom", "Wedding"]
    path.write_text("{not json")
    assert load_settings(path) == {} and load_occasions(path) == []


def test_occasions_file_for_the_command_line(tmp_path):
    good = tmp_path / "days.json"
    good.write_text(json.dumps([{"name": "Mom", "month": 6, "day": 14}, {"name": "Wed", "month": 5, "day": 3,
                                                                        "year": 2025}]))
    assert [o.year for o in load_occasions_file(good)] == [None, 2025]
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"name": "Nope", "month": 2, "day": 31}]))
    with pytest.raises(ValueError, match="occasion 1"):
        load_occasions_file(bad)


@needs_holidays
def test_cli_sort_by_occasion(tmp_path, capsys):
    from placesorter.cli import main
    src = tmp_path / "src"
    src.mkdir()
    make_photo(src / "xmas.jpg", taken=datetime(2025, 12, 25, 10))
    make_photo(src / "bday.jpg", taken=datetime(2025, 6, 14, 10))
    days = tmp_path / "days.json"
    days.write_text(json.dumps([{"name": "Mom's birthday", "month": 6, "day": 14}]))
    assert main([str(src), str(tmp_path / "out"), "--dry-run", "--sort-by", "occasion",
                 "--country", "us", "--occasions", str(days)]) == 0
    out = capsys.readouterr().out
    assert "Mom's birthday 2025  (1 photo)" in out and "Christmas Day 2025  (1 photo)" in out
    with pytest.raises(SystemExit) as e:
        main([str(src), str(tmp_path / "out"), "--sort-by", "occasion", "--country", "Narnia"])
    assert e.value.code == 2


def test_occasions_window_adds_edits_and_removes(tmp_path):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    try:
        from placesorter.gui import PlaceSorterApp
        app = PlaceSorterApp(root)
        app.sort_by_var.set(SortBy.OCCASION.label)
        app._on_sort_by_changed()
        assert app.occasion_opts.winfo_manager() == "grid"       # its options are on show
        app._edit_occasions()
        d = app._occasions_dialog
        d.name_var.set("Sam's birthday"); d.month_var.set("June"); d.day_var.set("14"); d._save()
        d.name_var.set("Bad"); d.month_var.set("February"); d.day_var.set("30"); d._save()
        assert "February" in d.error.cget("text") and len(app.occasions) == 1
        d.tree.selection_set("0"); d._on_select()
        d.name_var.set("Sam's party"); d._save()                 # edits in place
        assert [o.name for o in app.occasions] == ["Sam's party"]
        assert [o.name for o in load_occasions()] == ["Sam's party"]   # saved for next time
        assert app.settings().occasions[0].name == "Sam's party"
        d.tree.selection_set("0"); d._on_select(); d._remove()
        assert app.occasions == [] and load_occasions() == []
    finally:
        root.destroy()


# ---------------------------------------------------------------- main colour

from placesorter.colors import COLOR_NAMES, dominant_color, photo_color  # noqa: E402
from placesorter.sorting import ColorKey  # noqa: E402


@pytest.mark.parametrize("rgb,name", [((220, 30, 30), "Red"), ((240, 140, 30), "Orange"), ((240, 220, 40), "Yellow"),
                                      ((60, 170, 70), "Green"), ((20, 170, 170), "Teal"), ((30, 80, 220), "Blue"),
                                      ((140, 60, 210), "Purple"), ((240, 120, 200), "Pink"), ((120, 70, 30), "Brown"),
                                      ((128, 128, 128), "Black & white"), ((5, 5, 5), "Black & white"),
                                      ((250, 250, 250), "Black & white")])
def test_dominant_color_families(rgb, name):
    assert dominant_color(Image.new("RGB", (120, 80), rgb)) == name


def test_dominant_color_mostly_grey_or_mostly_colour():
    img = Image.new("RGB", (100, 100), (128, 128, 128))
    img.paste((30, 80, 220), (0, 0, 100, 10))       # 10% blue: still black and white
    assert dominant_color(img) == "Black & white"
    img.paste((30, 80, 220), (0, 0, 100, 40))       # 40% blue: blue
    assert dominant_color(img) == "Blue"
    two = Image.new("RGB", (100, 100), (60, 170, 70))
    two.paste((30, 80, 220), (0, 0, 100, 30))       # more green than blue
    assert dominant_color(two) == "Green"


def test_photo_color_from_files(tmp_path):
    red = tmp_path / "red.jpg"
    Image.new("RGB", (300, 200), (220, 30, 30)).save(red, quality=90)
    assert photo_color(red) == "Red"
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not a picture")
    assert photo_color(broken) is None


@needs_av
def test_photo_color_from_video_frame(tmp_path):
    assert photo_color(make_video(tmp_path / "clip.mp4")) == "Blue"


def test_color_sort_reads_once_in_rainbow_order(tmp_path):
    for name, rgb in [("a_blue.jpg", (30, 80, 220)), ("b_red.jpg", (220, 30, 30)), ("c_grey.png", (128, 128, 128)),
                      ("d_blue.jpg", (40, 90, 230))]:
        Image.new("RGB", (200, 150), rgb).save(tmp_path / name)
    (tmp_path / "e_broken.jpg").write_bytes(b"\xff\xd8\xff\xe0 broken")
    s = PhotoSortSession()
    settings = SortSettings(sort_by=SortBy.COLOR)
    s.scan(tmp_path, settings)
    assert s.needs_colors(settings) and not s.needs_colors(SortSettings())   # only for a colour sort
    steps = []
    assert s.ensure_colors(progress=lambda i, n: steps.append((i, n))) == 4  # the broken one is skipped as unreadable
    assert steps[-1] == (4, 4) and not s.needs_colors(settings)
    assert s.ensure_colors() == 0                                            # read once, then kept
    plan = s.build_plan(settings)
    assert [g.folder_name() for g in plan.groups] == ["Red", "Blue", "Black & white"]
    assert [p.name for p in plan.unreadable] == ["e_broken.jpg"]


def test_color_key_unknown_and_order():
    assert ColorKey().key(M("x.jpg")) is None                 # not read yet
    assert ColorKey().key(Photo(path=Path("y.jpg"), color="")) is None   # couldn't tell
    assert ColorKey().key(Photo(path=Path("z.jpg"), color="Teal"))[1] == COLOR_NAMES.index("Teal")


def test_color_reading_can_be_cancelled(tmp_path):
    for n in range(6):
        Image.new("RGB", (100, 100), (220, 30, 30)).save(tmp_path / f"{n}.jpg")
    s = PhotoSortSession()
    s.scan(tmp_path, SortSettings())
    assert s.ensure_colors(cancelled=lambda: True) == 0
    assert all(p.color is None for p in s.photos)              # nothing half-done; it can run again later
    assert s.ensure_colors() == 6


def test_demo_colors_and_color_then_date(tmp_path):
    from placesorter.demo import make_demo_library
    s = PhotoSortSession()
    s.scan(make_demo_library(tmp_path / "demo"), SortSettings())
    by_color = SortSettings(sort_by=SortBy.COLOR, then_by=SortBy.DATE)
    s.ensure_colors()
    plan = s.build_plan(by_color)
    names = [g.folder_name() for g in plan.groups]
    assert names == ["Orange", "Green", "Blue", "Brown", "Black & white"]   # sunset, zoo, sky, museum, b&w
    orange = plan.groups[0]
    assert [c.folder_name() for c in orange.children] == ["2026-06-14"]


def test_cli_sort_by_color(tmp_path, capsys):
    from placesorter.cli import main
    src = tmp_path / "src"
    src.mkdir()
    Image.new("RGB", (200, 150), (60, 170, 70)).save(src / "leaf.jpg")
    Image.new("RGB", (200, 150), (240, 220, 40)).save(src / "sun.jpg")
    assert main([str(src), str(tmp_path / "out"), "--dry-run", "--sort-by", "color"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("Yellow") and out[1].startswith("Green")


def test_icon_is_drawn_at_every_size(tmp_path):
    from placesorter.icon import ICO_SIZES, draw_icon, save_ico
    for size in (16, 256):
        img = draw_icon(size)
        assert img.size == (size, size) and img.mode == "RGBA"
        assert img.getpixel((0, 0))[3] == 0  # the corners stay clear
    path = tmp_path / "icon.ico"
    save_ico(path)
    with Image.open(path) as ico:
        assert set(ICO_SIZES) <= {s[0] for s in ico.info["sizes"]}


def test_self_test_checks_the_whole_app(tmp_path, monkeypatch):
    """The Windows build runs this to prove the packaged app really works."""
    tk = pytest.importorskip("tkinter")
    for lib in ("av", "pillow_heif", "holidays"):
        pytest.importorskip(lib)
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    from placesorter import gui
    for name in ("showerror", "showwarning", "showinfo"):  # put them back afterwards
        monkeypatch.setattr(gui.messagebox, name, getattr(gui.messagebox, name))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    app = gui.PlaceSorterApp(root)
    report = tmp_path / "report.txt"
    root.after(0, gui.self_test, app, report)
    root.mainloop()  # self_test closes the window when it is done
    text = report.read_text(encoding="utf-8")
    assert app.self_test_ok, text
    assert "ok: " in text and "6 places, 3 videos" in text
