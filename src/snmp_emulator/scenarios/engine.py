from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from decimal import Decimal

from ..config import (
    RampActionConfig,
    ScenarioConfig,
    SequenceActionConfig,
    SetActionConfig,
    StepActionConfig,
)
from ..domain.metric import Metric
from ..domain.store import MetricStore
from .actions import (
    Action,
    RampAction,
    SequenceAction,
    SetAction,
    StepAction,
    decimal_divmod,
    decimal_number,
)
from .clock import Clock, MonotonicClock

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    actions: tuple[Action, ...]
    repeat_every: float | None = None


def build_scenarios(configs: list[ScenarioConfig]) -> tuple[Scenario, ...]:
    scenarios: list[Scenario] = []
    for item in configs:
        actions: list[Action] = []
        for action in sorted(item.actions, key=lambda candidate: candidate.at):
            if isinstance(action, SetActionConfig):
                actions.append(SetAction(action.metric, action.at, action.value))
            elif isinstance(action, SequenceActionConfig):
                actions.append(
                    SequenceAction(
                        action.metric,
                        action.at,
                        action.interval,
                        tuple(action.values),
                    )
                )
            elif isinstance(action, RampActionConfig):
                actions.append(
                    RampAction(
                        action.metric,
                        action.at,
                        action.duration,
                        action.start,
                        action.end,
                    )
                )
            elif isinstance(action, StepActionConfig):
                actions.append(
                    StepAction(
                        action.metric,
                        action.at,
                        action.interval,
                        action.start,
                        action.amount,
                        action.minimum,
                        action.maximum,
                    )
                )
        scenarios.append(Scenario(item.name, tuple(actions), item.repeat_every))
    return tuple(scenarios)


class ScenarioEngine:
    def __init__(
        self,
        store: MetricStore,
        scenarios: tuple[Scenario, ...],
        clock: Clock | None = None,
        tick_interval: float = 0.1,
        duration: float | None = None,
    ) -> None:
        self.store = store
        self.scenarios = scenarios
        self.clock = clock or MonotonicClock()
        self.tick_interval = tick_interval
        self.duration = duration
        self._started_at: Decimal | None = None
        self._scenario_baselines: dict[str, dict[str, object]] = {}
        self._scenario_cycles: dict[str, int] = {}

    def start(self) -> None:
        self._started_at = decimal_number(self.clock.now())
        self._scenario_baselines = {}
        self._scenario_cycles = {}
        for scenario in self.scenarios:
            if scenario.repeat_every is None:
                continue
            baseline: dict[str, object] = {}
            for action in scenario.actions:
                metric = self.store.get_by_name(action.metric)
                if metric is not None:
                    baseline[action.metric] = metric.value
            self._scenario_baselines[scenario.name] = baseline
            self._scenario_cycles[scenario.name] = 0

    def tick(self) -> bool:
        if self._started_at is None:
            self.start()
        elapsed = decimal_number(self.clock.now()) - self._started_at
        return self._advance(elapsed) is None

    def _advance(self, elapsed: Decimal) -> Decimal | None:
        interval = decimal_number(self.tick_interval)
        duration = decimal_number(self.duration) if self.duration is not None else None
        tick_elapsed = elapsed if duration is None else min(elapsed, duration)
        tick_index, _ = decimal_divmod(tick_elapsed, interval)
        scheduled_elapsed = tick_index * interval
        self._apply_tick(tick_elapsed if duration is None else scheduled_elapsed)
        next_elapsed = scheduled_elapsed + interval
        if duration is None:
            return next_elapsed
        return min(next_elapsed, duration) if elapsed < duration else None

    def apply_initial_tick(self) -> None:
        self.start()
        self._apply_tick(Decimal(0))

    def _apply_tick(self, elapsed: Decimal) -> None:
        log_changes = LOGGER.isEnabledFor(logging.INFO)
        assignments: dict[str, tuple[Metric, object, str]] = {}

        def update_metric(name: str, value: object, scenario_name: str) -> None:
            metric = self.store.get_by_name(name)
            if metric is None:
                raise KeyError(name)
            if log_changes:
                previous = assignments[name][1] if name in assignments else metric.value
                assignments[name] = metric, previous, scenario_name
            metric.update(value)

        for scenario in self.scenarios:
            local_elapsed = elapsed
            if scenario.repeat_every is not None:
                repeat_every = decimal_number(scenario.repeat_every)
                cycle, local_elapsed = decimal_divmod(elapsed, repeat_every)
                if cycle != self._scenario_cycles[scenario.name]:
                    for metric_name, value in self._scenario_baselines[scenario.name].items():
                        update_metric(metric_name, value, scenario.name)
                    self._scenario_cycles[scenario.name] = cycle
            for action in scenario.actions:
                active, value = action.value_at(local_elapsed)
                if active:
                    update_metric(action.metric, value, scenario.name)
        changes = sorted(
            (
                assignment
                for assignment in assignments.values()
                if assignment[0].value != assignment[1]
            ),
            key=lambda assignment: assignment[0].oid,
        )
        for metric, previous, scenario_name in changes:
            LOGGER.info(
                "metric %s oid=%s changed: %r -> %r (scenario=%s)",
                metric.name,
                metric.oid,
                previous,
                metric.value,
                scenario_name,
            )

    async def run(self) -> None:
        self.start()
        await self.run_started()

    async def run_started(self) -> None:
        if self._started_at is None:
            raise RuntimeError("scenario clock has not been started")
        while True:
            elapsed = decimal_number(self.clock.now()) - self._started_at
            next_elapsed = self._advance(elapsed)
            if next_elapsed is None:
                return
            delay = self._started_at + next_elapsed - decimal_number(self.clock.now())
            await asyncio.sleep(max(0.0, float(delay)))
