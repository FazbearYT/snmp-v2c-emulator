from __future__ import annotations

import json
from ipaddress import IPv4Address
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic_core import InitErrorDetails

from .config import (
    AgentConfig,
    ConfigurationError,
    DeviceUnavailabilityConfig,
    EmulatorConfig,
    MetricConfig,
    OidResponseConfig,
    ScenarioConfig,
    validation_message,
)
from .domain.oid import ObjectIdentifier
from .domain.types import validate_snmp_value
from .paths import filesystem_path

Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]
PositiveSeconds = Annotated[float, Field(gt=0, allow_inf_nan=False, strict=True)]
Document = TypeVar("Document", bound=BaseModel)


class ConfigurationBindingError(ValueError):
    def __init__(self, field: tuple[str | int, ...], message: str) -> None:
        super().__init__(message)
        self.field = field


def json_error_location(field: tuple[str | int, ...], error_type: str) -> tuple[str | int, ...]:
    if field == ("agent",) and error_type == "value_error":
        return "agent", "host"
    if field[:1] == ("rules",):
        if error_type.startswith("union_tag_"):
            return *field, "type"
        if len(field) > 2 and field[2] in ("constant", "jump", "step", "sequence"):
            return *field[:2], *field[3:]
    return field


def _value_error(field: tuple[str | int, ...], error: ValueError) -> InitErrorDetails:
    return {"type": "value_error", "loc": field, "ctx": {"error": error}}


class DeviceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: AgentConfig
    metrics: list[MetricConfig] = Field(min_length=1)

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, value: AgentConfig) -> AgentConfig:
        try:
            IPv4Address(value.host)
        except ValueError as exc:
            raise ValueError("agent host must be an IPv4 address") from exc
        return value

    @model_validator(mode="after")
    def validate_metrics(self) -> DeviceConfig:
        EmulatorConfig.validate_unique_metrics(self.metrics)
        return self


class OidRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    oid: str

    @field_validator("oid")
    @classmethod
    def normalize_oid(cls, value: str) -> str:
        return str(ObjectIdentifier.parse(value))


class ConstantRule(OidRule):
    type: Literal["constant"]
    value: Any


class JumpRule(OidRule):
    type: Literal["jump"]
    at: Seconds
    value: Any


class StepRule(OidRule):
    type: Literal["step"]
    step: int = Field(strict=True)
    limit: int = Field(strict=True)

    @field_validator("step")
    @classmethod
    def validate_step(cls, value: int) -> int:
        if value == 0:
            raise ValueError("step must be nonzero")
        return value


class SequenceRule(OidRule):
    type: Literal["sequence"]
    values: list[Any] = Field(min_length=1)


Rule = Annotated[ConstantRule | JumpRule | StepRule | SequenceRule, Field(discriminator="type")]


class OidResponseRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    oid: str
    mode: Literal["normal", "noSuchObject", "noSuchInstance", "genErr"]

    @field_validator("oid")
    @classmethod
    def normalize_oid(cls, value: str) -> str:
        return str(ObjectIdentifier.parse(value))


class ScenarioDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration: PositiveSeconds
    update_interval: PositiveSeconds
    rules: list[Rule] = Field(default_factory=list)
    unavailability: DeviceUnavailabilityConfig | None = None
    oid_responses: list[OidResponseRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_rules(self) -> ScenarioDocument:
        if not self.rules and self.unavailability is None and not self.oid_responses:
            raise ValueError("scenario requires rules, unavailability or OID responses")
        mode_oids = [item.oid for item in self.oid_responses]
        if len(mode_oids) != len(set(mode_oids)):
            raise ValueError("OID response configuration may contain only one mode per OID")
        if self.unavailability is not None:
            if self.unavailability.ends_after(self.duration):
                raise ValueError("unavailability interval must end within scenario duration")
            if any(not isinstance(rule, ConstantRule) for rule in self.rules):
                raise ValueError("unavailability requires constant metric values")
        oids = [rule.oid for rule in self.rules]
        if len(set(oids)) != len(oids):
            raise ValueError("scenario may contain only one rule per OID")
        late_jumps = [
            _value_error(("rules", index, "at"), ValueError("jump at must not exceed duration"))
            for index, rule in enumerate(self.rules)
            if isinstance(rule, JumpRule) and rule.at > self.duration
        ]
        if late_jumps:
            raise ValidationError.from_exception_data(type(self).__name__, late_jumps)
        return self


def _validate_rule_value(metric: MetricConfig, value: Any, field: tuple[str | int, ...]) -> None:
    try:
        validate_snmp_value(metric.type, value)
    except ValueError as exc:
        raise ValidationError.from_exception_data(
            EmulatorConfig.__name__, [_value_error(field, exc)]
        ) from exc


def bind_config(device: DeviceConfig, scenario: ScenarioDocument) -> EmulatorConfig:
    metrics = {metric.oid: metric for metric in device.metrics}
    actions: list[dict[str, Any]] = []
    for index, rule in enumerate(scenario.rules):
        metric = metrics.get(rule.oid)
        if metric is None:
            raise ConfigurationBindingError(
                ("rules", index, "oid"), f"unknown scenario OID: {rule.oid}"
            )
        if isinstance(rule, ConstantRule | JumpRule):
            _validate_rule_value(metric, rule.value, ("rules", index, "value"))
            actions.append(
                {
                    "type": "set",
                    "metric": metric.name,
                    "at": rule.at if isinstance(rule, JumpRule) else 0.0,
                    "value": rule.value,
                }
            )
        elif isinstance(rule, SequenceRule):
            for value_index, value in enumerate(rule.values):
                _validate_rule_value(metric, value, ("rules", index, "values", value_index))
            actions.append(
                {
                    "type": "sequence",
                    "metric": metric.name,
                    "interval": scenario.update_interval,
                    "values": rule.values,
                }
            )
        else:
            if type(metric.initial) is not int:
                raise ConfigurationBindingError(
                    ("rules", index, "oid"), "step requires a numeric metric"
                )
            if (rule.limit - metric.initial) * rule.step < 0:
                raise ConfigurationBindingError(
                    ("rules", index, "step"), "step must move from initial towards limit"
                )
            _validate_rule_value(metric, rule.limit, ("rules", index, "limit"))
            actions.append(
                {
                    "type": "step",
                    "metric": metric.name,
                    "at": 0.0,
                    "interval": scenario.update_interval,
                    "start": metric.initial,
                    "amount": rule.step,
                    "maximum" if rule.step > 0 else "minimum": rule.limit,
                }
            )
    for index, response in enumerate(scenario.oid_responses):
        if response.oid not in metrics:
            error = ValueError(f"unknown OID response target: {response.oid}")
            raise ValidationError.from_exception_data(
                EmulatorConfig.__name__, [_value_error(("oid_responses", index, "oid"), error)]
            )
    return EmulatorConfig(
        schema_version=1,
        agent=device.agent,
        metrics=device.metrics,
        scenarios=[ScenarioConfig(name="json", actions=actions)],
        duration=scenario.duration,
        update_interval=scenario.update_interval,
        oid_responses=[
            OidResponseConfig(oid=item.oid, mode=item.mode) for item in scenario.oid_responses
        ],
        unavailability=scenario.unavailability,
    )


def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def reject_json_constant(value: str) -> Any:
    raise ValueError(f"invalid JSON constant: {value}")


def read_json(path: str | Path) -> Any:
    source = Path(path)
    try:
        return json.loads(
            filesystem_path(source).read_text(encoding="utf-8"),
            object_pairs_hook=unique_json_object,
            parse_constant=reject_json_constant,
        )
    except OSError as exc:
        raise ConfigurationError(f"cannot read {source}: {exc}") from exc
    except UnicodeError as exc:
        raise ConfigurationError(f"cannot decode {source} as UTF-8: {exc}") from exc
    except (ValueError, RecursionError) as exc:
        raise ConfigurationError(f"invalid JSON in {source}: {exc}") from exc


def _load_json_document(model: type[Document], path: str | Path, role: str) -> Document:
    data = read_json(path)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        detail = validation_message(exc, field_location=json_error_location)
        raise ConfigurationError(f"invalid JSON {role} configuration in {path}: {detail}") from exc


def load_json_config(device_path: str | Path, scenario_path: str | Path) -> EmulatorConfig:
    device = _load_json_document(DeviceConfig, device_path, "device")
    scenario = _load_json_document(ScenarioDocument, scenario_path, "scenario")
    context = f"cannot bind JSON scenario {scenario_path} to device {device_path}"
    try:
        return bind_config(device, scenario)
    except ConfigurationBindingError as exc:
        location = ".".join(map(str, exc.field))
        raise ConfigurationError(f"{context}: {location}: {exc}") from exc
    except ValidationError as exc:
        raise ConfigurationError(f"{context}: {validation_message(exc)}") from exc
    except ValueError as exc:
        raise ConfigurationError(f"{context}: {exc}") from exc
