from __future__ import annotations

import tkinter as tk
from tkinter import font, ttk

BG = "#0c1420"
SURFACE = "#131f2e"
FIELD = "#1b2a3d"
BORDER = "#2b3d52"
DIVIDER = "#223245"
HOVER = "#24384e"
PRESSED = "#192b40"
DISABLED = "#74859a"
TEXT = "#e2e9f2"
MUTED = "#9caec2"
ACCENT = "#2767ae"
ACCENT_HOVER = "#2e73bb"
ACCENT_TEXT = "#8abcea"
FOCUS = "#629bd4"
SELECTED = "#254463"
TABLE_ALT = "#172434"
GRID = "#26384c"
SERIES = "#5ba2e7"
GREEN = "#6cc29c"
AMBER = "#ebbd74"
RED = "#f0999c"

SANS = "TkDefaultFont"
MONO = "TkFixedFont"
THEME = "deep-navy"


def _image(window, size, fill=None, edge=None):
    width, height = size
    result = tk.PhotoImage(master=window, width=width, height=height)
    if edge:
        result.put(edge, to=(0, 0, width, height))
        result.put(fill, to=(1, 1, width - 1, height - 1))
    elif fill:
        result.put(fill, to=(0, 0, width, height))
    return result


def _elements(window, style):
    images = []

    def element(name, default, states=(), *, size=(128, 32), minimum=(3, 3), border=1):
        option_images = [_image(window, size, *colors) for _, colors in states]
        base = _image(window, size, *default)
        images.extend((base, *option_images))
        options = [(*state, item) for (state, _), item in zip(states, option_images, strict=True)]
        style.element_create(
            name,
            "image",
            base,
            *options,
            border=border,
            sticky="nsew",
            width=minimum[0],
            height=minimum[1],
        )

    element(
        "Navy.Button.border",
        (FIELD, BORDER),
        (
            (("disabled",), (SURFACE, DIVIDER)),
            (("pressed", "focus"), (PRESSED, FOCUS)),
            (("pressed",), (PRESSED, BORDER)),
            (("active", "focus"), (HOVER, FOCUS)),
            (("focus",), (FIELD, FOCUS)),
            (("active",), (HOVER, FOCUS)),
        ),
    )
    element(
        "Navy.Accent.border",
        (ACCENT, ACCENT),
        (
            (("disabled",), (SURFACE, DIVIDER)),
            (("pressed", "focus"), ("#21568e", ACCENT_TEXT)),
            (("pressed",), ("#21568e", "#21568e")),
            (("focus",), (ACCENT, ACCENT_TEXT)),
            (("active",), (ACCENT_HOVER, ACCENT_HOVER)),
        ),
    )
    element(
        "Navy.Field.border",
        (FIELD, BORDER),
        (
            (("disabled",), (SURFACE, DIVIDER)),
            (("invalid",), (FIELD, RED)),
            (("focus",), (FIELD, FOCUS)),
            (("active",), (FIELD, FOCUS)),
        ),
    )
    element(
        "Navy.Inline.border",
        (SURFACE, SURFACE),
        ((("focus",), (SURFACE, FOCUS)),),
    )
    element(
        "Navy.Mode.border",
        (SURFACE, BORDER),
        (
            (("disabled", "selected"), (PRESSED, BORDER)),
            (("disabled",), (SURFACE, DIVIDER)),
            (("focus", "selected"), (SELECTED, FOCUS)),
            (("focus",), (FIELD, FOCUS)),
            (("pressed",), (PRESSED, FOCUS)),
            (("selected",), (SELECTED, "#527ba3")),
            (("active",), (FIELD, FOCUS)),
        ),
    )
    element(
        "Navy.Tree.field",
        (SURFACE, DIVIDER),
        ((("focus",), (SURFACE, FOCUS)),),
        size=(256, 256),
    )
    element("Navy.Heading.border", (FIELD, FIELD))
    element("Navy.Notebook.client", (BG, DIVIDER), size=(256, 256))
    element(
        "Navy.Tab.border",
        (BG, BG),
        (
            (("focus", "selected"), (SELECTED, FOCUS)),
            (("selected",), (FIELD, BORDER)),
            (("active",), (SURFACE, DIVIDER)),
        ),
    )
    element("Navy.HLine", (DIVIDER,), size=(128, 1), minimum=(1, 1), border=0)
    element("Navy.VLine", (DIVIDER,), size=(1, 128), minimum=(1, 1), border=0)
    for orientation, size, minimum in (
        ("Vertical", (8, 128), (8, 24)),
        ("Horizontal", (128, 8), (24, 8)),
    ):
        element(f"Navy.{orientation}.Scrollbar.trough", (BG,), size=size, minimum=(8, 8), border=0)
        element(
            f"Navy.{orientation}.Scrollbar.thumb",
            ("#3a526a", BG),
            (
                (("pressed",), (FOCUS, BG)),
                (("active",), ("#5c7996", BG)),
            ),
            size=size,
            minimum=minimum,
            border=2,
        )
        element(f"Navy.{orientation}.Quiet.thumb", (BG,), size=size, minimum=minimum, border=0)
    element("Navy.Progress.trough", (FIELD,), size=(128, 4), minimum=(1, 4), border=0)
    element("Navy.Progress.pbar", (SERIES,), size=(128, 4), minimum=(1, 4), border=0)

    def arrow(color):
        icon = _image(window, (17, 9))
        for offset in range(5):
            y = 2 + offset
            for x in (4 + offset, 12 - offset):
                icon.put(color, to=(x, y, x + 1, y + 2))
        images.append(icon)
        return icon

    style.element_create(
        "Navy.Combobox.downarrow",
        "image",
        arrow(MUTED),
        ("disabled", arrow(DISABLED)),
        ("pressed", arrow(TEXT)),
        ("active", arrow(ACCENT_TEXT)),
        ("focus", arrow(ACCENT_TEXT)),
        sticky="",
    )

    def checkbox(on, disabled, hover=False):
        indicator = _image(window, (20, 13))
        indicator.put(FOCUS if hover else BORDER, to=(0, 0, 13, 13))
        indicator.put(ACCENT if on and not disabled else FIELD, to=(1, 1, 12, 12))
        if on:
            color = DISABLED if disabled else "#ffffff"
            for x, y in ((3, 6), (4, 7), (5, 8), (6, 7), (7, 6), (8, 5), (9, 4)):
                indicator.put(color, to=(x, y, x + 1, y + 2))
        images.append(indicator)
        return indicator

    style.element_create(
        "Navy.Checkbutton.indicator",
        "image",
        checkbox(False, False),
        ("disabled", "selected", checkbox(True, True)),
        ("active", "selected", checkbox(True, False, hover=True)),
        ("selected", checkbox(True, False)),
        ("active", checkbox(False, False, hover=True)),
        sticky="",
    )
    window._emulator_images = images


def _layouts(style):
    def node(name, *children, **options):
        return name, {
            "sticky": "nsew",
            **({"children": list(children)} if children else {}),
            **options,
        }

    for variant, box in (("TButton", "Button"), ("Accent.TButton", "Accent")):
        style.layout(
            variant,
            [
                node(f"Navy.{box}.border", node("Button.padding", node("Button.label"))),
            ],
        )
    for variant, box in (("TEntry", "Field"), ("Inline.TEntry", "Inline")):
        style.layout(
            variant, [node(f"Navy.{box}.border", node("Entry.padding", node("Entry.textarea")))]
        )
    style.layout(
        "TCombobox",
        [
            node(
                "Navy.Field.border",
                node("Navy.Combobox.downarrow", side="right", sticky=""),
                node("Combobox.padding", node("Combobox.textarea")),
            ),
        ],
    )
    style.layout(
        "Mode.TRadiobutton",
        [
            node("Navy.Mode.border", node("Radiobutton.padding", node("Radiobutton.label"))),
        ],
    )
    style.layout(
        "TCheckbutton",
        [
            node(
                "Checkbutton.padding",
                node("Navy.Checkbutton.indicator", side="left", sticky=""),
                node("Checkbutton.focus", node("Checkbutton.label"), side="left"),
            ),
        ],
    )
    style.layout(
        "Treeview", [node("Navy.Tree.field", node("Treeview.padding", node("Treeview.treearea")))]
    )
    style.layout(
        "Treeview.Heading",
        [
            node(
                "Navy.Heading.border",
                node(
                    "Treeheading.padding",
                    node("Treeheading.image", side="right"),
                    node("Treeheading.text", sticky="we"),
                ),
            ),
        ],
    )
    style.layout("TNotebook", [node("Navy.Notebook.client")])
    style.layout(
        "TNotebook.Tab", [node("Navy.Tab.border", node("Notebook.padding", node("Notebook.label")))]
    )
    style.layout("Horizontal.TSeparator", [node("Navy.HLine")])
    style.layout("Vertical.TSeparator", [node("Navy.VLine")])
    for orientation in ("Vertical", "Horizontal"):
        element = f"Navy.{orientation}.Scrollbar"
        style.layout(
            f"{orientation}.TScrollbar", [node(f"{element}.trough", node(f"{element}.thumb"))]
        )
        style.layout(
            f"Quiet.{orientation}.TScrollbar",
            [node(f"{element}.trough", node(f"Navy.{orientation}.Quiet.thumb"))],
        )
    style.layout(
        "Run.Horizontal.TProgressbar",
        [
            node("Navy.Progress.trough", node("Navy.Progress.pbar", side="left", sticky="ns")),
        ],
    )


def apply_theme(window: tk.Misc) -> None:
    window.configure(background=BG)
    style = ttk.Style(window)
    if THEME in style.theme_names():
        style.theme_use(THEME)
        return
    root = window._root()
    style.theme_create(THEME, parent="clam")
    style.theme_use(THEME)
    _elements(root, style)
    _layouts(style)

    default_family = font.nametofont(SANS, root=root).actual("family")
    mono_family = font.nametofont(MONO, root=root).actual("family")
    fonts = {
        name: font.Font(root=root, family=family, size=size, weight=weight)
        for name, family, size, weight in (
            ("body", default_family, 10, "normal"),
            ("small", default_family, 9, "normal"),
            ("section", default_family, 11, "bold"),
            ("title", default_family, 15, "bold"),
            ("value", mono_family, 16, "bold"),
            ("data", mono_family, 10, "normal"),
        )
    }
    root._emulator_fonts = fonts
    body, small, section, title, value, data = (
        fonts[key] for key in ("body", "small", "section", "title", "value", "data")
    )
    style.configure(".", background=BG, foreground=TEXT, font=body, borderwidth=0)
    for name in ("TFrame", "TLabel"):
        style.configure(name, background=BG, foreground=TEXT, font=body)
    style.configure("Surface.TFrame", background=SURFACE)
    style.configure("Muted.TLabel", foreground=MUTED, font=small)
    style.configure("Title.TLabel", font=title)
    style.configure("Section.TLabel", font=section)
    style.configure("Error.TLabel", foreground=RED)
    style.configure("Surface.TLabel", background=SURFACE)
    style.configure("SurfaceMuted.TLabel", background=SURFACE, foreground=MUTED, font=small)
    style.configure("SurfaceSection.TLabel", background=SURFACE, font=section)
    style.configure("SurfaceData.TLabel", background=SURFACE, font=data)
    style.configure("Value.TLabel", background=SURFACE, font=value)
    style.configure("Accent.TLabel", background=SURFACE, foreground=ACCENT_TEXT, font=data)
    style.configure("TButton", padding=(11, 6), anchor="center")
    style.configure("Accent.TButton", foreground="#ffffff")
    style.map("TButton", foreground=[("disabled", DISABLED)])
    style.map("Accent.TButton", foreground=[("disabled", DISABLED), ("!disabled", "#ffffff")])
    style.configure("Mode.TRadiobutton", background=SURFACE, padding=(7, 5), anchor="center")
    style.map("Mode.TRadiobutton", foreground=[("disabled", DISABLED), ("selected", ACCENT_TEXT)])
    style.configure("TCheckbutton", padding=(0, 3), focuscolor=FOCUS)

    for name in ("TEntry", "TCombobox"):
        style.configure(
            name,
            padding=(8, 5),
            insertcolor=TEXT,
            selectbackground=SELECTED,
            selectforeground=TEXT,
            foreground=TEXT,
        )
        style.map(
            name,
            foreground=[("disabled", DISABLED)],
            selectbackground=[("!focus", FIELD), ("focus", SELECTED)],
        )
    style.configure("Mono.TEntry", font=data)
    style.configure("Mono.TCombobox", font=data)
    style.configure("Inline.TEntry", font=data, padding=(4, 0))
    style.map("Inline.TEntry", selectbackground=[("!focus", SURFACE), ("focus", SELECTED)])

    style.configure(
        "Treeview",
        background=SURFACE,
        fieldbackground=SURFACE,
        rowheight=body.metrics("linespace") + 8,
    )
    style.configure(
        "Treeview.Heading", foreground=MUTED, background=FIELD, font=small, padding=(7, 5)
    )
    style.map("Treeview", background=[("selected", SELECTED)], foreground=[("selected", TEXT)])
    style.configure("TNotebook", tabmargins=(0, 0, 0, 1))
    style.configure("TNotebook.Tab", padding=(12, 6), foreground=MUTED)
    style.map("TNotebook.Tab", foreground=[("selected", ACCENT_TEXT), ("active", TEXT)])

    for option, setting in (
        ("background", FIELD),
        ("foreground", TEXT),
        ("selectBackground", SELECTED),
        ("selectForeground", TEXT),
        ("font", str(body)),
        ("highlightThickness", 0),
        ("borderWidth", 0),
    ):
        root.option_add(f"*TCombobox*Listbox.{option}", setting)
    for orientation in ("Horizontal", "Vertical"):
        style.configure(f"{orientation}.TScrollbar", background=BG)
    style.configure("ComboboxPopdownFrame", borderwidth=1, relief="solid", bordercolor=BORDER)
