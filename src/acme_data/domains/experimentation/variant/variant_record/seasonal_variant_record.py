"""Seasonal variant records: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.targets.legacy_metric_preference import (
    normalize_legacy_metric_preference_code,
)
from acme_data.domains.experimentation.metric.targets.metric_entry import MetricEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalVariantRecordStatus(StrEnum):
    """Where a seasonal variant record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalVariantRecord:
    """A seasonal variant record as the variant team keeps it."""

    code: str
    name: str
    quantity: int
    pinned: bool
    amount: float
    weight: float
    duration_minutes: int
    discount: float
    model_id: str
    cost: float
    source: str
    status: SeasonalVariantRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalVariantRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalVariantRecordStatus) -> bool:
        match self.status:
            case SeasonalVariantRecordStatus.DRAFT:
                return next_ == SeasonalVariantRecordStatus.PENDING
            case SeasonalVariantRecordStatus.PENDING:
                match next_:
                    case SeasonalVariantRecordStatus.ACTIVE:
                        return True
                return False
            case SeasonalVariantRecordStatus.ACTIVE:
                return next_ == SeasonalVariantRecordStatus.CLOSED
            case SeasonalVariantRecordStatus.SUSPENDED:
                return next_ == SeasonalVariantRecordStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalVariantRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal variant record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal variant record'} {self.code}"

    def effective_value(self) -> float:
        return round(self.cost * self.weight, 2)

    def copy(self) -> SeasonalVariantRecord:
        return SeasonalVariantRecord(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            pinned=self.pinned,
            amount=self.amount,
            weight=self.weight,
            duration_minutes=self.duration_minutes,
            discount=self.discount,
            model_id=self.model_id,
            cost=self.cost,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_variant_record(code: str, name: str) -> SeasonalVariantRecord:
    """Starts a seasonal variant record in status draft."""
    return SeasonalVariantRecord(
        code=code,
        name=name,
        quantity=0,
        pinned=False,
        amount=0.0,
        weight=0.0,
        duration_minutes=0,
        discount=0.0,
        model_id="",
        cost=0.0,
        source="",
        status=SeasonalVariantRecordStatus.DRAFT,
    )


class SeasonalVariantRecordRule(Protocol):
    """A rule a seasonal variant record must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalVariantRecord) -> list[str]: ...


@dataclass
class SeasonalVariantRecordDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalVariantRecord) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalVariantRecordRequiredCodeRule:
    message: str

    def check(self, item: SeasonalVariantRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalVariantRecordRequiredNameRule:
    message: str

    def check(self, item: SeasonalVariantRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalVariantRecordSourceLengthRule:
    max_length: int

    def check(self, item: SeasonalVariantRecord) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalVariantRecordValidator:
    """Runs every rule of a seasonal variant record."""

    rules: list[SeasonalVariantRecordRule]

    def validate(self, item: SeasonalVariantRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalVariantRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalVariantRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_variant_record_validator() -> SeasonalVariantRecordValidator:
    return SeasonalVariantRecordValidator(
        rules=[SeasonalVariantRecordDurationMinutesRangeRule(min=120, max=255), SeasonalVariantRecordRequiredCodeRule(message="seasonal variant record needs a value"), SeasonalVariantRecordRequiredNameRule(message="seasonal variant record needs an entry"), SeasonalVariantRecordSourceLengthRule(max_length=120)],
    )


class SeasonalVariantRecordStep(Protocol):
    """One step of the seasonal variant record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalVariantRecord, value: float) -> float: ...


@dataclass
class SourceSeasonalVariantRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SeasonalVariantRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalVariantRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalVariantRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalVariantRecordQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: SeasonalVariantRecord, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredSeasonalVariantRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalVariantRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalVariantRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalVariantRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalVariantRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalVariantRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalVariantRecordEngine:
    """Runs the seasonal variant record steps in order and keeps a trace of each."""

    steps: list[SeasonalVariantRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalVariantRecord) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[SeasonalVariantRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_variant_record_engine() -> SeasonalVariantRecordEngine:
    return SeasonalVariantRecordEngine(
        steps=[SourceSeasonalVariantRecordAdjuster(factors={"east": 0.73}), CapSeasonalVariantRecordAdjuster(cap=9085.0), SeasonalVariantRecordQuantityOffsetAdjuster(weight=0.32), TieredSeasonalVariantRecordAdjuster(bounds=[7259.0, 7703.0, 9715.0], rates=[0.9, 1.17, 1.05]), PercentSeasonalVariantRecordAdjuster(percent=19.9), RoundingSeasonalVariantRecordAdjuster(step=0.5)],
        trace=[],
        floor=0.3,
        ceiling=8852.7,
    )


@dataclass
class SeasonalVariantRecordReport:
    """Totals of seasonal variant records by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_seasonal_variant_record_report(
    title: str,
    items: list[SeasonalVariantRecord],
    clock: Clock,
) -> SeasonalVariantRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalVariantRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_seasonal_variant_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-variant-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_variant_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_seasonal_variant_record(score: float) -> str:
    """Names the band a seasonal variant record score falls in."""
    if score < 65.5:
        return "elevated"
    if score < 90.5:
        return "watch"
    return "ok"


def seasonal_variant_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_metric_entries_for_record(items: list[MetricEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_variant_records_from_entry(items: list[MetricEntry]) -> list[SeasonalVariantRecord]:
    out: list[SeasonalVariantRecord] = []
    for item in items:
        derived = new_seasonal_variant_record(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_seasonal_variant_record(item: SeasonalVariantRecord) -> str:
    return normalize_legacy_metric_preference_code(item.code)
