from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import font, ttk

from .gui_theme import HOVER


class Scrollbar(ttk.Scrollbar):
    def set(self, first: float, last: float) -> None:
        full = float(first) <= 0 and float(last) >= 1
        orientation = str(self.cget("orient")).capitalize()
        style = f"Quiet.{orientation}.TScrollbar" if full else ""
        if self.cget("style") != style:
            self.configure(style=style)
        super().set(first, last)


class PathEntry(ttk.Entry):
    def __init__(self, parent: tk.Misc, path: tk.StringVar) -> None:
        self.path = path
        self.displayed = tk.StringVar(parent)
        self.focused = False
        super().__init__(
            parent, textvariable=self.displayed, style="Mono.TEntry", state="readonly", width=1
        )
        self.bind("<FocusIn>", self._show_path)
        self.bind("<FocusOut>", self._show_name)
        self.bind("<Configure>", self._refresh)
        trace = path.trace_add("write", self._refresh)
        self.bind("<Destroy>", lambda _: path.trace_remove("write", trace))
        self._refresh()

    def _show_path(self, _: tk.Event) -> None:
        self.focused = True
        self._refresh()
        self.xview_moveto(1)

    def _show_name(self, _: tk.Event) -> None:
        self.focused = False
        self.selection_clear()
        self._refresh()
        self.xview_moveto(0)

    def _refresh(self, *_: object) -> None:
        path = self.path.get()
        text = path
        if not self.focused:
            text = self._shorten(Path(path).name)
        if self.displayed.get() != text:
            self.displayed.set(text)

    def _shorten(self, name: str) -> str:
        if self.winfo_width() <= 1:
            return name
        measure = font.nametofont(str(self.cget("font")) or "TkFixedFont", root=self).measure
        available = max(0, self.winfo_width() - 20)
        if measure(name) <= available:
            return name
        stem, suffix = Path(name).stem, Path(name).suffix
        cell = stem
        while cell and measure(f"{cell}…{suffix}") > available:
            cell = cell[:-1]
        return f"{cell}…{suffix}" if cell else "…"


def style_table_rows(table: ttk.Treeview) -> None:
    table.tag_configure("hover", background=HOVER)
    current = ""

    def highlight(event: tk.Event) -> None:
        nonlocal current
        row = table.identify_row(event.y) if event.type != tk.EventType.Leave else ""
        if row == current:
            return
        if current and table.exists(current):
            tags = table.item(current, "tags")
            table.item(current, tags=tuple(tag for tag in tags if tag != "hover"))
        current = row
        if row:
            table.item(row, tags=(*table.item(row, "tags"), "hover"))

    table.bind("<Motion>", highlight, add=True)
    table.bind("<Leave>", highlight, add=True)
