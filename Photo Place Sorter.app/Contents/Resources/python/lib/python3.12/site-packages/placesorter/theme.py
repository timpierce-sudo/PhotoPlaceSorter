"""The window's soft, warm look: one palette, applied to every ttk widget.

Uses Tk's portable "clam" theme so the app looks the same on macOS (even in
Dark Mode), Windows and Linux. Rounded buttons, fields, chips and cards are
small images drawn with Pillow and stretched by ttk ("9-slice" images), so no
extra package is needed. Change colours here, not in gui.py.
"""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# Palette: warm cream with a soft terracotta accent.
BG = "#faf6f1"            # window background (cream)
CARD = "#ffffff"          # cards, list, preview
BORDER = "#efe6dc"        # card edges and dividers
FIELD_BORDER = "#e3d7ca"  # text boxes, menus, buttons
FIELD_HOVER = "#d4c4b4"
TEXT = "#3b3530"          # warm charcoal
MUTED = "#7a6f65"         # hints and labels (4.9:1 on white)
ACCENT = "#bf6640"        # terracotta; white text on it stays readable
ACCENT_HOVER = "#a95a36"
ACCENT_TEXT = "#9c5231"   # accent-coloured text on a light background
ACCENT_SOFT = "#f8e9e0"   # chips, hover
ACCENT_FADED = "#e8c3ae"  # disabled accent button, ticked-but-disabled boxes
SELECT = "#f3ddd0"        # selected row
STRIPE = "#fdfaf7"        # alternate rows
TILE = "#f4eee8"          # behind thumbnails
HEADING = "#fbf7f3"       # list column headings
PRESSED = "#f1e9e1"       # a plain button while pressed
TRACK = "#eadfd4"         # slider and progress track
SCROLL = "#e2d6ca"        # scrollbar thumb
SCROLL_HOVER = "#cdbdad"
WARN = "#9a6a12"          # estimated / matched by time (amber)
BAD = "#b83a3a"           # no location / unknown / unreadable (brick)
DISABLED = "#b3a89d"
ART_HILL = "#ead2c2"      # the empty-preview picture
ART_SUN = "#f3c77d"

RADIUS = 9                # buttons and fields
CARD_RADIUS = 14
CARD_INSET = 5            # keeps a card's content clear of its rounded corners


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


def light_title_bar(window: tk.Misc) -> None:
    """A light title bar (and native dialogs) even when macOS is in Dark Mode."""
    if sys.platform == "darwin":
        try:
            window.tk.call("::tk::unsupported::MacWindowStyle", "appearance", window, "aqua")
        except tk.TclError:
            pass


def apply(root: tk.Tk) -> Fonts:
    """Style the whole app. Call once, before building widgets."""
    light_title_bar(root)
    root.configure(background=BG)
    fonts = Fonts(root)
    style = ttk.Style(root)
    style.theme_use("clam")

    style.configure(".", background=CARD, foreground=TEXT, bordercolor=BORDER,
                    lightcolor=CARD, darkcolor=CARD, troughcolor=TILE, focuscolor=ACCENT,
                    selectbackground=SELECT, selectforeground=TEXT,
                    insertcolor=TEXT, font=fonts.body)
    style.map(".", foreground=[("disabled", DISABLED)])

    # Frames and labels: white inside cards, cream on the window background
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

    # Buttons (flat colours here; _use_drawn_controls rounds them when Pillow's Tk support is there)
    style.configure("TButton", background=CARD, foreground=TEXT, bordercolor=FIELD_BORDER,
                    lightcolor=CARD, darkcolor=CARD, padding=(12, 5), relief="raised",
                    focusthickness=0)
    style.map("TButton",
              background=[("disabled", CARD), ("pressed", PRESSED), ("active", STRIPE)],
              bordercolor=[("disabled", BORDER), ("active", FIELD_HOVER)],
              lightcolor=[("pressed", PRESSED), ("active", STRIPE)],
              darkcolor=[("pressed", PRESSED), ("active", STRIPE)])
    style.configure("App.TButton", background=BG, padding=(14, 7))
    style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", bordercolor=ACCENT,
                    lightcolor=ACCENT, darkcolor=ACCENT, padding=(18, 8), font=fonts.bold)
    style.map("Accent.TButton",
              background=[("disabled", ACCENT_FADED), ("pressed", ACCENT_HOVER), ("active", ACCENT_HOVER)],
              foreground=[("disabled", "#ffffff")],
              bordercolor=[("disabled", ACCENT_FADED), ("active", ACCENT_HOVER)],
              lightcolor=[("disabled", ACCENT_FADED), ("active", ACCENT_HOVER)],
              darkcolor=[("disabled", ACCENT_FADED), ("active", ACCENT_HOVER)])
    style.configure("Big.TButton", padding=(16, 8))
    style.configure("Chip.TButton", background=ACCENT_SOFT, foreground=ACCENT_TEXT, bordercolor=ACCENT_SOFT,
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
        style.configure(widget, fieldbackground=CARD, foreground=TEXT, bordercolor=FIELD_BORDER,
                        lightcolor=CARD, darkcolor=CARD, arrowcolor=MUTED,
                        background=CARD, padding=(8, 5))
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
                        bordercolor=FIELD_HOVER, upperbordercolor=FIELD_HOVER, lowerbordercolor=FIELD_HOVER,
                        focusthickness=0, padding=(0, 2))
        style.map(widget,
                  background=[("active", CARD)],
                  indicatorbackground=[("disabled", BG), ("selected", ACCENT), ("pressed", ACCENT_SOFT)],
                  indicatorforeground=[("disabled", DISABLED)],
                  bordercolor=[("selected", ACCENT)],
                  upperbordercolor=[("selected", ACCENT)],
                  lowerbordercolor=[("selected", ACCENT)])

    style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=TRACK,
                    bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT, thickness=6)

    # The photo list
    style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT,
                    bordercolor=CARD, lightcolor=CARD, darkcolor=CARD, rowheight=34,
                    font=fonts.body)
    style.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background=HEADING, foreground=MUTED, font=fonts.small_bold,
                    bordercolor=HEADING, lightcolor=HEADING, darkcolor=HEADING, relief="flat",
                    padding=(10, 7))
    style.map("Treeview.Heading", background=[("active", TILE)],
              lightcolor=[("active", TILE)], darkcolor=[("active", TILE)])
    style.configure("Vertical.TScrollbar", background=SCROLL, troughcolor=CARD, bordercolor=CARD,
                    lightcolor=SCROLL, darkcolor=SCROLL, arrowcolor=MUTED, gripcount=0,
                    arrowsize=12)
    style.map("Vertical.TScrollbar", background=[("active", SCROLL_HOVER)])
    style.configure("TPanedwindow", background=BG)
    style.configure("Sash", sashthickness=14, gripcount=0, background=BG,
                    lightcolor=BG, darkcolor=BG, bordercolor=BG)
    style.configure("Card.TFrame", background=BG)  # BG shows in the rounded corners

    _use_drawn_controls(root, style)
    return fonts


def _drawn_images(root: tk.Misc) -> dict:
    """Smooth controls and rounded shapes, drawn 4x larger and scaled down."""
    from PIL import Image, ImageDraw, ImageFilter, ImageTk

    k = 4

    def make(size, draw) -> "ImageTk.PhotoImage":
        w, h = size
        im = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
        draw(ImageDraw.Draw(im), w * k, h * k)
        return ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS), master=root)

    def box(fill, outline, tick=None):
        def draw(d, w, h):
            d.rounded_rectangle([k, k, 18 * k - k - 1, h - k - 1], radius=5 * k, fill=fill, outline=outline,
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
            d.ellipse([k, 2 * k, w - k, h], fill=(80, 50, 30, 36))                  # soft warm shadow
            d.ellipse([k, k, w - k - 1, h - 2 * k], fill="#ffffff", outline=colour, width=3 * k)
        return make((20, 21), draw)

    def track(colour):
        def draw(d, w, h):
            d.rounded_rectangle([0, h / 2 - 2 * k, w - 1, h / 2 + 2 * k], radius=2 * k, fill=colour)
        return make((220, 21), draw)

    def rounded(fill, outline=None, radius=RADIUS, width=1.0, shadow=0, middle=(120, 40)):
        """A rounded rectangle for ttk to stretch, plus room below for a shadow.

        ttk keeps ``radius + 1`` pixels at each edge as they are and *tiles* the
        middle to fill the widget. A big plain middle keeps that to a few tiles:
        a 2-pixel middle made a large card take thousands of draws per redraw,
        which froze the window under Tk 9 on macOS."""
        edge = 2 * (radius + 1)
        iw, ih = edge + middle[0], edge + middle[1]
        w, h = iw * k, (ih + shadow) * k
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        if shadow:
            sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(sh).rounded_rectangle([k, (shadow + 1) * k, w - k - 1, h - 1],
                                                 radius=radius * k, fill=(120, 80, 50, 34))
            im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(shadow * k * 0.6)))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, w - 1, ih * k - 1], radius=radius * k, fill=fill,
                            outline=outline or fill, width=max(1, int(width * k)))
        return ImageTk.PhotoImage(im.resize((iw, ih + shadow), Image.LANCZOS), master=root)

    def pill(colour):
        """A scrollbar thumb: a narrow rounded bar with a little space either side."""
        def draw(d, w, h):
            d.rounded_rectangle([2 * k, 0, w - 2 * k - 1, h - 1], radius=3 * k, fill=colour)
        return make((10, 80), draw)

    return {
        "check": box(CARD, FIELD_HOVER), "check_on": box(ACCENT, ACCENT, "#ffffff"),
        "check_dis": box(BG, BORDER), "check_on_dis": box(ACCENT_FADED, ACCENT_FADED, "#ffffff"),
        "radio": ring(CARD, FIELD_HOVER), "radio_on": ring(CARD, ACCENT, ACCENT),
        "radio_dis": ring(BG, BORDER), "radio_on_dis": ring(BG, ACCENT_FADED, ACCENT_FADED),
        "knob": knob(ACCENT), "knob_active": knob(ACCENT_HOVER), "knob_dis": knob(DISABLED),
        "track": track(TRACK), "track_dis": track(TILE),
        # Buttons
        "btn": rounded(CARD, FIELD_BORDER), "btn_hover": rounded(STRIPE, FIELD_HOVER),
        "btn_press": rounded(PRESSED, FIELD_HOVER), "btn_dis": rounded(CARD, BORDER),
        "accent": rounded(ACCENT), "accent_hover": rounded(ACCENT_HOVER), "accent_dis": rounded(ACCENT_FADED),
        "chip": rounded(ACCENT_SOFT, radius=RADIUS + 2), "chip_hover": rounded(SELECT, radius=RADIUS + 2),
        "chip_dis": rounded(TILE, radius=RADIUS + 2),
        # Text boxes and menus
        "field": rounded(CARD, FIELD_BORDER), "field_hover": rounded(CARD, FIELD_HOVER),
        "field_focus": rounded(CARD, ACCENT, width=1.5), "field_dis": rounded(BG, BORDER),
        # Cards: white with a thin warm edge and a soft shadow underneath
        "card": rounded(CARD, BORDER, radius=CARD_RADIUS, shadow=3, middle=(400, 300)),
        "thumb": pill(SCROLL), "thumb_hover": pill(SCROLL_HOVER),
    }


def _use_drawn_controls(root: tk.Misc, style: ttk.Style) -> None:
    """Replace clam's boxy controls with drawn, rounded ones."""
    try:
        img = _drawn_images(root)
    except Exception:  # Pillow's Tk support missing: keep clam's own flat look
        style.configure("Horizontal.TScale", background=ACCENT, troughcolor=TRACK)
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
                         ("disabled", img["track_dis"]), border=(10, 0), width=24, sticky="ew")
    style.element_create("Lite.Horizontal.Scale.slider", "image", img["knob"],
                         ("disabled", img["knob_dis"]), ("pressed", img["knob_active"]),
                         ("active", img["knob_active"]), sticky="")
    style.layout("Horizontal.TScale", [("Lite.Horizontal.Scale.trough", {"sticky": "nswe", "children": [
        ("Lite.Horizontal.Scale.slider", {"side": "left", "sticky": ""})]})])
    style.configure("Horizontal.TScale", background=CARD)

    # Image elements would otherwise ask for their full image size (the images have a
    # big middle, see rounded()), so each one gets a small width/height of its own.
    # Rounded buttons. "background" first paints the colour behind the corners
    # (white in cards, cream on the window), then the rounded image goes on top.
    edge = RADIUS + 1
    for name, base, states in (
            ("Button", "btn", (("disabled", "btn_dis"), ("pressed", "btn_press"), ("active", "btn_hover"))),
            ("Accent", "accent", (("disabled", "accent_dis"), ("pressed", "accent_hover"),
                                  ("active", "accent_hover"))),
            ("Chip", "chip", (("disabled", "chip_dis"), ("pressed", "chip_hover"), ("active", "chip_hover")))):
        e = edge + 2 if name == "Chip" else edge
        style.element_create(f"Lite.{name}.border", "image", img[base],
                             *[(state, img[key]) for state, key in states],
                             border=e, padding=(4, 1), width=2 * e + 2, height=2 * e + 2, sticky="nswe")
    for style_name, element in (("TButton", "Button"), ("Accent.TButton", "Accent"), ("Chip.TButton", "Chip")):
        style.layout(style_name, [("Button.background", {"sticky": "nswe", "children": [
            (f"Lite.{element}.border", {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [
                    ("Button.label", {"sticky": "nswe"})]})]})]})])
    # Styles derived from TButton (App., Big.) pick up the TButton layout; their
    # corners match whatever they sit on through the "background" option.
    style.configure("Accent.TButton", background=BG)
    style.configure("Chip.TButton", background=CARD)
    style.map("Accent.TButton", background=[])
    style.map("Chip.TButton", background=[])
    style.map("TButton", background=[])

    # Rounded text boxes and menus
    style.element_create("Lite.field", "image", img["field"],
                         ("disabled", img["field_dis"]), ("focus", img["field_focus"]),
                         ("hover", img["field_hover"]),
                         border=edge, padding=(2, 1, 7, 1), width=2 * edge + 2, height=2 * edge + 2,
                         sticky="nswe")
    style.layout("TEntry", [("Entry.background", {"sticky": "nswe", "children": [
        ("Lite.field", {"sticky": "nswe", "children": [
            ("Entry.padding", {"sticky": "nswe", "children": [
                ("Entry.textarea", {"sticky": "nswe"})]})]})]})])
    style.layout("TCombobox", [("Combobox.background", {"sticky": "nswe", "children": [
        ("Lite.field", {"sticky": "nswe", "children": [
            ("Combobox.downarrow", {"side": "right", "sticky": "ns"}),
            ("Combobox.padding", {"sticky": "nswe", "children": [
                ("Combobox.textarea", {"sticky": "nswe"})]})]})]})])
    style.layout("TSpinbox", [("Spinbox.background", {"sticky": "nswe", "children": [
        ("Lite.field", {"side": "top", "sticky": "we", "children": [
            ("null", {"side": "right", "sticky": "", "children": [
                ("Spinbox.uparrow", {"side": "top", "sticky": "e"}),
                ("Spinbox.downarrow", {"side": "bottom", "sticky": "e"})]}),
            ("Spinbox.padding", {"sticky": "nswe", "children": [
                ("Spinbox.textarea", {"sticky": "nswe"})]})]})]})])
    for widget in ("TCombobox", "TSpinbox"):
        # The arrows sit inside the rounded field, so draw them without their own box.
        style.configure(widget, arrowsize=12, padding=(8, 5, 4, 5))
        style.map(widget, background=[], lightcolor=[], darkcolor=[], bordercolor=[])
        style.configure(widget, lightcolor=CARD, darkcolor=CARD, bordercolor=CARD)

    # Cards
    style.element_create("Lite.card", "image", img["card"], border=(CARD_RADIUS + 1, CARD_RADIUS + 1,
                                                                    CARD_RADIUS + 1, CARD_RADIUS + 4),
                         width=2 * CARD_RADIUS + 4, height=2 * CARD_RADIUS + 7,
                         sticky="nswe")
    style.layout("Card.TFrame", [("Frame.background", {"sticky": "nswe", "children": [
        ("Lite.card", {"sticky": "nswe"})]})])

    # A slim rounded scrollbar thumb with no arrows
    style.element_create("Lite.Vertical.Scrollbar.thumb", "image", img["thumb"],
                         ("pressed", img["thumb_hover"]), ("active", img["thumb_hover"]),
                         border=(0, 5), width=10, height=14, sticky="nswe")
    style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        ("Lite.Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
    style.configure("Vertical.TScrollbar", troughcolor=CARD, bordercolor=CARD, width=10)


def card(parent: tk.Misc, padding: int = 14) -> tuple:
    """A white panel with rounded corners. Returns (outer, inner): pack/grid
    the outer frame, put widgets in the inner one."""
    outer = ttk.Frame(parent, style="Card.TFrame",
                      padding=(CARD_INSET, CARD_INSET, CARD_INSET, CARD_INSET + 3))  # +3: the shadow
    inner = ttk.Frame(outer, padding=max(padding - CARD_INSET, 0))
    inner.pack(fill=tk.BOTH, expand=True)
    return outer, inner


def step_heading(parent: tk.Misc, number: int, text: str, fonts: Fonts) -> ttk.Frame:
    """'(1)  Choose photos' with a small coloured number badge."""
    row = ttk.Frame(parent)
    size = fonts.section.metrics("linespace") + 2
    badge = tk.Canvas(row, width=size, height=size, background=CARD, highlightthickness=0, bd=0)
    badge.create_oval(1, 1, size - 1, size - 1, fill=ACCENT_SOFT, outline=ACCENT_SOFT)
    badge.create_text(size / 2, size / 2, text=str(number), fill=ACCENT_TEXT, font=fonts.small_bold)
    badge.pack(side=tk.LEFT, padx=(0, 8))
    ttk.Label(row, text=text, style="Section.TLabel").pack(side=tk.LEFT)
    return row
