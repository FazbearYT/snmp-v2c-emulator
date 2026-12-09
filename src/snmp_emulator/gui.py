from __future__ import annotations

import logging
import os
import subprocess
import sys
import tkinter as tk
from collections import deque
from math import ceil, log10
from pathlib import Path
from tkinter import filedialog, ttk
from tkinter.font import nametofont

from . import gui_dialogs as messagebox
from . import gui_theme as theme
from .gui_console import SnmpConsoleWindow
from .gui_controller import PROFILES, PanelController, PanelSnapshot, examples_directory
from .gui_editor import ConfigEditor
from .gui_widgets import PathEntry, Scrollbar, style_table_rows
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
    "idle": "",
    "starting": "",
    "running": "",
    "unavailable": "SNMP-ответы временно подавлены",
    "completed": "Сценарий завершён · значения доступны по SNMP",
    "stopped": "UDP-порт освобождён",
    "error": "",
}

SUMMARY_METRICS = (
    "cpu_usage",
    "memory_usage",
    "temperature",
    "inbound_mbps",
    "outbound_mbps",
    "active_ports",
    "port_count",
)
METRIC_UNITS = {
    "cpu_usage": "%",
    "memory_usage": "%",
    "temperature": " °C",
    "inbound_mbps": " Мбит/с",
    "outbound_mbps": " Мбит/с",
    "dropped_packets_per_second": " пакетов/с",
}


REPORT_OUTCOMES = {
    "completed": "Сценарий завершён",
    "stopped_early": "Сценарий остановлен досрочно",
    "failed": "Прогон завершился ошибкой",
}
SNMP_AVAILABLE_STATES = ("running", "completed", "unavailable")


class EmulatorPanel:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.controller = PanelController()
        self.console: SnmpConsoleWindow | None = None
        self.editor: ConfigEditor | None = None
        self._closing = False
        self._stopping = False
        self._layout_id: str | None = None
        self._compact: bool | None = None
        self._controls_state: tuple[bool, bool, bool] | None = None
        self._history: deque[tuple[float, dict[str, int]]] = deque(maxlen=600)
        self._numeric_names: list[str] = []
        self._examples = examples_directory()
        self.mode = tk.StringVar(root, "preset")
        self.profile = tk.StringVar(root, next(iter(PROFILES)))
        self.device = tk.StringVar(root, str(self._examples / "device.json"))
        self.scenario = tk.StringVar(root, str(self._examples / "stable.json"))
        self.preset_device = tk.StringVar(root)
        self.preset_scenario = tk.StringVar(root)
        self.status = tk.StringVar(root, STATES["idle"])
        self.device_state = tk.StringVar(root, "Не запущено")
        self.address = tk.StringVar(root, "—")
        self.community = tk.StringVar(root, "—")
        self.uptime = tk.StringVar(root, "—")
        self.scenario_time = tk.StringVar(root, "—")
        self.progress = tk.DoubleVar(root)
        self.error = tk.StringVar(root)
        self.report_status = tk.StringVar(root)
        self.report_path = tk.StringVar(root)
        self.selected_metric = tk.StringVar(root)
        self.chart_value = tk.StringVar(root, "—")
        self.metric_count = tk.StringVar(root)
        self._build()
        self.error.trace_add("write", self._show_error)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Destroy>", self._cancel_refresh, add=True)
        self._refresh_id = root.after(100, self._refresh)

    def _build(self) -> None:
        root = self.root
        root.title("SNMP · Панель эмулятора")
        width = min(1220, max(760, root.winfo_screenwidth() - 48))
        height = min(780, max(420, root.winfo_screenheight() - 96))
        root.geometry(f"{width}x{height}")
        root.minsize(760, 420)
        theme.apply_theme(root)

        viewport = ttk.Frame(root)
        viewport.pack(fill="both", expand=True)
        viewport.columnconfigure(0, weight=1)
        viewport.rowconfigure(0, weight=1)
        self.content_canvas = tk.Canvas(
            viewport, background=theme.BG, highlightthickness=0, takefocus=True
        )
        self.content_canvas.grid(row=0, column=0, sticky="nsew")
        self.content_scrollbar = Scrollbar(viewport, command=self.content_canvas.yview)
        self.content_scrollbar.grid(row=0, column=1, sticky="ns")
        self.content_scrollbar.grid_remove()
        self.content_canvas.configure(yscrollcommand=self._update_content_scrollbar)
        self.content = ttk.Frame(self.content_canvas)
        self.content_item = self.content_canvas.create_window(
            0, 0, window=self.content, anchor="nw"
        )
        self.content_canvas.bind("<Configure>", self._schedule_content_resize)
        self.content.bind("<Configure>", self._schedule_content_resize)
        root.bind("<MouseWheel>", self._scroll_content)
        root.bind("<Button-4>", self._scroll_content)
        root.bind("<Button-5>", self._scroll_content)
        root.bind("<FocusIn>", self._show_focused_control)
        for key, direction in (("<Prior>", -1), ("<Next>", 1)):
            self.content_canvas.bind(key, lambda _, step=direction: self._scroll_content_page(step))

        self._inputs: list[ttk.Widget] = []
        self._build_header()
        ttk.Separator(self.content).pack(fill="x")
        body = ttk.Frame(self.content)
        body.pack(fill="both", expand=True)
        self.body = body
        self.sidebar = sidebar = ttk.Frame(body, style="Surface.TFrame", padding=(16, 16))
        sidebar.columnconfigure(0, minsize=278, weight=1)
        sidebar.rowconfigure(4, weight=1)
        self.divider = ttk.Separator(body, orient="vertical")
        self.monitor = monitor = ttk.Frame(body, padding=(18, 14))
        self._build_configuration(sidebar)
        self._build_connection(sidebar)
        self._build_monitor(monitor)
        self.profile.trace_add("write", self._show_profile)
        self._show_profile()
        self._arrange_body(width)
        for widget in (sidebar, monitor, self.lifecycle, self.error_frame, self.report_frame):
            widget.bind("<Configure>", self._schedule_content_resize)

    def _build_header(self) -> None:
        header = ttk.Frame(self.content, padding=(16, 8))
        header.pack(fill="x")
        ttk.Label(header, text="Эмулятор SNMP", style="Section.TLabel").pack(side="left")
        ttk.Label(header, text="v2c", style="Muted.TLabel").pack(side="left", padx=(8, 0))

        self.console_button = ttk.Button(header, text="SNMP-консоль…", command=self.open_console)
        self.console_button.pack(side="right")
        self.editor_button = ttk.Button(
            header, text="Редактор конфигураций…", command=self.open_editor
        )
        self.editor_button.pack(side="right", padx=(0, 8))
        self._inputs.append(self.editor_button)

    def _build_configuration(self, sidebar: ttk.Frame) -> None:
        config = ttk.Frame(sidebar, style="Surface.TFrame")
        config.grid(row=0, column=0, sticky="ew")
        config.columnconfigure(0, weight=1)
        ttk.Label(config, text="Конфигурация", style="SurfaceSection.TLabel").grid(sticky="w")

        modes = ttk.Frame(config, style="Surface.TFrame")
        modes.grid(row=1, column=0, sticky="ew", pady=(8, 8))
        for column, (value, label) in enumerate(
            (("preset", "Готовый пример"), ("custom", "Свои JSON-файлы"))
        ):
            button = ttk.Radiobutton(
                modes,
                text=label,
                value=value,
                variable=self.mode,
                command=self._change_mode,
                style="Mode.TRadiobutton",
            )
            modes.columnconfigure(column, weight=1, uniform="mode")
            button.grid(row=0, column=column, sticky="ew", padx=(0, 4) if column == 0 else 0)
            self._inputs.append(button)

        self.preset_frame = ttk.Frame(config, style="Surface.TFrame")
        self.preset_frame.grid(row=2, column=0, sticky="ew")
        self.preset_frame.columnconfigure(0, weight=1)
        ttk.Label(self.preset_frame, text="Демонстрация", style="SurfaceMuted.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self._profile_names = tuple(PROFILES)
        display_names = [
            name.removeprefix("Демо ТЗ · ").removeprefix("device · ")
            for name in self._profile_names
        ]
        self.profiles = ttk.Combobox(
            self.preset_frame, values=display_names, state="readonly", width=1
        )
        self.profiles.grid(row=1, column=0, sticky="ew", pady=(4, 8))
        self.profiles.bind(
            "<<ComboboxSelected>>",
            lambda _: self.profile.set(self._profile_names[self.profiles.current()]),
        )
        self._inputs.append(self.profiles)
        for row, label, variable in (
            (2, "Устройство", self.preset_device),
            (3, "Сценарий", self.preset_scenario),
        ):
            line = ttk.Frame(self.preset_frame, style="Surface.TFrame")
            line.grid(row=row, column=0, sticky="ew", pady=(1, 0))
            ttk.Label(line, text=label, style="SurfaceMuted.TLabel", width=12).pack(side="left")
            ttk.Label(line, textvariable=variable, style="Surface.TLabel").pack(side="left")

        self.files_frame = ttk.Frame(config, style="Surface.TFrame")
        self.files_frame.grid(row=2, column=0, sticky="ew")
        self.files_frame.columnconfigure(0, weight=1)
        for row, label, variable in (
            (0, "Устройство JSON", self.device),
            (2, "Сценарий JSON", self.scenario),
        ):
            ttk.Label(self.files_frame, text=label, style="SurfaceMuted.TLabel").grid(
                row=row, column=0, columnspan=2, sticky="w"
            )
            entry = PathEntry(self.files_frame, variable)
            entry.grid(row=row + 1, column=0, sticky="ew", pady=(3, 5))
            button = ttk.Button(
                self.files_frame, text="Выбрать…", command=lambda v=variable: self._browse(v)
            )
            button.grid(row=row + 1, column=1, padx=(6, 0), pady=(3, 5))
            self._inputs.append(button)
        self._change_mode()

        actions = ttk.Frame(config, style="Surface.TFrame")
        actions.grid(row=3, column=0, sticky="ew", pady=(11, 0))
        actions.columnconfigure((0, 1), weight=1, uniform="actions")
        self.start_button = ttk.Button(
            actions, text="Запустить", command=self.start, style="Accent.TButton"
        )
        self.start_button.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.stop_button = ttk.Button(
            actions, text="Остановить", command=self.stop, state="disabled"
        )
        self.stop_button.grid(row=0, column=1, sticky="ew", padx=(4, 0))

    def _build_connection(self, sidebar: ttk.Frame) -> None:
        ttk.Separator(sidebar).grid(row=1, column=0, sticky="ew", pady=(13, 11))
        connection = ttk.Frame(sidebar, style="Surface.TFrame")
        connection.grid(row=2, column=0, sticky="ew")
        connection.columnconfigure(1, weight=1)
        ttk.Label(connection, text="Состояние устройства", style="SurfaceSection.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        state_line = ttk.Frame(connection, style="Surface.TFrame")
        state_line.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 2))
        dot = tk.Canvas(state_line, width=12, height=12, bg=theme.SURFACE, highlightthickness=0)
        dot.pack(side="left", padx=(0, 6))
        self.state_dot = dot
        self._state_dot_item = dot.create_oval(2, 2, 10, 10, fill=theme.MUTED, outline="")
        self.state_label = tk.Label(
            state_line,
            textvariable=self.device_state,
            foreground=theme.MUTED,
            background=theme.SURFACE,
            font=theme.SANS,
            padx=0,
            pady=0,
        )
        self.state_label.pack(side="left")
        self.lifecycle = ttk.Label(
            connection, textvariable=self.status, style="SurfaceMuted.TLabel", wraplength=276
        )
        self.lifecycle.grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self.lifecycle.grid_remove()

        for row, caption, variable in (
            (3, "Адрес UDP", self.address),
            (4, "Community", self.community),
            (5, "Время работы", self.uptime),
            (6, "Время сценария", self.scenario_time),
        ):
            ttk.Label(connection, text=caption, style="SurfaceMuted.TLabel").grid(
                row=row, column=0, sticky="w", pady=1
            )
            if variable is self.community:
                ttk.Entry(
                    connection,
                    textvariable=variable,
                    style="Inline.TEntry",
                    state="readonly",
                    justify="right",
                    width=1,
                ).grid(row=row, column=1, sticky="ew", pady=1, padx=(8, 0))
            else:
                ttk.Label(connection, textvariable=variable, style="SurfaceData.TLabel").grid(
                    row=row, column=1, sticky="e", pady=1, padx=(8, 0)
                )
        ttk.Progressbar(
            connection, variable=self.progress, style="Run.Horizontal.TProgressbar"
        ).grid(row=7, column=0, columnspan=2, sticky="ew", pady=(7, 0))

        self.error_frame = ttk.Frame(sidebar, style="Surface.TFrame")
        self.error_frame.grid(row=3, column=0, sticky="ew", pady=(9, 0))
        tk.Label(
            self.error_frame,
            text="Ошибка эмулятора",
            foreground=theme.RED,
            background=theme.SURFACE,
            font=theme.SANS,
            padx=0,
        ).pack(side="left")
        ttk.Button(self.error_frame, text="Подробнее", command=self._open_error).pack(side="right")
        self.error_frame.grid_remove()

        self.report_frame = ttk.Frame(sidebar, style="Surface.TFrame")
        self.report_frame.grid(row=4, column=0, sticky="sew", pady=(8, 0))
        ttk.Separator(self.report_frame).pack(fill="x", pady=(0, 8))
        ttk.Label(
            self.report_frame,
            textvariable=self.report_status,
            style="SurfaceMuted.TLabel",
            wraplength=276,
        ).pack(anchor="w")
        PathEntry(self.report_frame, self.report_path).pack(fill="x", pady=4)
        ttk.Button(self.report_frame, text="Открыть папку", command=self.open_report_folder).pack(
            anchor="e"
        )
        self.report_frame.grid_remove()

    def _build_monitor(self, monitor: ttk.Frame) -> None:
        monitor.columnconfigure(0, weight=1)
        monitor.rowconfigure(2, weight=3, minsize=190)
        monitor.rowconfigure(3, weight=5, minsize=172)
        ttk.Label(monitor, text="Мониторинг", style="Title.TLabel").grid(row=0, sticky="w")
        summary = ttk.Frame(monitor, style="Surface.TFrame", padding=(0, 7))
        summary.grid(row=1, sticky="ew", pady=(8, 10))
        self._summary = []
        for index in range(3):
            column = index * 2
            summary.columnconfigure(column, weight=1, uniform="metrics")
            tile = ttk.Frame(summary, style="Surface.TFrame", padding=(12, 0))
            tile.grid(row=0, column=column, sticky="ew")
            label = ttk.Label(tile, style="SurfaceMuted.TLabel", width=1, anchor="w")
            label.pack(fill="x")
            value = ttk.Label(tile, text="—", style="Value.TLabel", width=1, anchor="w")
            value.pack(fill="x")
            self._summary.append((label, value))
            if index < 2:
                ttk.Separator(summary, orient="vertical").grid(
                    row=0, column=column + 1, sticky="ns"
                )
        self._show_summary({})

        chart_frame = ttk.Frame(monitor, style="Surface.TFrame", padding=(12, 9, 8, 4))
        chart_frame.grid(row=2, column=0, sticky="nsew", pady=(0, 10))
        chart_frame.columnconfigure(0, weight=1)
        chart_frame.rowconfigure(1, weight=1)
        chart_header = ttk.Frame(chart_frame, style="Surface.TFrame")
        chart_header.grid(row=0, column=0, sticky="ew", padx=(0, 4), pady=(0, 5))
        ttk.Label(chart_header, text="График показателя", style="SurfaceSection.TLabel").pack(
            side="left", padx=(0, 12)
        )
        self.metric_picker = ttk.Combobox(
            chart_header, textvariable=self.selected_metric, state="readonly", width=24
        )
        self.metric_picker.pack(side="right")
        ttk.Label(chart_header, textvariable=self.chart_value, style="Accent.TLabel").pack(
            side="right", padx=(0, 10)
        )
        self.metric_picker.bind("<<ComboboxSelected>>", lambda _: self._draw_chart())
        self.chart = tk.Canvas(
            chart_frame, background=theme.SURFACE, height=1, highlightthickness=0
        )
        self.chart.grid(row=1, column=0, sticky="nsew")
        self.chart.bind("<Configure>", lambda _: self._draw_chart())
        self.chart_caption = ttk.Label(
            chart_frame,
            text="Последние 60 секунд · время от запуска, с",
            style="SurfaceMuted.TLabel",
        )
        self.chart_caption.grid(row=2, column=0, sticky="w")

        data = ttk.Frame(monitor, style="Surface.TFrame", padding=(12, 8, 10, 6))
        data.grid(row=3, column=0, sticky="nsew")
        data.columnconfigure(0, weight=1)
        data.rowconfigure(1, weight=1)
        heading = ttk.Frame(data, style="Surface.TFrame")
        heading.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(heading, text="Текущие метрики", style="SurfaceSection.TLabel").pack(side="left")
        ttk.Label(heading, textvariable=self.metric_count, style="SurfaceMuted.TLabel").pack(
            side="right"
        )
        self.table = ttk.Treeview(
            data,
            columns=("name", "value", "type", "oid"),
            show="headings",
            height=1,
            selectmode="browse",
        )
        for name, title, width, minimum in (
            ("name", "Показатель", 190, 185),
            ("value", "Значение", 125, 92),
            ("type", "Тип SNMP", 89, 84),
            ("oid", "OID", 178, 165),
        ):
            self.table.heading(name, text=title, anchor="w")
            self.table.column(name, width=width, minwidth=minimum, anchor="w")
        scrollbar = Scrollbar(data, command=self.table.yview)
        horizontal = Scrollbar(data, orient="horizontal", command=self.table.xview)
        self.table.configure(yscrollcommand=scrollbar.set, xscrollcommand=horizontal.set)
        self.table.grid(row=1, column=0, sticky="nsew")
        scrollbar.grid(row=1, column=1, sticky="ns")
        horizontal.grid(row=2, column=0, sticky="ew")
        style_table_rows(self.table)
        self.table.tag_configure("odd", background=theme.TABLE_ALT)
        self.table.tag_configure("warning", foreground=theme.RED)
        self.table.bind("<<TreeviewSelect>>", self._select_chart_metric)
        self.table.bind("<Double-1>", self._open_metric_details)

    def _show_profile(self, *_: object) -> None:
        profile = self.profile.get()
        if profile in PROFILES:
            self.profiles.current(self._profile_names.index(profile))
            device, scenario = PROFILES[profile]
            self.preset_device.set(device)
            self.preset_scenario.set(scenario)

    def _open_error(self) -> None:
        messagebox.showerror("Ошибка эмулятора", self.error.get(), parent=self.root)

    def _select_chart_metric(self, _: tk.Event) -> None:
        selected = self.table.selection()
        if selected and selected[0] in self._numeric_names:
            self.metric_picker.current(self._numeric_names.index(selected[0]))
            self._draw_chart()

    def _open_metric_details(self, event: tk.Event) -> None:
        row = self.table.identify_row(event.y)
        if row:
            name, value, data_type, oid = self.table.item(row, "values")
            messagebox.showinfo(name, f"{value}\n\n{data_type}  ·  {oid}", parent=self.root)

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
            self.metric_count.set("")
            self._show_summary({})
            self._draw_chart()
            self.error.set("")
            self._show_report(PanelSnapshot())
            self.status.set(STATES["starting"])
            self._show_connection(PanelSnapshot(state="starting"))
            self._set_active(True)

    def _set_active(self, active: bool) -> None:
        query_active = self.console is not None and self.console.client.active
        state = (active, self._stopping, query_active)
        if state == self._controls_state:
            return
        self._controls_state = state
        self.start_button.configure(state="disabled" if active or query_active else "normal")
        self.stop_button.configure(state="normal" if active and not self._stopping else "disabled")
        for widget in self._inputs:
            widget_state = "disabled" if active else "normal"
            if not active and isinstance(widget, (ttk.Entry, ttk.Combobox)):
                widget_state = "readonly"
            widget.configure(state=widget_state)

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
            if self.error.get() != snapshot.error:
                self.error.set(snapshot.error)
            self._show_report(snapshot)
            self._set_active(self.controller.active)
            self._show_connection(snapshot)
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
            self.error_frame.grid()
        else:
            self.error_frame.grid_remove()
        self._schedule_content_resize()

    def _arrange_body(self, width: int) -> None:
        compact = width < max(900, self.sidebar.winfo_reqwidth() + 520)
        if compact == self._compact:
            return
        self._compact = compact
        if compact:
            self.body.columnconfigure(0, weight=1)
            self.body.columnconfigure(2, weight=0)
            self.body.rowconfigure(0, weight=0)
            self.body.rowconfigure(1, weight=1)
            self.sidebar.grid(row=0, column=0, sticky="ew")
            self.divider.grid_remove()
            self.monitor.grid(row=1, column=0, sticky="nsew")
        else:
            self.body.columnconfigure(0, weight=0)
            self.body.columnconfigure(2, weight=1)
            self.body.rowconfigure(0, weight=1)
            self.body.rowconfigure(1, weight=0)
            self.sidebar.grid(row=0, column=0, sticky="ns")
            self.divider.grid(row=0, column=1, sticky="ns")
            self.monitor.grid(row=0, column=2, sticky="nsew")

    def _schedule_content_resize(self, *_args: str | tk.Event) -> None:
        if self._layout_id is None:
            self._layout_id = self.root.after_idle(self._resize_content)

    def _resize_content(self) -> None:
        self._layout_id = None
        canvas = self.content_canvas
        width = canvas.winfo_width()
        self._arrange_body(width)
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

    def _show_connection(self, snapshot: PanelSnapshot) -> None:
        interface = next(
            (metric.value for metric in snapshot.metrics if metric.name == "interface_status"), None
        )
        if self._stopping and self.controller.active:
            label, color = "Остановка", theme.MUTED
        elif snapshot.state == "unavailable":
            label, color = "Недоступно", theme.AMBER
        elif snapshot.state == "error":
            label, color = "Ошибка", theme.RED
        elif snapshot.state == "starting":
            label, color = "Запуск", theme.ACCENT_TEXT
        elif snapshot.state == "stopped":
            label, color = "Остановлено", theme.MUTED
        elif snapshot.state in ("running", "completed"):
            if interface == "down":
                label, color = "Авария интерфейса", theme.RED
            elif interface == "up":
                label, color = "В норме", theme.GREEN
            else:
                label, color = "Доступно по SNMP", theme.GREEN
        else:
            label, color = "Не запущено", theme.MUTED
        if self.device_state.get() != label:
            self.device_state.set(label)
            self.state_label.configure(foreground=color)
            self.state_dot.itemconfigure(self._state_dot_item, fill=color)

        if bool(self.status.get()) != bool(self.lifecycle.winfo_manager()):
            if self.status.get():
                self.lifecycle.grid()
            else:
                self.lifecycle.grid_remove()
            self._schedule_content_resize()
        self.address.set(snapshot.address or "—")
        community = snapshot.community or "—"
        if self.community.get() != community:
            self.community.set(community)
        self.uptime.set(f"{snapshot.elapsed:.1f} с" if snapshot.address else "—")
        if snapshot.duration is not None:
            elapsed = min(snapshot.elapsed, snapshot.duration)
            self.scenario_time.set(f"{elapsed:.1f} / {snapshot.duration:g} с")
            self.progress.set(100 * elapsed / snapshot.duration if snapshot.duration else 100)
        else:
            self.scenario_time.set("—")
            self.progress.set(0)

    def _show_summary(self, numeric: dict[str, int]) -> None:
        names = [name for name in SUMMARY_METRICS if name in numeric]
        names.extend(name for name in numeric if name not in SUMMARY_METRICS)
        for index, (caption, value) in enumerate(self._summary):
            if index < len(names):
                name = names[index]
                text = f"{numeric[name]}{METRIC_UNITS.get(name, '')}"
                caption.configure(text=METRIC_LABELS.get(name, name))
                value.configure(
                    text=text, style="Value.TLabel" if len(text) <= 9 else "SurfaceSection.TLabel"
                )
            else:
                caption.configure(text=METRIC_LABELS[SUMMARY_METRICS[index]] if not names else "")
                value.configure(text="—", style="Value.TLabel")

    def _show_metrics(self, snapshot: PanelSnapshot) -> None:
        numeric = {}
        for index, metric in enumerate(snapshot.metrics):
            values = (
                METRIC_LABELS.get(metric.name, metric.name),
                str(metric.value),
                metric.data_type.value,
                str(metric.oid),
            )
            tags = ("odd",) if index % 2 else ()
            if metric.name == "interface_status" and metric.value == "down":
                tags += ("warning",)
            if self.table.exists(metric.name):
                if self.table.item(metric.name, "values") != values:
                    if "hover" in self.table.item(metric.name, "tags"):
                        tags += ("hover",)
                    self.table.item(metric.name, values=values, tags=tags)
            else:
                self.table.insert("", "end", iid=metric.name, values=values, tags=tags)
            if isinstance(metric.value, int):
                numeric[metric.name] = metric.value
        self.metric_count.set(f"Всего: {len(snapshot.metrics)}")
        if list(numeric) != self._numeric_names:
            self._numeric_names = list(numeric)
            labels = [METRIC_LABELS.get(name, name) for name in numeric]
            self.metric_picker.configure(values=labels)
            self.selected_metric.set(labels[0] if labels else "")
        if not self._history or snapshot.elapsed > self._history[-1][0]:
            self._history.append((snapshot.elapsed, numeric))
            while snapshot.elapsed - self._history[0][0] > 60:
                self._history.popleft()
            self._show_summary(numeric)
            self._draw_chart()

    def _draw_chart(self) -> None:
        canvas = self.chart
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width == 1 or height == 1:
            width, height = 480, 150
        canvas.delete("all")
        index = self.metric_picker.current() if self.selected_metric.get() else -1
        samples = []
        if 0 <= index < len(self._numeric_names):
            name = self._numeric_names[index]
            samples = [
                (elapsed, values[name]) for elapsed, values in self._history if name in values
            ]
        if not samples:
            self.chart_value.set("—")
            message = (
                "В конфигурации нет числовых показателей"
                if self._history
                else "Нет данных для графика"
            )
            canvas.create_text(
                width / 2,
                height / 2,
                text=message,
                fill=theme.MUTED,
                font=theme.SANS,
                tags="empty",
            )
            return

        self.chart_value.set(f"{samples[-1][1]}{METRIC_UNITS.get(name, '')}")
        minimum = min(value for _, value in samples)
        maximum = max(value for _, value in samples)
        if METRIC_UNITS.get(name) == "%" and 0 <= minimum <= maximum <= 100:
            low, high, step = 0, 100, 25
        elif minimum == maximum:
            low, high, step = minimum - 2, maximum + 2, 1
        else:
            interval = max(1, (maximum - minimum) / 4)
            magnitude = 10 ** int(log10(interval))
            step = next(
                scale * magnitude for scale in (1, 2, 5, 10) if scale * magnitude >= interval
            )
            low = minimum // step * step
            high = ((maximum + step - 1) // step) * step
        scale_font = nametofont(
            ttk.Style(self.root).lookup("SurfaceData.TLabel", "font"), root=self.root
        )
        left = max(scale_font.measure(str(low)), scale_font.measure(str(high))) + 12
        top, right, bottom = 10, width - 35, height - 24
        if right <= left or bottom <= top:
            return

        latest = samples[-1][0]
        first = max(0, latest - 60)
        last = max(10, latest)
        time_span = last - first
        time_step = 10 if time_span > 30 else 5 if time_span > 10 else 2

        def x_at(elapsed: float) -> float:
            return left + (elapsed - first) / time_span * (right - left)

        def y_at(value: int) -> float:
            return bottom - (value - low) / (high - low) * (bottom - top)

        for value in range(low, high + 1, step):
            y = y_at(value)
            canvas.create_line(left, y, right, y, fill=theme.GRID)
            canvas.create_text(
                left - 7,
                y,
                anchor="e",
                text=str(value),
                fill=theme.MUTED,
                font=scale_font,
            )

        canvas.create_line(left, top, left, bottom, right, bottom, fill=theme.BORDER)
        for elapsed in range(ceil(first / time_step) * time_step, int(last) + 1, time_step):
            x = x_at(elapsed)
            label = str(elapsed)
            canvas.create_line(x, bottom, x, bottom + 4, fill=theme.BORDER)
            canvas.create_text(
                x,
                bottom + 13,
                text=label,
                fill=theme.MUTED,
                font=scale_font,
            )
        canvas.create_text(
            width - 5, bottom + 13, text="с", anchor="e", fill=theme.MUTED, font=scale_font
        )

        first_sample, value = samples[0]
        points = [x_at(first_sample), y_at(value)]
        for elapsed, current in samples[1:]:
            if current != value:
                x = x_at(elapsed)
                points.extend((x, y_at(value), x, y_at(current)))
                value = current
        x, y = x_at(latest), y_at(value)
        points.extend((x, y))
        canvas.create_line(*points, fill=theme.SERIES, width=2, joinstyle="miter", tags="series")
        canvas.create_oval(
            x - 3.5,
            y - 3.5,
            x + 3.5,
            y + 3.5,
            outline=theme.SURFACE,
            fill=theme.SERIES,
            tags="series",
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
