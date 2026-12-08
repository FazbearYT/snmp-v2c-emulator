from __future__ import annotations

import logging
import os
import subprocess
import sys
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .gui_console import SnmpConsoleWindow
from .gui_controller import PROFILES, PanelController, PanelSnapshot, examples_directory
from .gui_editor import ConfigEditor
from .logging_config import configure_logging

LOGGER = logging.getLogger(__name__)

METRIC_LABELS = {
    "cpu_usage": "Загрузка процессора",
    "temperature": "Температура",
    "description": "Описание устройства",
    "memory_usage": "Использование памяти",
    "status": "Состояние устройства",
    "port_count": "Количество портов",
    "active_ports": "Активные порты",
    "inbound_mbps": "Входящий трафик, Мбит/с",
    "outbound_mbps": "Исходящий трафик, Мбит/с",
    "active_flows": "Активные потоки",
    "dropped_packets_per_second": "Потери пакетов, пакетов/с",
    "interface_status": "Состояние интерфейса",
    "interface_errors": "Ошибки интерфейса",
}
STATES = {
    "idle": "Готов к запуску",
    "starting": "Загрузка и запуск…",
    "running": "Эмулятор работает",
    "unavailable": "Устройство временно недоступно · SNMP-ответы подавлены",
    "completed": "Сценарий завершён · значения доступны по SNMP",
    "stopped": "Эмулятор остановлен · порт освобождён",
    "error": "Не удалось запустить или продолжить работу",
}


REPORT_OUTCOMES = {
    "completed": "Сценарий завершён",
    "stopped_early": "Сценарий остановлен досрочно",
    "failed": "Прогон завершился ошибкой",
}
SNMP_AVAILABLE_STATES = ("running", "completed", "unavailable")
INITIAL_DETAILS = "Адрес и порт будут прочитаны из устройства"
PANEL_BACKGROUND = "#edf2f7"
PANEL_PADDING = 18
STATUS_COLORS = {
    "running": "#16664a",
    "unavailable": "#8f480e",
    "completed": "#16664a",
    "error": "#a32727",
}


class EmulatorPanel:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.controller = PanelController()
        self.console: SnmpConsoleWindow | None = None
        self.editor: ConfigEditor | None = None
        self._closing = False
        self._stopping = False
        self._layout_id: str | None = None
        self._history: deque[tuple[float, dict[str, int]]] = deque(maxlen=600)
        self._numeric_names: list[str] = []
        self._examples = examples_directory()
        self.mode = tk.StringVar(value="preset")
        self.profile = tk.StringVar(value=next(iter(PROFILES)))
        self.device = tk.StringVar(value=str(self._examples / "device.json"))
        self.scenario = tk.StringVar(value=str(self._examples / "stable.json"))
        self.status = tk.StringVar(value=STATES["idle"])
        self.details = tk.StringVar(value=INITIAL_DETAILS)
        self.error = tk.StringVar()
        self.report_status = tk.StringVar()
        self.report_path = tk.StringVar()
        self.selected_metric = tk.StringVar()
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Destroy>", self._cancel_refresh, add=True)
        self._refresh_id = root.after(100, self._refresh)

    def _build(self) -> None:
        root = self.root
        root.title("SNMP · Панель эмулятора")
        width = min(1060, max(760, root.winfo_screenwidth() - 48))
        height = min(690, max(420, root.winfo_screenheight() - 96))
        root.geometry(f"{width}x{height}")
        root.minsize(760, 420)
        root.configure(background=PANEL_BACKGROUND)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TFrame", background=PANEL_BACKGROUND)
        style.configure(
            "TLabel", background=PANEL_BACKGROUND, foreground="#24354b", font=("Segoe UI", 10)
        )
        style.configure("Title.TLabel", font=("Segoe UI", 22, "bold"))
        style.configure("Status.TLabel", font=("Segoe UI", 13, "bold"))
        style.configure("Error.TLabel", foreground="#a32727")
        style.configure("TButton", padding=(12, 6), font=("Segoe UI", 10))
        style.configure("Accent.TButton", background="#175ea1", foreground="#ffffff")
        style.map(
            "Accent.TButton",
            background=[("disabled", "#d9e3ed"), ("pressed", "#124b82"), ("active", "#1a6bb9")],
            foreground=[("disabled", "#53657c")],
        )
        style.configure("TRadiobutton", background=PANEL_BACKGROUND, foreground="#24354b")
        style.configure("Treeview", rowheight=28, font=("Segoe UI", 10), foreground="#24354b")
        style.configure(
            "Treeview.Heading",
            background="#dce6f0",
            foreground="#24354b",
            font=("Segoe UI", 10, "bold"),
        )
        viewport = ttk.Frame(root)
        viewport.pack(fill="both", expand=True)
        viewport.columnconfigure(0, weight=1)
        viewport.rowconfigure(0, weight=1)
        self.content_canvas = tk.Canvas(
            viewport, background=PANEL_BACKGROUND, highlightthickness=0, takefocus=True
        )
        self.content_canvas.grid(row=0, column=0, sticky="nsew")
        self.content_scrollbar = ttk.Scrollbar(viewport, command=self.content_canvas.yview)
        self.content_scrollbar.grid(row=0, column=1, sticky="ns")
        self.content_scrollbar.grid_remove()
        self.content_canvas.configure(yscrollcommand=self._update_content_scrollbar)
        self.content = frame = ttk.Frame(self.content_canvas, padding=PANEL_PADDING)
        self.content_item = self.content_canvas.create_window(0, 0, window=frame, anchor="nw")
        self.content_canvas.bind("<Configure>", self._resize_viewport)
        frame.bind("<Configure>", self._schedule_content_resize)
        root.bind("<MouseWheel>", self._scroll_content)
        root.bind("<Button-4>", self._scroll_content)
        root.bind("<Button-5>", self._scroll_content)
        root.bind("<FocusIn>", self._show_focused_control)
        for key, direction in (("<Prior>", -1), ("<Next>", 1)):
            self.content_canvas.bind(key, lambda _, step=direction: self._scroll_content_page(step))
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(8, weight=3, minsize=95)
        frame.rowconfigure(10, weight=2, minsize=90)
        ttk.Label(frame, text="Эмулятор SNMP", style="Title.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w"
        )
        modes = ttk.Frame(frame)
        modes.grid(row=2, column=0, columnspan=3, sticky="w", pady=(12, 6))
        self._inputs: list[ttk.Widget] = []
        for value, label in (("preset", "Готовый пример"), ("custom", "Свои JSON-файлы")):
            button = ttk.Radiobutton(
                modes, text=label, value=value, variable=self.mode, command=self._change_mode
            )
            button.pack(side="left", padx=(0, 24))
            self._inputs.append(button)
        self.preset_frame = ttk.Frame(frame)
        self.preset_frame.grid(row=3, column=0, columnspan=3, sticky="ew")
        self.preset_frame.columnconfigure(1, weight=1)
        ttk.Label(self.preset_frame, text="Демонстрация").grid(row=0, column=0, padx=(0, 16))
        self.profiles = ttk.Combobox(
            self.preset_frame, textvariable=self.profile, values=list(PROFILES), state="readonly"
        )
        self.profiles.grid(row=0, column=1, sticky="ew", pady=4)
        self._inputs.append(self.profiles)
        self.files_frame = ttk.Frame(frame)
        self.files_frame.grid(row=4, column=0, columnspan=3, sticky="ew")
        self.files_frame.columnconfigure(1, weight=1)
        for row, label, variable in (
            (0, "Устройство JSON", self.device),
            (1, "Сценарий JSON", self.scenario),
        ):
            ttk.Label(self.files_frame, text=label).grid(
                row=row, column=0, sticky="w", padx=(0, 16)
            )
            entry = ttk.Entry(self.files_frame, textvariable=variable, state="readonly")
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            button = ttk.Button(
                self.files_frame, text="Выбрать файл…", command=lambda v=variable: self._browse(v)
            )
            button.grid(row=row, column=2, padx=(8, 0))
            self._inputs.extend((entry, button))
        self._change_mode()
        actions = ttk.Frame(frame)
        actions.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(12, 8))
        actions.columnconfigure(4, weight=1)
        self.start_button = ttk.Button(
            actions, text="Запустить", command=self.start, style="Accent.TButton"
        )
        self.start_button.grid(row=0, column=0)
        self.stop_button = ttk.Button(
            actions, text="Остановить", command=self.stop, state="disabled"
        )
        self.stop_button.grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Button(actions, text="SNMP-запросы…", command=self.open_console).grid(
            row=0, column=2, sticky="w", padx=(16, 0)
        )
        self.editor_button = ttk.Button(
            actions, text="Редактор конфигураций…", command=self.open_editor
        )
        self.editor_button.grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))
        self._inputs.append(self.editor_button)
        self.status_label = ttk.Label(actions, textvariable=self.status, style="Status.TLabel")
        self.status_label.grid(row=2, column=0, columnspan=5, sticky="ew", pady=(8, 0))
        self.report_frame = ttk.Frame(actions)
        self.report_frame.grid(row=3, column=0, columnspan=5, sticky="ew", pady=(8, 0))
        self.report_frame.columnconfigure(0, weight=1)
        ttk.Label(self.report_frame, textvariable=self.report_status).grid(row=0, sticky="w")
        ttk.Entry(self.report_frame, textvariable=self.report_path, state="readonly").grid(
            row=1, column=0, sticky="ew"
        )
        ttk.Button(self.report_frame, text="Открыть папку", command=self.open_report_folder).grid(
            row=1, column=1, padx=(8, 0)
        )
        self.report_frame.grid_remove()
        self.details_label = ttk.Label(frame, textvariable=self.details)
        self.details_label.grid(row=6, column=0, columnspan=3, sticky="ew")
        self.error_label = ttk.Label(frame, textvariable=self.error, style="Error.TLabel")
        self.error_label.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(4, 8))
        self.error_label.grid_remove()
        self.error.trace_add("write", self._show_error)
        table_frame = ttk.Frame(frame)
        table_frame.grid(row=8, column=0, columnspan=3, sticky="nsew", pady=(10, 0))
        self.table = ttk.Treeview(
            table_frame, columns=("name", "value", "type", "oid"), show="headings", height=4
        )
        for name, title, width in (
            ("name", "Показатель", 230),
            ("value", "Текущее значение", 180),
            ("type", "Тип", 100),
            ("oid", "OID", 250),
        ):
            self.table.heading(name, text=title)
            self.table.column(name, width=width, minwidth=70)
        scrollbar = ttk.Scrollbar(table_frame, command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        chart_header = ttk.Frame(frame)
        chart_header.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(10, 6))
        ttk.Label(chart_header, text="Изменение показателя").pack(side="left", padx=(0, 12))
        self.metric_picker = ttk.Combobox(
            chart_header, textvariable=self.selected_metric, state="readonly", width=33
        )
        self.metric_picker.pack(side="left")
        self.metric_picker.bind("<<ComboboxSelected>>", lambda _: self._draw_chart())
        self.chart = tk.Canvas(frame, background="white", height=110, highlightthickness=0)
        self.chart.grid(row=10, column=0, columnspan=3, sticky="nsew")
        self.chart.bind("<Configure>", lambda _: self._draw_chart())
        self.chart_caption = ttk.Label(
            frame, text="График: последние 60 секунд · время от запуска, с"
        )
        self.chart_caption.grid(row=11, column=0, columnspan=3, sticky="w", pady=(6, 0))
        for widget in (self.files_frame, actions, self.details_label, self.error_label):
            widget.bind("<Configure>", self._schedule_content_resize)

    def _change_mode(self) -> None:
        if self.mode.get() == "preset":
            self.preset_frame.grid()
            self.files_frame.grid_remove()
        else:
            self.preset_frame.grid_remove()
            self.files_frame.grid()
        self._schedule_content_resize()

    def selected_paths(self) -> tuple[Path, Path]:
        if self.mode.get() == "preset":
            device, scenario = PROFILES[self.profile.get()]
            return self._examples / device, self._examples / scenario
        return Path(self.device.get()), Path(self.scenario.get())

    def _browse(self, variable: tk.StringVar) -> None:
        initial_directory = Path(variable.get()).parent if variable.get() else self._examples
        if not initial_directory.is_dir():
            initial_directory = self._examples
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Выберите готовый JSON-файл",
            initialdir=str(initial_directory.resolve()),
            filetypes=[("JSON", "*.json")],
        )
        if path:
            variable.set(path)

    def start(self) -> None:
        if self.console is not None and self.console.client.active:
            self.error.set("Дождитесь завершения текущего SNMP-запроса или отмените его.")
            return
        if self.controller.start(*self.selected_paths()):
            self._stopping = False
            self._history.clear()
            self._numeric_names.clear()
            self.metric_picker.configure(values=())
            self.selected_metric.set("")
            self.table.delete(*self.table.get_children())
            self.status.set(STATES["starting"])
            self.details.set(INITIAL_DETAILS)
            self.error.set("")
            self._show_report(PanelSnapshot())
            self._draw_chart()
            self._set_active(True)

    def _set_active(self, active: bool) -> None:
        query_active = self.console is not None and self.console.client.active
        self.start_button.configure(state="disabled" if active or query_active else "normal")
        self.stop_button.configure(state="normal" if active and not self._stopping else "disabled")
        for widget in self._inputs:
            state = "disabled" if active else "normal"
            if not active and isinstance(widget, (ttk.Entry, ttk.Combobox)):
                state = "readonly"
            widget.configure(state=state)

    def stop(self) -> None:
        self._stopping = True
        if self.console is not None:
            self.console.client.cancel()
            self.console.refresh(self.controller.snapshot(), False)
        self.controller.stop()
        if self.controller.active:
            self.status.set("Остановка…")
            self.stop_button.configure(state="disabled")

    def close(self) -> None:
        if (
            self.editor is not None
            and self.editor.window.winfo_exists()
            and not self.editor.close()
        ):
            return
        self._closing = True
        self.controller.stop()
        if self.console is not None:
            self.console.client.cancel()
        self.status.set("Завершение работы…")
        self._set_active(True)
        self.stop_button.configure(state="disabled")

    def _refresh(self) -> None:
        if self._closing:
            if not self.controller.active and (
                self.console is None or not self.console.client.active
            ):
                self.root.destroy()
                return
        else:
            snapshot = self.controller.snapshot()
            if self.console is not None:
                self.console.refresh(
                    snapshot,
                    self.controller.active
                    and not self._stopping
                    and snapshot.state in SNMP_AVAILABLE_STATES,
                )
            status = (
                "Остановка…"
                if self._stopping and self.controller.active
                else STATES[snapshot.state]
            )
            if self.status.get() != status:
                self.status.set(status)
            color = STATUS_COLORS.get(snapshot.state, "#24354b")
            style = ttk.Style(self.root)
            if style.lookup("Status.TLabel", "foreground") != color:
                style.configure("Status.TLabel", foreground=color)
            if self.error.get() != snapshot.error:
                self.error.set(snapshot.error)
            self._show_report(snapshot)
            self._set_active(self.controller.active)
            if snapshot.metrics:
                self._show_metrics(snapshot)
        self._refresh_id = self.root.after(100, self._refresh)

    def _cancel_refresh(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self.root.after_cancel(self._refresh_id)
            if self._layout_id is not None:
                self.root.after_cancel(self._layout_id)

    def _show_error(self, *_args: str) -> None:
        if self.error.get():
            self.error_label.grid()
        else:
            self.error_label.grid_remove()
        self._schedule_content_resize()

    def _resize_viewport(self, event: tk.Event) -> None:
        wraplength = max(1, event.width - 2 * PANEL_PADDING)
        for label in (self.status_label, self.details_label, self.error_label):
            label.configure(wraplength=wraplength)
        self._schedule_content_resize()

    def _schedule_content_resize(self, *_args: str | tk.Event) -> None:
        if self._layout_id is None:
            self._layout_id = self.root.after_idle(self._resize_content)

    def _resize_content(self) -> None:
        self._layout_id = None
        canvas = self.content_canvas
        width = canvas.winfo_width()
        height = max(canvas.winfo_height(), self.content.winfo_reqheight())
        canvas.itemconfigure(self.content_item, width=width, height=height)
        canvas.configure(scrollregion=(0, 0, width, height))

    def _update_content_scrollbar(self, first: str, last: str) -> None:
        self.content_scrollbar.set(first, last)
        if float(first) == 0 and float(last) == 1:
            self.content_scrollbar.grid_remove()
        else:
            self.content_scrollbar.grid()

    def _scroll_content(self, event: tk.Event) -> str | None:
        if isinstance(
            event.widget, (ttk.Treeview, ttk.Combobox, ttk.Scrollbar)
        ) or self.content_canvas.yview() == (0.0, 1.0):
            return None
        if event.num in (4, 5):
            units = -1 if event.num == 4 else 1
        elif event.delta:
            units = max(1, abs(event.delta) // 120)
            units = -units if event.delta > 0 else units
        else:
            return None
        self.content_canvas.yview_scroll(units, "units")
        return "break"

    def _scroll_content_page(self, units: int) -> str:
        self.content_canvas.yview_scroll(units, "pages")
        return "break"

    def _show_focused_control(self, event: tk.Event) -> None:
        widget = event.widget
        if not str(widget).startswith(f"{self.content}."):
            return
        canvas = self.content_canvas
        top = widget.winfo_rooty() - canvas.winfo_rooty()
        bottom = top + widget.winfo_height()
        height = canvas.winfo_height()
        if top < 0:
            canvas.yview_moveto(canvas.canvasy(top) / self.content.winfo_height())
        elif bottom > height:
            canvas.yview_moveto(canvas.canvasy(bottom - height) / self.content.winfo_height())

    def _show_report(self, snapshot: PanelSnapshot) -> None:
        if snapshot.report_path is not None:
            path = str(snapshot.report_path)
            status = f"Отчёт сохранён · {REPORT_OUTCOMES[snapshot.report_outcome]}"
            if self.report_path.get() != path or self.report_status.get() != status:
                self.report_frame.grid()
                self.report_status.set(status)
                self.report_path.set(path)
                self._schedule_content_resize()
        elif self.report_path.get():
            self.report_frame.grid_remove()
            self.report_status.set("")
            self.report_path.set("")
            self._schedule_content_resize()

    def open_report_folder(self) -> None:
        path = self.controller.snapshot().report_path
        if path is None:
            return
        folder = path.parent
        try:
            if sys.platform == "win32":
                os.startfile(folder)
            else:
                command = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([command, str(folder)])
        except OSError as exc:
            messagebox.showerror("Не удалось открыть папку", str(exc), parent=self.root)

    def open_console(self) -> None:
        if self.console is None:
            self.console = SnmpConsoleWindow(self.root)
        snapshot = self.controller.snapshot()
        self.console.refresh(
            snapshot,
            self.controller.active
            and not self._stopping
            and snapshot.state in SNMP_AVAILABLE_STATES,
        )
        self.console.show()

    def open_editor(self) -> None:
        if self._closing or self.controller.active:
            return
        if self.editor is not None and self.editor.window.winfo_exists():
            self.editor.window.lift()
            return
        self.editor = ConfigEditor(self.root, self.selected_paths(), self._select_saved_pair)

    def _select_saved_pair(self, device: Path, scenario: Path) -> None:
        self.device.set(str(device))
        self.scenario.set(str(scenario))
        self.mode.set("custom")
        self._change_mode()

    def _show_metrics(self, snapshot: PanelSnapshot) -> None:
        scenario_time = (
            f"сценарий: {min(snapshot.elapsed, snapshot.duration):.1f} / {snapshot.duration:g} с · "
            if snapshot.duration is not None
            else ""
        )
        uptime_label = (
            "время работы" if snapshot.state in ("stopped", "error") else "эмулятор работает"
        )
        self.details.set(
            f"UDP {snapshot.address} · community: {snapshot.community} · "
            f"{scenario_time}{uptime_label}: {snapshot.elapsed:.1f} с"
        )
        numeric = {}
        for metric in snapshot.metrics:
            values = (
                METRIC_LABELS.get(metric.name, metric.name),
                str(metric.value),
                metric.data_type.value,
                str(metric.oid),
            )
            if self.table.exists(metric.name):
                self.table.item(metric.name, values=values)
            else:
                self.table.insert("", "end", iid=metric.name, values=values)
            if isinstance(metric.value, int):
                numeric[metric.name] = metric.value
        if list(numeric) != self._numeric_names:
            self._numeric_names = list(numeric)
            labels = [METRIC_LABELS.get(name, name) for name in numeric]
            self.metric_picker.configure(values=labels)
            self.selected_metric.set(labels[0] if labels else "")
        if not self._history or snapshot.elapsed > self._history[-1][0]:
            self._history.append((snapshot.elapsed, numeric))
        self._draw_chart()

    def _draw_chart(self) -> None:
        canvas = self.chart
        canvas.delete("all")
        index = self.metric_picker.current()
        if index < 0 or not self._history:
            message = (
                "В конфигурации нет числовых показателей"
                if self._history
                else "Запустите пример с числовыми показателями"
            )
            canvas.create_text(
                24,
                24,
                anchor="nw",
                text=message,
                fill="#53657c",
            )
            return
        name = self._numeric_names[index]
        samples = [(elapsed, values[name]) for elapsed, values in self._history if name in values]
        width, height = canvas.winfo_width(), canvas.winfo_height()
        left, top, right, bottom = 64, 20, width - 24, height - 30
        low, high = min(v for _, v in samples), max(v for _, v in samples)
        if high == low:
            low, high = low - 1, high + 1
        first, last = samples[0][0], samples[-1][0]
        canvas.create_line(left, top, left, bottom, right, bottom, fill="#c8d3e0")
        for value, y in ((high, top), (low, bottom)):
            canvas.create_text(left - 8, y, anchor="e", text=str(value), fill="#53657c")
        canvas.create_text(left, bottom + 15, text=f"{first:.1f}", fill="#53657c")
        if last > first:
            canvas.create_text(right, bottom + 15, text=f"{last:.1f}", fill="#53657c")
        points = []
        for elapsed, value in samples:
            points.extend(
                (
                    left
                    + ((elapsed - first) / (last - first) if last > first else 0) * (right - left),
                    bottom - (value - low) / (high - low) * (bottom - top),
                )
            )
        if len(points) >= 4:
            canvas.create_line(*points, fill="#2376c8", width=3)
        x, y = points[-2:]
        canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill="#2376c8", outline="")
        canvas.create_text(
            right,
            top,
            anchor="ne",
            text=str(samples[-1][1]),
            fill="#24354b",
            font=("Segoe UI", 16, "bold"),
        )


def main() -> int:
    configure_logging()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        LOGGER.error("Не удалось открыть GUI: %s. Нужны Tk и графическая сессия.", exc)
        return 1
    EmulatorPanel(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
