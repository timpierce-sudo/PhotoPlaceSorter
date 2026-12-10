"""Desktop window (Tkinter, ships with Python on macOS and Windows)."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont
from typing import Callable, Dict, List, Optional, Tuple

from . import APP_NAME, __version__
from .exif_reader import IMAGE_EXTENSIONS
from .models import Photo, PhotoGroup, Placement, SortPlan
from .organizer import SortResult, TransferMode
from .service import PhotoSortSession, SortSettings
from .sorting import DATE_GRANULARITIES, SortBy
from .thumbnails import ThumbnailLoader

try:  # Pillow's Tk bridge; previews are simply hidden if it's missing
    from PIL import ImageTk
except Exception:  # pragma: no cover - depends on install
    ImageTk = None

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


def photo_details(photo: Photo, group: Optional[PhotoGroup] = None,
                  how: Optional[Placement] = None) -> str:
    """The facts shown under a photo's preview, one per line."""
    if photo.taken_at:
        taken = photo.taken_at.strftime("%Y-%m-%d %H:%M")
    elif photo.modified_at:
        taken = f"unknown (file date {photo.modified_at:%Y-%m-%d %H:%M})"
    else:
        taken = "unknown"
    size = ""
    if photo.width and photo.height:
        size = f"{photo.width} × {photo.height} ({photo.width * photo.height / 1e6:.1f} MP)"
    lines = [
        ("Taken", taken),
        ("Location", str(photo.location) if photo.location else "no GPS"),
        ("Camera", photo.camera or "unknown"),
        ("File", " · ".join(b for b in (photo.file_type, size) if b) or "unknown"),
    ]
    if group is not None:
        lines.append(("Folder", group.folder_name()))
    if how is not None:
        lines.append(("Placed by", PLACEMENT_TEXT[how]))
    lines.append(("Path", str(photo.path)))
    return "\n".join(f"{k}:  {v}" for k, v in lines)


class PreviewPanel(ttk.Frame):
    """Right-hand panel: a large preview of one photo, or thumbnails of a folder."""

    BIG = 300          # px, longest side of a single-photo preview
    THUMB = 88         # px, folder thumbnails
    COLUMNS = 3
    MAX_THUMBS = 12

    def __init__(self, parent, on_pick: Callable[[Path], None], on_open: Callable[[Path], None]) -> None:
        super().__init__(parent, padding=(12, 4, 4, 4))
        self.on_pick, self.on_open = on_pick, on_open
        self.loader = ThumbnailLoader() if ImageTk else None
        self._ticket = 0
        self._targets: Dict[Tuple[str, int], ttk.Label] = {}
        self._refs: List[object] = []      # Tk images must stay referenced
        self._current: Optional[Path] = None

        title_font = tkfont.nametofont("TkDefaultFont").copy()
        title_font.configure(weight="bold", size=title_font.actual("size") + 2)
        self.title = ttk.Label(self, font=title_font, wraplength=self.BIG)
        self.title.pack(anchor="w")
        self.subtitle = ttk.Label(self, style="Hint.TLabel", wraplength=self.BIG)
        self.subtitle.pack(anchor="w", pady=(0, 8))
        self.image = ttk.Label(self, anchor="center")
        self.grid_box = ttk.Frame(self)
        self.details = ttk.Label(self, justify=tk.LEFT, wraplength=self.BIG)
        self.open_btn = ttk.Button(self, text="Open photo", command=self._open_current)
        self.show_nothing()
        self.after(60, self._poll)

    # ---- what to show ----

    def show_nothing(self, text: str = "Click a photo to preview it, or a folder to see what's inside.") -> None:
        self._reset()
        self.title.configure(text="Preview")
        self.subtitle.configure(text=text)

    def show_photo(self, photo: Photo, group: Optional[PhotoGroup], how: Optional[Placement]) -> None:
        self._reset()
        self._current = photo.path
        self.title.configure(text=photo.name)
        self.subtitle.configure(text="")
        self.image.configure(text="Loading preview…", image="", width=0)
        self.image.pack(anchor="center", pady=(0, 10))
        self.details.configure(text=photo_details(photo, group, how))
        self.details.pack(anchor="w", fill=tk.X)
        self.open_btn.pack(anchor="w", pady=(10, 0))
        self._load([(photo.path, self.BIG, self.image)])

    def show_group(self, group: PhotoGroup) -> None:
        self._reset()
        n = len(group.photos)
        self.title.configure(text=group.folder_name())
        self.subtitle.configure(text=f"{n} photo{'s' if n != 1 else ''} · {group.date_label()}"
                                     + ("  ·  click one to see it" if n else ""))
        self.grid_box.pack(anchor="w")
        wanted = []
        for i, p in enumerate(group.photos[:self.MAX_THUMBS]):
            cell = ttk.Label(self.grid_box, text="…", anchor="center", cursor="hand2")
            cell.grid(row=i // self.COLUMNS, column=i % self.COLUMNS, padx=3, pady=3)
            cell.bind("<Button-1>", lambda _e, path=p.path: self.on_pick(path))
            wanted.append((p.path, self.THUMB, cell))
        if n > self.MAX_THUMBS:
            ttk.Label(self.grid_box, text=f"and {n - self.MAX_THUMBS} more…", style="Hint.TLabel").grid(
                row=self.MAX_THUMBS // self.COLUMNS + 1, column=0, columnspan=self.COLUMNS, sticky="w", pady=(4, 0))
        self._load(wanted)

    def show_unreadable(self, photo: Photo) -> None:
        self._reset()
        self.title.configure(text=photo.name)
        self.subtitle.configure(text="This file could not be read, so it won't be sorted.")
        self.details.configure(text=f"Error:  {photo.error}\nPath:  {photo.path}")
        self.details.pack(anchor="w", fill=tk.X)

    # ---- internals ----

    def _reset(self) -> None:
        for w in (self.image, self.grid_box, self.details, self.open_btn):
            w.pack_forget()
        for child in self.grid_box.winfo_children():
            child.destroy()
        self._targets.clear()
        self._refs.clear()
        self._current = None
        if self.loader:
            self._ticket = self.loader.request([])  # drop anything still waiting

    def _load(self, wanted: List[Tuple[Path, int, ttk.Label]]) -> None:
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

    def _set_image(self, label: ttk.Label, img) -> None:
        tk_img = ImageTk.PhotoImage(img)
        self._refs.append(tk_img)
        label.configure(image=tk_img, text="")

    def _poll(self) -> None:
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
                        label.configure(text="No preview available", image="")
                    else:
                        self._set_image(label, img)
            except queue.Empty:
                pass
        self.after(60, self._poll)

    def _open_current(self) -> None:
        if self._current:
            self.on_open(self._current)


class PlaceSorterApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.session = PhotoSortSession()
        self.task = BackgroundTask(root)
        self._scanned_source: Optional[Tuple[Path, ...]] = None
        self._scanned_recursive: Optional[bool] = None
        self._chosen_files: List[Path] = []  # set by "Choose files…"
        self._files_label = ""               # what the entry shows for those files
        self._items: Dict[str, tuple] = {}    # tree row id -> ("photo", photo, group, how) / ("group", group)

        root.title(APP_NAME)
        root.geometry("1240x800")
        root.minsize(980, 620)
        self._init_vars()
        self._build_style()
        self._build_ui()
        self._refresh_buttons()

    # ---------- state ----------

    def _init_vars(self) -> None:
        self.source_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.radius_var = tk.DoubleVar()
        self.radius_text = tk.StringVar()
        self.recursive_var = tk.BooleanVar(value=True)
        self.time_match_var = tk.BooleanVar(value=True)
        self.time_window_var = tk.IntVar(value=30)
        self.mode_var = tk.StringVar(value=TransferMode.COPY.value)
        self.sort_by_var = tk.StringVar(value=SortBy.PLACE.label)
        self.date_by_var = tk.StringVar(value="day")
        self.use_file_date_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Choose a folder of photos to start.")
        self._set_radius_m(100)
        self._update_radius_text()
        self.radius_var.trace_add("write", lambda *_: self._on_radius_changed())

    def settings(self) -> SortSettings:
        return SortSettings(radius_m=self._radius_m(),
                            match_no_gps_by_time=self.time_match_var.get(),
                            time_window_min=max(1, int(self.time_window_var.get() or 30)),
                            recursive=self.recursive_var.get(),
                            mode=TransferMode(self.mode_var.get()),
                            sort_by=SortBy.from_label(self.sort_by_var.get()),
                            date_granularity=self.date_by_var.get(),
                            use_file_date=self.use_file_date_var.get())

    def _radius_m(self) -> float:
        # slider is logarithmic: 0..100 -> 5 m .. 20 km
        return round(5 * (4000 ** (self.radius_var.get() / 100.0)))

    def _set_radius_m(self, metres: float) -> None:
        import math
        self.radius_var.set(100.0 * math.log(metres / 5) / math.log(4000))

    # ---------- layout ----------

    def _build_style(self) -> None:
        style = ttk.Style(self.root)
        if sys.platform.startswith("win") and "vista" in style.theme_names():
            style.theme_use("vista")
        elif sys.platform != "darwin":
            style.theme_use("clam")
        style.configure("Big.TButton", padding=(14, 8))
        style.configure("Hint.TLabel", foreground="#6e6e73")
        style.configure("Treeview", rowheight=24)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)

        # Step 1: folders
        folders = ttk.LabelFrame(outer, text="1. Folders", padding=10)
        folders.pack(fill=tk.X)
        self._folder_row(folders, 0, "Photos to sort:", self.source_var, self._choose_source,
                         button_text="Choose folder…")
        ttk.Button(folders, text="Choose files…", command=self._choose_files).grid(
            row=0, column=3, padx=(4, 0), pady=2)
        self._folder_row(folders, 1, "Save sorted folders in:", self.output_var, self._choose_output)
        ttk.Checkbutton(folders, text="Include subfolders", variable=self.recursive_var).grid(
            row=2, column=1, sticky="w", pady=(4, 0))
        folders.columnconfigure(1, weight=1)

        # Step 2: grouping options
        opts = ttk.LabelFrame(outer, text="2. How to group", padding=10)
        opts.pack(fill=tk.X, pady=(10, 0))

        sortrow = ttk.Frame(opts)
        sortrow.grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        ttk.Label(sortrow, text="Sort into folders by:").pack(side=tk.LEFT)
        sort_box = ttk.Combobox(sortrow, textvariable=self.sort_by_var, state="readonly", width=22,
                                values=[s.label for s in SortBy])
        sort_box.pack(side=tk.LEFT, padx=6)
        sort_box.bind("<<ComboboxSelected>>", lambda _e: self._on_sort_by_changed())
        self.date_opts = ttk.Frame(sortrow)
        ttk.Label(self.date_opts, text="one folder per").pack(side=tk.LEFT, padx=(8, 4))
        date_box = ttk.Combobox(self.date_opts, textvariable=self.date_by_var, state="readonly",
                                width=7, values=list(DATE_GRANULARITIES))
        date_box.pack(side=tk.LEFT)
        date_box.bind("<<ComboboxSelected>>", lambda _e: self._on_options_changed())
        ttk.Checkbutton(self.date_opts, text="Use the file's date when a photo has none",
                        variable=self.use_file_date_var,
                        command=self._on_options_changed).pack(side=tk.LEFT, padx=(10, 0))

        # Distance and no-GPS options only apply when sorting by place.
        self.place_opts = place = ttk.Frame(opts)
        place.grid(row=1, column=0, columnspan=4, sticky="ew")
        ttk.Label(place, text="Group photos taken within").grid(row=0, column=0, sticky="w")
        scale = ttk.Scale(place, from_=0, to=100, variable=self.radius_var, orient=tk.HORIZONTAL)
        scale.grid(row=0, column=1, sticky="ew", padx=8)
        ttk.Label(place, textvariable=self.radius_text, width=10).grid(
            row=0, column=2, sticky="w")
        presets = ttk.Frame(place)
        presets.grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 6))
        ttk.Label(presets, text="Presets:").pack(side=tk.LEFT, padx=(0, 6))
        for label, metres in DISTANCE_PRESETS:
            ttk.Button(presets, text=label.split(" (")[0],
                       command=lambda m=metres: self._set_radius_m(m)).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(place, text="of each other", style="Hint.TLabel").grid(row=0, column=3, sticky="w")

        nogps = ttk.Frame(place)
        nogps.grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Checkbutton(nogps, text="Photos without GPS: put them with the photo taken closest in time, within",
                        variable=self.time_match_var, command=self._on_options_changed).pack(side=tk.LEFT)
        spin = ttk.Spinbox(nogps, from_=1, to=720, width=5, textvariable=self.time_window_var,
                           command=self._on_options_changed)
        spin.pack(side=tk.LEFT, padx=4)
        spin.bind("<FocusOut>", lambda _e: self._on_options_changed())
        spin.bind("<Return>", lambda _e: self._on_options_changed())
        ttk.Label(nogps, text="minutes. Others go to “No GPS location”.").pack(side=tk.LEFT)
        place.columnconfigure(1, weight=1)

        mode = ttk.Frame(opts)
        mode.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Label(mode, text="Files:").pack(side=tk.LEFT)
        ttk.Radiobutton(mode, text="Copy (originals stay where they are)", value="copy",
                        variable=self.mode_var).pack(side=tk.LEFT, padx=6)
        ttk.Radiobutton(mode, text="Move", value="move", variable=self.mode_var).pack(side=tk.LEFT)
        opts.columnconfigure(1, weight=1)

        # Step 3: preview + actions
        actions = ttk.Frame(outer)
        actions.pack(fill=tk.X, pady=(12, 6))
        self.scan_btn = ttk.Button(actions, text="Preview groups", style="Big.TButton", command=self._scan)
        self.scan_btn.pack(side=tk.LEFT)
        self.sort_btn = ttk.Button(actions, text="Sort photos into folders", style="Big.TButton",
                                   command=self._sort)
        self.sort_btn.pack(side=tk.LEFT, padx=8)
        self.cancel_btn = ttk.Button(actions, text="Cancel", command=self.task.cancel)
        self.cancel_btn.pack(side=tk.LEFT)
        self.open_btn = ttk.Button(actions, text="Open output folder", command=self._open_output)
        self.open_btn.pack(side=tk.RIGHT)

        panes = ttk.PanedWindow(outer, orient=tk.HORIZONTAL)
        panes.pack(fill=tk.BOTH, expand=True)
        tree_frame = ttk.Frame(panes)
        self.preview = PreviewPanel(panes, on_pick=self._select_photo, on_open=self._open_path)
        panes.add(tree_frame, weight=3)
        panes.add(self.preview, weight=1)
        cols = ("photos", "dates", "center", "spread")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="tree headings")
        self.tree.heading("#0", text="Folder / photo")
        self.tree.heading("photos", text="Photos")
        self.tree.heading("dates", text="Taken")
        self.tree.heading("center", text="Location")
        self.tree.heading("spread", text="Spread")
        self.tree.column("#0", width=300)
        self.tree.column("photos", width=60, anchor="center")
        self.tree.column("dates", width=170)
        self.tree.column("center", width=190)
        self.tree.column("spread", width=70, anchor="e")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._on_tree_select())
        self.tree.bind("<Double-1>", lambda _e: self._on_tree_double_click())
        self.tree.tag_configure("inferred", foreground="#a05a00")
        self.tree.tag_configure("nogps", foreground="#b00020")
        ysb = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ysb.pack(side=tk.RIGHT, fill=tk.Y)

        bottom = ttk.Frame(outer)
        bottom.pack(fill=tk.X, pady=(8, 0))
        self.progress = ttk.Progressbar(bottom, mode="determinate", length=220)
        self.progress.pack(side=tk.RIGHT)
        ttk.Label(bottom, textvariable=self.status_var).pack(side=tk.LEFT)
        ttk.Label(bottom, text=f"v{__version__} · works offline", style="Hint.TLabel").pack(side=tk.RIGHT, padx=10)

    def _folder_row(self, parent, row, label, var, command, button_text="Choose…") -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=2)
        ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", padx=8, pady=2)
        ttk.Button(parent, text=button_text, command=command).grid(row=row, column=2, pady=2, sticky="ew")

    # ---------- events ----------

    def _choose_source(self) -> None:
        d = filedialog.askdirectory(title="Choose the folder with your photos")
        if d:
            self._chosen_files, self._files_label = [], ""
            self.source_var.set(d)
            if not self.output_var.get():
                self.output_var.set(str(Path(d).parent / f"{Path(d).name} - sorted"))
            self._scan()

    def _choose_files(self) -> None:
        patterns = " ".join(f"*{e} *{e.upper()}" for e in sorted(IMAGE_EXTENSIONS))
        picked = filedialog.askopenfilenames(
            title="Choose photos to sort (hold ⌘ or Shift to pick several)",
            filetypes=[("Photos", patterns), ("All files", "*")])
        if not picked:
            return
        self._chosen_files = [Path(f) for f in picked]
        self._files_label = self._describe_files(self._chosen_files)
        self.source_var.set(self._files_label)
        if not self.output_var.get():
            first_dir = self._chosen_files[0].parent
            self.output_var.set(str(first_dir.parent / f"{first_dir.name} - sorted"))
        self._scan()

    @staticmethod
    def _describe_files(files: List[Path]) -> str:
        folders = {f.parent for f in files}
        where = str(next(iter(folders))) if len(folders) == 1 else f"{len(folders)} folders"
        return f"{len(files)} photo{'s' if len(files) != 1 else ''} chosen from {where}"

    def _sources(self) -> List[Path]:
        """The chosen files, or the folder (or file) typed in the box."""
        text = self.source_var.get().strip()
        if self._chosen_files and text == self._files_label:
            return list(self._chosen_files)
        return [Path(text).expanduser()] if text else []

    def _choose_output(self) -> None:
        d = filedialog.askdirectory(title="Choose where to create the place folders")
        if d:
            self.output_var.set(d)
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

    def _on_sort_by_changed(self) -> None:
        by_place = self._sort_by() is SortBy.PLACE
        self._set_enabled(self.place_opts, by_place)
        if self._sort_by() is SortBy.DATE:
            self.date_opts.pack(side=tk.LEFT)
        else:
            self.date_opts.pack_forget()
        self.tree.heading("center", text="Location" if by_place else "Detail")
        self._regroup()

    def _sort_by(self) -> SortBy:
        return SortBy.from_label(self.sort_by_var.get())

    def _set_enabled(self, widget: tk.Misc, enabled: bool) -> None:
        for child in widget.winfo_children():
            if hasattr(child, "state"):
                try:
                    child.state(["!disabled"] if enabled else ["disabled"])
                except tk.TclError:
                    pass
            self._set_enabled(child, enabled)

    def _regroup(self) -> None:
        self._regroup_job = None
        if self.session.photos and not self.task.running:
            self._show_plan(self.session.build_plan(self.settings()))

    def _scan(self) -> None:
        sources = self._sources()
        if not sources or not all(s.exists() for s in sources):
            messagebox.showwarning(APP_NAME, "Choose a folder of photos, or some photo files, first.")
            return
        src = tuple(sources)
        settings = self.settings()
        out = self.output_var.get().strip()
        exclude = Path(out).expanduser() if out else None
        self.status_var.set("Reading photo locations…")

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
                self.tree.delete(*self.tree.get_children())
                self.status_var.set("No photos found there.")
                return
            self._show_plan(self.session.build_plan(self.settings()))

        self.task.start(work, done, self._on_progress)
        self._refresh_buttons()

    def _sort(self) -> None:
        out = self.output_var.get().strip()
        if not out:
            messagebox.showwarning(APP_NAME, "Choose where the sorted folders should go.")
            return
        src = tuple(self._sources())
        if self._scanned_source != src or self._scanned_recursive != self.recursive_var.get():
            self._scan()  # folder changed since preview: preview first
            return
        plan = self.session.plan or self.session.build_plan(self.settings())
        settings = self.settings()
        verb = "Move" if settings.mode is TransferMode.MOVE else "Copy"
        if not messagebox.askokcancel(
                APP_NAME, f"{verb} {plan.photo_count} photos into {len(plan.groups)} folders in:\n\n{out}\n\n"
                          f"Existing files are never overwritten."):
            return
        output = Path(out).expanduser()
        self.status_var.set(f"{verb[:-1] if verb.endswith('e') else verb}ing photos…")

        def work(progress, cancelled):
            return self.session.apply(output, settings, progress, cancelled)

        def done(result: Optional[SortResult], error):
            self._refresh_buttons()
            if error:
                messagebox.showerror(APP_NAME, f"Sorting stopped:\n{error}")
                self.status_var.set("Sorting failed.")
                return
            msg = f"{'Moved' if settings.mode is TransferMode.MOVE else 'Copied'} {result.done} photos."
            if result.cancelled:
                msg += " Cancelled before the end."
            if result.errors:
                msg += f" {len(result.errors)} could not be copied."
                messagebox.showwarning(APP_NAME, msg + "\n\n" + "\n".join(result.errors[:15]))
            self.status_var.set(msg + " A list of every photo and its location is in photo_locations.csv.")
            if settings.mode is TransferMode.MOVE:
                self.session.photos, self.session.plan = [], None
                self._scanned_source = None

        self.task.start(work, done, self._on_progress)
        self._refresh_buttons()

    def _on_progress(self, i: int, n: int) -> None:
        self.progress["maximum"] = max(n, 1)
        self.progress["value"] = i

    def _open_output(self) -> None:
        path = Path(self.output_var.get().strip()).expanduser()
        if not path.is_dir():
            messagebox.showinfo(APP_NAME, "The output folder doesn't exist yet. Sort some photos first.")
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
        busy = self.task.running
        self.scan_btn.state(["disabled"] if busy else ["!disabled"])
        self.sort_btn.state(["disabled"] if busy or not self.session.photos else ["!disabled"])
        self.cancel_btn.state(["!disabled"] if busy else ["disabled"])

    # ---------- preview ----------

    def _show_plan(self, plan: SortPlan) -> None:
        keep = self._selected_photo_path()
        self.tree.delete(*self.tree.get_children())
        self._items.clear()
        by_place = plan.sort_by == "place"
        for g in plan.groups:
            spread = "" if g.is_no_location or not by_place else (
                f"{g.max_spread_m / 1000:.1f} km" if g.max_spread_m >= 1000 else f"{g.max_spread_m:.0f} m")
            parent = self.tree.insert("", tk.END, text=g.folder_name(), open=False,
                                      values=(len(g.photos), g.date_label(),
                                              str(g.center or "—") if by_place else "", spread),
                                      tags=("nogps",) if g.is_no_location else ())
            self._items[parent] = ("group", g)
            for p in g.photos:
                how = g.placements[p.path]
                note = self._photo_note(p, how, by_place)
                tag = {Placement.TIME_MATCH: ("inferred",), Placement.ESTIMATED: ("inferred",),
                       Placement.NO_LOCATION: ("nogps",), Placement.UNKNOWN: ("nogps",)}.get(how, ())
                when = p.taken_at.strftime("%Y-%m-%d %H:%M") if p.taken_at else ""
                if how is Placement.ESTIMATED and p.modified_at:
                    when = p.modified_at.strftime("%Y-%m-%d %H:%M") + " (file)"
                iid = self.tree.insert(parent, tk.END, text=p.name, values=("", when, note, ""), tags=tag)
                self._items[iid] = ("photo", p, g, how)
        if plan.unreadable:
            parent = self.tree.insert("", tk.END, text="Skipped (could not be read)",
                                      values=(len(plan.unreadable), "", "", ""), tags=("nogps",))
            for p in plan.unreadable:
                iid = self.tree.insert(parent, tk.END, text=p.name, values=("", "", p.error or "", ""))
                self._items[iid] = ("unreadable", p)
        hint = ". Adjust the distance to regroup instantly." if by_place else ". Change “Sort by” to regroup instantly."
        self.status_var.set(plan.summary() + hint)
        self._refresh_buttons()
        if not (keep and self._select_photo(keep)):
            self.preview.show_nothing()

    # ---------- preview panel ----------

    def _selected_photo_path(self) -> Optional[Path]:
        sel = self.tree.selection()
        item = self._items.get(sel[0]) if sel else None
        return item[1].path if item and item[0] in ("photo", "unreadable") else None

    def _select_photo(self, path: Path) -> bool:
        """Highlight a photo in the list (opening its folder); the preview follows."""
        for iid, item in self._items.items():
            if item[0] in ("photo", "unreadable") and item[1].path == path:
                self.tree.item(self.tree.parent(iid), open=True)
                self.tree.selection_set(iid)
                self.tree.focus(iid)
                self.tree.see(iid)
                return True
        return False

    def _on_tree_select(self) -> None:
        sel = self.tree.selection()
        item = self._items.get(sel[0]) if sel else None
        if item is None:
            self.preview.show_nothing()
        elif item[0] == "photo":
            self.preview.show_photo(item[1], item[2], item[3])
        elif item[0] == "group":
            self.preview.show_group(item[1])
        else:
            self.preview.show_unreadable(item[1])

    def _on_tree_double_click(self) -> None:
        path = self._selected_photo_path()
        if path:
            self._open_path(path)


    @staticmethod
    def _photo_note(p, how: Placement, by_place: bool) -> str:
        if how is Placement.GPS:
            return str(p.location)
        if how is Placement.TIME_MATCH:
            return "no GPS · matched by time"
        if how is Placement.NO_LOCATION:
            return "no GPS"
        if how is Placement.ESTIMATED:
            return "no date in photo · using file date (estimated)"
        size = f"{p.width}×{p.height}" if p.width and p.height else ""
        bits = [b for b in (p.file_type, size, p.camera) if b]
        detail = " · ".join(bits)
        return f"missing this info · {detail}" if how is Placement.UNKNOWN and detail else (
            detail or "no metadata")


def main() -> None:
    root = tk.Tk()
    PlaceSorterApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
