"""Regenerate the README screenshots and demo GIF (macOS only).

    .venv/bin/pip install -r requirements-dev.txt
    .venv/bin/python tools/capture_demo.py

Opens the app on the demo photo library, steps through it, and captures only
the app's own window (other windows on screen are never recorded). The first
run asks for permission: System Settings > Privacy & Security > Screen &
System Audio Recording, then allow your terminal or editor.

Writes docs/images/*.png and docs/images/demo.gif.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "images"
WIDTH = 1240          # window size in the pictures
HEIGHT = 800
GIF_WIDTH = 960       # smaller GIF keeps the README fast to load
FRAME_MS = 2600       # how long each GIF frame stays up

# A throwaway home folder, so the paths in the pictures read "~/Pictures/..."
# instead of showing a real home or temp folder.
FAKE_HOME = Path(tempfile.mkdtemp(prefix="pps-capture-"))
os.environ["HOME"] = str(FAKE_HOME)
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from placesorter import gui  # noqa: E402
from placesorter.sorting import SortBy  # noqa: E402

try:
    import Quartz  # noqa: E402
except ImportError:
    sys.exit("Needs the Quartz bindings: .venv/bin/pip install -r requirements-dev.txt")


def window_id() -> int:
    """This process's main window, found by owner and size (menus are excluded)."""
    wins = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID)
    mine = [w for w in wins if w.get("kCGWindowOwnerPID") == os.getpid() and w.get("kCGWindowLayer") == 0
            and w["kCGWindowBounds"]["Width"] > 400 and w["kCGWindowBounds"]["Height"] > 300]
    if not mine:
        raise RuntimeError("could not find the app window")
    return max(mine, key=lambda w: w["kCGWindowBounds"]["Width"])["kCGWindowNumber"]


class Capture:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.app = gui.PlaceSorterApp(self.root)
        self.root.geometry(f"{WIDTH}x{HEIGHT}+40+40")
        self.frames: list = []
        self.steps = [
            (self.step_empty, 1200),
            (self.step_load, 0),
            (self.step_place, 2500),
            (self.step_photo, 2000),
            (self.step_video, 2200),
            (self.step_wider, 2000),
            (self.step_two_levels, 2200),
            (self.step_date, 2000),
        ]

    # ---- driving the app ----

    def run(self) -> None:
        self.root.report_callback_exception = self.crash
        self.root.after(800, self.next_step)
        self.root.mainloop()

    def crash(self, *exc) -> None:
        import traceback
        traceback.print_exception(*exc)
        self.root.destroy()
        sys.exit(1)

    def next_step(self) -> None:
        if not self.steps:
            self.finish()
            return
        step, wait = self.steps.pop(0)
        step()
        self.root.after(wait, self.when_idle)

    def when_idle(self) -> None:
        if self.app.task.running:
            self.root.after(100, self.when_idle)
        else:
            self.root.after(300, self.next_step)

    def shot(self, name: str, gif: bool = True) -> Path:
        self.root.update()
        path = OUT / f"{name}.png"
        subprocess.run(["screencapture", "-x", "-o", f"-l{window_id()}", str(path)], check=True)
        if gif:
            self.frames.append(path)
        return path

    def shot_when_previewed(self, name: str, tries: int = 0) -> None:
        """Take the picture once the large preview has loaded (video frames take a moment)."""
        if self.app.preview.image.cget("image") or tries > 50:
            self.root.after(300, lambda: self.shot(name))
        else:
            self.root.after(100, self.shot_when_previewed, name, tries + 1)

    def select_group(self, index: int = 0) -> None:
        """Open and select the index-th top-level folder in the list."""
        groups = self.app.tree.get_children()
        self.app.tree.item(groups[index], open=True)
        self.app.tree.selection_set(groups[index])
        self.app.tree.see(groups[index])

    def select_file(self, name: str) -> None:
        path = next(it[1].path for it in self.app._items.values() if it[0] == "photo" and it[1].name == name)
        self.app._select_photo(path)

    def set_sort(self, sort_by: SortBy, then_by: SortBy = None) -> None:
        self.app.sort_by_var.set(sort_by.label)
        self.app._on_sort_by_changed()
        self.app.then_by_var.set(then_by.label if then_by else gui.NO_SUBFOLDERS)
        self.app._on_sort_by_changed()

    # ---- the story ----

    def step_empty(self) -> None:
        self.root.after(900, lambda: self.shot("01-start"))

    def step_load(self) -> None:
        self.app.load_demo(FAKE_HOME / "Pictures" / "Chicago weekend")

    def step_place(self) -> None:
        self.select_group(0)
        self.root.after(2000, lambda: self.shot("02-places"))

    def step_photo(self) -> None:
        self.select_file("IMG_4102.heic")
        self.shot_when_previewed("03-photo")

    def step_video(self) -> None:
        self.select_file("IMG_4124.MOV")  # filmed upright on an iPhone
        self.shot_when_previewed("04-video")

    def step_wider(self) -> None:
        self.app._set_radius_m(500)
        self.root.after(400, lambda: (self.select_group(0), self.root.after(1300, lambda: self.shot("05-wider"))))

    def step_two_levels(self) -> None:
        self.app._set_radius_m(100)
        self.set_sort(SortBy.MEDIA, then_by=SortBy.PLACE)
        self.select_file("MVI_0252.MP4")  # camera video, no GPS: in Videos / Place 05 by time
        self.shot_when_previewed("06-photo-or-video-then-place")

    def step_date(self) -> None:
        self.set_sort(SortBy.DATE)
        self.select_group(0)
        self.root.after(1600, lambda: self.shot("07-by-date"))

    # ---- output ----

    def finish(self) -> None:
        self.root.destroy()
        frames = []
        for path in self.frames:
            img = Image.open(path).convert("RGB")
            # On a Retina screen the capture is 2x; store stills at 1x, crisp enough and much smaller.
            if img.width >= WIDTH * 1.5:
                img = img.resize((img.width // 2, img.height // 2), Image.LANCZOS)
            img.save(path, optimize=True)
            gif = img.resize((GIF_WIDTH, round(img.height * GIF_WIDTH / img.width)), Image.LANCZOS)
            frames.append(gif.quantize(colors=255, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))
        frames[0].save(OUT / "demo.gif", save_all=True, append_images=frames[1:],
                       duration=FRAME_MS, loop=0, optimize=True)
        for p in sorted(OUT.iterdir()):
            print(f"{p.relative_to(ROOT)}  {p.stat().st_size // 1024} KB")


def main() -> None:
    if sys.platform != "darwin":
        sys.exit("This capture script uses macOS screencapture.")
    OUT.mkdir(parents=True, exist_ok=True)
    for old in list(OUT.glob("*.png")) + list(OUT.glob("*.gif")):  # no stale pictures left behind
        old.unlink()
    try:
        Capture().run()
    finally:
        import shutil
        shutil.rmtree(FAKE_HOME, ignore_errors=True)


if __name__ == "__main__":
    main()
