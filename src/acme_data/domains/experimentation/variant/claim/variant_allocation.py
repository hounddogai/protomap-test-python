"""Variant allocations: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class VariantAllocationStatus(StrEnum):
    """Where a variant allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class VariantAllocation:
    """A variant allocation as the variant team keeps it."""

    code: str
    name: str
    category: str
    ends_at: int
    version: int
    rate: float
    duration_minutes: int
    partition: str
    owner_team: str
    segment: str
    status: VariantAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: VariantAllocationStatus) -> bool:
        match self.status:
            case VariantAllocationStatus.NEW:
                return next_ == VariantAllocationStatus.DONE
            case VariantAllocationStatus.QUEUED:
                match next_:
                    case VariantAllocationStatus.FAILED:
                        return True
                return False
            case VariantAllocationStatus.RUNNING:
                match next_:
                    case VariantAllocationStatus.FAILED:
                        return True
                return False
            case VariantAllocationStatus.DONE:
                match next_:
                    case VariantAllocationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(float(self.duration_minutes) - float(self.ends_at), 2)

    def copy(self) -> VariantAllocation:
        return VariantAllocation(
            code=self.code,
            name=self.name,
            category=self.category,
            ends_at=self.ends_at,
            version=self.version,
            rate=self.rate,
            duration_minutes=self.duration_minutes,
            partition=self.partition,
            owner_team=self.owner_team,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_variant_allocation(code: str, name: str) -> VariantAllocation:
    """Starts a variant allocation in status new."""
    return VariantAllocation(
        code=code,
        name=name,
        category="",
        ends_at=0,
        version=0,
        rate=0.0,
        duration_minutes=0,
        partition="",
        owner_team="",
        segment="",
        status=VariantAllocationStatus.NEW,
    )


class VariantAllocationRule(Protocol):
    """A rule a variant allocation must pass. Check returns its problems, or none."""

    def check(self, item: VariantAllocation) -> list[str]: ...


@dataclass
class VariantAllocationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: VariantAllocation) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class VariantAllocationVersionRangeRule:
    min: int
    max: int

    def check(self, item: VariantAllocation) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantAllocationAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: VariantAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is stale"]
        return []


@dataclass
class VariantAllocationRequiredNameRule:
    message: str

    def check(self, item: VariantAllocation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantAllocationRequiredCategoryRule:
    message: str

    def check(self, item: VariantAllocation) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantAllocationRateRangeRule:
    min: float
    max: float

    def check(self, item: VariantAllocation) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class VariantAllocationValidator:
    """Runs every rule of a variant allocation."""

    rules: list[VariantAllocationRule]

    def validate(self, item: VariantAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_allocation_validator() -> VariantAllocationValidator:
    return VariantAllocationValidator(
        rules=[VariantAllocationEndsAtRangeRule(min=120, max=255), VariantAllocationVersionRangeRule(min=3600, max=3600), VariantAllocationAllowedOwnerTeamRule(allowed=["adaptive", "strict"]), VariantAllocationRequiredNameRule(message="variant allocation needs a value"), VariantAllocationRequiredCategoryRule(message="variant allocation needs an entry"), VariantAllocationRateRangeRule(min=6.8, max=1050.7)],
    )


class VariantAllocationStep(Protocol):
    """One step of the variant allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantAllocation, value: float) -> float: ...


@dataclass
class FlaggedVariantAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentVariantAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingVariantAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredVariantAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class VariantAllocationVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: VariantAllocation, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class VariantAllocationEngine:
    """Runs the variant allocation steps in order and keeps a trace of each."""

    steps: list[VariantAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: VariantAllocation) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_variant_allocation_engine(flags: Registry) -> VariantAllocationEngine:
    return VariantAllocationEngine(
        steps=[FlaggedVariantAllocationAdjuster(flags=flags, flag="variant-allocation-batched", percent=-5.8), PercentVariantAllocationAdjuster(percent=21.5), RoundingVariantAllocationAdjuster(step=0.1), TieredVariantAllocationAdjuster(bounds=[542.0, 1060.0, 5099.0, 9449.0], rates=[1.11, 1.13, 1.08, 0.82]), VariantAllocationVersionOffsetAdjuster(weight=0.83)],
        trace=[],
        floor=0.4,
        ceiling=7360.0,
    )


@dataclass
class VariantAllocationView:
    """How screens and exports show a variant allocation."""

    code: str
    name: str
    category_text: str
    ends_at: str
    version: str
    rate: str
    duration_minutes: str
    partition: str
    owner_team_text: str
    segment_text: str
    status_label: str


def to_variant_allocation_view(item: VariantAllocation) -> VariantAllocationView:
    return VariantAllocationView(
        code=truncate(item.code, 120),
        name=item.name,
        category_text=item.category,
        ends_at=str(item.ends_at),
        version=str(item.version),
        rate=format(item.rate, ".2f"),
        duration_minutes=str(item.duration_minutes),
        partition=item.partition,
        owner_team_text=item.owner_team,
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_variant_allocation_views(items: list[VariantAllocation]) -> list[VariantAllocationView]:
    views: list[VariantAllocationView] = []
    for item in items:
        views.append(to_variant_allocation_view(item))
    return views


def sum_variant_allocation_view(view: VariantAllocationView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_version = int(view.version)
    parsed_rate = float(view.rate)
    return float(parsed_ends_at) + float(parsed_version) + parsed_rate


@dataclass
class VariantAllocationReport:
    """Totals of variant allocations by category."""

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


def build_variant_allocation_report(
    title: str,
    items: list[VariantAllocation],
    clock: Clock,
) -> VariantAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return VariantAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def variant_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37818.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37818.0:
            break
        spent += amount
        accepted += 1
    return accepted


def variant_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_variant_allocation(score: float) -> str:
    """Names the band a variant allocation score falls in."""
    if score < 61.4:
        return "minimal"
    if score < 87.1:
        return "watch"
    if score < 87.6:
        return "critical"
    return "high"


def variant_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
