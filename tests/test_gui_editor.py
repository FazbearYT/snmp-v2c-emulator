import json
import sys
from pathlib import Path

import pytest
from installed_smoke import reserve_udp_port
from test_gui import pump_until, tk
from test_gui import window as window

from snmp_emulator import gui_editor, gui_pair_dialog
from snmp_emulator.gui_editor import ttk


def widgets(container):
    for widget in container.winfo_children():
        yield widget
        yield from widgets(widget)


def click(container, text):
    button = next(
        widget
        for widget in widgets(container)
        if isinstance(widget, ttk.Button) and widget.cget("text") == text
    )
    button.invoke()


def choose_paths(editor, monkeypatch, *paths, saving=False):
    caption = "Сохранить для запуска…" if saving else "Открыть пару…"
    click(editor.window, caption)
    dialog = next(
        widget
        for widget in editor.window.winfo_children()
        if isinstance(widget, gui_pair_dialog.PairDialog)
    )
    choices = iter(str(path) for path in paths)
    picker = "asksaveasfilename" if saving else "askopenfilename"
    monkeypatch.setattr(gui_pair_dialog.filedialog, picker, lambda **_: next(choices))
    for index in range(len(paths)):
        dialog.browse(index)
    return dialog


def open_step_editor(panel):
    panel.mode.set("preset")
    panel._change_mode()
    panel.profile.set("device · 5 метрик · Рост загрузки процессора")
    panel.editor_button.invoke()
    return panel.editor


def test_invalid_port_and_rule_mark_fields_without_saving(window, monkeypatch):
    root, panel = window
    editor = open_step_editor(panel)
    paths = panel.selected_paths()
    editor.agent.variables["port"].set("потерян")
    editor.rules.fields.variables["step"].set("0")
    dialogs = []
    monkeypatch.setattr(gui_editor, "PairDialog", lambda *args, **kwargs: dialogs.append(args))

    click(editor.window, "Сохранить для запуска…")
    root.update()
    assert editor.agent.errors["port"].cget("text")
    assert editor.tabs.select() == str(editor.device_tab)
    editor.agent.variables["port"].set("1161")

    click(editor.window, "Сохранить для запуска…")
    root.update()
    assert not editor.agent.errors["port"].cget("text")
    assert editor.rules.fields.errors["step"].cget("text")
    assert "invalid" in editor.rules.tree.item("0", "tags")
    assert editor.tabs.select() == str(editor.scenario_tab)
    assert editor.scenario_sections.select() == str(editor.rules_tab)
    assert dialogs == []
    assert panel.selected_paths() == paths
    assert not panel.controller.active

    editor.rules.fields.variables["step"].set("10")
    click(editor.window, "Проверить")
    assert editor.status.get() == "Конфигурация корректна."
    assert not editor.rules.fields.errors["step"].cget("text")

    editor.metrics.select(1)
    editor.metrics.fields.variables["name"].set("cpu_usage")
    click(editor.window, "Проверить")
    assert editor.tabs.select() == str(editor.device_tab)
    assert editor.metrics.error_label.cget("text")


def test_save_reopen_and_run_edited_pair(window, tmp_path, monkeypatch):
    root, panel = window
    editor = open_step_editor(panel)
    source_device, source_scenario = panel.selected_paths()
    input_contents = source_device.read_bytes(), source_scenario.read_bytes()
    saved_device, saved_scenario = tmp_path / "device-new.json", tmp_path / "scenario-new.json"
    port = reserve_udp_port()
    editor.agent.variables["port"].set(str(port))
    editor.metrics.fields.variables["initial"].set("20")
    editor.times.variables["duration"].set("0.3")
    editor.times.variables["update_interval"].set("0.05")
    editor.rules.fields.variables["step"].set("7")
    editor.rules.fields.variables["limit"].set("34")
    dialog = choose_paths(editor, monkeypatch, saved_device, saved_scenario, saving=True)
    dialog.confirm_button.invoke()
    assert not editor.window.winfo_exists()
    assert panel.mode.get() == "custom"
    assert panel.selected_paths() == (saved_device, saved_scenario)
    assert (source_device.read_bytes(), source_scenario.read_bytes()) == input_contents

    editor = open_step_editor(panel)
    dialog = choose_paths(editor, monkeypatch, saved_device, saved_scenario)
    dialog.confirm_button.invoke()
    assert editor.agent.variables["port"].get() == str(port)
    assert editor.metrics.fields.variables["initial"].get() == "20"
    assert editor.rules.fields.variables["limit"].get() == "34"
    click(editor.window, "Закрыть")

    panel.mode.set("custom")
    panel._change_mode()
    panel.start_button.invoke()
    pump_until(root, lambda: panel.controller.snapshot().state == "completed")
    snapshot = panel.controller.snapshot()
    assert snapshot.metrics[0].name == "cpu_usage"
    assert snapshot.metrics[0].value == 34
    assert snapshot.address == f"127.0.0.1:{port}"
    assert panel.editor_button.instate(["disabled"])


def test_create_pair_with_sequence_and_oid_response(window, tmp_path, monkeypatch):
    _, panel = window
    editor = open_step_editor(panel)
    click(editor.window, "Новая пара")
    oid = "1.3.6.1.4.1.55555.1.1.0"
    editor.metrics.fields.variables["name"].set("cpu_usage")
    editor.metrics.fields.variables["oid"].set(oid)
    editor.metrics.fields.variables["initial"].set("5")
    editor.tabs.select(editor.scenario_tab)
    click(editor.rules, "Добавить")
    editor.rules.fields.variables["oid"].set(oid)
    editor.rules.fields.variables["type"].set("sequence")

    def set_values():
        dialog = next(widget for widget in widgets(editor.rules) if isinstance(widget, tk.Toplevel))
        try:
            entry = next(widget for widget in widgets(dialog) if isinstance(widget, ttk.Entry))
            items = next(widget for widget in widgets(dialog) if isinstance(widget, tk.Listbox))
            for value in ("15", "20", "30"):
                entry.delete(0, "end")
                entry.insert(0, value)
                click(dialog, "Добавить")
            items.selection_set(1)
            entry.delete(0, "end")
            entry.insert(0, "25")
            click(dialog, "Изменить")
            items.selection_clear(0, "end")
            items.selection_set(2)
            click(dialog, "Удалить")
            click(dialog, "Готово")
        finally:
            if dialog.winfo_exists():
                dialog.destroy()

    editor.window.after_idle(set_values)
    editor.rules.fields.controls["values"].invoke()
    assert editor.rules.fields.variables["values"].get() == "Значения… (2)"

    editor.scenario_sections.select(editor.modes_tab)
    click(editor.modes, "Добавить")
    editor.modes.fields.variables["oid"].set(oid)
    editor.modes.fields.variables["mode"].set("noSuchInstance")
    device, scenario = tmp_path / "new-device.json", tmp_path / "new-scenario.json"
    dialog = choose_paths(editor, monkeypatch, device, scenario, saving=True)
    dialog.confirm_button.invoke()

    document = json.loads(scenario.read_text(encoding="utf-8"))
    assert document["rules"] == [{"type": "sequence", "oid": oid, "values": [15, 25]}]
    assert document["oid_responses"] == [{"oid": oid, "mode": "noSuchInstance"}]


def test_outage_validation_and_unsupported_file_keep_loaded_pair(window, tmp_path, monkeypatch):
    _, panel = window
    panel.mode.set("preset")
    panel._change_mode()
    panel.profile.set("Демо ТЗ · 4/5 · Полная недоступность")
    panel.editor_button.invoke()
    editor = panel.editor
    device, scenario = editor.paths
    editor.outage.variables["duration"].set("999")
    click(editor.window, "Проверить")
    assert "interval" in editor.status.get()
    assert editor.outage.errors["duration"].cget("text")
    assert editor.tabs.select() == str(editor.scenario_tab)

    unknown = tmp_path / "unsupported.json"
    contents = {**json.loads(scenario.read_text(encoding="utf-8")), "unknown": 1}
    unknown.write_text(json.dumps(contents), encoding="utf-8")

    def unexpected_confirmation(*_args, **_kwargs):
        raise AssertionError("Invalid pair should not trigger the discard prompt")

    monkeypatch.setattr(gui_editor.messagebox, "askyesno", unexpected_confirmation)
    dialog = choose_paths(editor, monkeypatch, device, unknown)
    assert "не поддерживается" in dialog.error.get("1.0", "end")
    assert dialog.paths[1].get() == str(scenario)
    click(dialog, "Отмена")
    assert editor.paths == (device, scenario)
    assert editor.outage.variables["duration"].get() == "999"
    assert json.loads(unknown.read_text(encoding="utf-8")) == contents

    editor.outage.variables["duration"].set("3")
    saved_device = tmp_path / "edited-device.json"
    saved_scenario = tmp_path / "edited-scenario.json"
    dialog = choose_paths(editor, monkeypatch, saved_device, saved_scenario, saving=True)
    dialog.confirm_button.invoke()
    saved = json.loads(saved_scenario.read_text(encoding="utf-8"))
    assert saved["unavailability"] == {"at": 2, "duration": 3}


def test_cancelled_save_leaves_editor_and_files_intact(window, tmp_path, monkeypatch):
    _, panel = window
    editor = open_step_editor(panel)
    paths = panel.selected_paths()
    editor.rules.fields.variables["limit"].set("70")
    device = tmp_path / "device.json"
    device.write_text("old contents", encoding="utf-8")
    dialog = choose_paths(editor, monkeypatch, device, "", saving=True)
    assert dialog.confirm_button.instate(["disabled"])
    click(dialog, "Отмена")
    assert editor.window.winfo_exists()
    assert panel.selected_paths() == paths
    assert editor.rules.fields.variables["limit"].get() == "70"
    assert device.read_text(encoding="utf-8") == "old contents"

    dialog = choose_paths(editor, monkeypatch, device, device, saving=True)
    dialog.confirm_button.invoke()
    assert "разные файлы" in dialog.error.get("1.0", "end")
    click(dialog, "Отмена")
    assert device.read_text(encoding="utf-8") == "old contents"


def test_open_dialog_rejects_files_chosen_for_wrong_roles(window, monkeypatch):
    _, panel = window
    editor = open_step_editor(panel)
    device, scenario = editor.paths
    dialog = choose_paths(editor, monkeypatch, scenario)

    assert dialog.winfo_exists()
    assert dialog.confirm_button.instate(["!disabled"])
    assert "файл сценария" in dialog.error.get("1.0", "end")
    assert dialog.paths[0].get() == str(device)

    choices = iter((str(device), str(scenario)))
    monkeypatch.setattr(gui_pair_dialog.filedialog, "askopenfilename", lambda **_: next(choices))
    dialog.browse(1)
    assert "файл устройства" in dialog.error.get("1.0", "end")
    assert dialog.paths[1].get() == str(scenario)
    assert editor.paths == (device, scenario)

    dialog.browse(1)
    dialog.confirm_button.invoke()
    assert not dialog.winfo_exists()
    assert editor.window.grab_current() == editor.window
    assert editor.paths == (device, scenario)
    assert editor.status.get() == "Файлы открыты."


def test_open_dialog_keeps_incompatible_paths_available_for_correction(
    window, tmp_path, monkeypatch
):
    _, panel = window
    editor = open_step_editor(panel)
    device, scenario = editor.paths
    contents = json.loads(scenario.read_text(encoding="utf-8"))
    contents["rules"][0]["oid"] = "1.3.99"
    incompatible = tmp_path / "incompatible.json"
    incompatible.write_text(json.dumps(contents), encoding="utf-8")
    dialog = choose_paths(editor, monkeypatch, device, incompatible)
    assert dialog.paths[1].get() == str(incompatible)

    dialog.confirm_button.invoke()
    assert "unknown scenario OID: 1.3.99" in dialog.error.get("1.0", "end")
    assert dialog.confirm_button.instate(["!disabled"])
    assert editor.paths == (device, scenario)
    assert dialog.paths[1].get() == str(incompatible)
    click(dialog, "Отмена")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows legacy path limit")
def test_editor_confirms_and_reopens_a_pair_on_an_ordinary_long_windows_path(
    window, tmp_path, monkeypatch
):
    root, panel = window
    editor = open_step_editor(panel)
    port = reserve_udp_port()
    editor.agent.variables["port"].set(str(port))
    relative = Path("x" * 100) / ("y" * 150)
    ordinary = tmp_path / relative
    extended = Path("\\\\?\\" + str(tmp_path.resolve())) / relative
    extended.mkdir(parents=True)
    device, scenario = ordinary / "device.json", ordinary / "scenario.json"
    device_io, scenario_io = extended / device.name, extended / scenario.name
    device_io.write_bytes(b"old device")
    scenario_io.write_bytes(b"old scenario")
    answers = iter([False, True])
    prompts = []

    def confirm(_title, message, **_kwargs):
        prompts.append(message)
        return next(answers)

    monkeypatch.setattr(gui_pair_dialog.messagebox, "askyesno", confirm)
    try:
        dialog = choose_paths(editor, monkeypatch, device, scenario, saving=True)
        dialog.confirm_button.invoke()
        assert len(prompts) == 1
        assert device_io.read_bytes() == b"old device"
        assert scenario_io.read_bytes() == b"old scenario"
        dialog.confirm_button.invoke()
        assert not editor.window.winfo_exists()
        assert panel.selected_paths() == (device, scenario)
        assert len(prompts) == 2
        assert all(str(device) in message and str(scenario) in message for message in prompts)

        panel.open_editor()
        assert panel.editor.validate() is not None
        click(panel.editor.window, "Закрыть")
        panel.start_button.invoke()
        pump_until(root, lambda: panel.controller.snapshot().state == "running")
        assert panel.controller.snapshot().address == f"127.0.0.1:{port}"
        assert sorted(path.name for path in extended.iterdir()) == ["device.json", "scenario.json"]
    finally:
        panel.controller.stop()
        pump_until(root, lambda: not panel.controller.active)
        device_io.unlink(missing_ok=True)
        scenario_io.unlink(missing_ok=True)
        extended.rmdir()
        extended.parent.rmdir()


def test_save_rejects_hard_link_to_other_destination_before_overwrite_prompt(
    window, tmp_path, monkeypatch
):
    _, panel = window
    editor = open_step_editor(panel)
    device = tmp_path / "device.json"
    scenario = tmp_path / "scenario.json"
    original = b"original data"
    device.write_bytes(original)
    scenario.hardlink_to(device)
    dialog = choose_paths(editor, monkeypatch, device, scenario, saving=True)

    prompts = []

    def record_confirmation(_title, message, **_kwargs):
        prompts.append(message)
        return False

    monkeypatch.setattr(gui_pair_dialog.messagebox, "askyesno", record_confirmation)
    dialog.confirm_button.invoke()
    assert not prompts
    assert dialog.winfo_exists()
    assert "разные файлы" in dialog.error.get("1.0", "end")
    assert device.read_bytes() == scenario.read_bytes() == original
    assert device.samefile(scenario)


def test_save_confirms_replacing_both_files_together(window, tmp_path, monkeypatch):
    _, panel = window
    editor = open_step_editor(panel)
    device, scenario = tmp_path / "device.json", tmp_path / "scenario.json"
    device.write_bytes(b"old device")
    scenario.write_bytes(b"old scenario")
    dialog = choose_paths(editor, monkeypatch, device, scenario, saving=True)
    answers = iter([False, True])
    prompts = []

    def confirm(_title, message, *, parent):
        assert parent == dialog
        prompts.append(message)
        return next(answers)

    monkeypatch.setattr(gui_pair_dialog.messagebox, "askyesno", confirm)
    dialog.confirm_button.invoke()
    assert dialog.winfo_exists()
    assert device.read_bytes() == b"old device"
    assert scenario.read_bytes() == b"old scenario"

    dialog.confirm_button.invoke()
    assert not editor.window.winfo_exists()
    assert panel.selected_paths() == (device, scenario)
    assert len(prompts) == 2
    assert all(str(device) in message and str(scenario) in message for message in prompts)


def test_scenario_fields_remain_reachable_with_errors_in_small_window(window):
    root, panel = window
    panel.mode.set("preset")
    panel._change_mode()
    panel.profile.set("device · 5 метрик · Скачок температуры")
    panel.editor_button.invoke()
    editor = panel.editor
    editor.window.transient("")
    editor.window.deiconify()
    editor.window.geometry("800x640")
    editor.times.variables["duration"].set("-1")
    editor.times.variables["update_interval"].set("0")
    editor.outage_enabled.set(True)
    editor._show_outage()
    editor.outage.variables["at"].set("-1")
    editor.outage.variables["duration"].set("0")
    jump_index = next(index for index, row in enumerate(editor.rules.rows) if row["type"] == "jump")
    editor.rules.select(jump_index)
    editor.rules.fields.variables["oid"].set("bad")
    editor.rules.fields.variables["at"].set("-1")
    click(editor.window, "Проверить")
    root.update()

    viewport = editor.rules.field_canvas
    value = editor.rules.fields.controls["value"]
    assert viewport.yview()[1] < 1
    editor.rules.fields.errors["oid"].event_generate("<MouseWheel>", delta=-120)
    root.update()
    assert viewport.yview()[0] > 0
    viewport.yview_moveto(0)
    value.event_generate("<FocusIn>")
    root.update()

    assert viewport.yview()[0] > 0
    assert value.winfo_rooty() >= viewport.winfo_rooty()
    assert value.winfo_rooty() + value.winfo_height() <= (
        viewport.winfo_rooty() + viewport.winfo_height()
    )
    assert value.winfo_rootx() >= viewport.winfo_rootx()
    assert value.winfo_rootx() + value.winfo_width() <= (
        viewport.winfo_rootx() + viewport.winfo_width()
    )
