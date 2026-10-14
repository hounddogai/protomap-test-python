"""Regional cache entry plans: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCacheEntryPlanStatus(StrEnum):
    """Where a regional cache entry plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalCacheEntryPlan:
    """A regional cache entry plan as the cache entry team keeps it."""

    code: str
    name: str
    duration_minutes: int
    feature_name: str
    accuracy: float
    contact_email: str
    maximum: float
    schema_version: int
    partition: str
    channel: str
    status: RegionalCacheEntryPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCacheEntryPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalCacheEntryPlanStatus) -> bool:
        match self.status:
            case RegionalCacheEntryPlanStatus.OPEN:
                return next_ == RegionalCacheEntryPlanStatus.IN_REVIEW
            case RegionalCacheEntryPlanStatus.IN_REVIEW:
                match next_:
                    case RegionalCacheEntryPlanStatus.REOPENED:
                        return True
                return False
            case RegionalCacheEntryPlanStatus.RESOLVED:
                return next_ == RegionalCacheEntryPlanStatus.REOPENED or next_ == RegionalCacheEntryPlanStatus.ARCHIVED
            case RegionalCacheEntryPlanStatus.REOPENED:
                match next_:
                    case RegionalCacheEntryPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCacheEntryPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cache entry plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(self.accuracy * self.maximum, 2)

    def copy(self) -> RegionalCacheEntryPlan:
        return RegionalCacheEntryPlan(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            feature_name=self.feature_name,
            accuracy=self.accuracy,
            contact_email=self.contact_email,
            maximum=self.maximum,
            schema_version=self.schema_version,
            partition=self.partition,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_cache_entry_plan(code: str, name: str) -> RegionalCacheEntryPlan:
    """Starts a regional cache entry plan in status open."""
    return RegionalCacheEntryPlan(
        code=code,
        name=name,
        duration_minutes=0,
        feature_name="",
        accuracy=0.0,
        contact_email="",
        maximum=0.0,
        schema_version=0,
        partition="",
        channel="",
        status=RegionalCacheEntryPlanStatus.OPEN,
    )


class RegionalCacheEntryPlanModifier(Protocol):
    """One step of the regional cache entry plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCacheEntryPlan, value: float) -> float: ...


@dataclass
class RoundingRegionalCacheEntryPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalCacheEntryPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalCacheEntryPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCacheEntryPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalCacheEntryPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCacheEntryPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRegionalCacheEntryPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCacheEntryPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRegionalCacheEntryPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCacheEntryPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalCacheEntryPlanMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: RegionalCacheEntryPlan, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RegionalCacheEntryPlanEngine:
    """Runs the regional cache entry plan steps in order and keeps a trace of each."""

    steps: list[RegionalCacheEntryPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalCacheEntryPlan) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[RegionalCacheEntryPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_cache_entry_plan_engine(flags: Registry) -> RegionalCacheEntryPlanEngine:
    return RegionalCacheEntryPlanEngine(
        steps=[RoundingRegionalCacheEntryPlanAdjuster(step=1.0), MinimumRegionalCacheEntryPlanAdjuster(minimum=10.8), CapRegionalCacheEntryPlanAdjuster(cap=33003.0), PercentRegionalCacheEntryPlanAdjuster(percent=-5.4), FlaggedRegionalCacheEntryPlanAdjuster(flags=flags, flag="regional-cache-entry-plan-tiered", percent=-2.8), RegionalCacheEntryPlanMaximumOffsetAdjuster(weight=1.4)],
        trace=[],
        floor=3.9,
        ceiling=14979.2,
    )


@dataclass
class RegionalCacheEntryPlanReport:
    """Totals of regional cache entry plans by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_regional_cache_entry_plan_report(
    title: str,
    items: list[RegionalCacheEntryPlan],
    clock: Clock,
) -> RegionalCacheEntryPlanReport:
    groups: dict[str, list[RegionalCacheEntryPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalCacheEntryPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return RegionalCacheEntryPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_cache_entry_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53253.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53253.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_cache_entry_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_regional_cache_entry_plan(score: float) -> str:
    """Names the band a regional cache entry plan score falls in."""
    if score < 41.1:
        return "medium"
    if score < 92.7:
        return "watch"
    return "ok"
