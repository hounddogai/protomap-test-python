"""Strict query plan schedules: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.mapping.tiered_view_mapping import tiered_view_mapping_weight
from acme_data.domains.semantic.view.mapping.weighted_view_assignment import WeightedViewAssignment
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictQueryPlanScheduleStatus(StrEnum):
    """Where a strict query plan schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictQueryPlanSchedule:
    """One strict query plan schedule, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    attributes: dict[str, str]
    name: str
    status: StrictQueryPlanScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQueryPlanScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictQueryPlanScheduleStatus) -> bool:
        match self.status:
            case StrictQueryPlanScheduleStatus.NEW:
                return next_ == StrictQueryPlanScheduleStatus.RUNNING or next_ == StrictQueryPlanScheduleStatus.FAILED
            case StrictQueryPlanScheduleStatus.QUEUED:
                return next_ == StrictQueryPlanScheduleStatus.RUNNING or next_ == StrictQueryPlanScheduleStatus.FAILED
            case StrictQueryPlanScheduleStatus.RUNNING:
                match next_:
                    case StrictQueryPlanScheduleStatus.FAILED:
                        return True
                return False
            case StrictQueryPlanScheduleStatus.DONE:
                return next_ == StrictQueryPlanScheduleStatus.FAILED
        return False

    def move_to(self, next_: StrictQueryPlanScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict query plan schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict query plan schedule'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> StrictQueryPlanSchedule:
        return StrictQueryPlanSchedule(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            attributes=self.attributes,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_query_plan_schedule(code: str, title: str) -> StrictQueryPlanSchedule:
    """Starts a strict query plan schedule in status new."""
    return StrictQueryPlanSchedule(
        code=code,
        title=title,
        sample_rate=0.0,
        attributes={},
        name="",
        status=StrictQueryPlanScheduleStatus.NEW,
    )


class StrictQueryPlanScheduleAdjuster(Protocol):
    """One step of the strict query plan schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictQueryPlanSchedule, value: float) -> float: ...


@dataclass
class MinimumStrictQueryPlanScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictQueryPlanSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStrictQueryPlanScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictQueryPlanSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStrictQueryPlanScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictQueryPlanSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictQueryPlanScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictQueryPlanSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictQueryPlanScheduleEngine:
    """Runs the strict query plan schedule steps in order and keeps a trace of each."""

    steps: list[StrictQueryPlanScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictQueryPlanSchedule) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[StrictQueryPlanSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_query_plan_schedule_engine() -> StrictQueryPlanScheduleEngine:
    return StrictQueryPlanScheduleEngine(
        steps=[MinimumStrictQueryPlanScheduleAdjuster(minimum=35.7), CapStrictQueryPlanScheduleAdjuster(cap=15554.0), RoundingStrictQueryPlanScheduleAdjuster(step=1.0), TieredStrictQueryPlanScheduleAdjuster(bounds=[4469.0, 9265.0, 9635.0], rates=[0.92, 1.15, 0.9])],
        trace=[],
        floor=1.2,
        ceiling=41573.3,
    )


@dataclass
class StrictQueryPlanScheduleView:
    """How screens and exports show a strict query plan schedule."""

    code: str
    title: str
    sample_rate: str
    name_text: str
    status_label: str


def to_strict_query_plan_schedule_view(item: StrictQueryPlanSchedule) -> StrictQueryPlanScheduleView:
    return StrictQueryPlanScheduleView(
        code=item.code,
        title=item.title,
        sample_rate=format(item.sample_rate, ".2f"),
        name_text=truncate(item.name, 120),
        status_label=f"{item.status}".upper(),
    )


def to_strict_query_plan_schedule_views(items: list[StrictQueryPlanSchedule]) -> list[StrictQueryPlanScheduleView]:
    views: list[StrictQueryPlanScheduleView] = []
    for item in items:
        views.append(to_strict_query_plan_schedule_view(item))
    return views


def sum_strict_query_plan_schedule_view(view: StrictQueryPlanScheduleView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


def strict_query_plan_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_strict_query_plan_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-query-plan-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_query_plan_schedule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_strict_query_plan_schedule_code(code: str) -> str:
    """Puts a strict query plan schedule code in its canonical SQPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQPS-"):
        return clean
    return f"SQPS-{clean.replace(' ', '-')}"


def summarize_weighted_view_assignments_for_schedule(items: list[WeightedViewAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_strict_query_plan_schedules_from_assignment(
    items: list[WeightedViewAssignment],
) -> list[StrictQueryPlanSchedule]:
    out: list[StrictQueryPlanSchedule] = []
    for item in items:
        derived = new_strict_query_plan_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_strict_query_plan_schedule(item: StrictQueryPlanSchedule) -> float:
    return tiered_view_mapping_weight(4, True)
