"""Seasonal backfill cycles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalBackfillCycleStatus(StrEnum):
    """Where a seasonal backfill cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalBackfillCycle:
    """A seasonal backfill cycle. Its code is unique within a tenant."""

    code: str
    label: str
    sample_rate: float
    batch_size: int
    duration_minutes: int
    currency: str
    status: SeasonalBackfillCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBackfillCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalBackfillCycleStatus) -> bool:
        match self.status:
            case SeasonalBackfillCycleStatus.PLANNED:
                return next_ == SeasonalBackfillCycleStatus.SCHEDULED or next_ == SeasonalBackfillCycleStatus.IN_PROGRESS
            case SeasonalBackfillCycleStatus.SCHEDULED:
                match next_:
                    case SeasonalBackfillCycleStatus.COMPLETED:
                        return True
                return False
            case SeasonalBackfillCycleStatus.IN_PROGRESS:
                match next_:
                    case SeasonalBackfillCycleStatus.COMPLETED | SeasonalBackfillCycleStatus.CANCELLED:
                        return True
                return False
            case SeasonalBackfillCycleStatus.COMPLETED:
                match next_:
                    case SeasonalBackfillCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalBackfillCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal backfill cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(self.sample_rate * float(self.batch_size), 2)

    def copy(self) -> SeasonalBackfillCycle:
        return SeasonalBackfillCycle(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            duration_minutes=self.duration_minutes,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_backfill_cycle(code: str, label: str) -> SeasonalBackfillCycle:
    """Starts a seasonal backfill cycle in status planned."""
    return SeasonalBackfillCycle(
        code=code,
        label=label,
        sample_rate=0.0,
        batch_size=0,
        duration_minutes=0,
        currency="",
        status=SeasonalBackfillCycleStatus.PLANNED,
    )


class SeasonalBackfillCycleRule(Protocol):
    """A rule a seasonal backfill cycle must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalBackfillCycle) -> list[str]: ...


@dataclass
class SeasonalBackfillCycleRequiredLabelRule:
    message: str

    def check(self, item: SeasonalBackfillCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBackfillCycleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalBackfillCycle) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class SeasonalBackfillCycleRequiredCodeRule:
    message: str

    def check(self, item: SeasonalBackfillCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBackfillCycleBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalBackfillCycle) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalBackfillCycleCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalBackfillCycle) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalBackfillCycleValidator:
    """Runs every rule of a seasonal backfill cycle."""

    rules: list[SeasonalBackfillCycleRule]

    def validate(self, item: SeasonalBackfillCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalBackfillCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalBackfillCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_backfill_cycle_validator() -> SeasonalBackfillCycleValidator:
    return SeasonalBackfillCycleValidator(
        rules=[SeasonalBackfillCycleRequiredLabelRule(message="seasonal backfill cycle needs this field"), SeasonalBackfillCycleSampleRateRangeRule(min=7.1, max=1699.5), SeasonalBackfillCycleRequiredCodeRule(message="seasonal backfill cycle needs this field"), SeasonalBackfillCycleBatchSizeRangeRule(min=120, max=86400), SeasonalBackfillCycleCurrencyLengthRule(max_length=80)],
    )


class SeasonalBackfillCycleStep(Protocol):
    """One step of the seasonal backfill cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalBackfillCycle, value: float) -> float: ...


@dataclass
class SeasonalBackfillCycleBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: SeasonalBackfillCycle, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CapSeasonalBackfillCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalBackfillCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalBackfillCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalBackfillCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalBackfillCycleEngine:
    """Runs the seasonal backfill cycle steps in order and keeps a trace of each."""

    steps: list[SeasonalBackfillCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalBackfillCycle) -> float:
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

    def evaluate_all(self, items: list[SeasonalBackfillCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_backfill_cycle_engine() -> SeasonalBackfillCycleEngine:
    return SeasonalBackfillCycleEngine(
        steps=[SeasonalBackfillCycleBatchSizeOffsetAdjuster(weight=1.33), CapSeasonalBackfillCycleAdjuster(cap=45825.0), PercentSeasonalBackfillCycleAdjuster(percent=-8.3)],
        trace=[],
        floor=4.7,
        ceiling=86386.6,
    )


def merge_seasonal_backfill_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_seasonal_backfill_cycle_code(code: str) -> str:
    """Puts a seasonal backfill cycle code in its canonical SBC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SBC-"):
        return clean
    return f"SBC-{clean.replace(' ', '-')}"


def probe_seasonal_backfill_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-backfill-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
