from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .config import ConfigurationError
from .config_editor import read_device, read_scenario


class PairDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Toplevel,
        directory: Path,
        paths: tuple[Path | None, Path | None],
        accept: Callable[[Path, Path], bool],
        *,
        saving: bool = False,
    ) -> None:
        super().__init__(parent)
        self.saving = saving
        self.directory = directory
        self.accept = accept
        self.previous_grab = self.grab_current()
        self.paths = [tk.StringVar(self, value=str(path) if path else "") for path in paths]
        self.roles = ("Устройство", "Сценарий")
        self.title("Сохранить пару JSON" if saving else "Открыть пару JSON")
        self.transient(parent)
        self.resizable(True, False)
        self.minsize(630, 0)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _event: self.close())

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        if not saving:
            ttk.Label(
                frame, text="Устройство содержит метрики, сценарий задаёт их поведение."
            ).grid(row=0, columnspan=3, sticky="w", pady=(0, 10))
        self.entries = []
        for index, (role, path) in enumerate(zip(self.roles, self.paths, strict=True)):
            row = index + 1
            ttk.Label(frame, text=role).grid(row=row, column=0, sticky="w", padx=(0, 12))
            entry = ttk.Entry(frame, textvariable=path, state="readonly")
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            self.entries.append(entry)
            browse = ttk.Button(frame, text="Обзор…", command=lambda i=index: self.browse(i))
            browse.grid(row=row, column=2, padx=(8, 0))
            if index == 0:
                browse.focus_set()

        actions = ttk.Frame(frame)
        actions.grid(row=3, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Button(actions, text="Отмена", command=self.close).pack(side="right")
        self.confirm_button = ttk.Button(
            actions, text="Сохранить" if saving else "Открыть", command=self.confirm
        )
        self.confirm_button.pack(side="right", padx=(0, 8))

        self.details = ttk.Frame(frame)
        self.details.grid(row=4, columnspan=3, sticky="ew", pady=(10, 0))
        self.details.columnconfigure(0, weight=1)
        self.error = tk.Text(
            self.details,
            height=4,
            width=1,
            wrap="word",
            font=ttk.Style(self).lookup("TLabel", "font"),
            foreground="#a32727",
            state="disabled",
        )
        self.error.grid(row=0, column=0, sticky="ew")
        scrollbar = ttk.Scrollbar(self.details, orient="vertical", command=self.error.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.error.configure(yscrollcommand=scrollbar.set)
        self.details.grid_remove()
        for path in self.paths:
            path.trace_add("write", self.refresh)
        self.refresh()
        self.update_idletasks()
        left = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_width()) // 2)
        top = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_height()) // 3)
        self.geometry(f"+{left}+{top}")
        self.grab_set()
        self.scroll_paths()

    def refresh(self, *_args: str) -> None:
        self.details.grid_remove()
        self.confirm_button.state(
            ["!disabled"] if all(p.get() for p in self.paths) else ["disabled"]
        )

    def scroll_paths(self) -> None:
        for entry in self.entries:
            entry.xview_moveto(1)

    def browse(self, index: int) -> None:
        current = self.paths[index].get()
        other = self.paths[1 - index].get()
        initial = Path(current or other).parent if current or other else self.directory
        if not initial.is_dir():
            initial = self.directory
        options = {
            "parent": self,
            "title": f"{'Сохранить' if self.saving else 'Выбрать'}: {self.roles[index].lower()}",
            "initialdir": initial,
            "filetypes": [("JSON", "*.json")],
        }
        if self.saving:
            chosen = filedialog.asksaveasfilename(
                **options,
                initialfile=Path(current).name
                or ("device-edited.json", "scenario-edited.json")[index],
                defaultextension=".json",
                confirmoverwrite=False,
            )
        else:
            chosen = filedialog.askopenfilename(**options)
        if not chosen:
            return
        if not self.saving:
            read_document = (read_device, read_scenario)[index]
            try:
                read_document(chosen)
            except ConfigurationError as exc:
                previous = "\nПредыдущий путь сохранён." if current else ""
                self.show_error(f"{exc}{previous}")
                return
        self.paths[index].set(chosen)
        self.scroll_paths()

    def confirm(self) -> None:
        device, scenario = (Path(value.get()) for value in self.paths)
        try:
            if device.resolve() == scenario.resolve():
                raise ConfigurationError("Для устройства и сценария нужны разные файлы.")
            if self.saving:
                existing = "\n".join(str(path) for path in (device, scenario) if path.is_file())
                if existing and not messagebox.askyesno(
                    "Заменить файлы?", f"Заменить существующие файлы?\n\n{existing}", parent=self
                ):
                    return
            accepted = self.accept(device, scenario)
        except (OSError, RuntimeError, ConfigurationError) as exc:
            self.show_error(str(exc))
            return
        if accepted and self.winfo_exists():
            self.close()

    def show_error(self, message: str) -> None:
        self.details.grid()
        self.error.configure(state="normal")
        self.error.delete("1.0", "end")
        self.error.insert("1.0", message)
        self.error.configure(state="disabled")

    def close(self) -> None:
        self.destroy()
        if self.previous_grab is not None and self.previous_grab.winfo_exists():
            self.previous_grab.grab_set()
