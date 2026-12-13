from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .gui_theme import BG, BORDER, FOCUS, MONO, RED, SELECTED, SURFACE, TEXT
from .gui_widgets import Scrollbar


def showinfo(title: str, message: str, *, parent: tk.Misc) -> None:
    _show(parent, title, message)


def showerror(title: str, message: str, *, parent: tk.Misc) -> None:
    _show(parent, title, message, error=True)


def askyesno(title: str, message: str, *, parent: tk.Misc) -> bool:
    return _show(parent, title, message, confirm=True)


def _show(
    parent: tk.Misc, title: str, message: str, *, error: bool = False, confirm: bool = False
) -> bool:
    host = parent.winfo_toplevel()
    previous_grab = host.grab_current()
    previous_focus = host.focus_get()
    accepted = False
    dialog = tk.Toplevel(host, background=BG)
    dialog.withdraw()
    dialog.title(title)
    dialog.transient(host)
    dialog.resizable(True, True)
    dialog.minsize(410, 155)
    dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
    dialog.bind("<Escape>", lambda _: dialog.destroy())

    frame = ttk.Frame(dialog, padding=16)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(1, weight=1)
    ttk.Label(frame, text=title, style="Section.TLabel", wraplength=500).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 9)
    )
    lines = sum(max(1, (len(line) + 51) // 52) for line in message.splitlines())
    text = tk.Text(
        frame,
        width=58,
        height=max(2, min(8, lines)),
        wrap="word",
        font=MONO if error else ttk.Style(frame).lookup("TLabel", "font"),
        background=SURFACE,
        foreground=RED if error else TEXT,
        selectbackground=SELECTED,
        selectforeground=TEXT,
        padx=10,
        pady=8,
        highlightthickness=1,
        highlightbackground=BORDER,
        highlightcolor=FOCUS,
        borderwidth=0,
    )
    scrollbar = Scrollbar(frame, command=text.yview)
    text.configure(yscrollcommand=scrollbar.set)
    text.grid(row=1, column=0, sticky="nsew")
    scrollbar.grid(row=1, column=1, sticky="ns")
    text.insert("1.0", message)
    text.configure(state="disabled")

    def accept() -> None:
        nonlocal accepted
        accepted = True
        dialog.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0))
    submit = ttk.Button(
        buttons,
        text="Подтвердить" if confirm else "Закрыть",
        command=accept,
        style="Accent.TButton",
    )
    submit.pack(side="right")
    initial_focus = submit
    if confirm:
        initial_focus = ttk.Button(buttons, text="Отмена", command=dialog.destroy)
        initial_focus.pack(side="right", padx=(0, 8))
    for button in buttons.winfo_children():
        button.bind("<Return>", lambda _, control=button: control.invoke())

    dialog.update_idletasks()
    width, height = dialog.winfo_reqwidth(), dialog.winfo_reqheight()
    x = host.winfo_rootx() + (host.winfo_width() - width) // 2
    y = host.winfo_rooty() + (host.winfo_height() - height) // 3
    dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
    dialog.deiconify()
    dialog.wait_visibility()
    dialog.grab_set()
    initial_focus.focus_set()
    dialog.wait_window()
    if previous_grab is not None and previous_grab.winfo_exists():
        previous_grab.grab_set()
    if previous_focus is not None and previous_focus.winfo_exists():
        previous_focus.focus_set()
    return accepted
