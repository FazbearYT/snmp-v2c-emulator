from __future__ import annotations

from collections.abc import Callable
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from yaml.constructor import ConstructorError
from yaml.error import MarkedYAMLError
from yaml.nodes import MappingNode, Node, ScalarNode

from .domain.oid import ObjectIdentifier
from .domain.types import SnmpDataType, encode_octet_string, validate_snmp_value
from .paths import filesystem_path

NonEmptyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class UniqueKeySafeLoader(yaml.SafeLoader):
    def construct_object(self, node: Node, deep: bool = False) -> Any:
        try:
            return super().construct_object(node, deep=deep)
        except (AttributeError, IndexError, KeyError, ValueError) as exc:
            if not isinstance(node, ScalarNode):
                raise
            tag = node.tag.rsplit(":", 1)[-1]
            raise ConstructorError(
                None, None, f"invalid value for YAML tag {tag!r}", node.start_mark
            ) from exc

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[Any, Any]:
        self.flatten_mapping(node)
        mapping: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicate = key in mapping
            except TypeError as exc:
                raise ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "found an unhashable mapping key",
                    key_node.start_mark,
                ) from exc
            if duplicate:
                raise ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found duplicate key ({key!r})",
                    key_node.start_mark,
                )
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = "0.0.0.0"
    port: int = Field(default=1161, ge=1, le=65535, strict=True)
    community: str = Field(default="public", min_length=1)

    @field_validator("community")
    @classmethod
    def validate_community(cls, value: str) -> str:
        encode_octet_string(value)
        return value


class MetricConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: NonEmptyName
    oid: str
    type: SnmpDataType
    initial: Any
    access: Literal["read-only"] = "read-only"

    @field_validator("oid")
    @classmethod
    def validate_oid(cls, value: str) -> str:
        return str(ObjectIdentifier.parse(value))

    @field_validator("initial")
    @classmethod
    def validate_initial(cls, value: Any, info: Any) -> Any:
        data_type = info.data.get("type")
        if data_type is None:
            return value
        return validate_snmp_value(data_type, value)


class SetActionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["set"]
    metric: NonEmptyName
    at: float = Field(ge=0, allow_inf_nan=False, strict=True)
    value: Any


class SequenceActionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["sequence"]
    metric: NonEmptyName
    at: float = Field(default=0.0, ge=0, allow_inf_nan=False, strict=True)
    interval: float = Field(gt=0, allow_inf_nan=False, strict=True)
    values: list[Any] = Field(min_length=1)


class RampActionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["ramp"]
    metric: NonEmptyName
    at: float = Field(default=0.0, ge=0, allow_inf_nan=False, strict=True)
    duration: float = Field(gt=0, allow_inf_nan=False, strict=True)
    start: int = Field(strict=True)
    end: int = Field(strict=True)


class StepActionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["step"]
    metric: NonEmptyName
    at: float = Field(default=0.0, ge=0, allow_inf_nan=False, strict=True)
    interval: float = Field(gt=0, allow_inf_nan=False, strict=True)
    start: int = Field(strict=True)
    amount: int = Field(strict=True)
    minimum: int | None = Field(default=None, strict=True)
    maximum: int | None = Field(default=None, strict=True)

    @model_validator(mode="after")
    def validate_limits(self) -> StepActionConfig:
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("step minimum cannot exceed maximum")
        return self


ActionConfig = Annotated[
    SetActionConfig | SequenceActionConfig | RampActionConfig | StepActionConfig,
    Field(discriminator="type"),
]


class ScenarioConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: NonEmptyName
    repeat_every: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        strict=True,
    )
    actions: list[ActionConfig] = Field(default_factory=list)


class DeviceUnavailabilityConfig(BaseModel):
    """An absolute interval relative to the scenario start."""

    model_config = ConfigDict(extra="forbid")
    at: float = Field(ge=0, allow_inf_nan=False, strict=True)
    duration: float = Field(gt=0, allow_inf_nan=False, strict=True)

    def ends_after(self, scenario_duration: float) -> bool:
        return Decimal(str(self.at)) + Decimal(str(self.duration)) > Decimal(str(scenario_duration))


class OidResponseConfig(BaseModel):
    """Simulated response behavior for a configured metric OID."""

    model_config = ConfigDict(extra="forbid")

    oid: str
    mode: Literal["normal", "noSuchObject", "noSuchInstance", "genErr"]

    @field_validator("oid")
    @classmethod
    def normalize_oid(cls, value: str) -> str:
        return str(ObjectIdentifier.parse(value))


class EmulatorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    agent: AgentConfig = Field(default_factory=AgentConfig)
    metrics: list[MetricConfig] = Field(min_length=1)
    scenarios: list[ScenarioConfig] = Field(default_factory=list)
    duration: float | None = Field(default=None, gt=0, allow_inf_nan=False, strict=True)
    update_interval: float = Field(default=0.1, gt=0, allow_inf_nan=False, strict=True)
    unavailability: DeviceUnavailabilityConfig | None = None
    oid_responses: list[OidResponseConfig] = Field(default_factory=list)

    @field_validator("schema_version", mode="before")
    @classmethod
    def validate_schema_version_type(cls, value: Any) -> Any:
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value

    @field_validator("metrics")
    @classmethod
    def validate_unique_metrics(cls, metrics: list[MetricConfig]) -> list[MetricConfig]:
        names = [metric.name for metric in metrics]
        oids = [metric.oid for metric in metrics]
        if len(names) != len(set(names)):
            raise ValueError("metric names must be unique")
        if len(oids) != len(set(oids)):
            raise ValueError("metric OIDs must be unique")
        return metrics

    @model_validator(mode="after")
    def validate_scenarios(self) -> EmulatorConfig:
        if self.unavailability is not None:
            if self.duration is None:
                raise ValueError("unavailability requires a finite scenario duration")
            if self.unavailability.ends_after(self.duration):
                raise ValueError("unavailability interval must end within scenario duration")
            for scenario in self.scenarios:
                if scenario.repeat_every is not None:
                    raise ValueError("unavailability does not support repeating scenarios")
                if any(action.type != "set" or action.at != 0 for action in scenario.actions):
                    raise ValueError("unavailability requires constant metric values")
        configured_oids = {metric.oid for metric in self.metrics}
        response_oids = [item.oid for item in self.oid_responses]
        if len(response_oids) != len(set(response_oids)):
            raise ValueError("OID response configuration may contain only one mode per OID")
        for oid in response_oids:
            if oid not in configured_oids:
                raise ValueError(f"unknown OID response target: {oid}")
        metrics = {metric.name: metric for metric in self.metrics}
        scenario_names = [scenario.name for scenario in self.scenarios]
        metric_owners: dict[str, str] = {}
        if len(scenario_names) != len(set(scenario_names)):
            raise ValueError("scenario names must be unique")
        for scenario in self.scenarios:
            if not scenario.actions and self.unavailability is None and not self.oid_responses:
                raise ValueError("scenario requires at least one action")
            action_moments: set[tuple[str, float]] = set()
            for action in scenario.actions:
                moment = (action.metric, action.at)
                if moment in action_moments:
                    raise ValueError(
                        f"scenario {scenario.name} has multiple actions for "
                        f"{action.metric} at={action.at}"
                    )
                action_moments.add(moment)
                owner = metric_owners.setdefault(action.metric, scenario.name)
                if owner != scenario.name:
                    raise ValueError(
                        f"metric {action.metric} is written by multiple scenarios: "
                        f"{owner}, {scenario.name}"
                    )
                if scenario.repeat_every is not None and action.at >= scenario.repeat_every:
                    raise ValueError(
                        f"scenario action at={action.at} must be less than "
                        f"repeat_every={scenario.repeat_every}"
                    )
                metric = metrics.get(action.metric)
                if metric is None:
                    raise ValueError(f"unknown scenario metric: {action.metric}")
                if isinstance(action, SetActionConfig):
                    validate_snmp_value(metric.type, action.value)
                elif isinstance(action, SequenceActionConfig):
                    for value in action.values:
                        validate_snmp_value(metric.type, value)
                else:
                    if metric.type in {
                        SnmpDataType.OCTET_STRING,
                        SnmpDataType.OBJECT_IDENTIFIER,
                        SnmpDataType.IP_ADDRESS,
                    }:
                        raise ValueError(f"{action.type} requires a numeric metric")
                    if isinstance(action, RampActionConfig):
                        validate_snmp_value(metric.type, action.start)
                        validate_snmp_value(metric.type, action.end)
                    elif isinstance(action, StepActionConfig):
                        self._validate_step_action(scenario, action, metric.type)
        return self

    @staticmethod
    def _validate_step_action(
        scenario: ScenarioConfig,
        action: StepActionConfig,
        data_type: SnmpDataType,
    ) -> None:
        for value in (action.start, action.minimum, action.maximum):
            if value is not None:
                validate_snmp_value(data_type, value)

        if scenario.repeat_every is None:
            if action.amount > 0 and action.maximum is None:
                raise ValueError(
                    "a non-repeating positive step requires maximum to prevent overflow"
                )
            if action.amount < 0 and action.minimum is None:
                raise ValueError(
                    "a non-repeating negative step requires minimum to prevent overflow"
                )
            return

        active_duration = Decimal(str(scenario.repeat_every)) - Decimal(str(action.at))
        step_count = (active_duration / Decimal(str(action.interval))).to_integral_value(
            rounding=ROUND_CEILING
        )
        last_step = max(0, int(step_count) - 1)
        final_value = action.start + last_step * action.amount
        if action.minimum is not None:
            final_value = max(final_value, action.minimum)
        if action.maximum is not None:
            final_value = min(final_value, action.maximum)
        validate_snmp_value(data_type, final_value)


class ConfigurationError(ValueError):
    pass


def validation_message(
    error: ValidationError,
    *,
    field_location: Callable[[tuple[str | int, ...], str], tuple[str | int, ...]] | None = None,
) -> str:
    messages = []
    for issue in error.errors(include_input=False, include_context=False, include_url=False):
        field = issue["loc"]
        if field_location is not None:
            field = field_location(field, issue["type"])
        location = ".".join(map(str, field))
        message = (
            "unrecognized configuration type"
            if issue["type"] == "union_tag_invalid"
            else issue["msg"]
        )
        messages.append(f"{location}: {message}" if location else message)
    return "\n".join(messages)


def load_config(path: str | Path) -> EmulatorConfig:
    source = Path(path)
    try:
        with filesystem_path(source).open(encoding="utf-8") as stream:
            document = yaml.load(stream, Loader=UniqueKeySafeLoader)
        return EmulatorConfig.model_validate(document)
    except OSError as exc:
        raise ConfigurationError(f"cannot read {source}: {exc}") from exc
    except UnicodeError as exc:
        raise ConfigurationError(f"cannot decode {source} as UTF-8: {exc}") from exc
    except MarkedYAMLError as exc:
        mark = exc.problem_mark
        location = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        raise ConfigurationError(f"invalid YAML: {exc.problem} in {source}{location}") from exc
    except (yaml.YAMLError, RecursionError) as exc:
        raise ConfigurationError(f"invalid YAML in {source}: {exc}") from exc
    except ValidationError as exc:
        raise ConfigurationError(
            f"invalid YAML configuration in {source}: {validation_message(exc)}"
        ) from exc
