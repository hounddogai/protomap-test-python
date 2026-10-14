"""Primary certification thresholds: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryCertificationThresholdStatus(StrEnum):
    """Where a primary certification threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryCertificationThreshold:
    """A primary certification threshold as the certification team keeps it."""

    code: str
    name: str
    visible: bool
    contact_email: str
    currency: str
    column: str
    checksum: str
    ceiling: float
    country: str
    score: float
    status: PrimaryCertificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCertificationThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCertificationThresholdStatus) -> bool:
        match self.status:
            case PrimaryCertificationThresholdStatus.PLANNED:
                return next_ == PrimaryCertificationThresholdStatus.IN_PROGRESS
            case PrimaryCertificationThresholdStatus.SCHEDULED:
                return next_ == PrimaryCertificationThresholdStatus.CANCELLED
            case PrimaryCertificationThresholdStatus.IN_PROGRESS:
                return next_ == PrimaryCertificationThresholdStatus.CANCELLED
            case PrimaryCertificationThresholdStatus.COMPLETED:
                match next_:
                    case PrimaryCertificationThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCertificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary certification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(self.ceiling * self.score, 2)

    def copy(self) -> PrimaryCertificationThreshold:
        return PrimaryCertificationThreshold(
            code=self.code,
            name=self.name,
            visible=self.visible,
            contact_email=self.contact_email,
            currency=self.currency,
            column=self.column,
            checksum=self.checksum,
            ceiling=self.ceiling,
            country=self.country,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_certification_threshold(code: str, name: str) -> PrimaryCertificationThreshold:
    """Starts a primary certification threshold in status planned."""
    return PrimaryCertificationThreshold(
        code=code,
        name=name,
        visible=False,
        contact_email="",
        currency="",
        column="",
        checksum="",
        ceiling=0.0,
        country="",
        score=0.0,
        status=PrimaryCertificationThresholdStatus.PLANNED,
    )


class PrimaryCertificationThresholdRule(Protocol):
    """A rule a primary certification threshold must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCertificationThreshold) -> list[str]: ...


@dataclass
class PrimaryCertificationThresholdRequiredContactEmailRule:
    message: str

    def check(self, item: PrimaryCertificationThreshold) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationThresholdRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCertificationThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationThresholdCurrencyLengthRule:
    max_length: int

    def check(self, item: PrimaryCertificationThreshold) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCertificationThresholdRequiredCurrencyRule:
    message: str

    def check(self, item: PrimaryCertificationThreshold) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationThresholdValidator:
    """Runs every rule of a primary certification threshold."""

    rules: list[PrimaryCertificationThresholdRule]

    def validate(self, item: PrimaryCertificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCertificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCertificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_certification_threshold_validator() -> PrimaryCertificationThresholdValidator:
    return PrimaryCertificationThresholdValidator(
        rules=[PrimaryCertificationThresholdRequiredContactEmailRule(message="primary certification threshold needs an entry"), PrimaryCertificationThresholdRequiredCodeRule(message="primary certification threshold needs this field"), PrimaryCertificationThresholdCurrencyLengthRule(max_length=120), PrimaryCertificationThresholdRequiredCurrencyRule(message="primary certification threshold needs a value")],
    )


class PrimaryCertificationThresholdFactor(Protocol):
    """One step of the primary certification threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCertificationThreshold, value: float) -> float: ...


@dataclass
class PercentPrimaryCertificationThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCertificationThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryCertificationThresholdScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PrimaryCertificationThreshold, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedPrimaryCertificationThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryCertificationThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryCertificationThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryCertificationThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryCertificationThresholdEngine:
    """Runs the primary certification threshold steps in order and keeps a trace of each."""

    steps: list[PrimaryCertificationThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryCertificationThreshold) -> float:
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

    def evaluate_all(self, items: list[PrimaryCertificationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_certification_threshold_engine(flags: Registry) -> PrimaryCertificationThresholdEngine:
    return PrimaryCertificationThresholdEngine(
        steps=[PercentPrimaryCertificationThresholdAdjuster(percent=19.5), PrimaryCertificationThresholdScoreOffsetAdjuster(weight=0.76), FlaggedPrimaryCertificationThresholdAdjuster(flags=flags, flag="primary-certification-threshold-global", percent=6.2), MinimumPrimaryCertificationThresholdAdjuster(minimum=17.5)],
        trace=[],
        floor=0.8,
        ceiling=40467.3,
    )


@dataclass
class PrimaryCertificationThresholdReport:
    """Totals of primary certification thresholds by country."""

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


def build_primary_certification_threshold_report(
    title: str,
    items: list[PrimaryCertificationThreshold],
    clock: Clock,
) -> PrimaryCertificationThresholdReport:
    groups: dict[str, list[PrimaryCertificationThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryCertificationThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return PrimaryCertificationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_certification_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_certification_threshold(score: float) -> str:
    """Names the band a primary certification threshold score falls in."""
    if score < 11.1:
        return "elevated"
    if score < 63.6:
        return "critical"
    return "low"


def primary_certification_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_primary_certification_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
