"""Desktop window (Tkinter, ships with Python on macOS and Windows)."""
from __future__ import annotations

import math
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Dict, List, Optional, Tuple

from . import APP_NAME, __version__
from . import theme
from . import demo
from .exif_reader import IMAGE_EXTENSIONS, MEDIA_EXTENSIONS
from .models import Photo, PhotoGroup, Placement, SortPlan, count_items
from .occasions import (HOLIDAYS_SUPPORTED, MONTHS, Occasion, country_choices, guess_country,
                        load_occasions, load_settings, save_occasions, save_settings)
from .organizer import SortResult, TransferMode
from .service import PhotoSortSession, SortSettings
from .sorting import DATE_GRANULARITIES, SortBy
from .thumbnails import ThumbnailLoader
from .video_reader import VIDEO_EXTENSIONS, format_duration, video_size_label

try:  # Pillow's Tk bridge; previews are simply hidden if it's missing
    from PIL import ImageTk
except Exception:  # pragma: no cover - depends on install
    ImageTk = None

def display_path(path) -> str:
    """A path as people read it: '~/Pictures/Trip' rather than '/Users/me/Pictures/Trip'.

    Uses the system's own separator, so Windows shows '~\\Pictures\\Trip'.
    """
    p = Path(path).expanduser()
    home = Path.home()
    try:
        return str(Path("~") / p.relative_to(home)) if p != home else "~"
    except ValueError:
        return str(p)


def plural(n: int, word: str) -> str:
    """'1 photo', '3 photos'."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def wheel_units(delta: int, platform: str, tk_version: float) -> int:
    """How many lines to scroll for one mouse-wheel event (negative = up).

    Tk reports wheel movement differently by version and system: Tk 8.6 on a
    Mac sends small numbers (1, 2, 3 ...), while Windows, Linux and every Tk 9
    send 120 per wheel notch. Treating 120 as 120 lines would jump to the end
    of the panel, so those are divided down, keeping at least one line.
    """
    if delta == 0:
        return 0
    if platform == "darwin" and tk_version < 8.7:
        return -delta
    lines = int(delta / 120)
    return -lines if lines else (-1 if delta > 0 else 1)


DISTANCE_PRESETS = [("Same room / spot (15 m)", 15), ("Same building / lot (50 m)", 50),
                    ("Same block (100 m)", 100), ("Same neighborhood (500 m)", 500),
                    ("Same town (5 km)", 5000)]


class BackgroundTask:
    """Runs a function off the UI thread and hands results back via a queue."""

    def __init__(self, root: tk.Misc) -> None:
        self.root = root
        self.events: "queue.Queue[tuple]" = queue.Queue()
        self.cancel_flag = threading.Event()
        self.running = False

    def start(self, work: Callable, on_done: Callable, on_progress: Callable[[int, int], None]) -> None:
        """Run ``work(progress, cancelled)`` on a thread; ``on_done(result, error)`` runs on the UI thread."""
        self.cancel_flag.clear()
        self.running = True

        def runner():
            try:
                result = work(lambda i, n: self.events.put(("progress", i, n)), self.cancel_flag.is_set)
                self.events.put(("done", result, None))
            except Exception as exc:  # surface any crash in the UI
                self.events.put(("done", None, exc))

        threading.Thread(target=runner, daemon=True).start()
        self._poll(on_done, on_progress)

    def _poll(self, on_done, on_progress) -> None:
        """Pass the worker's messages to the UI; Tk widgets may only be touched from this thread."""
        try:
            while True:
                kind, a, b = self.events.get_nowait()
                if kind == "progress":
                    on_progress(a, b)
                else:
                    self.running = False
                    on_done(a, b)
                    return
        except queue.Empty:
            pass
        self.root.after(80, self._poll, on_done, on_progress)

    def cancel(self) -> None:
        self.cancel_flag.set()


PLACEMENT_TEXT = {
    Placement.GPS: "its own GPS position",
    Placement.TIME_MATCH: "time: no GPS, taken close in time to a photo here",
    Placement.NO_LOCATION: "no GPS and nothing taken close in time",
    Placement.METADATA: "its metadata",
    Placement.ESTIMATED: "the file's date (the photo has no date of its own)",
    Placement.UNKNOWN: "missing information",
}


def photo_detail_rows(photo: Photo, group: Optional[PhotoGroup] = None,
                      how: Optional[Placement] = None) -> List[Tuple[str, str]]:
    """(label, value) facts shown under a photo's or video's preview."""
    if photo.taken_at:
        taken = photo.taken_at.strftime("%Y-%m-%d %H:%M")
    elif photo.modified_at:
        taken = f"unknown (file date {photo.modified_at:%Y-%m-%d %H:%M})"
    else:
        taken = "unknown"
    size = ""
    if photo.width and photo.height:
        if photo.is_video:  # '1080p (1920 × 1080)'
            size = f"{video_size_label(photo.width, photo.height)} ({photo.width} × {photo.height})"
        else:               # '4032 × 3024 (12.2 MP)'
            size = f"{photo.width} × {photo.height} ({photo.width * photo.height / 1e6:.1f} MP)"
    rows = [("Taken", taken)]
    if photo.is_video and photo.duration is not None:
        rows.append(("Length", format_duration(photo.duration)))
    rows += [
        ("Location", str(photo.location) if photo.location else "no GPS"),
        ("Camera", photo.camera or "unknown"),
        ("File", " · ".join(b for b in (photo.file_type, size) if b) or "unknown"),
    ]
    if group is not None:
        rows.append(("Folder", group.folder_name()))
    if how is not None:
        rows.append(("Placed by", PLACEMENT_TEXT[how]))
    rows.append(("Path", str(photo.path)))
    return rows


def photo_details(photo: Photo, group: Optional[PhotoGroup] = None,
                  how: Optional[Placement] = None) -> str:
    """The same facts as one block of text."""
    return "\n".join(f"{k}:  {v}" for k, v in photo_detail_rows(photo, group, how))


def split_folder_name(name: str) -> Tuple[str, str]:
    """'Place 01 - 2026-06-02 - 41.88, -87.62' -> ('Place 01', '2026-06-02\n41.88, -87.62')."""
    head, sep, rest = name.partition(" - ")
    return (head, rest.replace(" - ", "\n")) if sep else (name, "")


class PreviewPanel(ttk.Frame):
    """Right-hand panel: a large preview of one photo or video, or thumbnails of a folder."""

    BIG = 280          # px, longest side of a single-photo preview
    THUMB = 88         # px, folder thumbnails
    COLUMNS = 3
    MAX_THUMBS = 12
    TEXT_WIDTH = 310   # px, where long text wraps
    WIDTH = 384        # px, starting width of the panel (its card included)

    def __init__(self, parent, fonts: "theme.Fonts", on_pick: Callable[[Path], None],
                 on_open: Callable[[Path], None]) -> None:
        super().__init__(parent)
        self.fonts = fonts
        self.on_pick, self.on_open = on_pick, on_open
        self.loader = ThumbnailLoader() if ImageTk else None
        self._ticket = 0
        self._targets: Dict[Tuple[str, int], tk.Label] = {}
        self._refs: List[object] = []      # Tk images must stay referenced
        self._current: Optional[Path] = None

        # Everything sits on a scrollable canvas, so tall content never gets cut off.
        self.canvas = tk.Canvas(self, background=theme.CARD, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._scrolled)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.body = ttk.Frame(self.canvas)
        self._body_id = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._body_id, width=e.width))
        self.bind("<Enter>", lambda _e: self._wheel(True))
        self.bind("<Leave>", lambda e: self._wheel(False, e))

        self.eyebrow = ttk.Label(self.body, style="Key.TLabel")
        self.eyebrow.pack(anchor="w")
        self.title = ttk.Label(self.body, style="Section.TLabel", wraplength=self.TEXT_WIDTH)
        self.title.pack(anchor="w")
        self.subtitle = ttk.Label(self.body, style="Hint.TLabel", wraplength=self.TEXT_WIDTH, justify=tk.LEFT)
        self.subtitle.pack(anchor="w", pady=(2, 12))

        box = self.BIG + 16
        self.image_box = tk.Frame(self.body, width=box, height=box, background=theme.TILE)
        self.image_box.pack_propagate(False)
        self.image: Optional[tk.Label] = None
        self._new_image_label()
        self.grid_box = ttk.Frame(self.body)
        self.details = ttk.Frame(self.body)
        self.details.columnconfigure(1, weight=1)
        self.open_btn = ttk.Button(self.body, text="Open photo", command=self._open_current)
        self.empty = tk.Canvas(self.body, width=box, height=120, background=theme.CARD,
                               highlightthickness=0, bd=0)
        self._draw_empty_icon()
        self.show_nothing()
        self.after(60, self._poll)

    # ---- what to show ----

    def show_nothing(self, text: str = "Click a photo or video to see it here, or click a folder "
                                       "to see thumbnails of what will go in it.") -> None:
        self._reset()
        self.eyebrow.configure(text="PREVIEW")
        self.title.configure(text="Nothing selected")
        self.subtitle.configure(text=text)
        self.empty.pack(anchor="w")

    def show_photo(self, photo: Photo, group: Optional[PhotoGroup], how: Optional[Placement],
                   where: str = "") -> None:
        """One photo or video, large, with its details and where it will go."""
        self._reset()
        self._current = photo.path
        self.eyebrow.configure(text="VIDEO" if photo.is_video else "PHOTO")
        self.open_btn.configure(text="Play video" if photo.is_video else "Open photo")
        self.title.configure(text=photo.name)
        target = where or (group.folder_name() if group else "")  # "Videos / Place 01 - ..."
        self.subtitle.configure(text=f"Goes to: {target}" if target else "")
        self._new_image_label()
        self.image.configure(text="Loading preview…")
        self.image_box.pack(anchor="w", pady=(0, 12))
        self._fill_details(photo_detail_rows(photo, None, how))
        self.details.pack(anchor="w", fill=tk.X)
        self.open_btn.pack(anchor="w", pady=(12, 0))
        self._load([(photo.path, self.BIG, self.image)])

    def show_group(self, group: PhotoGroup, where: str = "") -> None:
        """A folder: its name, how many files, and thumbnails of the first ones."""
        self._reset()
        n = len(group.photos)
        head, rest = split_folder_name(group.folder_name())
        self.eyebrow.configure(text="FOLDER")
        self.title.configure(text=head)
        bits = [count_items(group.photos)]
        if group.children:
            bits[0] += f" in {plural(len(group.children), 'subfolder')}"
        elif " / " in where:  # a subfolder: say which folder it is in
            bits.append(f"in {where.split(' / ')[0]}")
        if rest:
            bits.append(rest)
        elif group.first_taken:
            bits.append(group.date_label())
        self.subtitle.configure(text="\n".join(bits) + ("\n\nClick a thumbnail to see it larger." if n else ""))
        self.grid_box.pack(anchor="w")
        wanted = []
        cell_size = self.THUMB + 8
        for i, p in enumerate(group.photos[:self.MAX_THUMBS]):
            cell = tk.Frame(self.grid_box, width=cell_size, height=cell_size, background=theme.TILE,
                            cursor="hand2")
            cell.pack_propagate(False)
            cell.grid(row=i // self.COLUMNS, column=i % self.COLUMNS, padx=(0, 6), pady=(0, 6))
            label = tk.Label(cell, background=theme.TILE, foreground=theme.MUTED, text="…",
                             font=self.fonts.small, cursor="hand2")
            label.pack(expand=True)
            for w in (cell, label):
                w.bind("<Button-1>", lambda _e, path=p.path: self.on_pick(path))
                w.bind("<Enter>", lambda _e, c=cell, l=label: self._hover(c, l, True))
                w.bind("<Leave>", lambda _e, c=cell, l=label: self._hover(c, l, False))
            wanted.append((p.path, self.THUMB, label))
        if n > self.MAX_THUMBS:
            ttk.Label(self.grid_box, text=f"and {n - self.MAX_THUMBS} more", style="Hint.TLabel").grid(
                row=self.MAX_THUMBS // self.COLUMNS + 1, column=0, columnspan=self.COLUMNS,
                sticky="w", pady=(2, 0))
        self._load(wanted)

    def show_unreadable(self, photo: Photo) -> None:
        """A file that couldn't be read, with the reason."""
        self._reset()
        self.eyebrow.configure(text="SKIPPED")
        self.title.configure(text=photo.name)
        self.subtitle.configure(text="This file could not be read, so it won't be sorted.")
        self._fill_details([("Error", photo.error or "unknown"), ("Path", str(photo.path))])
        self.details.pack(anchor="w", fill=tk.X)

    # ---- internals ----

    def _new_image_label(self) -> None:
        """Replace the large-preview label with a fresh one.

        On macOS, a label that is hidden and shown again within moments (the
        list is rebuilt when the distance slider moves, then the same photo is
        reselected) is sometimes never redrawn, leaving an empty box. A new
        widget is always drawn, so each photo gets its own label.
        """
        if self.image is not None:
            self.image.destroy()
        self.image = tk.Label(self.image_box, background=theme.TILE, foreground=theme.MUTED,
                              font=self.fonts.small, text="")
        self.image.pack(expand=True)

    def _fill_details(self, rows: List[Tuple[str, str]]) -> None:
        for child in self.details.winfo_children():
            child.destroy()
        for r, (key, value) in enumerate(rows):
            ttk.Label(self.details, text=key, style="Key.TLabel").grid(
                row=r, column=0, sticky="nw", padx=(0, 12), pady=2)
            ttk.Label(self.details, text=value, wraplength=self.TEXT_WIDTH - 90, justify=tk.LEFT).grid(
                row=r, column=1, sticky="nw", pady=2)

    def _hover(self, cell: tk.Frame, label: tk.Label, on: bool) -> None:
        colour = theme.SELECT if on else theme.TILE
        cell.configure(background=colour)
        label.configure(background=colour)

    def _draw_empty_icon(self) -> None:
        c, x, y = self.empty, 2, 8
        c.create_rectangle(x, y, x + 120, y + 92, fill=theme.TILE, outline=theme.BORDER, width=2)
        c.create_polygon(x + 10, y + 80, x + 48, y + 38, x + 72, y + 62, x + 86, y + 50, x + 110, y + 80,
                         fill=theme.ART_HILL, outline="")
        c.create_oval(x + 80, y + 14, x + 100, y + 34, fill=theme.ART_SUN, outline="")

    def _scrolled(self, first, last) -> None:
        if float(first) <= 0.0 and float(last) >= 1.0:
            self.scrollbar.pack_forget()
        elif not self.scrollbar.winfo_ismapped():
            self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y, before=self.canvas)
        self.scrollbar.set(first, last)

    # Wheel events go to the widget under the pointer, and the panel's content
    # is many small widgets. So while the pointer is anywhere over the panel we
    # catch wheel events app-wide (bind_all), and release them when it leaves.
    _WHEEL_EVENTS = ("<MouseWheel>", "<Button-4>", "<Button-5>", "<TouchpadScroll>")

    def _wheel(self, on: bool, event=None) -> None:
        """Scroll with the mouse wheel / trackpad while the pointer is over the panel."""
        if on:
            self.bind_all("<MouseWheel>", self._on_wheel)
            self.bind_all("<Button-4>", lambda _e: self._scroll_units(-1))  # Linux wheel up
            self.bind_all("<Button-5>", lambda _e: self._scroll_units(1))   # Linux wheel down
            try:  # Tk 9 sends trackpad scrolling as its own event; Tk 8.6 doesn't have it
                self.bind_all("<TouchpadScroll>", self._on_touchpad)
            except tk.TclError:
                pass
            return
        # Tk also reports "leave" when the pointer moves onto one of the panel's
        # own child widgets. Only let go when it has really left the panel.
        if event is not None:
            under = self.winfo_containing(event.x_root, event.y_root)
            if under is not None and str(under).startswith(str(self)):
                return
        for seq in self._WHEEL_EVENTS:
            try:
                self.unbind_all(seq)
            except tk.TclError:
                pass

    def _scroll_units(self, step: int) -> None:
        if self.scrollbar.winfo_ismapped():  # only when there is something to scroll
            self.canvas.yview_scroll(step, "units")

    def _on_wheel(self, event) -> None:
        self._scroll_units(wheel_units(event.delta, sys.platform, tk.TkVersion))

    def _on_touchpad(self, event) -> None:
        """Tk 9 trackpad scrolling: move by the exact number of pixels swiped."""
        if not self.scrollbar.winfo_ismapped():
            return
        _dx, dy = (int(v) for v in self.tk.splitlist(
            self.tk.call("::tk::PreciseScrollDeltas", event.delta)))
        top = self.canvas.yview()[0]
        content = self.body.winfo_height() or 1
        # yview works in fractions of the content's height, so convert pixels.
        self.canvas.yview_moveto(max(0.0, top - dy / content))

    def _reset(self) -> None:
        """Clear the panel and forget any thumbnails still being made for it."""
        self.canvas.yview_moveto(0)
        for w in (self.image_box, self.grid_box, self.details, self.open_btn, self.empty):
            w.pack_forget()
        for child in self.grid_box.winfo_children():
            child.destroy()
        self._targets.clear()
        self._refs.clear()
        self._current = None
        if self.loader:
            self._ticket = self.loader.request([])  # drop anything still waiting

    def _load(self, wanted: List[Tuple[Path, int, tk.Label]]) -> None:
        """Show cached thumbnails at once; ask the loader thread for the rest."""
        if not self.loader:
            for _, _, label in wanted:
                label.configure(text="(preview needs Pillow's Tk support)")
            return
        todo = []
        for path, size, label in wanted:
            img = self.loader.cached(path, size)
            if img is not None:
                self._set_image(label, img)
            else:
                self._targets[(str(path), size)] = label
                todo.append((path, size))
        self._ticket = self.loader.request(todo)

    def _set_image(self, label: tk.Label, img) -> None:
        tk_img = ImageTk.PhotoImage(img)
        self._refs.append(tk_img)
        label.configure(image=tk_img, text="")

    def _poll(self) -> None:
        """Put finished thumbnails in place. Results for an older selection are dropped."""
        if self.loader:
            try:
                while True:
                    ticket, path, size, img = self.loader.results.get_nowait()
                    if ticket != self._ticket:
                        continue  # the user has moved on
                    label = self._targets.pop((str(path), size), None)
                    if label is None or not label.winfo_exists():
                        continue
                    if img is None:
                        label.configure(text="No preview", image="")
                    else:
                        self._set_image(label, img)
            except queue.Empty:
                pass
        self.after(60, self._poll)

    def _open_current(self) -> None:
        if self._current:
            self.on_open(self._current)


class OccasionsDialog(tk.Toplevel):
    """A small window to add, change and remove birthdays and other occasions.

    Every change is handed to ``on_change`` straight away (which saves it and
    regroups), so there is no separate Save step to forget.
    """

    def __init__(self, parent: tk.Misc, fonts: "theme.Fonts", occasions: List[Occasion],
                 on_change: Callable[[List[Occasion]], None]) -> None:
        super().__init__(parent)
        self.title("Birthdays and occasions")
        self.update_idletasks()  # macOS sets the title bar's look only once the window exists
        theme.light_title_bar(self)
        self.configure(background=theme.BG)
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        self.occasions = list(occasions)
        self.on_change = on_change
        self._editing: Optional[int] = None  # index being changed, or None when adding

        outer, box = theme.card(self, padding=20)
        outer.pack(fill=tk.BOTH, expand=True, padx=16, pady=16)
        ttk.Label(box, text="Birthdays and occasions", style="Section.TLabel").pack(anchor="w")
        ttk.Label(box, text="Photos taken on these days get a folder of their own, such as "
                            "“Mom's birthday 2025”.\nThey come before public holidays on the same day.",
                  style="Hint.TLabel", justify=tk.LEFT).pack(anchor="w", pady=(4, 10))

        self.tree = ttk.Treeview(box, columns=("name", "when"), show="headings", height=7,
                                 selectmode="browse")
        self.tree.heading("name", text="Name", anchor="w")
        self.tree.heading("when", text="Date", anchor="w")
        self.tree.column("name", width=230)
        self.tree.column("when", width=190)
        self.tree.pack(fill=tk.X)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._on_select())

        form = ttk.Frame(box)
        form.pack(fill=tk.X, pady=(14, 0))
        self.name_var = tk.StringVar()
        self.month_var = tk.StringVar(value=MONTHS[0])
        self.day_var = tk.StringVar(value="1")
        self.repeats_var = tk.BooleanVar(value=True)
        self.year_var = tk.StringVar()
        ttk.Label(form, text="Name", style="Key.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(form, text="Month", style="Key.TLabel").grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Label(form, text="Day", style="Key.TLabel").grid(row=0, column=2, sticky="w", padx=(8, 0))
        self.name_entry = ttk.Entry(form, textvariable=self.name_var, width=22)
        self.name_entry.grid(row=1, column=0, sticky="ew")
        ttk.Combobox(form, textvariable=self.month_var, values=MONTHS, state="readonly", width=10).grid(
            row=1, column=1, padx=(8, 0))
        ttk.Spinbox(form, from_=1, to=31, textvariable=self.day_var, width=3).grid(row=1, column=2, padx=(8, 0))
        form.columnconfigure(0, weight=1)
        once = ttk.Frame(form)
        once.grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Checkbutton(once, text="Every year", variable=self.repeats_var,
                        command=self._on_repeats_changed).pack(side=tk.LEFT)
        ttk.Label(once, text="or only in").pack(side=tk.LEFT, padx=(12, 6))
        self.year_box = ttk.Spinbox(once, from_=1900, to=2100, textvariable=self.year_var, width=5)
        self.year_box.pack(side=tk.LEFT)
        self.error = ttk.Label(box, style="Hint.TLabel", foreground=theme.BAD)
        self.error.pack(anchor="w", pady=(6, 0))

        buttons = ttk.Frame(box)
        buttons.pack(fill=tk.X, pady=(10, 0))
        self.save_btn = ttk.Button(buttons, text="Add", style="Accent.TButton", command=self._save)
        self.save_btn.pack(side=tk.LEFT)
        self.new_btn = ttk.Button(buttons, text="New", command=self._clear_form)
        self.remove_btn = ttk.Button(buttons, text="Remove", command=self._remove)
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side=tk.RIGHT)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.name_entry.bind("<Return>", lambda _e: self._save())

        self._refresh()
        self._clear_form()
        self.name_entry.focus_set()

    def _refresh(self) -> None:
        """Show the occasions, in calendar order."""
        self.occasions.sort(key=lambda o: (o.month, o.day, o.year or 0, o.name.lower()))
        self.tree.delete(*self.tree.get_children())
        for n, o in enumerate(self.occasions):
            self.tree.insert("", tk.END, iid=str(n), values=(o.name, o.describe()))

    def _on_repeats_changed(self) -> None:
        self.year_box.state(["disabled"] if self.repeats_var.get() else ["!disabled"])
        if not self.repeats_var.get() and not self.year_var.get().strip():
            self.year_var.set(str(date.today().year))

    def _on_select(self) -> None:
        """Load the chosen occasion into the form, to change or remove it."""
        sel = self.tree.selection()
        if not sel:
            return
        self._editing = int(sel[0])
        o = self.occasions[self._editing]
        self.name_var.set(o.name)
        self.month_var.set(MONTHS[o.month - 1])
        self.day_var.set(str(o.day))
        self.repeats_var.set(o.repeats)
        self.year_var.set("" if o.repeats else str(o.year))
        self._on_repeats_changed()
        self.save_btn.configure(text="Save changes")
        self.new_btn.pack(side=tk.LEFT, padx=(8, 0))
        self.remove_btn.pack(side=tk.LEFT, padx=(8, 0))
        self.error.configure(text="")

    def _clear_form(self) -> None:
        self._editing = None
        self.tree.selection_remove(*self.tree.selection())
        self.name_var.set("")
        self.day_var.set("1")
        self.repeats_var.set(True)
        self.year_var.set("")
        self._on_repeats_changed()
        self.save_btn.configure(text="Add")
        self.new_btn.pack_forget()
        self.remove_btn.pack_forget()
        self.error.configure(text="")

    def _form_occasion(self) -> Tuple[Optional[Occasion], str]:
        """The occasion typed into the form, or (None, what's wrong)."""
        try:
            day = int(self.day_var.get())
        except ValueError:
            return None, "The day should be a number from 1 to 31."
        year = None
        if not self.repeats_var.get():
            try:
                year = int(self.year_var.get())
            except ValueError:
                return None, "Type the year it happened, or tick Every year."
        occasion = Occasion(self.name_var.get().strip(), MONTHS.index(self.month_var.get()) + 1, day, year)
        problem = occasion.validate()
        return (None, problem) if problem else (occasion, "")

    def _save(self) -> None:
        occasion, problem = self._form_occasion()
        if occasion is None:
            self.error.configure(text=problem)
            return
        if self._editing is None:
            self.occasions.append(occasion)
        else:
            self.occasions[self._editing] = occasion
        self._changed()
        self._clear_form()
        self.name_entry.focus_set()

    def _remove(self) -> None:
        if self._editing is not None:
            del self.occasions[self._editing]
            self._changed()
            self._clear_form()

    def _changed(self) -> None:
        self._refresh()
        self.on_change(list(self.occasions))


NO_SUBFOLDERS = "Nothing (no subfolders)"  # the "then by" menu's first choice

SORT_HINTS = {
    SortBy.MEDIA: "A “Photos” folder and a “Videos” folder (MP4, MOV and M4V).",
    SortBy.CAMERA: "One folder per camera or phone model. Photos that don't record one "
                   "(screenshots, edited copies) go to “Unknown camera”.",
    SortBy.FILE_TYPE: "One folder per file type: JPEG, HEIC, PNG and so on.",
    SortBy.ORIENTATION: "Landscape, Portrait and Square folders. Photos taken sideways are "
                        "counted the way they're shown.",
    SortBy.SIZE: "Folders by resolution, from Small (under 2 MP) to Very large (20+ MP). "
                 "A 1080p video is about 2 MP, a 4K video about 8 MP.",
    SortBy.COLOR: "One folder per main color, from Red to Pink, then Brown and “Black & white”. "
                  "Colors are read the first time you choose this, then kept.",
}


class PlaceSorterApp:
    """The main window: choose photos, choose how to group, preview, then sort.

    Scanning and sorting run on a background thread (see :class:`BackgroundTask`);
    regrouping is instant, so every option change just rebuilds the list.
    """

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.session = PhotoSortSession()
        self.task = BackgroundTask(root)
        self._scanned_source: Optional[Tuple[Path, ...]] = None
        self._scanned_recursive: Optional[bool] = None
        self._chosen_files: List[Path] = []  # set by "Choose files…"
        self._files_label = ""               # what the entry shows for those files
        # tree row id -> ("photo", photo, group, how, folder path) / ("group", group, folder path)
        #                / ("unreadable", photo)
        self._items: Dict[str, tuple] = {}

        root.title(APP_NAME)
        root.geometry("1240x800")
        root.minsize(980, 620)
        self._init_vars()
        self._build_style()
        self._set_window_icon()
        self._build_ui()
        self._refresh_buttons()

    def _set_window_icon(self) -> None:
        """Our map-pin icon in the title bar and taskbar, instead of Tk's feather."""
        if ImageTk is None:
            return
        try:
            from .icon import draw_icon
            self._icons = [ImageTk.PhotoImage(draw_icon(s), master=self.root) for s in (16, 32, 64, 256)]
            self.root.iconphoto(True, *self._icons)
        except Exception:  # an icon is never worth failing over
            pass

    # ---------- state ----------

    def _init_vars(self) -> None:
        """The Tk variables behind every control, with their starting values."""
        self.source_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.radius_var = tk.DoubleVar()
        self.radius_text = tk.StringVar()
        self.recursive_var = tk.BooleanVar(value=True)
        self.time_match_var = tk.BooleanVar(value=True)
        self.time_window_var = tk.IntVar(value=30)
        self.mode_var = tk.StringVar(value=TransferMode.COPY.value)
        self.sort_by_var = tk.StringVar(value=SortBy.PLACE.label)
        self.then_by_var = tk.StringVar(value=NO_SUBFOLDERS)  # second sort: subfolders
        self.date_by_var = tk.StringVar(value="day")
        self.use_file_date_var = tk.BooleanVar(value=True)
        # Holiday sort: the country and your own occasions are remembered between runs.
        saved = load_settings()
        self._countries = dict(country_choices())  # code -> name
        code = str(saved.get("country") or guess_country()).upper()
        self.country_code = code if code in self._countries or not self._countries else guess_country()
        self.country_var = tk.StringVar(value=self._countries.get(self.country_code, self.country_code))
        self.occasion_window_var = tk.BooleanVar(value=bool(saved.get("occasion_window_days", 0)))
        self.occasions: List[Occasion] = load_occasions()
        self.occasion_hint = tk.StringVar()
        self.status_var = tk.StringVar(value="Choose a folder of photos and videos to start, or try the demo.")
        self._set_radius_m(100)
        self._update_radius_text()
        self.radius_var.trace_add("write", lambda *_: self._on_radius_changed())

    def settings(self) -> SortSettings:
        """The choices currently on screen, as one settings object."""
        return SortSettings(radius_m=self._radius_m(),
                            match_no_gps_by_time=self.time_match_var.get(),
                            time_window_min=self._time_window_min(),
                            recursive=self.recursive_var.get(),
                            mode=TransferMode(self.mode_var.get()),
                            sort_by=self._sort_by(),
                            then_by=self._then_by(),
                            date_granularity=self.date_by_var.get(),
                            use_file_date=self.use_file_date_var.get(),
                            country=self.country_code,
                            occasions=list(self.occasions),
                            occasion_window_days=1 if self.occasion_window_var.get() else 0)

    def _time_window_min(self) -> int:
        """The minutes box, kept usable whatever was typed into it.

        Reading a Tk number variable raises an error when the box is empty or
        holds letters, which would silently break scanning and sorting. Fall
        back to 30 minutes and put the number actually used back in the box.
        """
        try:
            typed = int(self.time_window_var.get())
        except (tk.TclError, ValueError):
            typed = None
        minutes = min(max(typed if typed is not None else 30, 1), 720)  # the spinbox's range
        if minutes != typed:
            self.time_window_var.set(minutes)
        return minutes

    # The distance slider is logarithmic, so small distances get as much room
    # as large ones: slider 0..100 maps to 5 m .. 20 km (5 m × 4000^(x/100)).

    def _radius_m(self) -> float:
        return round(5 * (4000 ** (self.radius_var.get() / 100.0)))

    def _set_radius_m(self, metres: float) -> None:
        self.radius_var.set(100.0 * math.log(metres / 5) / math.log(4000))

    # ---------- layout ----------

    def _build_style(self) -> None:
        self.fonts = theme.apply(self.root)

    def _build_ui(self) -> None:
        """Header, the two step cards, the action buttons, the list and preview, the status bar."""
        self._build_header()
        body = ttk.Frame(self.root, style="App.TFrame", padding=(20, 16, 20, 12))
        body.pack(fill=tk.BOTH, expand=True)

        steps = ttk.Frame(body, style="App.TFrame")
        steps.pack(fill=tk.X)
        steps.columnconfigure(0, weight=5, uniform="steps")
        steps.columnconfigure(1, weight=6, uniform="steps")
        self._build_step_photos(steps).grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self._build_step_grouping(steps).grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        actions = ttk.Frame(body, style="App.TFrame")
        actions.pack(fill=tk.X, pady=(12, 10))
        self.sort_btn = ttk.Button(actions, text="Sort photos into folders", style="Accent.TButton",
                                   command=self._sort)
        self.sort_btn.pack(side=tk.LEFT)
        self.scan_btn = ttk.Button(actions, text="Refresh preview", style="App.TButton", command=self._scan)
        self.scan_btn.pack(side=tk.LEFT, padx=(8, 0))
        self.cancel_btn = ttk.Button(actions, text="Cancel", style="App.TButton", command=self.task.cancel)
        self.cancel_btn.pack(side=tk.LEFT, padx=(8, 0))
        self.open_btn = ttk.Button(actions, text="Open output folder", style="App.TButton",
                                   command=self._open_output)
        self.open_btn.pack(side=tk.RIGHT)

        panes = ttk.PanedWindow(body, orient=tk.HORIZONTAL)
        panes.pack(fill=tk.BOTH, expand=True)
        list_card, list_inner = theme.card(panes, padding=0)
        preview_card, preview_inner = theme.card(panes, padding=20)
        self.preview = PreviewPanel(preview_inner, self.fonts, on_pick=self._select_photo,
                                    on_open=self._open_path)
        self.preview.pack(fill=tk.BOTH, expand=True)
        panes.add(list_card, weight=3)
        panes.add(preview_card, weight=1)
        # Start the preview at a width that fits its photo and three thumbnails across.
        def place_divider(tries: int = 0) -> None:
            width = panes.winfo_width()
            if width < 600 and tries < 40:  # window not laid out yet
                self.root.after(50, place_divider, tries + 1)
            else:
                panes.sashpos(0, max(400, width - PreviewPanel.WIDTH))
        self.root.after(50, place_divider)
        self._build_list(list_inner)

        bottom = ttk.Frame(body, style="App.TFrame")
        # Packed at the bottom before the list, so a short window shrinks the list, not the status line.
        bottom.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0), before=panes)
        ttk.Label(bottom, textvariable=self.status_var, style="App.TLabel").pack(side=tk.LEFT)
        self.progress = ttk.Progressbar(bottom, mode="determinate", length=200)  # shown while working

    def _build_header(self) -> None:
        header = ttk.Frame(self.root, padding=(22, 14, 22, 14))
        header.pack(fill=tk.X)
        logo = tk.Canvas(header, width=40, height=40, background=theme.CARD, highlightthickness=0, bd=0)
        logo.create_oval(2, 2, 38, 38, fill=theme.ACCENT, outline="")
        logo.create_polygon(20, 31, 12, 18, 14, 12, 20, 9, 26, 12, 28, 18, fill="#ffffff", outline="",
                            smooth=True)
        logo.create_oval(16, 13, 24, 21, fill=theme.ACCENT, outline="")
        logo.pack(side=tk.LEFT, padx=(0, 12))
        words = ttk.Frame(header)
        words.pack(side=tk.LEFT)
        ttk.Label(words, text=APP_NAME, style="Title.TLabel").pack(anchor="w")
        ttk.Label(words, text="Sort photos and videos into folders by place, date, camera and more. "
                              "Everything stays on your computer.", style="Hint.TLabel").pack(anchor="w")
        ttk.Label(header, text=f"v{__version__}  ·  works offline", style="Hint.TLabel").pack(side=tk.RIGHT)
        tk.Frame(self.root, height=1, background=theme.BORDER).pack(fill=tk.X)

    def _build_step_photos(self, parent) -> ttk.Frame:
        """Card 1: what to sort, where to put it, copy or move."""
        outer, box = theme.card(parent, padding=20)
        theme.step_heading(box, 1, "Choose photos and videos", self.fonts).grid(row=0, column=0, columnspan=3,
                                                                      sticky="w", pady=(0, 10))
        ttk.Label(box, text="Folder or files to sort", style="Key.TLabel").grid(row=1, column=0, columnspan=3, sticky="w")
        ttk.Entry(box, textvariable=self.source_var).grid(row=2, column=0, columnspan=3, sticky="ew", pady=(2, 6))
        pick = ttk.Frame(box)
        pick.grid(row=3, column=0, columnspan=3, sticky="ew")
        ttk.Button(pick, text="Choose folder…", command=self._choose_source).pack(side=tk.LEFT)
        ttk.Button(pick, text="Choose files…", command=self._choose_files).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Checkbutton(pick, text="Include subfolders", variable=self.recursive_var).pack(side=tk.RIGHT)

        ttk.Label(box, text="Save sorted folders in", style="Key.TLabel").grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(12, 0))
        ttk.Entry(box, textvariable=self.output_var).grid(row=5, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        ttk.Button(box, text="Choose…", command=self._choose_output).grid(row=5, column=2, padx=(6, 0), pady=(2, 0))

        mode = ttk.Frame(box)
        mode.grid(row=6, column=0, columnspan=3, sticky="w", pady=(12, 0))
        ttk.Radiobutton(mode, text="Copy (originals stay where they are)", value="copy",
                        variable=self.mode_var).pack(side=tk.LEFT)
        ttk.Radiobutton(mode, text="Move", value="move", variable=self.mode_var).pack(side=tk.LEFT, padx=(14, 0))
        box.columnconfigure(0, weight=1)
        return outer

    def _build_step_grouping(self, parent) -> ttk.Frame:
        """Card 2: the two Sort by menus, and the options for the chosen sorts."""
        outer, box = theme.card(parent, padding=20)
        theme.step_heading(box, 2, "How to group", self.fonts).grid(row=0, column=0, sticky="w", pady=(0, 10))
        sortrow = ttk.Frame(box)
        sortrow.grid(row=1, column=0, sticky="w")
        ttk.Label(sortrow, text="Sort into folders by").pack(side=tk.LEFT)
        sort_box = ttk.Combobox(sortrow, textvariable=self.sort_by_var, state="readonly", width=22,
                                values=[s.label for s in SortBy])
        sort_box.pack(side=tk.LEFT, padx=(8, 0))
        sort_box.bind("<<ComboboxSelected>>", lambda _e: self._on_sort_by_changed())
        # Second, optional sort: subfolders inside each folder ("Videos" > "Place 01").
        ttk.Label(sortrow, text="then by").pack(side=tk.LEFT, padx=(10, 0))
        self.then_box = ttk.Combobox(sortrow, textvariable=self.then_by_var, state="readonly", width=22)
        self.then_box.pack(side=tk.LEFT, padx=(8, 0))
        self.then_box.bind("<<ComboboxSelected>>", lambda _e: self._on_sort_by_changed())
        self._update_then_choices()

        # The options for the chosen sorts sit under the menus (place and date have some).
        self.options_cell = cell = ttk.Frame(box)
        cell.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
        cell.columnconfigure(0, weight=1)

        self.place_opts = place = ttk.Frame(cell)
        within = ttk.Frame(place)
        within.pack(fill=tk.X)
        ttk.Label(within, text="Group photos taken within").pack(side=tk.LEFT)
        ttk.Label(within, textvariable=self.radius_text, style="Bold.TLabel", width=7,
                  anchor="e").pack(side=tk.RIGHT)
        ttk.Scale(within, from_=0, to=100, variable=self.radius_var, orient=tk.HORIZONTAL).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=10)
        presets = ttk.Frame(place)
        presets.pack(fill=tk.X, pady=(8, 0))
        for label, metres in DISTANCE_PRESETS:
            ttk.Button(presets, text=label.split(" (")[0].replace("Same ", "").capitalize(),
                       style="Chip.TButton", command=lambda m=metres: self._set_radius_m(m)).pack(
                side=tk.LEFT, padx=(0, 6))
        nogps = ttk.Frame(place)
        nogps.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(nogps, text="Photos without GPS join the photo taken closest in time, within",
                        variable=self.time_match_var, command=self._on_options_changed).pack(side=tk.LEFT)
        spin = ttk.Spinbox(nogps, from_=1, to=720, width=4, textvariable=self.time_window_var,
                           command=self._on_options_changed)
        spin.pack(side=tk.LEFT, padx=(6, 4))
        spin.bind("<FocusOut>", lambda _e: self._on_options_changed())
        spin.bind("<Return>", lambda _e: self._on_options_changed())
        ttk.Label(nogps, text="min").pack(side=tk.LEFT)

        self.date_opts = dated = ttk.Frame(cell)
        per = ttk.Frame(dated)
        per.pack(fill=tk.X)
        ttk.Label(per, text="One folder per").pack(side=tk.LEFT)
        date_box = ttk.Combobox(per, textvariable=self.date_by_var, state="readonly",
                                width=7, values=list(DATE_GRANULARITIES))
        date_box.pack(side=tk.LEFT, padx=(8, 0))
        date_box.bind("<<ComboboxSelected>>", lambda _e: self._on_options_changed())
        ttk.Checkbutton(dated, text="When a photo has no date, use the file's date (marked estimated)",
                        variable=self.use_file_date_var, command=self._on_options_changed).pack(
            anchor="w", pady=(10, 0))
        ttk.Label(dated, text="Photos with no date at all go to “Unknown date”.", style="Hint.TLabel").pack(
            anchor="w", pady=(6, 0))

        self.occasion_opts = occ = ttk.Frame(cell)
        which = ttk.Frame(occ)
        which.pack(fill=tk.X)
        ttk.Label(which, text="Holidays for").pack(side=tk.LEFT)
        country_box = ttk.Combobox(which, textvariable=self.country_var, state="readonly", width=24,
                                   values=sorted(self._countries.values()))
        country_box.pack(side=tk.LEFT, padx=(8, 0))
        country_box.bind("<<ComboboxSelected>>", lambda _e: self._on_country_changed())
        if not HOLIDAYS_SUPPORTED:
            country_box.state(["disabled"])
        ttk.Button(which, text="Birthdays & occasions…", command=self._edit_occasions).pack(
            side=tk.LEFT, padx=(10, 0))
        ttk.Checkbutton(occ, text="Also count the day before and after (Christmas Eve, the night before)",
                        variable=self.occasion_window_var, command=self._on_occasion_window_changed).pack(
            anchor="w", pady=(10, 0))
        ttk.Label(occ, textvariable=self.occasion_hint, style="Hint.TLabel", wraplength=520,
                  justify=tk.LEFT).pack(anchor="w", pady=(6, 0))
        self._update_occasion_hint()

        self.other_opts = ttk.Label(cell, style="Hint.TLabel", wraplength=480, justify=tk.LEFT)

        box.columnconfigure(0, weight=1)
        self._show_sort_options()
        return outer

    def _build_list(self, parent) -> None:
        """The folder/photo list, and the message shown while it is empty."""
        cols = ("photos", "dates", "center", "spread")
        self.tree = ttk.Treeview(parent, columns=cols, show="tree headings")
        self.tree.heading("#0", text="Folder / file", anchor="w")
        self.tree.heading("photos", text="Files")
        self.tree.heading("dates", text="Taken", anchor="w")
        self.tree.heading("center", text="Location", anchor="w")
        self.tree.heading("spread", text="Spread", anchor="e")
        self.tree.column("#0", width=290, minwidth=160, stretch=True)
        self.tree.column("photos", width=64, minwidth=50, anchor="center", stretch=False)
        self.tree.column("dates", width=190, minwidth=120, stretch=False)
        self.tree.column("center", width=210, minwidth=120, stretch=False)
        self.tree.column("spread", width=66, minwidth=50, anchor="e", stretch=False)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._on_tree_select())
        self.tree.bind("<Double-1>", lambda _e: self._on_tree_double_click())
        self.tree.tag_configure("group", font=self.fonts.bold)
        self.tree.tag_configure("stripe", background=theme.STRIPE)
        self.tree.tag_configure("inferred", foreground=theme.WARN)
        self.tree.tag_configure("nogps", foreground=theme.BAD)
        ysb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=self.tree.yview)

        def scrolled(first, last):  # show the scrollbar only when the list is longer than the window
            if float(first) <= 0.0 and float(last) >= 1.0:
                ysb.pack_forget()
            elif not ysb.winfo_ismapped():
                ysb.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 1), pady=1, before=self.tree)
            ysb.set(first, last)

        self.tree.configure(yscrollcommand=scrolled)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=1, pady=1)

        self.empty_state = empty = ttk.Frame(parent, padding=24)
        ttk.Label(empty, text="Nothing to sort yet", style="Section.TLabel").pack()
        ttk.Label(empty, text="Choose a folder or some files in step 1, and they'll be grouped here.\n"
                              "Just looking? Try it on a made-up weekend of photos.",
                  style="Hint.TLabel", justify=tk.CENTER).pack(pady=(6, 14))
        ttk.Button(empty, text="Try demo photos", command=self.load_demo).pack()
        self._show_empty_state(True)

    def _clear_list(self) -> None:
        """Empty the list and preview, and show the "Nothing to sort yet" message."""
        self.tree.delete(*self.tree.get_children())
        self._items.clear()
        self.preview.show_nothing()
        self._show_empty_state(True)

    def _show_empty_state(self, show: bool) -> None:
        if show:
            self.empty_state.place(relx=0.5, rely=0.45, anchor="center")
        else:
            self.empty_state.place_forget()

    # ---------- events ----------

    def _choose_source(self) -> None:
        """Pick a folder; suggests an output folder next to it and scans."""
        d = filedialog.askdirectory(title="Choose the folder with your photos and videos")
        if d:
            self._chosen_files, self._files_label = [], ""
            self.source_var.set(display_path(d))
            if not self.output_var.get():
                self.output_var.set(display_path(Path(d).parent / f"{Path(d).name} - sorted"))
            self._scan()

    def _choose_files(self) -> None:
        """Pick individual photos and videos; the entry then shows a summary of them."""
        def patterns(exts):  # "*.jpg *.JPG *.png *.PNG ..."
            return " ".join(f"*{e} *{e.upper()}" for e in sorted(exts))
        picked = filedialog.askopenfilenames(
            title="Choose photos and videos to sort (hold ⌘ or Shift to pick several)",
            filetypes=[("Photos and videos", patterns(MEDIA_EXTENSIONS)),
                       ("Photos", patterns(IMAGE_EXTENSIONS)), ("Videos", patterns(VIDEO_EXTENSIONS)),
                       ("All files", "*")])
        if not picked:
            return
        self._chosen_files = [Path(f) for f in picked]
        self._files_label = self._describe_files(self._chosen_files)
        self.source_var.set(self._files_label)
        if not self.output_var.get():
            first_dir = self._chosen_files[0].parent
            self.output_var.set(display_path(first_dir.parent / f"{first_dir.name} - sorted"))
        self._scan()

    @staticmethod
    def _describe_files(files: List[Path]) -> str:
        folders = {f.parent for f in files}
        where = display_path(next(iter(folders))) if len(folders) == 1 else f"{len(folders)} folders"
        return f"{plural(len(files), 'file')} chosen from {where}"

    def _sources(self) -> List[Path]:
        """The chosen files, or the folder (or file) typed in the box."""
        text = self.source_var.get().strip()
        if self._chosen_files and text == self._files_label:
            return list(self._chosen_files)
        return [Path(text).expanduser()] if text else []

    def _choose_output(self) -> None:
        d = filedialog.askdirectory(title="Choose where to create the place folders")
        if d:
            self.output_var.set(display_path(d))
        self._refresh_buttons()

    def _update_radius_text(self) -> None:
        m = self._radius_m()
        self.radius_text.set(f"{m / 1000:.1f} km" if m >= 1000 else f"{m:.0f} m")

    def _on_radius_changed(self) -> None:
        self._update_radius_text()
        # re-grouping is instant once photos are scanned; debounce slider drags
        if getattr(self, "_regroup_job", None):
            self.root.after_cancel(self._regroup_job)
        self._regroup_job = self.root.after(150, self._regroup)

    def _on_options_changed(self) -> None:
        self._regroup()

    # ---------- holidays and occasions ----------

    def _on_country_changed(self) -> None:
        names = {name: code for code, name in self._countries.items()}
        self.country_code = names.get(self.country_var.get(), self.country_code)
        self._remember({"country": self.country_code})
        self._regroup()

    def _on_occasion_window_changed(self) -> None:
        self._remember({"occasion_window_days": 1 if self.occasion_window_var.get() else 0})
        self._regroup()

    def _edit_occasions(self) -> None:
        """Open the Birthdays and occasions window (or bring it forward)."""
        dialog = getattr(self, "_occasions_dialog", None)
        if dialog is not None and dialog.winfo_exists():
            dialog.lift()
            return
        self._occasions_dialog = OccasionsDialog(self.root, self.fonts, self.occasions, self._set_occasions)

    def _set_occasions(self, occasions: List[Occasion]) -> None:
        """Keep, save and use a changed list of occasions."""
        self.occasions = occasions
        try:
            save_occasions(occasions)
        except OSError as exc:
            self.status_var.set(f"Couldn't save your occasions: {exc.strerror or exc}")
        self._update_occasion_hint()
        self._regroup()

    def _remember(self, updates: dict) -> None:
        """Save a setting for next time; a read-only settings folder isn't worth an error box."""
        try:
            save_settings(updates)
        except OSError:
            pass

    def _update_occasion_hint(self) -> None:
        n = len(self.occasions)
        mine = (f"{plural(n, 'occasion')} of your own (yours come before holidays). " if n else
                "Add birthdays, anniversaries and other days with “Birthdays & occasions…”. ")
        rest = ("Photos from other days go to “Other days”." if HOLIDAYS_SUPPORTED else
                "Public holidays need one more package: pip install holidays")
        self.occasion_hint.set(mine + rest)

    def _on_sort_by_changed(self) -> None:
        self._update_then_choices()
        self._show_sort_options()
        sorts = (self._sort_by(), self._then_by())
        self.tree.heading("center", text="Location" if SortBy.PLACE in sorts else "Detail")
        self._regroup()

    def _update_then_choices(self) -> None:
        """The 'then by' menu offers every sort except the first one."""
        first = self._sort_by()
        self.then_box.configure(values=[NO_SUBFOLDERS] + [s.label for s in SortBy if s is not first])
        if self.then_by_var.get() == first.label:  # can't sort by the same thing twice
            self.then_by_var.set(NO_SUBFOLDERS)

    def _show_sort_options(self) -> None:
        """Show the options for the chosen sorts, keeping the card's height steady.

        Place, Date and Holiday have settings of their own; when two are chosen,
        both sets are shown. Other sorts just get a line explaining them.
        """
        sorts = [s for s in (self._sort_by(), self._then_by()) if s is not None]
        for w in (self.place_opts, self.date_opts, self.occasion_opts, self.other_opts):
            w.grid_remove()
        row = 0
        for sort, opts in ((SortBy.PLACE, self.place_opts), (SortBy.DATE, self.date_opts),
                           (SortBy.OCCASION, self.occasion_opts)):
            if sort in sorts:
                opts.grid(row=row, column=0, sticky="nsew", pady=(12, 0) if row else 0)
                row += 1
        if not row:
            self.other_opts.configure(text="\n".join(SORT_HINTS[s] for s in sorts))
            self.other_opts.grid(row=0, column=0, sticky="nw")
        self.options_cell.update_idletasks()
        tallest = max(w.winfo_reqheight() for w in (self.place_opts, self.date_opts, self.occasion_opts))
        self.options_cell.rowconfigure(0, minsize=tallest)

    def _sort_by(self) -> SortBy:
        return SortBy.from_label(self.sort_by_var.get())

    def _then_by(self) -> Optional[SortBy]:
        """The second sort, or None for no subfolders."""
        label = self.then_by_var.get()
        return None if label == NO_SUBFOLDERS else SortBy.from_label(label)

    def _regroup(self) -> None:
        self._regroup_job = None
        if self.session.photos and not self.task.running:
            self._show_grouping()

    def _show_grouping(self) -> None:
        """Group the scanned files with the current choices and show the result.

        A colour sort first needs each picture's colour. That's read once, in the
        background with a progress bar, and kept, so regrouping stays instant.
        """
        settings = self.settings()
        if not self.session.needs_colors(settings):
            self._show_plan(self.session.build_plan(settings))
            return
        self.status_var.set("Reading colors…")

        def done(_count, error):
            self._refresh_buttons()
            if error:
                messagebox.showerror(APP_NAME, f"Could not read the colors:\n{error}")
            # Shown even after Cancel: files not read yet go to "Unknown color" until the next regroup.
            self._show_plan(self.session.build_plan(self.settings()))

        self.task.start(self.session.ensure_colors, done, self._on_progress)
        self._refresh_buttons()

    def load_demo(self, folder: Optional[Path] = None) -> None:
        """Make the made-up photo library (if needed) and preview it."""
        if self.task.running:
            return
        folder = Path(folder) if folder else demo.default_demo_folder()
        self.status_var.set("Making demo photos…")

        def work(progress, cancelled):
            if not demo.demo_library_complete(folder):
                demo.make_demo_library(folder, progress)
            return folder

        def done(made, error):
            self._refresh_buttons()
            if error:
                messagebox.showerror(APP_NAME, f"Could not make the demo photos:\n{error}")
                self.status_var.set("Demo failed.")
                return
            self._chosen_files, self._files_label = [], ""
            self.source_var.set(display_path(made))
            self.output_var.set(display_path(made.parent / f"{made.name} - sorted"))
            self._scan()

        self.task.start(work, done, self._on_progress)
        self._refresh_buttons()

    def _scan(self) -> None:
        """Read the chosen photos in the background, then show the grouping."""
        sources = self._sources()
        if not sources or not all(s.exists() for s in sources):
            messagebox.showwarning(APP_NAME, "Choose a folder of photos and videos, or some files, first.")
            return
        src = tuple(sources)
        settings = self.settings()
        out = self.output_var.get().strip()
        exclude = Path(out).expanduser() if out else None
        self.status_var.set("Reading photos and videos…")

        def work(progress, cancelled):
            photos = self.session.scan(list(src), settings, exclude, progress, cancelled)
            return None if cancelled() else photos

        def done(photos, error):
            self._refresh_buttons()
            if error:
                messagebox.showerror(APP_NAME, f"Could not read the folder:\n{error}")
                self.status_var.set("Scan failed.")
                return
            if photos is None:
                self.session.photos = []
                self.status_var.set("Scan cancelled.")
                return
            self._scanned_source, self._scanned_recursive = src, settings.recursive
            if not photos:
                self._clear_list()
                self.status_var.set("No photos or videos found there.")
                return
            self._show_grouping()

        self.task.start(work, done, self._on_progress)
        self._refresh_buttons()

    def _sort(self) -> None:
        """Copy or move the photos as previewed, after asking to confirm."""
        out = self.output_var.get().strip()
        if not out:
            messagebox.showwarning(APP_NAME, "Choose where the sorted folders should go.")
            return
        src = tuple(self._sources())
        if self._scanned_source != src or self._scanned_recursive != self.recursive_var.get():
            self._scan()  # folder changed since preview: preview first
            return
        settings = self.settings()
        # Sort exactly what the list shows (it is regrouped on every change).
        plan = self.session.plan or self.session.build_plan(settings)
        moving = settings.mode is TransferMode.MOVE
        verb = "Move" if moving else "Copy"
        if not messagebox.askokcancel(
                APP_NAME, f"{verb} {plan.item_count_text()} into "
                          f"{self._folder_count_text(plan)} in:\n\n{out}\n\n"
                          f"Existing files are never overwritten."):
            return
        output = Path(out).expanduser()
        self.status_var.set("Moving files…" if moving else "Copying files…")

        def work(progress, cancelled):
            return self.session.apply(output, settings, progress, cancelled)

        def done(result: Optional[SortResult], error):
            self._refresh_buttons()
            if error:
                messagebox.showerror(APP_NAME, f"Sorting stopped:\n{error}")
                self.status_var.set("Sorting failed.")
                return
            msg = f"{'Moved' if moving else 'Copied'} {plural(result.done, 'file')}."
            if result.cancelled:
                msg += " Cancelled before the end."
            problems = result.errors + result.warnings
            if result.errors:
                msg += f" {len(result.errors)} could not be {'moved' if moving else 'copied'}."
            if problems:
                messagebox.showwarning(APP_NAME, msg + "\n\n" + "\n".join(problems[:15]))
            if result.manifest:
                msg += f" A list of every file and where it went is in {result.manifest.name}."
            if moving:
                # The photos are no longer where the list says they are, so
                # clear it; "Refresh preview" shows whatever is left behind.
                self.session.photos, self.session.plan = [], None
                self._scanned_source = None
                self._clear_list()
            self.status_var.set(msg)
            self._refresh_buttons()

        self.task.start(work, done, self._on_progress)
        self._refresh_buttons()

    @staticmethod
    def _folder_count_text(plan: SortPlan) -> str:
        """'6 folders', or '2 folders with 10 subfolders'."""
        text = plural(len(plan.groups), "folder")
        if plan.nested:
            text += f" with {plural(len(plan.leaf_groups()), 'subfolder')}"
        return text

    def _on_progress(self, i: int, n: int) -> None:
        self.progress["maximum"] = max(n, 1)
        self.progress["value"] = i

    def _open_output(self) -> None:
        path = Path(self.output_var.get().strip()).expanduser()
        if not path.is_dir():
            messagebox.showinfo(APP_NAME, "The output folder doesn't exist yet. Sort something first.")
            return
        self._open_path(path)

    @staticmethod
    def _open_path(path: Path) -> None:
        """Open a file or folder with the computer's usual app."""
        if not Path(path).exists():
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        elif sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def _refresh_buttons(self) -> None:
        """Enable or disable buttons, and show the progress bar, to match what is going on."""
        busy = self.task.running
        if busy and not self.progress.winfo_ismapped():
            self.progress["value"] = 0
            self.progress.pack(side=tk.RIGHT, pady=4)
        elif not busy:
            self.progress.pack_forget()
        self.scan_btn.state(["disabled"] if busy else ["!disabled"])
        self.sort_btn.state(["disabled"] if busy or not self.session.photos else ["!disabled"])
        self.cancel_btn.state(["!disabled"] if busy else ["disabled"])

    # ---------- preview ----------

    def _show_plan(self, plan: SortPlan) -> None:
        """Fill the list: a row per folder (and subfolder), and inside it one per file."""
        self._show_empty_state(False)
        keep = self._selected_photo_path()
        self.tree.delete(*self.tree.get_children())
        self._items.clear()
        by_place = "place" in (plan.sort_by, plan.then_by)
        for g in plan.groups:
            parent = self._insert_group("", g, plan.sort_by == "place", g.folder_name())
            if not g.children:
                self._insert_files(parent, g, by_place, g.folder_name())
            for child in g.children:  # sorting by two things
                path = f"{g.folder_name()} / {child.folder_name()}"
                sub = self._insert_group(parent, child, plan.then_by == "place", path)
                self._insert_files(sub, child, by_place, path)
        if plan.unreadable:
            parent = self.tree.insert("", tk.END, text="Skipped (could not be read)",
                                      values=(len(plan.unreadable), "", "", ""), tags=("group", "nogps"))
            for p in plan.unreadable:
                iid = self.tree.insert(parent, tk.END, text=p.name, values=("", "", p.error or "", ""))
                self._items[iid] = ("unreadable", p)
        hint = ". Adjust the distance to regroup instantly." if by_place else ". Change “Sort by” to regroup instantly."
        self.status_var.set(plan.summary() + hint)
        self._refresh_buttons()
        if not (keep and self._select_photo(keep)):
            self.preview.show_nothing()

    def _insert_group(self, parent: str, g: PhotoGroup, is_place: bool, path: str) -> str:
        """A folder's row: name, file count, dates, and for places the centre and spread."""
        spread = center = ""
        if is_place and not g.is_no_location:
            m = g.max_spread_m
            spread = f"{m / 1000:.1f} km" if m >= 1000 else f"{m:.0f} m"
            center = str(g.center or "—")
        iid = self.tree.insert(parent, tk.END, text=g.folder_name(), open=False,
                               values=(len(g.photos), self._group_dates(g), center, spread),
                               tags=("group", "nogps") if g.is_no_location else ("group",))
        self._items[iid] = ("group", g, path)
        return iid

    def _insert_files(self, parent: str, g: PhotoGroup, by_place: bool, path: str) -> None:
        """One row per photo or video in a folder, coloured by how it was placed."""
        for n, p in enumerate(g.photos):
            how = g.placements[p.path]
            note = self._photo_note(p, how, by_place)
            tag = {Placement.TIME_MATCH: ("inferred",), Placement.ESTIMATED: ("inferred",),
                   Placement.NO_LOCATION: ("nogps",), Placement.UNKNOWN: ("nogps",)}.get(how, ())
            if n % 2:
                tag += ("stripe",)
            when = p.taken_at.strftime("%Y-%m-%d %H:%M") if p.taken_at else ""
            if how is Placement.ESTIMATED and p.modified_at:
                when = p.modified_at.strftime("%Y-%m-%d %H:%M") + " (file)"
            name = f"▶ {p.name}" if p.is_video else p.name  # mark videos in the list
            iid = self.tree.insert(parent, tk.END, text=name, values=("", when, note, ""), tags=tag)
            self._items[iid] = ("photo", p, g, how, path)

    @staticmethod
    def _group_dates(g: PhotoGroup) -> str:
        if g.first_taken:
            return g.date_label()
        if any(v is Placement.ESTIMATED for v in g.placements.values()):
            return "file dates only"
        return "undated"

    # ---------- preview panel ----------

    def _selected_photo_path(self) -> Optional[Path]:
        sel = self.tree.selection()
        item = self._items.get(sel[0]) if sel else None
        return item[1].path if item and item[0] in ("photo", "unreadable") else None

    def _select_photo(self, path: Path) -> bool:
        """Highlight a photo in the list (opening its folder); the preview follows."""
        for iid, item in self._items.items():
            if item[0] in ("photo", "unreadable") and item[1].path == path:
                parent = self.tree.parent(iid)
                while parent:  # open its folder, and the folder above when it's a subfolder
                    self.tree.item(parent, open=True)
                    parent = self.tree.parent(parent)
                self.tree.selection_set(iid)
                self.tree.focus(iid)
                self.tree.see(iid)
                return True
        return False

    def _on_tree_select(self) -> None:
        """Show the selected row (photo, folder or skipped file) in the preview."""
        sel = self.tree.selection()
        item = self._items.get(sel[0]) if sel else None
        if item is None:
            self.preview.show_nothing()
        elif item[0] == "photo":
            self.preview.show_photo(item[1], item[2], item[3], where=item[4])
        elif item[0] == "group":
            self.preview.show_group(item[1], where=item[2])
        else:
            self.preview.show_unreadable(item[1])

    def _on_tree_double_click(self) -> None:
        path = self._selected_photo_path()
        if path:
            self._open_path(path)


    @staticmethod
    def _photo_note(p, how: Placement, by_place: bool) -> str:
        """The short 'Location' / 'Detail' text for a photo's or video's row."""
        if how is Placement.GPS:
            return str(p.location)
        if how is Placement.TIME_MATCH:
            return "no GPS · matched by time"
        if how is Placement.NO_LOCATION:
            return "no GPS"
        if how is Placement.ESTIMATED:
            return f"no date in {p.kind} · using file date (estimated)"
        size = f"{p.width}×{p.height}" if p.width and p.height else ""
        length = format_duration(p.duration) if p.is_video else ""
        bits = [b for b in (p.file_type, length, size, p.camera) if b]
        detail = " · ".join(bits)
        return f"missing this info · {detail}" if how is Placement.UNKNOWN and detail else (
            detail or "no metadata")


def self_test(app: PlaceSorterApp, report: Path) -> None:
    """Check a built app end to end with nobody at the screen, then close it.

    Used by the Windows build (``--self-test REPORT``): it proves the packaged
    app can open its window, read and write videos, read HEIC, knows the
    holidays, groups the demo and reads colours. The outcome goes to ``report``
    and to ``app.self_test_ok``; message boxes are recorded instead of shown,
    because nobody would be there to close them.
    """
    import tempfile
    lines: List[str] = []
    app.self_test_ok = False

    def note(title, message, **_kw):
        lines.append(f"message: {message}")

    for name in ("showerror", "showwarning", "showinfo"):
        setattr(messagebox, name, note)

    def finish(ok: bool, message: str) -> None:
        app.self_test_ok = ok
        lines.append(("ok: " if ok else "FAILED: ") + message)
        Path(report).write_text("\n".join(lines) + "\n", encoding="utf-8")
        app.root.after(0, app.root.destroy)

    try:
        from .exif_reader import HEIF_SUPPORTED
        from .occasions import HolidayCalendar
        from .video_reader import VIDEO_SUPPORTED
        lines.append(f"Photo Place Sorter {__version__}, Tk {tk.TkVersion}, {sys.platform}")
        lines.append(f"videos: {VIDEO_SUPPORTED}, HEIC: {HEIF_SUPPORTED}, holidays: {HOLIDAYS_SUPPORTED}")
        if not (VIDEO_SUPPORTED and HEIF_SUPPORTED and HOLIDAYS_SUPPORTED):
            raise RuntimeError("a library is missing from the app")
        christmas = HolidayCalendar("US").name_on(date(2025, 12, 25))
        if christmas != "Christmas Day":
            raise RuntimeError(f"US holidays not found (got {christmas!r})")
        app.load_demo(Path(tempfile.mkdtemp()) / demo.DEMO_FOLDER_NAME)
    except Exception as exc:
        finish(False, f"{type(exc).__name__}: {exc}")
        return

    def check(tries: int = 0) -> None:
        if app.task.running or not app.session.plan:
            if tries < 1800:  # up to 3 minutes
                app.root.after(100, check, tries + 1)
            else:
                finish(False, "the demo took too long")
            return
        try:
            photos = app.session.photos
            places = len(app.session.plan.place_groups)
            videos = sum(p.is_video for p in photos)
            if places != 6 or videos != 3:
                raise RuntimeError(f"expected 6 places and 3 videos, got {places} and {videos}")
            app.session.ensure_colors()
            colors = sorted({p.color for p in photos if p.color})
            if "Orange" not in colors:
                raise RuntimeError(f"colors look wrong: {colors}")
            finish(True, f"{len(photos)} files, {places} places, {videos} videos, colors {', '.join(colors)}")
        except Exception as exc:
            finish(False, f"{type(exc).__name__}: {exc}")

    app.root.after(300, check)


def main(argv: Optional[List[str]] = None) -> None:
    """Open the window.  --demo [FOLDER] starts with the made-up photo library.

    --self-test REPORT runs :func:`self_test` and exits with 0 when it passed.
    """
    argv = sys.argv[1:] if argv is None else argv
    root = tk.Tk()
    app = PlaceSorterApp(root)
    if "--self-test" in argv:
        i = argv.index("--self-test")
        report = Path(argv[i + 1]) if i + 1 < len(argv) else Path("self-test.txt")
        root.after(200, self_test, app, report)
        root.mainloop()
        sys.exit(0 if app.self_test_ok else 1)
    if "--demo" in argv:
        i = argv.index("--demo")
        folder = Path(argv[i + 1]).expanduser() if i + 1 < len(argv) and not argv[i + 1].startswith("-") else None
        root.after(200, app.load_demo, folder)
    root.mainloop()


if __name__ == "__main__":
    main()
