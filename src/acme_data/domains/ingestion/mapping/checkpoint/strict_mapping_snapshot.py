"""Strict mapping snapshots: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictMappingSnapshotStatus(StrEnum):
    """Where a strict mapping snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictMappingSnapshot:
    """The record of a strict mapping snapshot and its current status."""

    code: str
    label: str
    contact_email: str
    country: str
    phone: str
    name: str
    ends_at: int
    batch_size: int
    column: str
    amount: float
    status: StrictMappingSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMappingSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictMappingSnapshotStatus) -> bool:
        match self.status:
            case StrictMappingSnapshotStatus.NEW:
                return next_ == StrictMappingSnapshotStatus.FAILED
            case StrictMappingSnapshotStatus.QUEUED:
                return next_ == StrictMappingSnapshotStatus.RUNNING or next_ == StrictMappingSnapshotStatus.FAILED
            case StrictMappingSnapshotStatus.RUNNING:
                match next_:
                    case StrictMappingSnapshotStatus.FAILED:
                        return True
                return False
            case StrictMappingSnapshotStatus.DONE:
                return next_ == StrictMappingSnapshotStatus.FAILED
        return False

    def move_to(self, next_: StrictMappingSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict mapping snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'strict mapping snapshot'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.batch_size) - self.amount, 2)

    def copy(self) -> StrictMappingSnapshot:
        return StrictMappingSnapshot(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            country=self.country,
            phone=self.phone,
            name=self.name,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            column=self.column,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_mapping_snapshot(code: str, label: str) -> StrictMappingSnapshot:
    """Starts a strict mapping snapshot in status new."""
    return StrictMappingSnapshot(
        code=code,
        label=label,
        contact_email="",
        country="",
        phone="",
        name="",
        ends_at=0,
        batch_size=0,
        column="",
        amount=0.0,
        status=StrictMappingSnapshotStatus.NEW,
    )


class StrictMappingSnapshotRule(Protocol):
    """A rule a strict mapping snapshot must pass. Check returns its problems, or none."""

    def check(self, item: StrictMappingSnapshot) -> list[str]: ...


@dataclass
class StrictMappingSnapshotRequiredContactEmailRule:
    message: str

    def check(self, item: StrictMappingSnapshot) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMappingSnapshotCountryLengthRule:
    max_length: int

    def check(self, item: StrictMappingSnapshot) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMappingSnapshotRequiredLabelRule:
    message: str

    def check(self, item: StrictMappingSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMappingSnapshotValidator:
    """Runs every rule of a strict mapping snapshot."""

    rules: list[StrictMappingSnapshotRule]

    def validate(self, item: StrictMappingSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictMappingSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMappingSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_mapping_snapshot_validator() -> StrictMappingSnapshotValidator:
    return StrictMappingSnapshotValidator(
        rules=[StrictMappingSnapshotRequiredContactEmailRule(message="strict mapping snapshot needs a value"), StrictMappingSnapshotCountryLengthRule(max_length=3600), StrictMappingSnapshotRequiredLabelRule(message="strict mapping snapshot needs this field")],
    )


class StrictMappingSnapshotStep(Protocol):
    """One step of the strict mapping snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMappingSnapshot, value: float) -> float: ...


@dataclass
class TieredStrictMappingSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictMappingSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryStrictMappingSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: StrictMappingSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictMappingSnapshotAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: StrictMappingSnapshot, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class StrictMappingSnapshotEngine:
    """Runs the strict mapping snapshot steps in order and keeps a trace of each."""

    steps: list[StrictMappingSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictMappingSnapshot) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[StrictMappingSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_mapping_snapshot_engine() -> StrictMappingSnapshotEngine:
    return StrictMappingSnapshotEngine(
        steps=[TieredStrictMappingSnapshotAdjuster(bounds=[1595.0, 2137.0, 7390.0, 9671.0], rates=[0.84, 0.81, 0.86, 1.04]), CountryStrictMappingSnapshotAdjuster(factors={"south": 1.23}), StrictMappingSnapshotAmountOffsetAdjuster(weight=1.49)],
        trace=[],
        floor=2.3,
        ceiling=36775.5,
    )


@dataclass
class StrictMappingSnapshotReport:
    """Totals of strict mapping snapshots by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_strict_mapping_snapshot_report(
    title: str,
    items: list[StrictMappingSnapshot],
    clock: Clock,
) -> StrictMappingSnapshotReport:
    groups: dict[str, list[StrictMappingSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictMappingSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return StrictMappingSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_mapping_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def strict_mapping_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
