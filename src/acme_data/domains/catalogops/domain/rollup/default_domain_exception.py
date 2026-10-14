"""Default domain exceptions: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultDomainExceptionStatus(StrEnum):
    """Where a default domain exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultDomainException:
    """The record of a default domain exception and its current status."""

    code: str
    label: str
    version: int
    discount: float
    batch_size: int
    window_days: int
    timezone: str
    attributes: dict[str, str]
    attempts: int
    watermark: int
    status: DefaultDomainExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDomainExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultDomainExceptionStatus) -> bool:
        match self.status:
            case DefaultDomainExceptionStatus.PROPOSED:
                return next_ == DefaultDomainExceptionStatus.REJECTED or next_ == DefaultDomainExceptionStatus.WITHDRAWN
            case DefaultDomainExceptionStatus.APPROVED:
                return next_ == DefaultDomainExceptionStatus.WITHDRAWN
            case DefaultDomainExceptionStatus.REJECTED:
                match next_:
                    case DefaultDomainExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDomainExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default domain exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.batch_size) * float(self.watermark), 2)

    def copy(self) -> DefaultDomainException:
        return DefaultDomainException(
            code=self.code,
            label=self.label,
            version=self.version,
            discount=self.discount,
            batch_size=self.batch_size,
            window_days=self.window_days,
            timezone=self.timezone,
            attributes=self.attributes,
            attempts=self.attempts,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_domain_exception(code: str, label: str) -> DefaultDomainException:
    """Starts a default domain exception in status proposed."""
    return DefaultDomainException(
        code=code,
        label=label,
        version=0,
        discount=0.0,
        batch_size=0,
        window_days=0,
        timezone="",
        attributes={},
        attempts=0,
        watermark=0,
        status=DefaultDomainExceptionStatus.PROPOSED,
    )


class DefaultDomainExceptionRule(Protocol):
    """A rule a default domain exception must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDomainException) -> list[str]: ...


@dataclass
class DefaultDomainExceptionBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: DefaultDomainException) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultDomainExceptionDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDomainException) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class DefaultDomainExceptionRequiredCodeRule:
    message: str

    def check(self, item: DefaultDomainException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDomainExceptionWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultDomainException) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DefaultDomainExceptionValidator:
    """Runs every rule of a default domain exception."""

    rules: list[DefaultDomainExceptionRule]

    def validate(self, item: DefaultDomainException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultDomainException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDomainException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_domain_exception_validator() -> DefaultDomainExceptionValidator:
    return DefaultDomainExceptionValidator(
        rules=[DefaultDomainExceptionBatchSizeRangeRule(min=16, max=120), DefaultDomainExceptionDiscountRangeRule(min=7.3, max=3003.1), DefaultDomainExceptionRequiredCodeRule(message="default domain exception needs an entry"), DefaultDomainExceptionWindowDaysRangeRule(min=120, max=255)],
    )


class DefaultDomainExceptionFactor(Protocol):
    """One step of the default domain exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDomainException, value: float) -> float: ...


@dataclass
class TieredDefaultDomainExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultDomainException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultDomainExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultDomainException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultDomainExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultDomainException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultDomainExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultDomainException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultDomainExceptionEngine:
    """Runs the default domain exception steps in order and keeps a trace of each."""

    steps: list[DefaultDomainExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultDomainException) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[DefaultDomainException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_domain_exception_engine() -> DefaultDomainExceptionEngine:
    return DefaultDomainExceptionEngine(
        steps=[TieredDefaultDomainExceptionAdjuster(bounds=[424.0, 7818.0], rates=[1.13, 0.89]), CapDefaultDomainExceptionAdjuster(cap=36024.0), PercentDefaultDomainExceptionAdjuster(percent=14.5), MinimumDefaultDomainExceptionAdjuster(minimum=1.3)],
        trace=[],
        floor=4.8,
        ceiling=71788.1,
    )


@dataclass
class DefaultDomainExceptionReport:
    """Totals of default domain exceptions by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_default_domain_exception_report(
    title: str,
    items: list[DefaultDomainException],
    clock: Clock,
) -> DefaultDomainExceptionReport:
    groups: dict[str, list[DefaultDomainException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultDomainException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return DefaultDomainExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_domain_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def default_domain_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_default_domain_exception_code(code: str) -> str:
    """Puts a default domain exception code in its canonical DDE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DDE-"):
        return clean
    return f"DDE-{clean.replace(' ', '-')}"


def default_domain_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
