"""The window's light look: one palette, applied to every ttk widget.

Uses Tk's portable "clam" theme so the app looks the same on macOS (even in
Dark Mode), Windows and Linux. Change colours here, not in gui.py.
"""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# Palette
BG = "#f3f5f9"            # window background
CARD = "#ffffff"          # cards, list, preview
BORDER = "#e1e6ee"
TEXT = "#1f2933"
MUTED = "#6b7785"
ACCENT = "#2f6fed"
ACCENT_HOVER = "#2559c7"
ACCENT_SOFT = "#e9f0fe"   # chips, hover
SELECT = "#dbe7fd"        # selected row
STRIPE = "#f9fbfd"        # alternate rows
TILE = "#eef2f7"          # behind thumbnails
WARN = "#b25e09"          # estimated / matched by time
BAD = "#c2412d"           # no location / unknown / unreadable
DISABLED = "#a7b0bc"


class Fonts:
    """Named fonts derived from the system font, so sizes suit each platform."""

    def __init__(self, root: tk.Misc) -> None:
        base = tkfont.nametofont("TkDefaultFont", root=root)
        size = abs(int(base.actual("size"))) or 13
        family = base.actual("family")
        self.body = base
        self.bold = tkfont.Font(root=root, family=family, size=size, weight="bold")
        self.small = tkfont.Font(root=root, family=family, size=max(size - 2, 9))
        self.small_bold = tkfont.Font(root=root, family=family, size=max(size - 2, 9), weight="bold")
        self.section = tkfont.Font(root=root, family=family, size=size + 2, weight="bold")
        self.title = tkfont.Font(root=root, family=family, size=size + 8, weight="bold")


def apply(root: tk.Tk) -> Fonts:
    """Style the whole app. Call once, before building widgets."""
    if sys.platform == "darwin":
        try:  # light title bar and native dialogs even when macOS is in Dark Mode
            root.tk.call("::tk::unsupported::MacWindowStyle", "appearance", root, "aqua")
        except tk.TclError:
            pass
    root.configure(background=BG)
    fonts = Fonts(root)
    style = ttk.Style(root)
    style.theme_use("clam")

    style.configure(".", background=CARD, foreground=TEXT, bordercolor=BORDER,
                    lightcolor=CARD, darkcolor=CARD, troughcolor=TILE, focuscolor=ACCENT,
                    selectbackground=SELECT, selectforeground=TEXT,
                    insertcolor=TEXT, font=fonts.body)
    style.map(".", foreground=[("disabled", DISABLED)])

    # Frames and labels: white inside cards, grey-blue on the window background
    style.configure("TFrame", background=CARD)
    style.configure("App.TFrame", background=BG)
    style.configure("TLabel", background=CARD, foreground=TEXT)
    style.configure("Hint.TLabel", background=CARD, foreground=MUTED, font=fonts.small)
    style.configure("Bold.TLabel", background=CARD, font=fonts.bold)
    style.configure("Section.TLabel", background=CARD, font=fonts.section)
    style.configure("Title.TLabel", background=CARD, font=fonts.title)
    style.configure("Key.TLabel", background=CARD, foreground=MUTED, font=fonts.small)
    style.configure("App.TLabel", background=BG, foreground=TEXT)
    style.configure("AppHint.TLabel", background=BG, foreground=MUTED, font=fonts.small)

    # Buttons
    style.configure("TButton", background=CARD, foreground=TEXT, bordercolor=BORDER,
                    lightcolor=CARD, darkcolor=CARD, padding=(12, 5), relief="raised",
                    focusthickness=0)
    style.map("TButton",
              background=[("disabled", "#f8f9fc"), ("pressed", "#e4e9f2"), ("active", "#f2f5fa")],
              bordercolor=[("disabled", "#e9edf3"), ("active", "#c9d3e2")],
              lightcolor=[("pressed", "#e4e9f2"), ("active", "#f2f5fa")],
              darkcolor=[("pressed", "#e4e9f2"), ("active", "#f2f5fa")])
    style.configure("App.TButton", padding=(14, 7))
    style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", bordercolor=ACCENT,
                    lightcolor=ACCENT, darkcolor=ACCENT, padding=(18, 8), font=fonts.bold)
    style.map("Accent.TButton",
              background=[("disabled", "#b5c9f3"), ("pressed", ACCENT_HOVER), ("active", ACCENT_HOVER)],
              foreground=[("disabled", "#ffffff")],
              bordercolor=[("disabled", "#b5c9f3"), ("active", ACCENT_HOVER)],
              lightcolor=[("disabled", "#b5c9f3"), ("active", ACCENT_HOVER)],
              darkcolor=[("disabled", "#b5c9f3"), ("active", ACCENT_HOVER)])
    style.configure("Big.TButton", padding=(16, 8))
    style.configure("Chip.TButton", background=ACCENT_SOFT, foreground=ACCENT, bordercolor=ACCENT_SOFT,
                    lightcolor=ACCENT_SOFT, darkcolor=ACCENT_SOFT, padding=(10, 3), font=fonts.small,
                    relief="flat", width=0)
    style.map("Chip.TButton",
              background=[("disabled", TILE), ("pressed", SELECT), ("active", SELECT)],
              foreground=[("disabled", DISABLED)],
              bordercolor=[("disabled", TILE), ("active", SELECT)],
              lightcolor=[("disabled", TILE), ("active", SELECT)],
              darkcolor=[("disabled", TILE), ("active", SELECT)])

    # Inputs
    for widget in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(widget, fieldbackground="#fbfcfe", foreground=TEXT, bordercolor=BORDER,
                        lightcolor="#fbfcfe", darkcolor="#fbfcfe", arrowcolor=MUTED,
                        background=CARD, padding=(6, 4))
        style.map(widget,
                  bordercolor=[("focus", ACCENT)],
                  lightcolor=[("focus", ACCENT)],
                  fieldbackground=[("readonly", CARD), ("disabled", BG)],
                  foreground=[("disabled", DISABLED)])
    root.option_add("*TCombobox*Listbox.background", CARD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", SELECT)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    root.option_add("*TCombobox*Listbox.font", fonts.body)

    for widget in ("TCheckbutton", "TRadiobutton"):
        style.configure(widget, background=CARD, foreground=TEXT, indicatorbackground=CARD,
                        indicatorforeground="#ffffff", indicatormargin=(0, 0, 6, 0),
                        bordercolor="#b9c3d1", upperbordercolor="#b9c3d1", lowerbordercolor="#b9c3d1",
                        focusthickness=0, padding=(0, 2))
        style.map(widget,
                  background=[("active", CARD)],
                  indicatorbackground=[("disabled", BG), ("selected", ACCENT), ("pressed", ACCENT_SOFT)],
                  indicatorforeground=[("disabled", DISABLED)],
                  bordercolor=[("selected", ACCENT)],
                  upperbordercolor=[("selected", ACCENT)],
                  lowerbordercolor=[("selected", ACCENT)])

    _use_drawn_controls(root, style)
    style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor="#e3e8f0",
                    bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT, thickness=6)

    # The photo list
    style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT,
                    bordercolor=CARD, lightcolor=CARD, darkcolor=CARD, rowheight=30,
                    font=fonts.body)
    style.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background="#f6f8fb", foreground=MUTED, font=fonts.small_bold,
                    bordercolor=BORDER, lightcolor="#f6f8fb", darkcolor="#f6f8fb", relief="flat",
                    padding=(8, 6))
    style.map("Treeview.Heading", background=[("active", "#eef2f7")])
    style.configure("Vertical.TScrollbar", background="#d5dce7", troughcolor=CARD, bordercolor=CARD,
                    lightcolor="#d5dce7", darkcolor="#d5dce7", arrowcolor=MUTED, gripcount=0,
                    arrowsize=12)
    style.map("Vertical.TScrollbar", background=[("active", "#bcc6d4")])
    style.configure("TPanedwindow", background=BG)
    style.configure("Sash", sashthickness=12, gripcount=0, background=BG,
                    lightcolor=BG, darkcolor=BG, bordercolor=BG)
    return fonts


def _drawn_images(root: tk.Misc) -> dict:
    """Smooth checkbox, radio and slider images, drawn 4x larger and scaled down."""
    from PIL import Image, ImageDraw, ImageTk

    k = 4

    def make(size, draw) -> "ImageTk.PhotoImage":
        w, h = size
        im = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
        draw(ImageDraw.Draw(im), w * k, h * k)
        return ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS), master=root)

    def box(fill, outline, tick=None):
        def draw(d, w, h):
            d.rounded_rectangle([k, k, 18 * k - k - 1, h - k - 1], radius=4 * k, fill=fill, outline=outline,
                                width=int(1.5 * k))
            if tick:
                d.line([(5 * k, 9.5 * k), (8 * k, 12.5 * k), (13.5 * k, 6 * k)], fill=tick,
                       width=2 * k, joint="curve")
        return make((26, 18), draw)

    def ring(fill, outline, dot=None):
        def draw(d, w, h):
            d.ellipse([k, k, 18 * k - k - 1, h - k - 1], fill=fill, outline=outline, width=int(1.5 * k))
            if dot:
                d.ellipse([5.5 * k, 5.5 * k, 18 * k - 5.5 * k, h - 5.5 * k], fill=dot)
        return make((26, 18), draw)

    def knob(colour):
        def draw(d, w, h):
            d.ellipse([k, 2 * k, w - k, h], fill=(0, 0, 0, 40))                     # soft shadow
            d.ellipse([k, k, w - k - 1, h - 2 * k], fill="#ffffff", outline=colour, width=3 * k)
        return make((20, 21), draw)

    def track(colour):
        def draw(d, w, h):
            d.rounded_rectangle([0, h / 2 - 2 * k, w - 1, h / 2 + 2 * k], radius=2 * k, fill=colour)
        return make((24, 21), draw)

    return {
        "check": box(CARD, "#b9c3d1"), "check_on": box(ACCENT, ACCENT, "#ffffff"),
        "check_dis": box(BG, BORDER), "check_on_dis": box("#b5c9f3", "#b5c9f3", "#ffffff"),
        "radio": ring(CARD, "#b9c3d1"), "radio_on": ring(CARD, ACCENT, ACCENT),
        "radio_dis": ring(BG, BORDER), "radio_on_dis": ring(BG, "#b5c9f3", "#b5c9f3"),
        "knob": knob(ACCENT), "knob_active": knob(ACCENT_HOVER), "knob_dis": knob(DISABLED),
        "track": track("#d9e1ec"), "track_dis": track(TILE),
    }


def _use_drawn_controls(root: tk.Misc, style: ttk.Style) -> None:
    """Replace clam's boxy checkboxes, radio buttons and slider with drawn ones."""
    try:
        img = _drawn_images(root)
    except Exception:  # Pillow's Tk support missing: keep clam's own look
        style.configure("Horizontal.TScale", background=ACCENT, troughcolor="#dde4ef")
        return
    root._theme_images = img  # Tk images vanish if nothing references them

    for kind, cls in (("check", "Checkbutton"), ("radio", "Radiobutton")):
        element = f"Lite.{cls}.indicator"
        style.element_create(element, "image", img[kind],
                             ("disabled", "selected", img[f"{kind}_on_dis"]),
                             ("disabled", img[f"{kind}_dis"]),
                             ("selected", img[f"{kind}_on"]),
                             sticky="")
        style.layout(f"T{cls}", [(f"{cls}.padding", {"sticky": "nswe", "children": [
            (element, {"side": "left", "sticky": ""}),
            (f"{cls}.focus", {"side": "left", "sticky": "w", "children": [
                (f"{cls}.label", {"sticky": "nswe"})]})]})])

    style.element_create("Lite.Horizontal.Scale.trough", "image", img["track"],
                         ("disabled", img["track_dis"]), border=(10, 0), sticky="ew")
    style.element_create("Lite.Horizontal.Scale.slider", "image", img["knob"],
                         ("disabled", img["knob_dis"]), ("pressed", img["knob_active"]),
                         ("active", img["knob_active"]), sticky="")
    style.layout("Horizontal.TScale", [("Lite.Horizontal.Scale.trough", {"sticky": "nswe", "children": [
        ("Lite.Horizontal.Scale.slider", {"side": "left", "sticky": ""})]})])
    style.configure("Horizontal.TScale", background=CARD)


def card(parent: tk.Misc, padding: int = 14) -> tuple:
    """A white panel with a thin border. Returns (outer, inner): pack/grid the
    outer frame, put widgets in the inner one."""
    outer = tk.Frame(parent, background=CARD, highlightthickness=1,
                     highlightbackground=BORDER, highlightcolor=BORDER, bd=0)
    inner = ttk.Frame(outer, padding=padding)
    inner.pack(fill=tk.BOTH, expand=True)
    return outer, inner


def step_heading(parent: tk.Misc, number: int, text: str, fonts: Fonts) -> ttk.Frame:
    """'(1)  Choose photos' with a small coloured number badge."""
    row = ttk.Frame(parent)
    size = fonts.section.metrics("linespace") + 2
    badge = tk.Canvas(row, width=size, height=size, background=CARD, highlightthickness=0, bd=0)
    badge.create_oval(1, 1, size - 1, size - 1, fill=ACCENT, outline=ACCENT)
    badge.create_text(size / 2, size / 2, text=str(number), fill="#ffffff", font=fonts.small_bold)
    badge.pack(side=tk.LEFT, padx=(0, 8))
    ttk.Label(row, text=text, style="Section.TLabel").pack(side=tk.LEFT)
    return row
