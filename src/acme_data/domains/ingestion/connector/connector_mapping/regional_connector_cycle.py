"""Regional connector cycles: the record, its calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.milestone.capped_throttle_milestone import (
    CappedThrottleMilestone,
    normalize_capped_throttle_milestone_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalConnectorCycleStatus(StrEnum):
    """Where a regional connector cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalConnectorCycle:
    """The record of a regional connector cycle and its current status."""

    code: str
    title: str
    threshold: float
    model_id: str
    maximum: float
    category: str
    duration_minutes: int
    created_at: int
    starts_at: int
    status: RegionalConnectorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConnectorCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalConnectorCycleStatus) -> bool:
        match self.status:
            case RegionalConnectorCycleStatus.NEW:
                match next_:
                    case RegionalConnectorCycleStatus.DONE:
                        return True
                return False
            case RegionalConnectorCycleStatus.QUEUED:
                match next_:
                    case RegionalConnectorCycleStatus.FAILED:
                        return True
                return False
            case RegionalConnectorCycleStatus.RUNNING:
                match next_:
                    case RegionalConnectorCycleStatus.DONE:
                        return True
                return False
            case RegionalConnectorCycleStatus.DONE:
                match next_:
                    case RegionalConnectorCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalConnectorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional connector cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'regional connector cycle'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.starts_at) * float(self.created_at), 2)

    def copy(self) -> RegionalConnectorCycle:
        return RegionalConnectorCycle(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            model_id=self.model_id,
            maximum=self.maximum,
            category=self.category,
            duration_minutes=self.duration_minutes,
            created_at=self.created_at,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_regional_connector_cycle(code: str, title: str) -> RegionalConnectorCycle:
    """Starts a regional connector cycle in status new."""
    return RegionalConnectorCycle(
        code=code,
        title=title,
        threshold=0.0,
        model_id="",
        maximum=0.0,
        category="",
        duration_minutes=0,
        created_at=0,
        starts_at=0,
        status=RegionalConnectorCycleStatus.NEW,
    )


class RegionalConnectorCycleFactor(Protocol):
    """One step of the regional connector cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConnectorCycle, value: float) -> float: ...


@dataclass
class MinimumRegionalConnectorCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalConnectorCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalConnectorCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalConnectorCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalConnectorCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConnectorCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalConnectorCycleDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: RegionalConnectorCycle, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class FlaggedRegionalConnectorCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalConnectorCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalConnectorCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalConnectorCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalConnectorCycleEngine:
    """Runs the regional connector cycle steps in order and keeps a trace of each."""

    steps: list[RegionalConnectorCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalConnectorCycle) -> float:
        current = item.weighted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalConnectorCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_connector_cycle_engine(flags: Registry) -> RegionalConnectorCycleEngine:
    return RegionalConnectorCycleEngine(
        steps=[MinimumRegionalConnectorCycleAdjuster(minimum=23.1), TieredRegionalConnectorCycleAdjuster(bounds=[1203.0, 5088.0], rates=[0.9, 1.18]), RoundingRegionalConnectorCycleAdjuster(step=0.25), RegionalConnectorCycleDurationMinutesOffsetAdjuster(weight=1.17), FlaggedRegionalConnectorCycleAdjuster(flags=flags, flag="regional-connector-cycle-tiered", percent=0.6), CapRegionalConnectorCycleAdjuster(cap=36739.0)],
        trace=[],
        floor=2.0,
        ceiling=14038.4,
    )


@dataclass
class RegionalConnectorCycleReport:
    """Totals of regional connector cycles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_regional_connector_cycle_report(
    title: str,
    items: list[RegionalConnectorCycle],
    clock: Clock,
) -> RegionalConnectorCycleReport:
    groups: dict[str, list[RegionalConnectorCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalConnectorCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return RegionalConnectorCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_connector_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def regional_connector_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2987.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2987.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_capped_throttle_milestones_for_cycle(items: list[CappedThrottleMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_regional_connector_cycles_from_milestone(
    items: list[CappedThrottleMilestone],
) -> list[RegionalConnectorCycle]:
    out: list[RegionalConnectorCycle] = []
    for item in items:
        derived = new_regional_connector_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_regional_connector_cycle(item: RegionalConnectorCycle) -> str:
    return normalize_capped_throttle_milestone_code(item.code)
