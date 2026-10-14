"""Strict budget snapshots: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StrictBudgetSnapshotStatus(StrEnum):
    """Where a strict budget snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictBudgetSnapshot:
    """The record of a strict budget snapshot and its current status."""

    code: str
    name: str
    limit: int
    summary: str
    priority: int
    timezone: str
    window_days: int
    watermark: int
    row_count: int
    status: StrictBudgetSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictBudgetSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictBudgetSnapshotStatus) -> bool:
        match self.status:
            case StrictBudgetSnapshotStatus.CREATED:
                match next_:
                    case StrictBudgetSnapshotStatus.RETIRED:
                        return True
                return False
            case StrictBudgetSnapshotStatus.VALIDATED:
                return next_ == StrictBudgetSnapshotStatus.RETIRED
            case StrictBudgetSnapshotStatus.PUBLISHED:
                return next_ == StrictBudgetSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: StrictBudgetSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict budget snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict budget snapshot'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.watermark) + float(self.limit), 2)

    def copy(self) -> StrictBudgetSnapshot:
        return StrictBudgetSnapshot(
            code=self.code,
            name=self.name,
            limit=self.limit,
            summary=self.summary,
            priority=self.priority,
            timezone=self.timezone,
            window_days=self.window_days,
            watermark=self.watermark,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_budget_snapshot(code: str, name: str) -> StrictBudgetSnapshot:
    """Starts a strict budget snapshot in status created."""
    return StrictBudgetSnapshot(
        code=code,
        name=name,
        limit=0,
        summary="",
        priority=0,
        timezone="",
        window_days=0,
        watermark=0,
        row_count=0,
        status=StrictBudgetSnapshotStatus.CREATED,
    )


class StrictBudgetSnapshotRule(Protocol):
    """A rule a strict budget snapshot must pass. Check returns its problems, or none."""

    def check(self, item: StrictBudgetSnapshot) -> list[str]: ...


@dataclass
class StrictBudgetSnapshotTimezoneLengthRule:
    max_length: int

    def check(self, item: StrictBudgetSnapshot) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictBudgetSnapshotRequiredCodeRule:
    message: str

    def check(self, item: StrictBudgetSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictBudgetSnapshotRequiredNameRule:
    message: str

    def check(self, item: StrictBudgetSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictBudgetSnapshotValidator:
    """Runs every rule of a strict budget snapshot."""

    rules: list[StrictBudgetSnapshotRule]

    def validate(self, item: StrictBudgetSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictBudgetSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictBudgetSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_budget_snapshot_validator() -> StrictBudgetSnapshotValidator:
    return StrictBudgetSnapshotValidator(
        rules=[StrictBudgetSnapshotTimezoneLengthRule(max_length=255), StrictBudgetSnapshotRequiredCodeRule(message="strict budget snapshot needs a value"), StrictBudgetSnapshotRequiredNameRule(message="strict budget snapshot needs this field")],
    )


class StrictBudgetSnapshotAdjuster(Protocol):
    """One step of the strict budget snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictBudgetSnapshot, value: float) -> float: ...


@dataclass
class NameStrictBudgetSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictBudgetSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedStrictBudgetSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictBudgetSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictBudgetSnapshotWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: StrictBudgetSnapshot, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class CapStrictBudgetSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictBudgetSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStrictBudgetSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictBudgetSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStrictBudgetSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictBudgetSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictBudgetSnapshotEngine:
    """Runs the strict budget snapshot steps in order and keeps a trace of each."""

    steps: list[StrictBudgetSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictBudgetSnapshot) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[StrictBudgetSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_budget_snapshot_engine(flags: Registry) -> StrictBudgetSnapshotEngine:
    return StrictBudgetSnapshotEngine(
        steps=[NameStrictBudgetSnapshotAdjuster(factors={"west": 1.02, "online": 0.98, "central": 0.76}), FlaggedStrictBudgetSnapshotAdjuster(flags=flags, flag="strict-budget-snapshot-scheduled", percent=6.4), StrictBudgetSnapshotWindowDaysOffsetAdjuster(weight=1.43), CapStrictBudgetSnapshotAdjuster(cap=4886.0), TieredStrictBudgetSnapshotAdjuster(bounds=[703.0, 4386.0, 8299.0, 9932.0], rates=[0.84, 0.84, 0.82, 0.89]), PercentStrictBudgetSnapshotAdjuster(percent=16.8)],
        trace=[],
        floor=2.1,
        ceiling=31296.7,
    )


def strict_budget_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def strict_budget_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
