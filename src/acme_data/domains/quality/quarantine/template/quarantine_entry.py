"""Quarantine entries: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QuarantineEntryStatus(StrEnum):
    """Where a quarantine entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineEntry:
    """The record of a quarantine entry and its current status."""

    code: str
    name: str
    quantity: int
    external_ref: str
    locale: str
    null_ratio: float
    starts_at: int
    status: QuarantineEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineEntryStatus) -> bool:
        match self.status:
            case QuarantineEntryStatus.PLANNED:
                return next_ == QuarantineEntryStatus.IN_PROGRESS or next_ == QuarantineEntryStatus.CANCELLED
            case QuarantineEntryStatus.SCHEDULED:
                return next_ == QuarantineEntryStatus.IN_PROGRESS or next_ == QuarantineEntryStatus.CANCELLED
            case QuarantineEntryStatus.IN_PROGRESS:
                return next_ == QuarantineEntryStatus.COMPLETED
            case QuarantineEntryStatus.COMPLETED:
                match next_:
                    case QuarantineEntryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.starts_at) * self.null_ratio, 2)

    def copy(self) -> QuarantineEntry:
        return QuarantineEntry(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            external_ref=self.external_ref,
            locale=self.locale,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_quarantine_entry(code: str, name: str) -> QuarantineEntry:
    """Starts a quarantine entry in status planned."""
    return QuarantineEntry(
        code=code,
        name=name,
        quantity=0,
        external_ref="",
        locale="",
        null_ratio=0.0,
        starts_at=0,
        status=QuarantineEntryStatus.PLANNED,
    )


class QuarantineEntryRule(Protocol):
    """A rule a quarantine entry must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineEntry) -> list[str]: ...


@dataclass
class QuarantineEntryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineEntry) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineEntryNameLengthRule:
    max_length: int

    def check(self, item: QuarantineEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineEntryRequiredLocaleRule:
    message: str

    def check(self, item: QuarantineEntry) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineEntryRequiredExternalRefRule:
    message: str

    def check(self, item: QuarantineEntry) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineEntryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineEntry) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineEntryRequiredNameRule:
    message: str

    def check(self, item: QuarantineEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineEntryValidator:
    """Runs every rule of a quarantine entry."""

    rules: list[QuarantineEntryRule]

    def validate(self, item: QuarantineEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_entry_validator() -> QuarantineEntryValidator:
    return QuarantineEntryValidator(
        rules=[QuarantineEntryQuantityRangeRule(min=64, max=3600), QuarantineEntryNameLengthRule(max_length=3600), QuarantineEntryRequiredLocaleRule(message="quarantine entry needs this field"), QuarantineEntryRequiredExternalRefRule(message="quarantine entry needs a value"), QuarantineEntryStartsAtRangeRule(min=32, max=255), QuarantineEntryRequiredNameRule(message="quarantine entry needs this field")],
    )


class QuarantineEntryStep(Protocol):
    """One step of the quarantine entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineEntry, value: float) -> float: ...


@dataclass
class RoundingQuarantineEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleQuarantineEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: QuarantineEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumQuarantineEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QuarantineEntryEngine:
    """Runs the quarantine entry steps in order and keeps a trace of each."""

    steps: list[QuarantineEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineEntry) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[QuarantineEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_entry_engine() -> QuarantineEntryEngine:
    return QuarantineEntryEngine(
        steps=[RoundingQuarantineEntryAdjuster(step=0.25), LocaleQuarantineEntryAdjuster(factors={"central": 1.15, "retail": 0.85}), MinimumQuarantineEntryAdjuster(minimum=29.5)],
        trace=[],
        floor=1.6,
        ceiling=14533.1,
    )


@dataclass
class QuarantineEntryView:
    """How screens and exports show a quarantine entry."""

    code_text: str
    name: str
    quantity: str
    external_ref_text: str
    locale_text: str
    null_ratio: str
    starts_at: str
    status_label: str


def to_quarantine_entry_view(item: QuarantineEntry) -> QuarantineEntryView:
    return QuarantineEntryView(
        code_text=item.code,
        name=item.name,
        quantity=str(item.quantity),
        external_ref_text=truncate(item.external_ref, 80),
        locale_text=truncate(item.locale, 64),
        null_ratio=format(item.null_ratio, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_entry_views(items: list[QuarantineEntry]) -> list[QuarantineEntryView]:
    views: list[QuarantineEntryView] = []
    for item in items:
        views.append(to_quarantine_entry_view(item))
    return views


def sum_quarantine_entry_view(view: QuarantineEntryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_null_ratio = float(view.null_ratio)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_quantity) + parsed_null_ratio + float(parsed_starts_at)


def probe_quarantine_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def quarantine_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15415.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15415.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_quarantine_entry(score: float) -> str:
    """Names the band a quarantine entry score falls in."""
    if score < 24.3:
        return "low"
    if score < 40.4:
        return "ok"
    if score < 56.2:
        return "high"
    if score < 70.0:
        return "elevated"
    return "minimal"
