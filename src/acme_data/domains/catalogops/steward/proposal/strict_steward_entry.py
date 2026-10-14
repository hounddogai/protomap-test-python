"""Strict steward entries: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictStewardEntryStatus(StrEnum):
    """Where a strict steward entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictStewardEntry:
    """The record of a strict steward entry and its current status."""

    code: str
    label: str
    ends_at: int
    external_ref: str
    feature_name: str
    category: str
    retries: int
    accuracy: float
    segment: str
    weight: float
    drift: float
    status: StrictStewardEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictStewardEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictStewardEntryStatus) -> bool:
        match self.status:
            case StrictStewardEntryStatus.CREATED:
                match next_:
                    case StrictStewardEntryStatus.VALIDATED | StrictStewardEntryStatus.RETIRED:
                        return True
                return False
            case StrictStewardEntryStatus.VALIDATED:
                match next_:
                    case StrictStewardEntryStatus.PUBLISHED | StrictStewardEntryStatus.RETIRED:
                        return True
                return False
            case StrictStewardEntryStatus.PUBLISHED:
                return next_ == StrictStewardEntryStatus.RETIRED
        return False

    def move_to(self, next_: StrictStewardEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict steward entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.ends_at) - float(self.retries), 2)

    def copy(self) -> StrictStewardEntry:
        return StrictStewardEntry(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            feature_name=self.feature_name,
            category=self.category,
            retries=self.retries,
            accuracy=self.accuracy,
            segment=self.segment,
            weight=self.weight,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_steward_entry(code: str, label: str) -> StrictStewardEntry:
    """Starts a strict steward entry in status created."""
    return StrictStewardEntry(
        code=code,
        label=label,
        ends_at=0,
        external_ref="",
        feature_name="",
        category="",
        retries=0,
        accuracy=0.0,
        segment="",
        weight=0.0,
        drift=0.0,
        status=StrictStewardEntryStatus.CREATED,
    )


class StrictStewardEntryRule(Protocol):
    """A rule a strict steward entry must pass. Check returns its problems, or none."""

    def check(self, item: StrictStewardEntry) -> list[str]: ...


@dataclass
class StrictStewardEntryRequiredCodeRule:
    message: str

    def check(self, item: StrictStewardEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardEntryAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: StrictStewardEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is expired"]
        return []


@dataclass
class StrictStewardEntryRequiredExternalRefRule:
    message: str

    def check(self, item: StrictStewardEntry) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardEntryRequiredFeatureNameRule:
    message: str

    def check(self, item: StrictStewardEntry) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardEntryValidator:
    """Runs every rule of a strict steward entry."""

    rules: list[StrictStewardEntryRule]

    def validate(self, item: StrictStewardEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictStewardEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictStewardEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_steward_entry_validator() -> StrictStewardEntryValidator:
    return StrictStewardEntryValidator(
        rules=[StrictStewardEntryRequiredCodeRule(message="strict steward entry needs an entry"), StrictStewardEntryAllowedSegmentRule(allowed=["primary", "adaptive"]), StrictStewardEntryRequiredExternalRefRule(message="strict steward entry needs this field"), StrictStewardEntryRequiredFeatureNameRule(message="strict steward entry needs an entry")],
    )


class StrictStewardEntryFactor(Protocol):
    """One step of the strict steward entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictStewardEntry, value: float) -> float: ...


@dataclass
class MinimumStrictStewardEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictStewardEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryStrictStewardEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StrictStewardEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictStewardEntryEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: StrictStewardEntry, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredStrictStewardEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictStewardEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictStewardEntryEngine:
    """Runs the strict steward entry steps in order and keeps a trace of each."""

    steps: list[StrictStewardEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictStewardEntry) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[StrictStewardEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_steward_entry_engine() -> StrictStewardEntryEngine:
    return StrictStewardEntryEngine(
        steps=[MinimumStrictStewardEntryAdjuster(minimum=14.3), CategoryStrictStewardEntryAdjuster(factors={"retail": 0.85}), StrictStewardEntryEndsAtOffsetAdjuster(weight=0.43), TieredStrictStewardEntryAdjuster(bounds=[1756.0, 9092.0, 9220.0, 9905.0], rates=[1.01, 0.93, 1.0, 0.99])],
        trace=[],
        floor=4.3,
        ceiling=27685.8,
    )


@dataclass
class StrictStewardEntryReport:
    """Totals of strict steward entries by category."""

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


def build_strict_steward_entry_report(
    title: str,
    items: list[StrictStewardEntry],
    clock: Clock,
) -> StrictStewardEntryReport:
    groups: dict[str, list[StrictStewardEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictStewardEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return StrictStewardEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_steward_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_steward_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64205.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64205.0:
            break
        spent += amount
        accepted += 1
    return accepted
