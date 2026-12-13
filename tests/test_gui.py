import gc
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from installed_smoke import reserve_udp_port

tk = pytest.importorskip("tkinter")
ttk = pytest.importorskip("tkinter.ttk")

from snmp_emulator.application import build_store  # noqa: E402
from snmp_emulator.domain.types import SnmpDataType  # noqa: E402
from snmp_emulator.gui import PROFILES, EmulatorPanel  # noqa: E402
from snmp_emulator.gui_controller import PanelSnapshot  # noqa: E402
from snmp_emulator.json_config import load_json_config  # noqa: E402


@pytest.fixture
def window(desktop, tmp_path, monkeypatch):
    gc.collect()
    root = tk.Toplevel(desktop)
    root.withdraw()
    monkeypatch.setattr("snmp_emulator.gui_console.SnmpConsoleWindow.show", lambda _: None)
    panel = EmulatorPanel(root)
    document = json.loads((Path(__file__).parents[1] / "examples" / "device.json").read_text())
    document["agent"]["port"] = reserve_udp_port()
    device = tmp_path / "device.json"
    device.write_text(json.dumps(document), encoding="utf-8")
    panel.device.set(str(device))
    panel.mode.set("custom")
    panel._change_mode()
    yield root, panel
    panel.controller.stop()
    if panel.console is not None:
        panel.console.client.cancel()
    deadline = time.monotonic() + 5
    while (
        panel.controller.active or (panel.console is not None and panel.console.client.active)
    ) and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    assert not panel.controller.active
    assert panel.console is None or not panel.console.client.active
    if root.winfo_exists():
        root.destroy()


def pump_until(root, predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline
        root.update()
        time.sleep(0.01)
    root.update()


def test_window_controls_real_application(window):
    root, panel = window
    panel.profile.set("device · 5 метрик · Рост загрузки процессора")
    assert PROFILES[panel.profile.get()] == ("device.json", "cpu-step.json")
    panel.scenario.set(str(panel._examples / "cpu-step.json"))
    panel.start()
    panel.start()
    pump_until(root, lambda: bool(panel.table.get_children()))
    assert len(panel.table.get_children()) == 5
    assert str(panel.start_button["state"]) == "disabled"
    assert panel.address.get().startswith("127.0.0.1:")
    pump_until(root, lambda: len(panel._history) > 1)
    assert panel.chart.find_all()
    panel.stop()
    pump_until(root, lambda: not panel.controller.active)
    panel.start()
    pump_until(root, lambda: panel.controller.snapshot().state == "running")
    panel.close()
    pump_until(root, lambda: not panel.controller.active)


def test_panel_keeps_two_columns_and_scrolls_only_on_overflow(window):
    root, panel = window
    root.geometry("960x660+0+0")
    root.deiconify()
    root.update()
    assert panel.sidebar.winfo_x() < panel.monitor.winfo_x()
    assert panel.sidebar.winfo_y() == panel.monitor.winfo_y()

    # Simulate genuinely overflowing content without changing the shipped layout.
    last_control = ttk.Button(panel.monitor, text="Проверка прокрутки")
    last_control.grid(row=99, column=0, sticky="w", pady=(700, 0))
    root.update_idletasks()
    panel._schedule_content_resize()
    root.update_idletasks()
    canvas = panel.content_canvas
    assert panel.content_scrollbar.winfo_ismapped()
    assert canvas.yview()[0] == 0

    panel.table.event_generate("<MouseWheel>", delta=-120)
    panel.metric_picker.event_generate("<MouseWheel>", delta=-120)
    assert canvas.yview()[0] == 0
    panel.monitor.event_generate("<MouseWheel>", delta=-120)
    assert canvas.yview()[0] > 0

    canvas.yview_moveto(0)
    last_control.event_generate("<FocusIn>")
    root.update_idletasks()
    assert canvas.yview()[0] > 0
    assert (
        last_control.winfo_rooty() + last_control.winfo_height()
        <= canvas.winfo_rooty() + canvas.winfo_height()
    )

    last_control.destroy()
    panel._schedule_content_resize()
    root.geometry("1060x900")
    root.update()
    assert canvas.yview() == (0.0, 1.0)
    assert not panel.content_scrollbar.winfo_ismapped()


def test_window_reports_file_error_and_keeps_responsive(window):
    root, panel = window
    device_path = panel.device.get()
    panel.device.set("missing-device.json")
    panel.start()
    pump_until(root, lambda: bool(panel.error.get()))
    assert "missing-device.json" in panel.error.get()
    assert str(panel.start_button["state"]) == "normal"
    panel.device.set(device_path)
    panel.start()
    pump_until(root, lambda: bool(panel.table.get_children()))
    assert not panel.error.get()


def test_window_identifies_invalid_scenario_field_and_runs_after_correction(
    window, tmp_path, monkeypatch
):
    root, panel = window
    scenario = tmp_path / "custom-scenario.json"
    original = json.loads((panel._examples / "stable.json").read_text(encoding="utf-8"))
    scenario.write_text(json.dumps({**original, "custom_label": "sample"}), encoding="utf-8")
    panel.scenario.set(str(scenario))
    panel.start()
    pump_until(root, lambda: bool(panel.error.get()))

    messages = []
    monkeypatch.setattr(
        "snmp_emulator.gui.messagebox.showerror",
        lambda title, message, **kwargs: messages.append(message),
    )
    assert panel.error_frame.winfo_manager() == "grid"
    panel._open_error()
    assert str(scenario) in messages[0]
    assert "custom_label:" in messages[0]
    assert not panel.table.get_children()

    scenario.write_text(json.dumps(original), encoding="utf-8")
    panel.start()
    pump_until(root, lambda: bool(panel.table.get_children()))
    assert not panel.error.get()


def test_switch_from_numeric_to_string_metrics_keeps_panel_responsive(window, tmp_path):
    root, panel = window
    panel.start()
    pump_until(root, lambda: panel.metric_picker.current() >= 0)
    panel.stop()
    pump_until(root, lambda: bool(panel.report_path.get()))
    assert panel.device_state.get() == "Остановлено"
    assert panel.uptime.get().endswith(" с")

    device_path = Path(panel.device.get())
    device = json.loads(device_path.read_text(encoding="utf-8"))
    device["metrics"] = [metric for metric in device["metrics"] if metric["type"] == "OctetString"]
    device_path.write_text(json.dumps(device), encoding="utf-8")
    scenario_path = tmp_path / "string-scenario.json"
    scenario_path.write_text(
        json.dumps(
            {
                "duration": 0.3,
                "update_interval": 0.1,
                "rules": [
                    {"oid": device["metrics"][0]["oid"], "type": "constant", "value": "ready"}
                ],
            }
        ),
        encoding="utf-8",
    )
    panel.scenario.set(str(scenario_path))
    panel.start()
    assert not panel.report_path.get()
    assert panel.metric_picker.current() == -1
    pump_until(root, lambda: "Сценарий завершён" in panel.status.get())
    assert set(panel.table.get_children()) == {metric["name"] for metric in device["metrics"]}
    assert any(
        panel.chart.itemcget(item, "text") == "В конфигурации нет числовых показателей"
        for item in panel.chart.find_all()
    )
    panel.stop()
    pump_until(root, lambda: bool(panel.report_path.get()))


def test_modes_keep_custom_files_independent(window, monkeypatch):
    root, panel = window
    custom_paths = panel.selected_paths()
    panel.mode.set("preset")
    panel._change_mode()
    root.update()
    assert panel.files_frame.winfo_manager() == ""
    assert panel.preset_frame.winfo_manager() == "grid"
    panel.profile.set("device · 5 метрик · Скачок температуры")
    assert panel.selected_paths()[1].name == "temperature-jump.json"
    panel.mode.set("custom")
    panel._change_mode()
    root.update()
    assert panel.selected_paths() == custom_paths
    assert panel.preset_frame.winfo_manager() == ""
    dialog_options = []

    def choose_file(**options):
        dialog_options.append(options)
        return "other.json"

    monkeypatch.setattr("snmp_emulator.gui.filedialog.askopenfilename", choose_file)
    panel._browse(panel.scenario)
    assert dialog_options[-1]["initialdir"] == str(panel._examples.resolve())
    assert panel.selected_paths()[1].name == "other.json"
    assert panel.profile.get() == "device · 5 метрик · Скачок температуры"
    panel._browse(panel.device)
    assert dialog_options[-1]["initialdir"] == str(custom_paths[0].parent.resolve())
    panel.device.set(str(custom_paths[0].parent / "missing-folder" / "device.json"))
    panel._browse(panel.device)
    assert dialog_options[-1]["initialdir"] == str(panel._examples.resolve())
    monkeypatch.setattr("snmp_emulator.gui.filedialog.askopenfilename", lambda **_: "")
    panel._browse(panel.scenario)
    assert panel.selected_paths()[1].name == "other.json"


def test_console_templates_completion_requests_and_history(window):
    root, panel = window
    panel.start()
    pump_until(root, lambda: bool(panel.table.get_children()))
    panel.open_console()
    console = panel.console
    console.command.set("GET cpu")
    assert "cpu_usage" in console.choices.get(0)
    console._complete_first()
    assert console.command.get() == "GET 1.3.6.1.4.1.55555.1.1.0"
    for operation in ("GET", "GETNEXT", "WALK", "GETBULK"):
        console.template(operation)
        console.execute()
        assert console.command.get() == ""
        pump_until(root, lambda: not console.client.active)
        console.refresh(panel.controller.snapshot(), True)
        output = console.output.get("1.0", "end")
        for _ in range(3):
            console._submit_key(None)
        assert console.output.get("1.0", "end") == output
        assert not console.client.active
    output = console.output.get("1.0", "end")
    assert "Ошибка" not in output
    assert output.count("Завершено за") == 4
    assert "OctetString" in output
    assert "Конец ветки" in output
    console._recall(-1)
    assert console.command.get().startswith("GETBULK")
    console.command.set("GET missing")
    console.execute()
    assert console.command.get() == "GET missing"
    assert "Ошибка команды" in console.output.get("1.0", "end")
    console.command.set("HELP")
    console.execute()
    assert "non-repeaters=0" in console.output.get("1.0", "end")
    console.command.set("CLEAR")
    console.execute()
    assert not console.output.get("1.0", "end").strip()
    panel.stop()
    console.command.set("GET cpu_usage")
    console.execute()
    assert "Сначала запустите" in console.output.get("1.0", "end")
    panel.close()
    pump_until(root, lambda: not panel.controller.active and not console.client.active)


def test_closing_panel_cancels_pending_console_request(window):
    root, panel = window
    panel.start()
    pump_until(root, lambda: bool(panel.table.get_children()))
    panel.open_console()
    console = panel.console
    console.refresh(
        replace(panel.controller.snapshot(), address=f"127.0.0.1:{reserve_udp_port()}"), True
    )
    console.command.set("GET cpu_usage")
    console.execute()
    assert console.client.active
    console.hide()
    panel.close()
    pump_until(root, lambda: not panel.controller.active and not console.client.active)


def test_closing_panel_honors_editor_discard_confirmation(window, monkeypatch):
    root, panel = window
    panel.open_editor()
    editor = panel.editor
    assert editor is not None
    editor.agent.variables["port"].set("12345")
    confirmations = iter((False, True))
    monkeypatch.setattr(
        "snmp_emulator.gui_editor.messagebox.askyesno", lambda *_, **__: next(confirmations)
    )

    panel.close()
    assert not panel._closing
    assert editor.window.winfo_exists()
    assert editor.agent.variables["port"].get() == "12345"

    panel.close()
    assert panel._closing
    assert not editor.window.winfo_exists()
    pump_until(root, lambda: not root.winfo_exists())


def test_destroy_cancels_the_scheduled_panel_refresh(window):
    root, panel = window
    callback = panel._refresh_id
    assert callback in root.tk.splitlist(root.tk.call("after", "info"))
    root.destroy()
    assert callback not in root.tk.splitlist(root.tk.call("after", "info"))


@pytest.mark.parametrize(
    "profile,count,branch",
    [
        ("device · 7 метрик · Рост трафика", 7, "2"),
        ("device · 8 метрик · Рост нагрузки", 8, "3"),
        ("device · 6 метрик · Восстановление", 6, "4"),
    ],
)
def test_device_profiles_populate_table_and_console(window, profile, count, branch):
    root, panel = window
    custom_device = Path(panel.device.get())
    panel.mode.set("preset")
    panel.profile.set(profile)
    device_path, scenario_path = panel.selected_paths()
    document = json.loads(device_path.read_text(encoding="utf-8"))
    assert 5 <= len(document["metrics"]) <= 10
    document["agent"]["port"] = reserve_udp_port()
    custom_device.write_text(json.dumps(document), encoding="utf-8")
    panel.mode.set("custom")
    panel.scenario.set(str(scenario_path))
    panel.start()
    pump_until(root, lambda: len(panel.table.get_children()) == count)
    panel.open_console()
    panel.console.command.set("GET ")
    suggestions = panel.console.choices.get(0, "end")
    assert len(suggestions) == count
    assert all(f"1.3.6.1.4.1.55555.{branch}." in item for item in suggestions)
    assert set(panel.table.get_children()) == {item["name"] for item in document["metrics"]}


def test_scenario_time_is_separate_from_emulator_uptime(window):
    _, panel = window
    device, scenario = panel.selected_paths()
    metrics = build_store(load_json_config(device, scenario)).snapshot()
    panel._show_connection(
        PanelSnapshot(
            metrics=metrics, elapsed=25.6, duration=20, state="completed", address="127.0.0.1:1161"
        )
    )
    assert panel.scenario_time.get() == "20.0 / 20 с"
    assert panel.uptime.get() == "25.6 с"


def test_chart_handles_counter64_values_with_a_small_difference(window):
    _, panel = window
    metric = build_store(load_json_config(*panel.selected_paths())).snapshot()[0]
    metric = replace(metric, name="packets", data_type=SnmpDataType.COUNTER64, value=2**64 - 2)
    panel._show_metrics(PanelSnapshot(metrics=(metric,), elapsed=0.1))
    panel._show_metrics(PanelSnapshot(metrics=(replace(metric, value=2**64 - 1),), elapsed=0.2))
    assert panel.chart.find_withtag("series")
    assert panel.chart_value.get() == str(2**64 - 1)


def test_monitor_distinguishes_numeric_metrics_with_the_same_caption(window):
    root, panel = window
    metrics = build_store(load_json_config(*panel.selected_paths())).snapshot()
    cpu = next(metric for metric in metrics if metric.name == "cpu_usage")
    temperature = next(metric for metric in metrics if metric.name == "temperature")
    named_like_cpu = replace(cpu, name="Загрузка процессора", oid=metrics[-1].oid, value=73)
    panel._show_metrics(PanelSnapshot(metrics=(cpu, named_like_cpu, temperature), elapsed=0.1))

    cards = {caption.cget("text"): value.cget("text") for caption, value in panel._summary}
    assert cards["cpu_usage"] == f"{cpu.value}%"
    assert cards["Загрузка процессора"] == "73"
    assert panel.table.item("cpu_usage", "values") == (
        "cpu_usage",
        str(cpu.value),
        "Integer32",
        str(cpu.oid),
    )
    assert panel.table.item(named_like_cpu.name, "values") == (
        "Загрузка процессора",
        "73",
        "Integer32",
        str(named_like_cpu.oid),
    )

    labels = panel.metric_picker["values"]
    assert labels == ("cpu_usage", "Загрузка процессора", "Температура")
    assert panel.chart_value.get() == f"{cpu.value}%"

    panel.metric_picker.current(1)
    panel.metric_picker.event_generate("<<ComboboxSelected>>")
    assert panel.chart_value.get() == "73"

    panel.table.selection_set("cpu_usage")
    root.update()
    assert panel.metric_picker.current() == 0
    assert panel.chart_value.get() == f"{cpu.value}%"


@pytest.mark.parametrize(("prefix_length", "scrollable"), [(30, False), (180, True)])
def test_chart_picker_exposes_the_end_of_long_metric_labels(window, prefix_length, scrollable):
    root, panel = window
    root.geometry("960x660+0+0")
    root.deiconify()
    metrics = build_store(load_json_config(*panel.selected_paths())).snapshot()
    prefix = "W" * prefix_length
    first = replace(metrics[0], name=f"{prefix}-A")
    second = replace(metrics[1], name=f"{prefix}-B")
    panel._show_metrics(PanelSnapshot(metrics=(first, second), elapsed=0.1))
    root.update()

    picker = panel.metric_picker
    picker_width = picker.winfo_width()
    popup = root.tk.call("ttk::combobox::PopdownWindow", str(picker))
    listbox = f"{popup}.f.l"
    root.tk.call("ttk::combobox::Post", str(picker))
    try:
        root.update()
        assert picker.winfo_width() == picker_width
        assert root.tk.call("winfo", "rootx", popup) >= root.winfo_rootx()
        assert root.tk.call("winfo", "width", popup) > picker_width
        scrollbars = [
            child
            for child in root.tk.call("winfo", "children", f"{popup}.f")
            if root.tk.call("winfo", "class", child) == "TScrollbar"
            and str(root.tk.call(child, "cget", "-orient")) == "horizontal"
        ]
        if scrollable:
            (scrollbar,) = scrollbars
            assert root.tk.call("winfo", "ismapped", scrollbar)
            assert root.tk.call(listbox, "xview")[1] < 1
            command = root.tk.splitlist(root.tk.call(scrollbar, "cget", "-command"))
            root.tk.call(*command, "moveto", 1)
            assert root.tk.call(listbox, "xview")[1] == 1
        else:
            assert not any(root.tk.call("winfo", "ismapped", bar) for bar in scrollbars)
            assert root.tk.call(listbox, "xview") == (0.0, 1.0)

        root.tk.call(listbox, "selection", "clear", 0, "end")
        root.tk.call(listbox, "selection", "set", 1)
        root.tk.call("ttk::combobox::LBSelected", listbox)
        root.update()
        assert panel.selected_metric.get() == second.name
        assert panel.chart_value.get() == str(second.value)
    finally:
        root.tk.call("ttk::combobox::Unpost", str(picker))


def test_monitor_uses_consistent_labels_when_a_text_metric_matches_a_caption(window):
    _, panel = window
    metrics = build_store(load_json_config(*panel.selected_paths())).snapshot()
    cpu = next(metric for metric in metrics if metric.name == "cpu_usage")
    description = next(metric for metric in metrics if metric.name == "description")
    named_like_cpu = replace(description, name="Загрузка процессора")
    panel._show_metrics(PanelSnapshot(metrics=(cpu, named_like_cpu), elapsed=0.1))

    assert panel._summary[0][0].cget("text") == "cpu_usage"
    assert panel.table.item(cpu.name, "values")[0] == "cpu_usage"
    assert panel.table.item(named_like_cpu.name, "values")[0] == "Загрузка процессора"
    assert panel.metric_picker["values"] == ("cpu_usage",)
    assert panel.chart_value.get() == f"{cpu.value}%"


def test_redesigned_profile_selector_and_monitor_stay_in_sync(window):
    root, panel = window
    panel.mode.set("preset")
    panel._change_mode()
    profile = next(name for name in PROFILES if "Деградация" in name)
    panel.profiles.current(tuple(PROFILES).index(profile))
    panel.profiles.event_generate("<<ComboboxSelected>>")
    assert panel.profile.get() == profile
    device, scenario = panel.selected_paths()
    assert panel.preset_device.get() == device.name
    assert panel.preset_scenario.get() == scenario.name

    metrics = build_store(load_json_config(device, scenario)).snapshot()
    panel._show_metrics(PanelSnapshot(metrics=metrics, elapsed=0.1))
    panel.table.selection_set("temperature")
    root.update()
    assert panel.selected_metric.get() == "Температура"
    assert panel.chart_value.get() == "35 °C"


def test_clear_input_preserves_output_and_command_history(window):
    root, panel = window
    panel.open_console()
    console = panel.console
    console.command.set("HELP")
    console._submit_key(None)
    assert console.command.get() == ""
    output = console.output.get("1.0", "end")
    console._submit_key(None)
    assert console.output.get("1.0", "end") == output
    console.command.set("GET unfinished")
    console.clear_input_button.invoke()
    root.update_idletasks()
    assert console.command.get() == ""
    assert str(console.run_button["state"]) == "disabled"
    assert console.output.get("1.0", "end") == output
    console._recall(-1)
    assert console.command.get() == "HELP"
    assert console.template_buttons["CLEAR"]["text"] == "CLEAR"
    console.template_buttons["CLEAR"].invoke()
    console._submit_key(None)
    assert console.command.get() == ""
    assert not console.output.get("1.0", "end").strip()


def test_template_tooltips_show_help_and_cancel_on_leave(window, monkeypatch):
    _, panel = window
    panel.open_console()
    console = panel.console
    monkeypatch.setattr(tk.Toplevel, "deiconify", lambda _: None)
    assert set(console.template_tooltips) == set(console.template_buttons)
    for tooltip in console.template_tooltips.values():
        tooltip._schedule(None)
        assert tooltip.pending is not None
        tooltip.hide()
        assert tooltip.pending is None
        tooltip.show()
        assert tooltip.window is not None
        (canvas,) = tooltip.window.winfo_children()
        (label,) = canvas.winfo_children()
        assert label["text"] == tooltip.text
        tooltip.hide()
        assert tooltip.window is None
    assert "историю ввода" in console.template_tooltips["CLEAR"].text
    assert not console.clear_input_button.bind("<Enter>")


def test_recovery_panel_completes_and_restarts_from_emergency_values(window):
    root, panel = window
    panel.mode.set("preset")
    panel.profile.set("device · 6 метрик · Восстановление")
    device_path, scenario_path = panel.selected_paths()
    document = json.loads(device_path.read_text(encoding="utf-8"))
    document["agent"]["port"] = reserve_udp_port()
    custom_device = Path(panel.device.get())
    custom_device.write_text(json.dumps(document), encoding="utf-8")
    panel.mode.set("custom")
    panel.scenario.set(str(scenario_path))
    initial = {m["name"]: m["initial"] for m in document["metrics"]}
    for completed in (True, False):
        panel.start()
        pump_until(root, lambda: panel.controller.snapshot().state == "running")
        assert {m.name: m.value for m in panel.controller.snapshot().metrics} == initial
        if completed:
            pump_until(root, lambda: panel.controller.snapshot().state == "completed", timeout=15)
            values = {m.name: m.value for m in panel.controller.snapshot().metrics}
            assert values == {
                **initial,
                "cpu_usage": 15,
                "temperature": 35,
                "memory_usage": 40,
                "interface_status": "up",
            }
            assert panel.table.set("interface_status", "value") == "up"
        panel.stop()
        pump_until(root, lambda: not panel.controller.active)


def test_console_marks_each_run_and_retains_previous_output(window):
    root, panel = window
    panel.start()
    pump_until(root, lambda: bool(panel.table.get_children()))
    panel.open_console()
    console = panel.console
    assert "Сеанс 1" in console.output.get("1.0", "end")
    console._append("Ответ предыдущего запуска")
    before = console.output.get("1.0", "end")
    console.refresh(panel.controller.snapshot(), True)
    assert console.output.get("1.0", "end") == before
    panel.stop()
    pump_until(root, lambda: not panel.controller.active)
    console.refresh(panel.controller.snapshot(), False)
    assert "Эмулятор остановлен" in console.output.get("1.0", "end")
    panel.start()
    pump_until(root, lambda: panel.controller.snapshot().state == "running")
    console.refresh(panel.controller.snapshot(), True)
    output = console.output.get("1.0", "end")
    assert output.index("Ответ предыдущего запуска") < output.index("Сеанс 2")
    assert output.count("Сеанс 2") == 1
    assert "device.json" in output
    assert "Сеанс 2" in console.target.get()


def test_console_marks_device_outage_and_recovery_once(window):
    _, panel = window
    panel.open_console()
    console = panel.console
    snapshot = PanelSnapshot(state="running", session=1, address="127.0.0.1:1161")
    console.refresh(snapshot, True)
    console.refresh(replace(snapshot, state="unavailable"), True)
    assert "Устройство недоступно" in console.target.get()
    console.refresh(snapshot, True)
    console.refresh(snapshot, True)
    assert "Устройство недоступно" not in console.target.get()
    assert console.output.get("1.0", "end").count("Доступ к устройству восстановлен") == 1


def test_local_templates_work_without_running_emulator_and_choices_scroll(window):
    root, panel = window
    panel.open_console()
    console = panel.console
    assert set(console.template_buttons) == {"GET", "GETNEXT", "WALK", "GETBULK", "HELP", "CLEAR"}
    assert console.choices.size() == 6
    root.update_idletasks()
    console.choices.yview_moveto(0)
    assert console._scroll_choices(SimpleNamespace(delta=-120)) == "break"
    assert console.choices.yview()[0] > 0
    console._scroll_choices(SimpleNamespace(delta=120))
    assert console.choices.yview()[0] == 0
    assert console.choices_scrollbar.winfo_manager() == "pack"
    console.template_buttons["HELP"].invoke()
    assert console.command.get() == "HELP"
    assert str(console.run_button["state"]) == "normal"
    console.run_button.invoke()
    assert "CLEAR —" in console.output.get("1.0", "end")
    console.template_buttons["CLEAR"].invoke()
    assert console.command.get() == "CLEAR"
    console.run_button.invoke()
    assert not console.output.get("1.0", "end").strip()
    assert not console.client.active


def test_template_and_oid_selection_restore_entry_focus_after_widget_bindings(window, monkeypatch):
    root, panel = window
    panel.open_console()
    console = panel.console
    focus_order = []
    monkeypatch.setattr(console.entry, "focus_set", lambda: focus_order.append("entry"))
    console.template_buttons["HELP"].invoke()
    focus_order.append("template")
    root.update_idletasks()
    assert focus_order[-1] == "entry"
    console.command.set("GET ")
    snapshot = PanelSnapshot(
        metrics=build_store(load_json_config(*panel.selected_paths())).snapshot()
    )
    console.refresh(snapshot, False)
    console.choices.selection_set(0)
    console._complete_selected()
    focus_order.append("suggestion")
    root.update_idletasks()
    assert focus_order[-1] == "entry"
    assert console.command.get().startswith("GET 1.3.")


def test_enter_and_keypad_enter_submit_once_from_entry_templates_and_suggestions(window):
    _, panel = window
    panel.open_console()
    console = panel.console
    widgets = (
        console.entry,
        console.choices,
        console.run_button,
        *console.template_buttons.values(),
    )
    for widget in widgets:
        for sequence in ("<Return>", "<KP_Enter>"):
            assert widget.bind(sequence)

    console.command.set("GET cpu_usage")
    output = console.output.get("1.0", "end-1c")
    inactive_agent_message = "Сначала запустите эмулятор в главном окне.\n"
    assert console.run_button.instate(("!disabled",))
    assert console._submit_key(None) == "break"
    assert console.command.get() == "GET cpu_usage"
    assert console.output.get("1.0", "end-1c") == output + inactive_agent_message
    console.run_button.invoke()
    assert console.command.get() == "GET cpu_usage"
    assert console.output.get("1.0", "end-1c") == output + 2 * inactive_agent_message

    console.command.set("HELP")
    assert console._submit_key(None) == "break"
    assert console.command.get() == ""
    assert console.output.get("1.0", "end").count("HELP — справка по командам") == 1


@pytest.mark.skipif(
    sys.platform == "win32", reason="Mapped keyboard test uses the CI virtual display"
)
def test_enter_after_template_and_oid_selection_sends_real_query(window):
    root, panel = window
    panel.start()
    pump_until(root, lambda: bool(panel.table.get_children()))
    panel.open_console()
    console = panel.console
    console.window.geometry("1000x700+10000+10000")
    console.window.deiconify()
    root.update()
    console.window.focus_force()
    console.template_buttons["HELP"].invoke()
    console.template_buttons["HELP"].focus_set()
    root.update()
    assert console.window.focus_get() is console.entry
    console.entry.event_generate("<Return>")
    root.update()
    assert console.output.get("1.0", "end").count("HELP — справка по командам") == 1
    console.command.set("GET cpu")
    console.choices.focus_set()
    console.choices.selection_set(0)
    console.choices.event_generate("<<ListboxSelect>>")
    root.update()
    assert console.window.focus_get() is console.entry
    console.entry.event_generate("<KP_Enter>")
    pump_until(root, lambda: not console.client.active)
    console.refresh(panel.controller.snapshot(), True)
    output = console.output.get("1.0", "end")
    assert output.count("Завершено за") == 1
    assert "Ошибка" not in output
