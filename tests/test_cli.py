import asyncio
import json
import logging
import signal
import sys
from pathlib import Path

import pytest

from snmp_emulator import __main__ as cli
from snmp_emulator import run_report
from snmp_emulator.paths import filesystem_path
from snmp_emulator.run_report import save_report

EXAMPLE_CONFIG = Path(__file__).parents[1] / "examples" / "device.yaml"
JSON_DEVICE = EXAMPLE_CONFIG.with_suffix(".json")
JSON_SCENARIO = EXAMPLE_CONFIG.parent / "cpu-step.json"


@pytest.mark.parametrize("scenario", ["stable", "temperature-jump", "cpu-step"])
def test_checks_json_pair_without_creating_application(monkeypatch, capsys, scenario) -> None:
    def unexpected_application(config):
        pytest.fail("--check-config must not create application or open a port")

    monkeypatch.setattr(cli, "EmulatorApplication", unexpected_application)
    assert (
        cli.main(
            [
                "--device-config",
                str(JSON_DEVICE),
                "--scenario",
                str(JSON_DEVICE.parent / f"{scenario}.json"),
                "--check-config",
            ]
        )
        == 0
    )
    assert "5 metrics" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--device-config", str(JSON_DEVICE)],
        ["--scenario", str(JSON_SCENARIO)],
        [
            "--config",
            str(EXAMPLE_CONFIG),
            "--device-config",
            str(JSON_DEVICE),
            "--scenario",
            str(JSON_SCENARIO),
        ],
    ],
)
def test_requires_unambiguous_configuration_arguments(args, capsys) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(args)
    assert error.value.code == 2
    assert "error:" in capsys.readouterr().err


def test_invalid_json_pair_is_rejected_before_application(monkeypatch, tmp_path, caplog) -> None:
    def unexpected_application(config):
        pytest.fail("invalid pair must not create application")

    monkeypatch.setattr(cli, "EmulatorApplication", unexpected_application)
    path = tmp_path / "bad.json"
    path.write_text('{"duration":1,"update_interval":1,"rules":[]}', encoding="utf-8")
    assert cli.main(["--device-config", str(JSON_DEVICE), "--scenario", str(path)]) == 2
    assert "configuration error:" in caplog.text
    assert "Traceback" not in caplog.text


def test_runs_json_application(monkeypatch) -> None:
    received = []

    class Application:
        def __init__(self, config):
            received.append(config)

        async def run(self):
            pass

    monkeypatch.setattr(cli, "EmulatorApplication", Application)
    assert (
        cli.main(
            [
                "--device-config",
                str(JSON_DEVICE),
                "--scenario",
                str(JSON_SCENARIO),
                "--log-level",
                "DEBUG",
            ]
        )
        == 0
    )
    assert received[0].duration == 20


@pytest.mark.parametrize("input_name", ["yaml", "device", "scenario"])
def test_rejects_report_destination_that_matches_input(
    input_name, monkeypatch, tmp_path, caplog
) -> None:
    def unexpected_application(config):
        pytest.fail("report destination must be validated before creating the application")

    monkeypatch.setattr(cli, "EmulatorApplication", unexpected_application)
    inputs = {"yaml": EXAMPLE_CONFIG, "device": JSON_DEVICE, "scenario": JSON_SCENARIO}
    original = inputs[input_name].read_bytes()
    target = tmp_path / inputs[input_name].name
    target.write_bytes(original)
    inputs[input_name] = target
    if input_name == "yaml":
        args = ["--config", str(target)]
    else:
        args = ["--device-config", str(inputs["device"]), "--scenario", str(inputs["scenario"])]

    monkeypatch.chdir(tmp_path)
    assert cli.main([*args, "--report-file", target.name]) == 2
    assert "report destination must differ from input configuration" in caplog.text
    assert target.read_bytes() == original


def test_version_needs_no_configuration(capsys) -> None:
    with pytest.raises(SystemExit) as result:
        cli.main(["--version"])
    assert result.value.code == 0
    assert capsys.readouterr().out.strip() == cli.__version__


@pytest.mark.parametrize("parent_is_file", [False, True])
def test_invalid_report_destination_is_rejected_before_application(
    parent_is_file, monkeypatch, tmp_path, caplog
) -> None:
    def unexpected_application(config):
        pytest.fail("invalid report location must not create application")

    monkeypatch.setattr(cli, "EmulatorApplication", unexpected_application)
    if parent_is_file:
        blocker = tmp_path / "existing-file"
        blocker.write_text("unchanged", encoding="utf-8")
        destination = blocker / "nested" / "report.json"
        expected = "report parent is not a directory"
    else:
        destination = tmp_path
        expected = "report destination is not a regular file"
    assert cli.main(["--config", str(EXAMPLE_CONFIG), "--report-file", str(destination)]) == 1
    assert expected in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="Reserved Windows path components")
@pytest.mark.parametrize(
    "relative_path",
    [
        "report?.json",
        "missing/report?.json",
        "bad?/missing/report.json",
        "NUL.json",
        "report.json:stream",
        "report.json.",
        "report.json ",
    ],
)
def test_rejects_reserved_windows_report_path_before_start(
    relative_path, monkeypatch, tmp_path, caplog
) -> None:
    def unexpected_application(config):
        pytest.fail("invalid report location must not create application")

    monkeypatch.setattr(cli, "EmulatorApplication", unexpected_application)
    destination = tmp_path / relative_path
    assert cli.main(["--config", str(EXAMPLE_CONFIG), "--report-file", str(destination)]) == 1
    assert "invalid Windows report path component" in caplog.text
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows volume component length")
@pytest.mark.parametrize("kind", ["file", "directory", "non-bmp"])
def test_rejects_overlong_windows_report_component_before_start(
    kind, monkeypatch, tmp_path, caplog
) -> None:
    def unexpected_application(config):
        pytest.fail("overlong report component must be rejected before creating application")

    limit = run_report._windows_volume_component_limit(tmp_path)
    suffix = ".json"
    names = {
        "file": "x" * (limit + 1 - len(suffix)) + suffix,
        "directory": "x" * (limit + 1) + "/nested/report.json",
        "non-bmp": "\U00010400" * ((limit - len(suffix)) // 2 + 1) + suffix,
    }
    monkeypatch.setattr(cli, "EmulatorApplication", unexpected_application)
    destination = tmp_path / names[kind]
    assert cli.main(["--config", str(EXAMPLE_CONFIG), "--report-file", str(destination)]) == 1
    assert f"> {limit} UTF-16 code units" in caplog.text
    assert not list(tmp_path.iterdir())


@pytest.fixture
def report_writer(monkeypatch) -> None:
    class Application:
        def __init__(self, config):
            pass

        def configure_report(self, *, scenario_id, path):
            self.path = path

        async def run(self):
            save_report(self.path, {"outcome": "completed"})

    monkeypatch.setattr(cli, "EmulatorApplication", Application)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows legacy total-path limit")
@pytest.mark.parametrize("relative", [False, True])
def test_saves_ordinary_long_windows_report(report_writer, tmp_path, monkeypatch, relative) -> None:
    monkeypatch.chdir(tmp_path)
    components = (Path("reports-" + "x" * 100), Path("каталог-" + "y" * 150))
    report = components[0] / components[1] / "report.json"
    extended = Path("\\\\?\\" + str(tmp_path.resolve())) / report
    destination = components[0] / ".." / report if relative else tmp_path / report
    try:
        assert len(str(extended)) > 264
        assert cli.main(["--config", str(EXAMPLE_CONFIG), "--report-file", str(destination)]) == 0
        assert json.loads(extended.read_text(encoding="utf-8")) == {"outcome": "completed"}
    finally:
        extended.unlink(missing_ok=True)
        for directory in (extended.parent, extended.parent.parent):
            if directory.is_dir():
                directory.rmdir()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows legacy total-path limit")
def test_long_windows_report_hard_link_to_config_is_rejected(monkeypatch, tmp_path, caplog) -> None:
    def unexpected_application(config):
        pytest.fail(
            "an alias of the input configuration must be rejected before creating application"
        )

    monkeypatch.setattr(cli, "EmulatorApplication", unexpected_application)
    source = tmp_path / "device.yaml"
    original = EXAMPLE_CONFIG.read_bytes()
    source.write_bytes(original)
    report = Path("x" * 110) / ("y" * 150) / "report.json"
    extended = Path("\\\\?\\" + str(tmp_path.resolve())) / report
    extended.parent.mkdir(parents=True)
    try:
        extended.hardlink_to(Path("\\\\?\\" + str(source.resolve())))
        assert cli.main(["--config", str(source), "--report-file", str(tmp_path / report)]) == 2
        assert "report destination must differ from input configuration" in caplog.text
        assert source.read_bytes() == original
        assert extended.samefile(source)
    finally:
        extended.unlink(missing_ok=True)
        extended.parent.rmdir()
        extended.parent.parent.rmdir()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows legacy total-path limit")
@pytest.mark.parametrize("format", ["yaml", "json"])
def test_reads_ordinary_long_windows_configuration(tmp_path, capsys, format) -> None:
    relative = Path("x" * 110) / ("y" * 150)
    extended = Path("\\\\?\\" + str(tmp_path.resolve())) / relative
    inputs = [EXAMPLE_CONFIG] if format == "yaml" else [JSON_DEVICE, JSON_SCENARIO]
    extended.mkdir(parents=True)
    try:
        for path in inputs:
            (extended / path.name).write_bytes(path.read_bytes())
        paths = [str(tmp_path / relative / path.name) for path in inputs]
        args = (
            ["--config", paths[0]]
            if format == "yaml"
            else ["--device-config", paths[0], "--scenario", paths[1]]
        )
        assert cli.main([*args, "--check-config"]) == 0
        assert "configuration is valid" in capsys.readouterr().out
    finally:
        for path in inputs:
            (extended / path.name).unlink(missing_ok=True)
        extended.rmdir()
        extended.parent.rmdir()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows UNC namespace")
def test_windows_report_io_path_keeps_unc_share_and_normalizes_relative_components() -> None:
    path = Path(r"\\server.invalid\reports\unused\..\report.json")
    assert str(filesystem_path(path)) == r"\\?\UNC\server.invalid\reports\report.json"


@pytest.mark.skipif(sys.platform != "win32", reason="Literal Windows path namespace")
@pytest.mark.parametrize("filename", ["NUL.json", "report.json.", "report.json "])
def test_accepts_literal_windows_report_paths(report_writer, tmp_path, filename) -> None:
    destination = Path("\\\\?\\" + str(tmp_path.resolve())) / filename
    try:
        assert cli.main(["--config", str(EXAMPLE_CONFIG), "--report-file", str(destination)]) == 0
        assert destination.is_file()
    finally:
        destination.unlink(missing_ok=True)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows volume component length")
def test_accepts_windows_report_at_volume_component_limit(report_writer, tmp_path) -> None:
    parent = Path("\\\\?\\" + str(tmp_path.resolve()))
    limit = run_report._windows_volume_component_limit(parent)
    suffix = ".json"
    filename = "x" * (limit - len(suffix)) + suffix
    destination = parent / filename
    try:
        assert cli.main(["--config", str(EXAMPLE_CONFIG), "--report-file", str(destination)]) == 0
        assert destination.is_file()
    finally:
        destination.unlink(missing_ok=True)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows volume component length")
def test_accepts_windows_report_if_volume_query_is_unavailable(
    report_writer, monkeypatch, tmp_path, caplog
) -> None:
    def unavailable_volume(directory):
        raise OSError("volume information unavailable")

    monkeypatch.setattr(run_report, "_windows_volume_component_limit", unavailable_volume)
    caplog.set_level(logging.DEBUG, logger=run_report.__name__)
    destination = tmp_path / "report.json"
    assert cli.main(["--config", str(EXAMPLE_CONFIG), "--report-file", str(destination)]) == 0
    assert destination.is_file()
    assert "cannot query report volume component limit" in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="Windows normalizes parent traversal")
def test_accepts_windows_report_path_after_parent_normalization(report_writer, tmp_path) -> None:
    report = tmp_path / "report.json"
    destination = tmp_path / "unused?" / ".." / report.name
    assert cli.main(["--config", str(EXAMPLE_CONFIG), "--report-file", str(destination)]) == 0
    assert list(tmp_path.iterdir()) == [report]


@pytest.mark.skipif(sys.platform == "win32", reason="Question marks are permitted in POSIX paths")
def test_accepts_report_path_with_question_mark_on_posix(report_writer, tmp_path) -> None:
    destination = tmp_path / "report?.json"
    assert cli.main(["--config", str(EXAMPLE_CONFIG), "--report-file", str(destination)]) == 0
    assert destination.is_file()


def test_checks_configuration(capsys: pytest.CaptureFixture[str]) -> None:
    result = cli.main(["--config", str(EXAMPLE_CONFIG), "--check-config"])

    assert result == 0
    assert capsys.readouterr().out == "configuration is valid: 2 metrics\n"


def test_reports_configuration_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    result = cli.main(["--config", str(tmp_path / "missing.yaml"), "--check-config"])

    assert result == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "configuration error: cannot read" in caplog.text


def test_reports_non_utf8_configuration_as_cli_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    config_path = tmp_path / "invalid-encoding.yaml"
    config_path.write_bytes(b"\xff")

    result = cli.main(["--config", str(config_path), "--check-config"])

    captured = capsys.readouterr()
    assert result == 2
    assert captured.out == ""
    assert "cannot decode" in caplog.text


def test_runs_application(monkeypatch: pytest.MonkeyPatch) -> None:
    was_run = False

    class FakeApplication:
        def __init__(self, config: object) -> None:
            assert config.metrics

        async def run(self) -> None:
            nonlocal was_run
            was_run = True

    monkeypatch.setattr(cli, "EmulatorApplication", FakeApplication)

    assert cli.main(["--config", str(EXAMPLE_CONFIG)]) == 0
    assert was_run


def test_requires_configuration_path() -> None:
    with pytest.raises(SystemExit) as error:
        cli.main([])

    assert error.value.code == 2


def test_reports_runtime_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingApplication:
        def __init__(self, config: object) -> None:
            pass

        async def run(self) -> None:
            raise OSError("cannot bind udp port")

    monkeypatch.setattr(cli, "EmulatorApplication", FailingApplication)

    assert cli.main(["--config", str(EXAMPLE_CONFIG)]) == 1


def test_reports_unexpected_application_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingApplication:
        def __init__(self, config: object) -> None:
            pass

        async def run(self) -> None:
            raise RuntimeError("scenario failed")

    monkeypatch.setattr(cli, "EmulatorApplication", FailingApplication)

    assert cli.main(["--config", str(EXAMPLE_CONFIG)]) == 1


def test_reports_nested_application_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class FailingApplication:
        def __init__(self, config: object) -> None:
            pass

        async def run(self) -> None:
            raise ExceptionGroup("scenario task failed", [RuntimeError("scenario failed")])

    monkeypatch.setattr(cli, "EmulatorApplication", FailingApplication)

    with caplog.at_level(logging.ERROR):
        assert cli.main(["--config", str(EXAMPLE_CONFIG)]) == 1
    assert "scenario failed" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("repeat", [False, True])
async def test_sigterm_requests_graceful_application_stop(repeat: bool) -> None:
    class SignalLoop:
        def __init__(self) -> None:
            self.callback: object | None = None
            self.removed: object | None = None

        def add_signal_handler(self, selected: object, callback: object) -> None:
            assert selected == signal.SIGTERM
            self.callback = callback

        def remove_signal_handler(self, selected: object) -> bool:
            self.removed = selected
            return True

    class WaitingApplication:
        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.cleanup_started = asyncio.Event()
            self.finish_cleanup = asyncio.Event()
            self.stopped = False

        async def run(self) -> None:
            self.started.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.cleanup_started.set()
                await self.finish_cleanup.wait()
                self.stopped = True

    loop = SignalLoop()
    application = WaitingApplication()
    task = asyncio.create_task(cli.run_application(application, loop=loop))
    await asyncio.wait_for(application.started.wait(), timeout=2)
    assert callable(loop.callback)

    loop.callback()
    await asyncio.wait_for(application.cleanup_started.wait(), timeout=2)
    if repeat:
        loop.callback()
    application.finish_cleanup.set()

    assert await asyncio.wait_for(task, timeout=2) is True
    assert application.stopped
    assert loop.removed == signal.SIGTERM


def test_cli_rejects_deep_yaml_without_traceback(tmp_path, caplog):
    path = tmp_path / "deep.yaml"
    path.write_text("[" * 1200 + "0" + "]" * 1200, encoding="utf-8")
    assert cli.main(["--config", str(path), "--check-config"]) == 2
    error = caplog.text
    assert "invalid YAML" in error
    assert "Traceback" not in error
