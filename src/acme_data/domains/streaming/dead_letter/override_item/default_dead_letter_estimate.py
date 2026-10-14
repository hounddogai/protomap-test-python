"""Default dead letter estimates: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultDeadLetterEstimateStatus(StrEnum):
    """Where a default dead letter estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultDeadLetterEstimate:
    """One default dead letter estimate, with what the planners need to act on it."""

    code: str
    label: str
    pinned: bool
    locale: str
    owner_team: str
    phone: str
    attributes: dict[str, str]
    duration_minutes: int
    status: DefaultDeadLetterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeadLetterEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeadLetterEstimateStatus) -> bool:
        match self.status:
            case DefaultDeadLetterEstimateStatus.REQUESTED:
                return next_ == DefaultDeadLetterEstimateStatus.GRANTED
            case DefaultDeadLetterEstimateStatus.GRANTED:
                match next_:
                    case DefaultDeadLetterEstimateStatus.REVOKED | DefaultDeadLetterEstimateStatus.EXPIRED:
                        return True
                return False
            case DefaultDeadLetterEstimateStatus.REVOKED:
                match next_:
                    case DefaultDeadLetterEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDeadLetterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dead letter estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> DefaultDeadLetterEstimate:
        return DefaultDeadLetterEstimate(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            locale=self.locale,
            owner_team=self.owner_team,
            phone=self.phone,
            attributes=self.attributes,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_dead_letter_estimate(code: str, label: str) -> DefaultDeadLetterEstimate:
    """Starts a default dead letter estimate in status requested."""
    return DefaultDeadLetterEstimate(
        code=code,
        label=label,
        pinned=False,
        locale="",
        owner_team="",
        phone="",
        attributes={},
        duration_minutes=0,
        status=DefaultDeadLetterEstimateStatus.REQUESTED,
    )


class DefaultDeadLetterEstimateRule(Protocol):
    """A rule a default dead letter estimate must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeadLetterEstimate) -> list[str]: ...


@dataclass
class DefaultDeadLetterEstimateLocaleLengthRule:
    max_length: int

    def check(self, item: DefaultDeadLetterEstimate) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeadLetterEstimateAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: DefaultDeadLetterEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is duplicated"]
        return []


@dataclass
class DefaultDeadLetterEstimateRequiredLabelRule:
    message: str

    def check(self, item: DefaultDeadLetterEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeadLetterEstimateRequiredCodeRule:
    message: str

    def check(self, item: DefaultDeadLetterEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeadLetterEstimateValidator:
    """Runs every rule of a default dead letter estimate."""

    rules: list[DefaultDeadLetterEstimateRule]

    def validate(self, item: DefaultDeadLetterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultDeadLetterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeadLetterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dead_letter_estimate_validator() -> DefaultDeadLetterEstimateValidator:
    return DefaultDeadLetterEstimateValidator(
        rules=[DefaultDeadLetterEstimateLocaleLengthRule(max_length=1000), DefaultDeadLetterEstimateAllowedPhoneRule(allowed=["rolling"]), DefaultDeadLetterEstimateRequiredLabelRule(message="default dead letter estimate needs this field"), DefaultDeadLetterEstimateRequiredCodeRule(message="default dead letter estimate needs an entry")],
    )


class DefaultDeadLetterEstimateStep(Protocol):
    """One step of the default dead letter estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDeadLetterEstimate, value: float) -> float: ...


@dataclass
class DefaultDeadLetterEstimateDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: DefaultDeadLetterEstimate, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class RoundingDefaultDeadLetterEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultDeadLetterEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultDeadLetterEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultDeadLetterEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultDeadLetterEstimateEngine:
    """Runs the default dead letter estimate steps in order and keeps a trace of each."""

    steps: list[DefaultDeadLetterEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultDeadLetterEstimate) -> float:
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

    def evaluate_all(self, items: list[DefaultDeadLetterEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_dead_letter_estimate_engine() -> DefaultDeadLetterEstimateEngine:
    return DefaultDeadLetterEstimateEngine(
        steps=[DefaultDeadLetterEstimateDurationMinutesOffsetAdjuster(weight=1.24), RoundingDefaultDeadLetterEstimateAdjuster(step=1.0), PercentDefaultDeadLetterEstimateAdjuster(percent=8.3)],
        trace=[],
        floor=4.4,
        ceiling=61971.4,
    )


@dataclass
class DefaultDeadLetterEstimateReport:
    """Totals of default dead letter estimates by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_default_dead_letter_estimate_report(
    title: str,
    items: list[DefaultDeadLetterEstimate],
    clock: Clock,
) -> DefaultDeadLetterEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultDeadLetterEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_dead_letter_estimate_code(code: str) -> str:
    """Puts a default dead letter estimate code in its canonical DDLE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DDLE-"):
        return clean
    return f"DDLE-{clean.replace(' ', '-')}"


def merge_default_dead_letter_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_dead_letter_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37180.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37180.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_dead_letter_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
