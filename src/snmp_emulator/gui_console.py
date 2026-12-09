from __future__ import annotations

import queue
import tkinter as tk
from collections import deque
from datetime import datetime
from tkinter import ttk

from .gui_controller import PanelSnapshot
from .gui_theme import (
    ACCENT_TEXT,
    AMBER,
    BORDER,
    FIELD,
    FOCUS,
    GREEN,
    MONO,
    MUTED,
    RED,
    SELECTED,
    SURFACE,
    TEXT,
    apply_theme,
)
from .gui_widgets import Scrollbar
from .snmp_console import (
    COMMAND_HELP,
    LOCAL_COMMANDS,
    ConsoleClient,
    parse_request,
    subtree_root,
    suggestions,
)


class TemplateTooltip:
    def __init__(self, button: ttk.Button, text: str) -> None:
        self.button = button
        self.text = text
        self.pending: str | None = None
        self.window: tk.Toplevel | None = None
        button.bind("<Enter>", self._schedule, add=True)
        for event in ("<Leave>", "<ButtonPress>", "<Destroy>"):
            button.bind(event, self.hide, add=True)

    def _schedule(self, _event: tk.Event) -> None:
        self.hide()
        self.pending = self.button.after(500, self.show)

    def show(self) -> None:
        self.pending = None
        self.window = tk.Toplevel(self.button)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self._draw_popup(self.window)
        self.window.update_idletasks()
        x = min(
            self.button.winfo_rootx(),
            self.button.winfo_screenwidth() - self.window.winfo_reqwidth(),
        )
        y = self.button.winfo_rooty() + self.button.winfo_height() + 6
        if y + self.window.winfo_reqheight() > self.button.winfo_screenheight():
            y = self.button.winfo_rooty() - self.window.winfo_reqheight() - 6
        self.window.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.window.deiconify()

    def _draw_popup(self, window: tk.Toplevel) -> None:
        canvas = tk.Canvas(
            window,
            background=FIELD,
            borderwidth=0,
            highlightthickness=0,
        )
        label = ttk.Label(canvas, text=self.text, background=FIELD, wraplength=340)
        padding_x, padding_y = 12, 8
        width = label.winfo_reqwidth() + 2 * padding_x
        height = label.winfo_reqheight() + 2 * padding_y
        canvas.configure(width=width, height=height)
        canvas.pack()
        canvas.create_rectangle(0, 0, width - 1, height - 1, outline=BORDER)
        canvas.create_window(padding_x, padding_y, window=label, anchor="nw")

    def hide(self, _event: tk.Event | None = None) -> None:
        if self.pending is not None:
            self.button.after_cancel(self.pending)
            self.pending = None
        if self.window is not None:
            self.window.destroy()
            self.window = None


class SnmpConsoleWindow:
    def __init__(self, parent: tk.Misc) -> None:
        self.window = tk.Toplevel(parent)
        self.window.withdraw()
        self.window.title("SNMP · Консоль запросов")
        self.window.geometry("900x660")
        self.window.minsize(680, 520)
        apply_theme(self.window)
        self.window.protocol("WM_DELETE_WINDOW", self.hide)
        self.client = ConsoleClient()
        self.snapshot = PanelSnapshot()
        self.ready = False
        self._suggestions: list[tuple[str, str]] = []
        self._history: deque[str] = deque(maxlen=100)
        self._history_index = 0
        self.command = tk.StringVar(master=self.window)
        self.hint = tk.StringVar(master=self.window, value="Выберите шаблон команды ниже")
        self.target = tk.StringVar(
            master=self.window, value="Сначала запустите эмулятор в главном окне"
        )
        self._build()
        self.command.trace_add("write", self._update_suggestions)
        self._update_suggestions()

    def _build(self) -> None:
        frame = ttk.Frame(self.window, padding=(18, 14))
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        ttk.Label(frame, text="SNMP-консоль", style="Title.TLabel").grid(row=0, sticky="w")
        self.target_label = ttk.Label(frame, textvariable=self.target, style="Muted.TLabel")
        self.target_label.grid(row=1, sticky="ew", pady=(4, 14))

        output_frame = ttk.Frame(frame, style="Surface.TFrame", padding=(1, 1, 1, 0))
        output_frame.grid(row=2, sticky="nsew")
        ttk.Label(output_frame, text="Журнал запросов", style="SurfaceSection.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=(7, 6)
        )
        self.output = tk.Text(
            output_frame,
            state="disabled",
            wrap="none",
            height=8,
            width=1,
            background=SURFACE,
            foreground=TEXT,
            selectbackground=SELECTED,
            selectforeground=TEXT,
            font=MONO,
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=FOCUS,
            padx=12,
            pady=8,
        )
        self.output.tag_configure("command", foreground=ACCENT_TEXT)
        self.output.tag_configure("event", foreground=MUTED)
        self.output.tag_configure("error", foreground=RED)
        vertical = Scrollbar(output_frame, command=self.output.yview)
        horizontal = Scrollbar(output_frame, orient="horizontal", command=self.output.xview)
        self.output.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        output_frame.columnconfigure(0, weight=1)
        output_frame.rowconfigure(1, weight=1)
        self.output.grid(row=1, column=0, sticky="nsew")
        vertical.grid(row=1, column=1, sticky="ns")
        horizontal.grid(row=2, column=0, sticky="ew")

        templates = ttk.Frame(frame)
        templates.grid(row=3, sticky="ew", pady=(12, 8))
        ttk.Style(templates).configure("ConsoleTemplate.TButton", font=MONO, padding=(8, 5))
        self.template_buttons = {}
        self.template_tooltips = {}
        for column, operation in enumerate(COMMAND_HELP):
            button = ttk.Button(
                templates,
                text=operation,
                command=lambda op=operation: self.template(op),
                style="ConsoleTemplate.TButton",
                width=0,
            )
            button.grid(row=0, column=column, sticky="w", padx=(0, 6))
            self.template_buttons[operation] = button
            self.template_tooltips[operation] = TemplateTooltip(button, COMMAND_HELP[operation])

        command_row = ttk.Frame(frame)
        command_row.grid(row=4, sticky="ew")
        self.entry = ttk.Entry(command_row, textvariable=self.command, style="Mono.TEntry", width=1)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Tab>", self._complete_first)
        self.entry.bind("<Up>", lambda _: self._recall(-1))
        self.entry.bind("<Down>", lambda _: self._recall(1))
        self.clear_input_button = ttk.Button(
            command_row, text="×", width=3, command=self._clear_input, takefocus=True
        )
        self.clear_input_button.pack(side="left", padx=(4, 0))
        self.run_button = ttk.Button(
            command_row,
            text="Выполнить",
            command=self.execute,
            state="disabled",
            style="Accent.TButton",
        )
        self.run_button.pack(side="left", padx=8)
        self.cancel_button = ttk.Button(
            command_row, text="Отменить", command=self.client.cancel, state="disabled"
        )
        self.cancel_button.pack(side="left")
        hint = ttk.Label(frame, textvariable=self.hint, style="Muted.TLabel")
        hint.grid(row=5, sticky="ew", pady=(8, 5))

        def resize_labels(event: tk.Event) -> None:
            wraplength = max(1, event.width - 44)
            self.target_label.configure(wraplength=wraplength)
            hint.configure(wraplength=wraplength)

        frame.bind("<Configure>", resize_labels)
        choices_frame = ttk.Frame(frame)
        choices_frame.grid(row=6, sticky="ew")
        self.choices = tk.Listbox(
            choices_frame,
            height=4,
            width=1,
            exportselection=False,
            font=MONO,
            background=FIELD,
            foreground=TEXT,
            selectbackground=SELECTED,
            selectforeground=TEXT,
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=FOCUS,
        )
        self.choices_scrollbar = Scrollbar(choices_frame, command=self.choices.yview)
        self.choices.configure(yscrollcommand=self.choices_scrollbar.set)
        self.choices_scrollbar.pack(side="right", fill="y")
        self.choices.pack(side="left", fill="x", expand=True)
        self.choices.bind("<<ListboxSelect>>", self._complete_selected)
        self.choices.bind("<MouseWheel>", self._scroll_choices)
        self.choices.bind("<Button-4>", lambda _: self._scroll_choices_units(-1))
        self.choices.bind("<Button-5>", lambda _: self._scroll_choices_units(1))
        ttk.Label(
            frame,
            text="Enter — выполнить    Tab — вставить подсказку    ↑/↓ — история ввода",
            style="Muted.TLabel",
        ).grid(row=7, sticky="w", pady=(8, 0))

        for widget in (self.entry, self.choices, self.run_button, *self.template_buttons.values()):
            widget.bind("<Return>", self._submit_key)
            widget.bind("<KP_Enter>", self._submit_key)

    def _submit_key(self, _event: tk.Event) -> str:
        self.run_button.invoke()
        return "break"

    def _focus_command_entry(self) -> None:
        self.entry.icursor("end")
        self.entry.focus_set()
        self.window.after_idle(self.entry.focus_set)

    def _clear_input(self) -> None:
        self.command.set("")
        self._history_index = len(self._history)
        self._focus_command_entry()

    def _remember_command(self, text: str) -> None:
        self._history.append(text)
        self._clear_input()

    def _append(self, text: str, tag: str = "") -> None:
        self.output.configure(state="normal")
        self.output.insert("end", text + "\n", tag)
        if int(self.output.index("end-1c").split(".")[0]) > 1200:
            self.output.delete("1.0", "end-1000l")
        self.output.see("end")
        self.output.configure(state="disabled")

    def show(self) -> None:
        self.window.deiconify()
        self.window.lift()
        self._focus_command_entry()

    def hide(self) -> None:
        self.client.cancel()
        for tooltip in self.template_tooltips.values():
            tooltip.hide()
        self.window.withdraw()

    def refresh(self, snapshot: PanelSnapshot, ready: bool) -> None:
        self._drain_output()
        session_changed = snapshot.session != self.snapshot.session
        if session_changed:
            self._event(f"Сеанс {snapshot.session} · {snapshot.profile}")
        recovered = (
            not session_changed
            and self.snapshot.state == "unavailable"
            and snapshot.state in ("running", "completed")
        )
        if recovered:
            self._event("Доступ к устройству восстановлен")
        if session_changed or snapshot.state != self.snapshot.state:
            message = {
                "starting": "Загрузка конфигурации и запуск",
                "running": "" if recovered else f"Эмулятор запущен · UDP {snapshot.address}",
                "unavailable": "Устройство временно недоступно · SNMP-ответы подавлены",
                "completed": "Сценарий завершён · последние значения доступны по SNMP",
                "stopped": "Эмулятор остановлен · UDP-порт освобождён",
                "error": f"Ошибка эмулятора: {snapshot.error}",
            }.get(snapshot.state)
            if message:
                self._event(message)
        changed = [(m.name, m.oid) for m in snapshot.metrics] != [
            (m.name, m.oid) for m in self.snapshot.metrics
        ]
        self.snapshot = snapshot
        self.ready = ready
        self._show_target(snapshot, ready)
        self._update_run_button()
        self.cancel_button.configure(state="normal" if self.client.active else "disabled")
        if changed:
            self._update_suggestions()

    def _show_target(self, snapshot: PanelSnapshot, ready: bool) -> None:
        if ready:
            target = f"Сеанс {snapshot.session} · SNMP v2c · UDP {snapshot.address}"
            color = GREEN
            if snapshot.state == "unavailable":
                target += " · Устройство недоступно"
                color = AMBER
        else:
            target, color = {
                "starting": ("Эмулятор запускается…", MUTED),
                "error": ("Ошибка эмулятора", RED),
            }.get(snapshot.state, ("Запустите эмулятор в главном окне", MUTED))
        if self.target.get() != target:
            self.target.set(target)
            self.target_label.configure(foreground=color)

    def _event(self, message: str) -> None:
        self._append(f"[{datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}] {message}", "event")

    def _update_run_button(self) -> None:
        text = self.command.get().strip()
        enabled = bool(text) and (text.upper() in LOCAL_COMMANDS or not self.client.active)
        self.run_button.configure(state="normal" if enabled else "disabled")

    def _drain_output(self) -> None:
        while True:
            try:
                message = self.client.output.get_nowait()
            except queue.Empty:
                break
            tag = ""
            if message.startswith("> "):
                tag = "command"
            elif message.startswith("Ошибка"):
                tag = "error"
            elif message.startswith(("SNMP v2c", "Завершено за")):
                tag = "event"
            self._append(message, tag)

    def template(self, operation: str) -> None:
        metrics = self.snapshot.metrics
        oid = str(metrics[0].oid) if metrics and operation == "GET" else subtree_root(metrics)
        self.command.set(
            operation
            if operation in LOCAL_COMMANDS
            else f"{operation} {oid}" + (" 5" if operation == "GETBULK" else "")
        )
        self._focus_command_entry()

    def _update_suggestions(self, *_args: object) -> None:
        text = self.command.get()
        operation = text.split()[0].upper() if text.split() else ""
        self.hint.set(
            COMMAND_HELP.get(operation, "Выберите команду; для SNMP введите OID или имя метрики")
        )
        self._suggestions = suggestions(text, self.snapshot.metrics)
        self.choices.delete(0, "end")
        for label, _ in self._suggestions:
            self.choices.insert("end", label)
        self._update_run_button()

    def _scroll_choices(self, event: tk.Event) -> str:
        units = (
            -max(1, abs(event.delta) // 120) if event.delta > 0 else max(1, abs(event.delta) // 120)
        )
        return self._scroll_choices_units(units)

    def _scroll_choices_units(self, units: int) -> str:
        self.choices.yview_scroll(units, "units")
        return "break"

    def _complete_first(self, _event: object = None) -> str:
        if self._suggestions:
            self.command.set(self._suggestions[0][1])
            self.entry.icursor("end")
        return "break"

    def _complete_selected(self, _event: object = None) -> None:
        selected = self.choices.curselection()
        if selected:
            replacement = self._suggestions[selected[0]][1]
            self.command.set(replacement)
            self._focus_command_entry()

    def _recall(self, step: int) -> str:
        self._history_index = min(len(self._history), max(0, self._history_index + step))
        self.command.set(
            self._history[self._history_index] if self._history_index < len(self._history) else ""
        )
        self.entry.icursor("end")
        return "break"

    def help(self) -> None:
        self._append(
            "\n".join(COMMAND_HELP.values()) + "\nWALK использует GETNEXT до конца ветки.\n"
            "GETBULK: non-repeaters=0, количество — max-repetitions (по умолчанию 5).\n"
            "OID можно вводить вручную, включая отсутствующие, или выбрать из подсказок.\n"
            "Таймаут ответа 1 с, без повторов. WALK: до 256 метрик, максимум 15 с.\n"
        )

    def execute(self) -> None:
        text = self.command.get().strip()
        if not text:
            return
        if text.upper() == "HELP":
            self.help()
            self._remember_command(text)
            return
        if text.upper() == "CLEAR":
            self.output.configure(state="normal")
            self.output.delete("1.0", "end")
            self.output.configure(state="disabled")
            self._remember_command(text)
            return
        if not self.ready:
            self._append("Сначала запустите эмулятор в главном окне.")
            return
        if self.client.active:
            self._append("Дождитесь ответа или отмените текущий запрос.")
            return
        try:
            request = parse_request(text, self.snapshot.metrics)
        except ValueError as exc:
            self._append(f"Ошибка команды: {exc}", "error")
            return
        host, port = self.snapshot.address.rsplit(":", 1)
        if self.client.start(request, host, int(port), self.snapshot.community):
            self._remember_command(text)
            self.run_button.configure(state="disabled")
