from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from .adapters.pysnmp_agent import SnmpAgent
from .config import EmulatorConfig
from .domain.metric import Metric
from .domain.oid import ObjectIdentifier
from .domain.store import MetricStore
from .run_report import RunStatistics, build_report, save_report, utc_now
from .scenarios.engine import ScenarioEngine, build_scenarios

LOGGER = logging.getLogger(__name__)


def build_store(config: EmulatorConfig) -> MetricStore:
    return MetricStore(
        Metric(
            name=item.name,
            oid=ObjectIdentifier.parse(item.oid),
            data_type=item.type,
            value=item.initial,
        )
        for item in config.metrics
    )


class EmulatorApplication:
    def __init__(
        self,
        config: EmulatorConfig,
        *,
        scenario_id: str = "unspecified",
        report_path: Path | None = None,
    ) -> None:
        self.config = config
        self.scenario_id = scenario_id
        self.report_path = report_path
        self.report: dict[str, Any] | None = None
        self.saved_report_path: Path | None = None
        self.stats = RunStatistics()
        self.scenario_completed = False
        self.scenario_started_at: float | None = None
        self.started = asyncio.Event()
        self._running = False
        self.store = build_store(config)
        self.agent = SnmpAgent(
            config.agent.host,
            config.agent.port,
            config.agent.community,
            self.store,
            oid_responses={item.oid: item.mode for item in config.oid_responses},
            request_counters=self.stats.requests,
        )
        self.scenario_engine = ScenarioEngine(
            self.store,
            build_scenarios(config.scenarios),
            tick_interval=config.update_interval,
            duration=config.duration,
        )

    def configure_report(self, *, scenario_id: str, path: Path) -> None:
        self.scenario_id = scenario_id
        self.report_path = path

    async def _schedule_unavailability(self, started_at: float) -> None:
        outage = self.config.unavailability
        if outage is None:
            return
        loop = asyncio.get_running_loop()
        outage_start = started_at + outage.at
        outage_end = outage_start + outage.duration
        delay = outage_start - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        try:
            if loop.time() < outage_end:
                self.agent.set_unavailable(True)
                await asyncio.sleep(max(0, outage_end - loop.time()))
        finally:
            self.agent.set_unavailable(False)

    def _record_failure(self, error: BaseException) -> None:
        if isinstance(error, BaseExceptionGroup):
            for nested in error.exceptions:
                self._record_failure(nested)
            return
        detail = str(error).replace(self.config.agent.community, "[redacted]")
        self.stats.record_error(f"{type(error).__name__}: {detail}")

    async def _run_scenario(self) -> None:
        await self.scenario_engine.run_started()
        self.scenario_completed = True

    async def run(self) -> None:
        if self._running:
            raise RuntimeError("emulator application is already running")
        for metric in self.config.metrics:
            self.store.update(metric.name, metric.initial)
        self._running = True
        self.scenario_completed = False
        self.scenario_started_at = None
        self.stats = RunStatistics()
        self.agent.request_counters = self.stats.requests
        self.report = None
        self.saved_report_path = None
        initial = {metric.name: metric.value for metric in self.store.snapshot()}
        started: datetime = utc_now()
        loop = asyncio.get_running_loop()
        run_started_at = loop.time()
        outage = self.config.unavailability
        failed = False
        try:
            startup_error = None
            async with asyncio.TaskGroup() as tasks:
                scenario_tasks = []

                def prepare_agent() -> None:
                    started_at = loop.time()
                    self.scenario_started_at = started_at
                    self.scenario_engine.apply_initial_tick()
                    if outage is not None:
                        elapsed = loop.time() - started_at
                        if outage.at <= elapsed < outage.at + outage.duration:
                            self.agent.set_unavailable(True)
                        scenario_tasks.append(
                            tasks.create_task(self._schedule_unavailability(started_at))
                        )
                    scenario_tasks.append(tasks.create_task(self._run_scenario()))

                try:
                    await self.agent.start(before_receiving=prepare_agent)
                except Exception as exc:
                    startup_error = exc
                    for task in scenario_tasks:
                        task.cancel()
                else:
                    LOGGER.info(
                        "listening on udp://%s:%d", self.config.agent.host, self.config.agent.port
                    )
                    self.started.set()
                    await asyncio.Event().wait()
            if startup_error is not None:
                raise startup_error
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            failed = True
            self._record_failure(exc)
            raise
        finally:
            was_started = self.started.is_set()
            self.started.clear()
            try:
                await self.agent.stop()
                if was_started:
                    LOGGER.info("emulator stopped")
            except Exception as exc:
                failed = True
                self.stats.record_error(type(exc).__name__)
                raise
            finally:
                ended = utc_now()
                final = {metric.name: metric.value for metric in self.store.snapshot()}
                self.report = build_report(
                    self.config,
                    self.stats,
                    scenario_id=self.scenario_id,
                    started=started,
                    ended=ended,
                    duration_seconds=loop.time() - run_started_at,
                    initial_values=initial,
                    final_values=final,
                    scenario_completed=self.scenario_completed,
                    failed=failed,
                )
                self._running = False
                if self.report_path is not None:
                    try:
                        save_report(self.report_path, self.report)
                        self.saved_report_path = self.report_path
                        LOGGER.debug("run report saved: %s", self.report_path)
                    except OSError as exc:
                        LOGGER.error("cannot save run report %s: %s", self.report_path, exc)
                        if not failed:
                            raise
