from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from errno import EACCES, EAGAIN, EDEADLK
from hashlib import sha256
from pathlib import Path
from shutil import copy2, copymode, rmtree
from stat import S_IREAD, S_IWRITE
from tempfile import TemporaryDirectory, gettempdir, mkdtemp
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ValidationError

from .config import ConfigurationError, EmulatorConfig
from .json_config import (
    ConfigurationBindingError,
    DeviceConfig,
    ScenarioDocument,
    SequenceRule,
    StepRule,
    bind_config,
    json_error_location,
    read_json,
)
from .paths import WINDOWS_LITERAL_PATH_PREFIXES, filesystem_path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

DocumentName = Literal["device", "scenario"]
Model = TypeVar("Model", bound=BaseModel)

ROOT_FIELDS = {
    "metric names must be unique": "metrics",
    "metric OIDs must be unique": "metrics",
    "scenario requires rules, unavailability or OID responses": "rules",
    "scenario may contain only one rule per OID": "rules",
    "OID response configuration may contain only one mode per OID": "oid_responses",
    "unavailability interval must end within scenario duration": "unavailability",
    "unavailability requires constant metric values": "unavailability",
}


@dataclass(frozen=True)
class EditorIssue:
    document: DocumentName
    field: tuple[str | int, ...]
    message: str


class EditorValidationError(ConfigurationError):
    def __init__(
        self, issues: tuple[EditorIssue, ...], *, source: str | Path | None = None
    ) -> None:
        self.issues = issues
        lines = []
        for issue in issues:
            name = "Устройство" if issue.document == "device" else "Сценарий"
            field = ".".join(str(part) for part in issue.field)
            location = f"{name}, {field}" if field else name
            lines.append(f"{location}: {issue.message}")
        if source is not None:
            lines.insert(0, f"Файл: {source}")
        super().__init__("\n".join(lines))


def _validate_document(
    model: type[Model], data: Any, document: DocumentName, *, source: str | Path | None = None
) -> Model:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        issues = []
        for error in exc.errors(include_url=False, include_input=False):
            field = json_error_location(error["loc"], error["type"])
            message = error["msg"].removeprefix("Value error, ")
            if not field and message in ROOT_FIELDS:
                field = (ROOT_FIELDS[message],)
            if error["type"] == "missing":
                message = "Обязательное поле отсутствует."
            elif error["type"] == "extra_forbidden":
                message = "Поле не поддерживается редактором."
            elif error["type"] == "union_tag_invalid":
                message = "Тип правила не поддерживается редактором."
            issues.append(EditorIssue(document, field, message))
        raise EditorValidationError(tuple(issues), source=source) from exc


def read_device(path: str | Path) -> dict[str, Any]:
    data = read_json(path)
    if (
        isinstance(data, dict)
        and {"duration", "update_interval"} <= data.keys()
        and not {"agent", "metrics"} & data.keys()
    ):
        raise ConfigurationError(
            f"«{Path(path).name}» — файл сценария. Укажите его в поле «Сценарий»."
        )
    _validate_document(DeviceConfig, data, "device", source=path)
    return data


def read_scenario(path: str | Path) -> dict[str, Any]:
    data = read_json(path)
    if (
        isinstance(data, dict)
        and {"agent", "metrics"} <= data.keys()
        and not {"duration", "update_interval"} & data.keys()
    ):
        raise ConfigurationError(
            f"«{Path(path).name}» — файл устройства. Укажите его в поле «Устройство»."
        )
    _validate_document(ScenarioDocument, data, "scenario", source=path)
    return data


def _binding_message(error: ValueError) -> str:
    if isinstance(error, ValidationError):
        return error.errors(include_input=False, include_url=False)[0]["msg"].removeprefix(
            "Value error, "
        )
    return str(error)


def _binding_issues(
    device: DeviceConfig, scenario: ScenarioDocument, error: ValueError
) -> tuple[EditorIssue, ...]:
    issues = []
    for index, rule in enumerate(scenario.rules):
        sample = scenario.model_copy(update={"rules": [rule], "oid_responses": []})
        try:
            bind_config(device, sample)
        except ValueError as exc:
            message = _binding_message(exc)
            if isinstance(exc, ConfigurationBindingError):
                field = exc.field[2]
            elif isinstance(rule, StepRule):
                field = "limit"
            elif isinstance(rule, SequenceRule):
                field = "values"
            else:
                field = "value"
            issues.append(EditorIssue("scenario", ("rules", index, field), message))

    for index, response in enumerate(scenario.oid_responses):
        sample = scenario.model_copy(update={"rules": [], "oid_responses": [response]})
        try:
            bind_config(device, sample)
        except ValueError as exc:
            issues.append(
                EditorIssue("scenario", ("oid_responses", index, "oid"), _binding_message(exc))
            )

    return tuple(issues) or (EditorIssue("scenario", (), _binding_message(error)),)


def validate_pair(device: dict[str, Any], scenario: dict[str, Any]) -> EmulatorConfig:
    device_model = _validate_document(DeviceConfig, device, "device")
    scenario_model = _validate_document(ScenarioDocument, scenario, "scenario")
    try:
        return bind_config(device_model, scenario_model)
    except ValueError as exc:
        raise EditorValidationError(_binding_issues(device_model, scenario_model, exc)) from exc


def _check_distinct_paths(device: Path, scenario: Path) -> None:
    if device == scenario or (device.exists() and scenario.exists() and device.samefile(scenario)):
        raise ConfigurationError("Для устройства и сценария нужны разные файлы.")


def _destination_lock_keys(destination: Path) -> set[bytes]:
    name = os.path.normcase(destination)
    names = {name}
    if os.name == "nt":
        drive = destination.drive
        if name.startswith(WINDOWS_LITERAL_PATH_PREFIXES):
            if drive[4:8].lower() == "unc\\":
                ordinary = "\\\\" + name[8:]
                names.update((ordinary, "\\\\?\\unc\\" + name[8:]))
            elif len(drive) == 6 and drive.endswith(":"):
                ordinary = name[4:]
                names.update((ordinary, "\\\\?\\" + ordinary))
        else:
            names.add(os.path.normcase(filesystem_path(destination)))
    return {os.fsencode(alias) for alias in names}


@contextmanager
def _lock_destinations(destinations: tuple[Path, Path]) -> Iterator[None]:
    if os.name == "nt":
        cache_root = Path(os.environ.get("LOCALAPPDATA") or gettempdir())
    else:
        cache_root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    lock_directory = cache_root / "snmp-v2c-emulator" / "config-locks"
    lock_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    keyed_destinations = {
        key: destination
        for destination in destinations
        for key in _destination_lock_keys(destination)
    }
    with ExitStack() as locks:
        for path_key, destination in sorted(keyed_destinations.items()):
            lock_path = lock_directory / sha256(path_key).hexdigest()
            lock_file = locks.enter_context(lock_path.open("a+b"))
            try:
                if os.name == "nt":
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno not in (EACCES, EAGAIN, EDEADLK):
                    raise
                raise ConfigurationError(
                    f"Файл уже сохраняется в другом окне или процессе: {destination}"
                ) from exc
        yield


def _remove_backup(backup: Path) -> None:
    if os.name == "nt" and backup.exists():
        backup.chmod(S_IREAD | S_IWRITE)
    rmtree(backup.parent)


def _write_pair(device: Path, scenario: Path, device_text: str, scenario_text: str) -> None:
    with (
        TemporaryDirectory(dir=device.parent) as device_folder,
        TemporaryDirectory(dir=scenario.parent) as scenario_folder,
        ExitStack() as backup_cleanup,
    ):
        device_temp = Path(device_folder) / "device.json"
        scenario_temp = Path(scenario_folder) / "scenario.json"
        device_temp.write_text(device_text, encoding="utf-8")
        scenario_temp.write_text(scenario_text, encoding="utf-8")
        backup = None
        if device.exists():
            backup = (
                Path(mkdtemp(prefix="snmp-config-backup-", dir=device.parent)) / "device-old.json"
            )
            backup_cleanup.callback(_remove_backup, backup)
            copy2(device, backup)
            copymode(device, device_temp)
        if scenario.exists():
            copymode(scenario, scenario_temp)

        device_temp.replace(device)
        try:
            _check_distinct_paths(device, scenario)
            scenario_temp.replace(scenario)
        except (OSError, ConfigurationError) as save_error:
            try:
                if backup is None:
                    device.unlink()
                else:
                    backup.replace(device)
            except OSError as rollback_error:
                if backup is None:
                    recovery = (
                        f"Удалите созданный файл устройства после снятия блокировки: {device}"
                    )
                else:
                    backup_cleanup.pop_all()
                    recovery = (
                        f"Исходный файл устройства сохранён: {backup}\n"
                        f"Восстановите его по пути: {device}"
                    )
                raise ConfigurationError(
                    f"Не удалось сохранить сценарий {scenario}: {save_error}\n"
                    f"Не удалось отменить запись устройства: {rollback_error}\n{recovery}"
                ) from rollback_error
            raise


def save_pair(
    device_path: str | Path,
    scenario_path: str | Path,
    device: dict[str, Any],
    scenario: dict[str, Any],
) -> None:
    validate_pair(device, scenario)
    try:
        device_file = filesystem_path(Path(device_path)).resolve()
        scenario_file = filesystem_path(Path(scenario_path)).resolve()
        _check_distinct_paths(device_file, scenario_file)
        device_text = json.dumps(device, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        scenario_text = json.dumps(scenario, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        with _lock_destinations((device_file, scenario_file)):
            _check_distinct_paths(device_file, scenario_file)
            for path in (device_file, scenario_file):
                if path.exists() and not path.is_file():
                    raise ConfigurationError(f"Выберите путь к файлу: {path}")
            _write_pair(device_file, scenario_file, device_text, scenario_text)
    except ConfigurationError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise ConfigurationError(f"Не удалось сохранить конфигурацию: {exc}") from exc
