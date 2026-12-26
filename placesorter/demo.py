"""A made-up photo library for trying the app: "a weekend in Chicago".

    python -m placesorter.demo [FOLDER]     # just make the photos
    python run.py --demo                    # make them and open the app

The pictures are drawn, not real, but their metadata is realistic and covers
every case the app handles: an iPhone with GPS (JPEG and HEIC), a camera with
no GPS whose photos are matched by time, indoor shots without a GPS fix,
screenshots and scans with no metadata at all, portrait and landscape, small
to large files, and one damaged file. Places are public landmarks.

There are short videos too (when PyAV is installed): iPhone MOV files with GPS,
one filmed upright (stored sideways, like a real phone does), and a camera MP4
without GPS that is matched by time.
"""
from __future__ import annotations

import math
import os
import random
import sys
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PIL import ExifTags, Image, ImageDraw, ImageFilter, ImageOps

from .exif_reader import HEIF_SUPPORTED
from .video_reader import VIDEO_SUPPORTED

DEMO_FOLDER_NAME = "Chicago weekend"
DAMAGED_NAME = "IMG_4199.jpg"  # a broken file, to show how unreadable photos are skipped
# Bump when the demo pictures change, so an older demo folder is rebuilt rather than reused.
DEMO_VERSION = 2
_VERSION_FILE = ".demo-version"  # hidden, so it isn't sorted with the photos

IPHONE = ("Apple", "iPhone 15 Pro")
CAMERA = ("Canon", "Canon EOS R6")

RGB = Tuple[int, int, int]


# ---------------------------------------------------------------- drawing

def _gradient(draw: ImageDraw.ImageDraw, box, top: RGB, bottom: RGB) -> None:
    x0, y0, x1, y1 = box
    h = max(1, y1 - y0)
    for i in range(h):
        t = i / h
        draw.line([(x0, y0 + i), (x1, y0 + i)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))


def _skyline(d, rng, w, h, base, colour, lit=None) -> None:
    x = -10
    while x < w:
        bw = rng.randint(w // 22, w // 9)
        bh = rng.randint(h // 8, int(h * 0.42))
        d.rectangle([x, base - bh, x + bw, base], fill=colour)
        if lit:
            for wy in range(base - bh + 8, base - 6, 14):
                for wx in range(x + 5, x + bw - 6, 11):
                    if rng.random() < 0.45:
                        d.rectangle([wx, wy, wx + 4, wy + 6], fill=lit)
        x += bw + rng.randint(0, 6)


def _city(rng, w, h):
    im = Image.new("RGB", (w, h)); d = ImageDraw.Draw(im)
    _gradient(d, (0, 0, w, h), (118, 170, 224), (214, 232, 246))
    d.ellipse([w * 0.74, h * 0.10, w * 0.86, h * 0.26], fill=(255, 238, 180))
    _skyline(d, rng, w, h, int(h * 0.70), (92, 108, 132))
    _skyline(d, rng, w, h, int(h * 0.74), (66, 80, 102))
    d.rectangle([0, int(h * 0.74), w, h], fill=(150, 160, 150))
    # a big shiny sculpture in the park
    d.ellipse([w * 0.30, h * 0.55, w * 0.62, h * 0.86], fill=(190, 200, 214), outline=(140, 150, 168), width=4)
    d.ellipse([w * 0.36, h * 0.60, w * 0.50, h * 0.70], fill=(232, 238, 246))
    return im


def _museum(rng, w, h):
    im = Image.new("RGB", (w, h), (236, 228, 214)); d = ImageDraw.Draw(im)
    d.rectangle([0, int(h * 0.78), w, h], fill=(150, 112, 80))
    for i in range(3):
        x0 = int(w * (0.08 + i * 0.31)); y0 = int(h * 0.20)
        fw, fh = int(w * 0.22), int(h * 0.36)
        d.rectangle([x0 - 8, y0 - 8, x0 + fw + 8, y0 + fh + 8], fill=(168, 132, 70))
        _gradient(d, (x0, y0, x0 + fw, y0 + fh),
                  tuple(rng.randint(60, 220) for _ in range(3)), tuple(rng.randint(60, 220) for _ in range(3)))
        d.ellipse([x0 + fw * 0.3, y0 + fh * 0.3, x0 + fw * 0.7, y0 + fh * 0.7],
                  fill=tuple(rng.randint(30, 250) for _ in range(3)))
    return im


def _pier(rng, w, h):
    im = Image.new("RGB", (w, h)); d = ImageDraw.Draw(im)
    _gradient(d, (0, 0, w, int(h * 0.62)), (96, 160, 226), (196, 224, 248))
    _gradient(d, (0, int(h * 0.62), w, h), (52, 112, 168), (28, 72, 120))
    for _ in range(40):
        x, y = rng.randint(0, w), rng.randint(int(h * 0.64), h)
        d.line([(x, y), (x + rng.randint(10, 40), y)], fill=(120, 176, 220), width=2)
    cx, cy, r = w * 0.66, h * 0.36, h * 0.24  # Ferris wheel
    for k in range(16):
        a = 2 * math.pi * k / 16
        d.line([(cx, cy), (cx + r * math.cos(a), cy + r * math.sin(a))], fill=(240, 240, 245), width=3)
        d.ellipse([cx + r * math.cos(a) - 7, cy + r * math.sin(a) - 7, cx + r * math.cos(a) + 7,
                   cy + r * math.sin(a) + 7], fill=(220, 60, 60))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(240, 240, 245), width=5)
    d.polygon([(cx - 40, h * 0.62), (cx, cy), (cx + 40, h * 0.62)], outline=(230, 230, 236), width=5)
    d.rectangle([0, int(h * 0.60), int(w * 0.85), int(h * 0.64)], fill=(120, 96, 80))
    return im


def _park(rng, w, h):
    im = Image.new("RGB", (w, h)); d = ImageDraw.Draw(im)
    _gradient(d, (0, 0, w, h), (126, 186, 236), (226, 240, 250))
    d.ellipse([-w * 0.2, h * 0.34, w * 0.7, h * 1.3], fill=(98, 160, 84))
    d.ellipse([w * 0.3, h * 0.40, w * 1.3, h * 1.4], fill=(76, 140, 70))
    for _ in range(9):
        x = rng.randint(0, w); y = rng.randint(int(h * 0.40), int(h * 0.75)); s = rng.randint(h // 12, h // 7)
        d.rectangle([x - 5, y, x + 5, y + s], fill=(96, 70, 48))
        d.ellipse([x - s * 0.7, y - s, x + s * 0.7, y + s * 0.3], fill=(52, rng.randint(110, 150), 60))
    return im


def _beach(rng, w, h):
    im = Image.new("RGB", (w, h)); d = ImageDraw.Draw(im)
    _gradient(d, (0, 0, w, int(h * 0.5)), (88, 164, 232), (200, 228, 248))
    _gradient(d, (0, int(h * 0.5), w, int(h * 0.68)), (40, 132, 190), (80, 170, 206))
    _gradient(d, (0, int(h * 0.68), w, h), (232, 212, 164), (214, 190, 140))
    d.ellipse([w * 0.12, h * 0.10, w * 0.22, h * 0.24], fill=(255, 236, 160))
    ux = w * rng.uniform(0.45, 0.75)
    d.line([(ux, h * 0.62), (ux, h * 0.88)], fill=(90, 80, 70), width=5)
    d.pieslice([ux - w * 0.10, h * 0.55, ux + w * 0.10, h * 0.73], 180, 360,
               fill=rng.choice([(230, 80, 70), (250, 190, 60), (70, 150, 220)]))
    return im


def _sunset(rng, w, h):
    """The skyline from the beach at sunset (in June, Chicago's sun sets around 8:30 pm)."""
    im = Image.new("RGB", (w, h)); d = ImageDraw.Draw(im)
    _gradient(d, (0, 0, w, int(h * 0.72)), (236, 120, 84), (252, 186, 96))
    d.ellipse([w * 0.58, h * 0.46, w * 0.72, h * 0.64], fill=(255, 226, 150))
    _skyline(d, rng, w, h, int(h * 0.72), (78, 46, 52), lit=(255, 214, 120))
    _gradient(d, (0, int(h * 0.72), w, h), (226, 128, 76), (150, 78, 62))  # the lake reflecting it
    for _ in range(30):
        x, y = rng.randint(0, w), rng.randint(int(h * 0.74), h)
        d.line([(x, y), (x + rng.randint(10, 40), y)], fill=(252, 190, 120), width=2)
    return im


def _map_screenshot(rng, w, h):
    im = Image.new("RGB", (w, h), (238, 240, 236)); d = ImageDraw.Draw(im)
    for _ in range(14):
        if rng.random() < 0.5:
            y = rng.randint(0, h); d.line([(0, y), (w, y + rng.randint(-40, 40))], fill=(255, 255, 255), width=10)
        else:
            x = rng.randint(0, w); d.line([(x, 0), (x + rng.randint(-40, 40), h)], fill=(255, 255, 255), width=10)
    d.rectangle([0, 0, w * 0.25, h], fill=(170, 210, 236))  # the lake
    pts = [(w * 0.4, h * 0.8), (w * 0.5, h * 0.6), (w * 0.62, h * 0.55), (w * 0.7, h * 0.3)]
    d.line(pts, fill=(47, 111, 237), width=12, joint="curve")
    px, py = pts[-1]
    d.ellipse([px - 22, py - 22, px + 22, py + 22], fill=(220, 60, 60))
    d.rectangle([0, 0, w, h * 0.06], fill=(250, 250, 252))
    d.rounded_rectangle([w * 0.05, h * 0.08, w * 0.95, h * 0.13], radius=20, fill=(255, 255, 255))
    return im


def _receipt(rng, w, h):
    im = Image.new("RGB", (w, h), (246, 244, 238)); d = ImageDraw.Draw(im)
    d.rectangle([w * 0.18, h * 0.04, w * 0.82, h * 0.96], fill=(255, 255, 255))
    y = h * 0.10
    while y < h * 0.9:
        d.rectangle([w * 0.24, y, w * rng.uniform(0.45, 0.76), y + 10], fill=(150, 150, 156))
        y += rng.randint(26, 44)
    return im


SCENES: dict = {"city": _city, "museum": _museum, "pier": _pier, "park": _park,
                "beach": _beach, "sunset": _sunset, "map": _map_screenshot, "receipt": _receipt}


# ---------------------------------------------------------------- the library

@dataclass
class DemoShot:
    """One made-up photo: its file name, what it shows, and the metadata to write."""

    name: str
    scene: str
    when: datetime
    camera: Optional[Tuple[str, str]] = IPHONE   # None: no EXIF at all
    place: Optional[Tuple[float, float]] = None  # None: no GPS
    size: Tuple[int, int] = (2016, 1512)        # as shown (portrait videos are stored sideways)
    fmt: str = "JPEG"                            # JPEG, HEIF, PNG, or MOV / MP4 for videos
    mono: bool = False                           # shot in the camera's black-and-white mode


MILLENNIUM_PARK = (41.88265, -87.62260)
ART_INSTITUTE = (41.87960, -87.62370)
NAVY_PIER = (41.89170, -87.60860)
LINCOLN_PARK_ZOO = (41.92110, -87.63400)
MONTROSE_BEACH = (41.96360, -87.63850)
NORTH_AVE_BEACH = (41.91450, -87.62350)


def demo_shots() -> List[DemoShot]:
    """The weekend, in order. Times and places are chosen so each sort shows something."""
    sat, sun = datetime(2026, 6, 13), datetime(2026, 6, 14)
    t = lambda day, hh, mm: day + timedelta(hours=hh, minutes=mm)  # noqa: E731
    shots = [
        # Saturday morning: Millennium Park, iPhone and a camera without GPS
        DemoShot("IMG_4101.jpg", "city", t(sat, 9, 12), place=MILLENNIUM_PARK),
        DemoShot("IMG_4102.heic", "city", t(sat, 9, 14), place=MILLENNIUM_PARK, fmt="HEIF"),
        DemoShot("IMG_4103.jpg", "city", t(sat, 9, 21), place=MILLENNIUM_PARK, size=(1512, 2016)),
        DemoShot("IMG_4104.jpg", "park", t(sat, 9, 30), place=MILLENNIUM_PARK),
        DemoShot("_MG_0211.jpg", "city", t(sat, 9, 25), camera=CAMERA, size=(4800, 3200)),
        DemoShot("IMG_4105.MOV", "city", t(sat, 9, 27), place=MILLENNIUM_PARK, size=(1920, 1080), fmt="MOV"),
        DemoShot("_MG_0214.jpg", "city", t(sat, 9, 38), camera=CAMERA, size=(4800, 3200), mono=True),
        # Art Institute next door (~350 m): one GPS fix, indoors no fix
        DemoShot("IMG_4110.jpg", "city", t(sat, 10, 28), place=ART_INSTITUTE),
        DemoShot("IMG_4111.jpg", "museum", t(sat, 10, 41)),
        DemoShot("IMG_4112.heic", "museum", t(sat, 10, 55), fmt="HEIF"),
        DemoShot("IMG_4113.jpg", "museum", t(sat, 11, 9), size=(1512, 2016)),
        # Saturday afternoon: Navy Pier
        DemoShot("IMG_4120.jpg", "pier", t(sat, 13, 5), place=NAVY_PIER),
        DemoShot("IMG_4121.heic", "pier", t(sat, 13, 11), place=NAVY_PIER, fmt="HEIF"),
        DemoShot("IMG_4122.jpg", "pier", t(sat, 13, 26), place=NAVY_PIER, size=(1512, 2016)),
        DemoShot("IMG_4123.jpg", "pier", t(sat, 13, 48), place=NAVY_PIER),
        DemoShot("_MG_0230.jpg", "pier", t(sat, 13, 40), camera=CAMERA, size=(4800, 3200)),
        DemoShot("IMG_4124.MOV", "pier", t(sat, 13, 35), place=NAVY_PIER, size=(1080, 1920), fmt="MOV"),
        DemoShot("Screenshot 2026-06-13 at 13.32.png", "map", t(sat, 13, 32), camera=None,
                 size=(590, 1278), fmt="PNG"),
        # Sunday: zoo, beach, skyline at sunset
        DemoShot("IMG_4140.jpg", "park", t(sun, 10, 4), place=LINCOLN_PARK_ZOO),
        DemoShot("IMG_4141.jpg", "park", t(sun, 10, 19), place=LINCOLN_PARK_ZOO),
        DemoShot("IMG_4142.heic", "park", t(sun, 10, 37), place=LINCOLN_PARK_ZOO, fmt="HEIF"),
        DemoShot("IMG_4143.jpg", "park", t(sun, 10, 52), place=LINCOLN_PARK_ZOO, size=(1512, 2016)),
        DemoShot("IMG_4150.jpg", "beach", t(sun, 15, 2), place=MONTROSE_BEACH),
        DemoShot("IMG_4151.jpg", "beach", t(sun, 15, 9), place=MONTROSE_BEACH),
        DemoShot("IMG_4152.jpg", "beach", t(sun, 15, 31), place=MONTROSE_BEACH, size=(1512, 2016)),
        DemoShot("IMG_4153.heic", "beach", t(sun, 15, 47), place=MONTROSE_BEACH, fmt="HEIF"),
        DemoShot("_MG_0251.jpg", "beach", t(sun, 15, 20), camera=CAMERA, size=(4800, 3200)),
        DemoShot("MVI_0252.MP4", "beach", t(sun, 15, 24), camera=CAMERA, size=(1920, 1080), fmt="MP4"),
        DemoShot("IMG_4160.jpg", "sunset", t(sun, 20, 41), place=NORTH_AVE_BEACH),
        DemoShot("IMG_4161.jpg", "sunset", t(sun, 20, 44), place=NORTH_AVE_BEACH),
        DemoShot("Scan - parking receipt.png", "receipt", t(sun, 21, 5), camera=None,
                 size=(1000, 1400), fmt="PNG"),
    ]
    if not VIDEO_SUPPORTED:  # no video writer: leave the videos out
        shots = [s for s in shots if s.fmt not in VIDEO_FORMATS]
    if not HEIF_SUPPORTED:  # no HEIC writer: same photos as JPEG
        shots = [replace(s, name=s.name.replace(".heic", ".jpg"), fmt="JPEG") if s.fmt == "HEIF" else s
                 for s in shots]
    return shots


def _dms(value: float):
    value = abs(value)
    d = int(value)
    m = int((value - d) * 60)
    s = round((value - d - m / 60) * 3600, 3)
    return (float(d), float(m), s)


def _exif(shot: DemoShot, rng: random.Random) -> Image.Exif:
    """EXIF for a shot: camera, date taken and (if it has a place) a GPS position."""
    exif = Image.Exif()
    make, model = shot.camera
    exif[ExifTags.Base.Make] = make
    exif[ExifTags.Base.Model] = model
    exif.get_ifd(ExifTags.IFD.Exif)[ExifTags.Base.DateTimeOriginal] = shot.when.strftime("%Y:%m:%d %H:%M:%S")
    if shot.place:
        # wander a few dozen metres around the spot, like walking around taking pictures
        lat = shot.place[0] + rng.uniform(-0.0003, 0.0003)
        lon = shot.place[1] + rng.uniform(-0.0004, 0.0004)
        exif[ExifTags.Base.GPSInfo] = {1: "N" if lat >= 0 else "S", 2: _dms(lat),
                                       3: "E" if lon >= 0 else "W", 4: _dms(lon)}
    return exif


VIDEO_FORMATS = ("MOV", "MP4")
VIDEO_SECONDS, VIDEO_FPS = 4, 12  # short and low frame rate: quick to make, tiny files


def _write_video(path: Path, shot: DemoShot, rng: random.Random) -> None:
    """A few seconds of slow pan across the scene, with phone- or camera-style metadata."""
    import av  # only needed here; the caller checks VIDEO_SUPPORTED
    from datetime import timezone

    w, h = shot.size
    portrait = h > w
    # Draw a scene a bit wider than the frame, then pan across it.
    scene = SCENES[shot.scene](rng, 800 if not portrait else 600, 600 if not portrait else 800)
    wide = scene.resize((int(w * 1.25), h), Image.BICUBIC).filter(ImageFilter.SMOOTH)

    fmt = "mov" if shot.fmt == "MOV" else "mp4"
    options = {"movflags": "use_metadata_tags"}  # keep custom tags such as make, model, Apple's keys
    with av.open(str(path), "w", format=fmt, options=options) as out:
        # creation_time is UTC; write the shot's local time as UTC so it reads back the same here.
        utc = shot.when.astimezone().astimezone(timezone.utc)
        out.metadata["creation_time"] = utc.strftime("%Y-%m-%dT%H:%M:%S.000000Z")
        make, model = shot.camera
        if shot.fmt == "MOV":  # iPhone: Apple's keys, with local time and ISO 6709 GPS
            local = shot.when.astimezone()
            out.metadata["com.apple.quicktime.creationdate"] = local.strftime("%Y-%m-%dT%H:%M:%S%z")
            out.metadata["com.apple.quicktime.make"] = make
            out.metadata["com.apple.quicktime.model"] = model
            if shot.place:
                lat = shot.place[0] + rng.uniform(-0.0003, 0.0003)
                lon = shot.place[1] + rng.uniform(-0.0004, 0.0004)
                out.metadata["com.apple.quicktime.location.ISO6709"] = f"{lat:+08.4f}{lon:+09.4f}+004.000/"
        else:  # a camera: plain make/model, no GPS
            out.metadata["make"], out.metadata["model"] = make, model

        stream = out.add_stream("libx264" if "libx264" in av.codecs_available else "mpeg4", rate=VIDEO_FPS)
        # Phones store upright video sideways plus "turn it 90°"; do the same.
        stored_w, stored_h = (h, w) if portrait else (w, h)
        stream.codec_context.width, stream.codec_context.height = stored_w, stored_h
        stream.codec_context.pix_fmt = "yuv420p"
        stream.codec_context.options = {"preset": "ultrafast"}
        if portrait:
            stream.set_display_rotation(-90)  # shown turned 90° clockwise
        frames = VIDEO_SECONDS * VIDEO_FPS
        for i in range(frames):
            x = int((wide.width - w) * i / max(1, frames - 1))
            frame = wide.crop((x, 0, x + w, h))
            if portrait:
                frame = frame.rotate(90, expand=True)  # stored sideways
            for packet in stream.encode(av.VideoFrame.from_image(frame)):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)


def make_demo_library(folder: Path, progress: Optional[Callable[[int, int], None]] = None) -> Path:
    """Write the demo photos and videos into ``folder`` (created if needed) and return it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    shots = demo_shots()
    for i, shot in enumerate(shots, 1):
        rng = random.Random(shot.name)
        path = folder / shot.name
        if shot.fmt in VIDEO_FORMATS:
            _write_video(path, shot, rng)
            os.utime(path, (shot.when.timestamp(),) * 2)
            if progress:
                progress(i, len(shots))
            continue
        w, h = shot.size
        base = SCENES[shot.scene](rng, 800 if w >= h else 600, 600 if w >= h else 800)
        img = base.resize((w, h), Image.BICUBIC).filter(ImageFilter.SMOOTH)
        if shot.mono:
            img = ImageOps.grayscale(img).convert("RGB")
        if shot.camera is None:
            img.save(path, shot.fmt)
        elif shot.fmt == "HEIF":
            img.save(path, "HEIF", quality=70, exif=_exif(shot, rng).tobytes())
        else:
            img.save(path, shot.fmt, quality=88, exif=_exif(shot, rng))
        stamp = shot.when.timestamp()
        os.utime(path, (stamp, stamp))  # files without metadata get their date from this
        if progress:
            progress(i, len(shots))
    (folder / DAMAGED_NAME).write_bytes(b"\xff\xd8\xff\xe0 damaged during copy")  # shows up as skipped
    (folder / _VERSION_FILE).write_text(str(DEMO_VERSION))
    return folder


def demo_library_complete(folder: Path) -> bool:
    """True when every demo file is already in ``folder``, made by this version of the demo.

    Lets the app reuse an existing library, but rebuild one that was only half
    written (the app closed mid-way), partly moved away by a "Move" sort,
    thinned out by the system cleaning its temporary folder, or made by an
    older version with different pictures.
    """
    folder = Path(folder)
    try:
        if (folder / _VERSION_FILE).read_text().strip() != str(DEMO_VERSION):
            return False
    except OSError:
        return False
    names = [s.name for s in demo_shots()] + [DAMAGED_NAME]
    return all((folder / n).is_file() for n in names)


def default_demo_folder() -> Path:
    """Where the app keeps the demo photos: a folder in the system's temp space."""
    return Path(tempfile.gettempdir()) / "Photo Place Sorter demo" / DEMO_FOLDER_NAME


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    folder = Path(argv[0]).expanduser() if argv else default_demo_folder()
    make_demo_library(folder, lambda i, n: print(f"\r{i}/{n} photos", end="", flush=True))
    print(f"\nDemo photos are in: {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
