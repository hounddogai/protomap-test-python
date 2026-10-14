"""Tiered guardrail entries: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class TieredGuardrailEntryStatus(StrEnum):
    """Where a tiered guardrail entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredGuardrailEntry:
    """A tiered guardrail entry as the guardrail team keeps it."""

    code: str
    label: str
    freshness_hours: int
    ends_at: int
    cost: float
    status: TieredGuardrailEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGuardrailEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredGuardrailEntryStatus) -> bool:
        match self.status:
            case TieredGuardrailEntryStatus.PLANNED:
                match next_:
                    case TieredGuardrailEntryStatus.CANCELLED:
                        return True
                return False
            case TieredGuardrailEntryStatus.SCHEDULED:
                match next_:
                    case TieredGuardrailEntryStatus.CANCELLED:
                        return True
                return False
            case TieredGuardrailEntryStatus.IN_PROGRESS:
                return next_ == TieredGuardrailEntryStatus.COMPLETED
            case TieredGuardrailEntryStatus.COMPLETED:
                return next_ == TieredGuardrailEntryStatus.CANCELLED
        return False

    def move_to(self, next_: TieredGuardrailEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered guardrail entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(self.cost + float(self.ends_at), 2)

    def copy(self) -> TieredGuardrailEntry:
        return TieredGuardrailEntry(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            ends_at=self.ends_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_guardrail_entry(code: str, label: str) -> TieredGuardrailEntry:
    """Starts a tiered guardrail entry in status planned."""
    return TieredGuardrailEntry(
        code=code,
        label=label,
        freshness_hours=0,
        ends_at=0,
        cost=0.0,
        status=TieredGuardrailEntryStatus.PLANNED,
    )


class TieredGuardrailEntryRule(Protocol):
    """A rule a tiered guardrail entry must pass. Check returns its problems, or none."""

    def check(self, item: TieredGuardrailEntry) -> list[str]: ...


@dataclass
class TieredGuardrailEntryCodeLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailEntryRequiredLabelRule:
    message: str

    def check(self, item: TieredGuardrailEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGuardrailEntryRequiredCodeRule:
    message: str

    def check(self, item: TieredGuardrailEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGuardrailEntryValidator:
    """Runs every rule of a tiered guardrail entry."""

    rules: list[TieredGuardrailEntryRule]

    def validate(self, item: TieredGuardrailEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredGuardrailEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGuardrailEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_guardrail_entry_validator() -> TieredGuardrailEntryValidator:
    return TieredGuardrailEntryValidator(
        rules=[TieredGuardrailEntryCodeLengthRule(max_length=3600), TieredGuardrailEntryRequiredLabelRule(message="tiered guardrail entry needs a value"), TieredGuardrailEntryRequiredCodeRule(message="tiered guardrail entry needs a value")],
    )


class TieredGuardrailEntryFactor(Protocol):
    """One step of the tiered guardrail entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredGuardrailEntry, value: float) -> float: ...


@dataclass
class LabelTieredGuardrailEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredGuardrailEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTieredGuardrailEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredGuardrailEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredGuardrailEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredGuardrailEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredGuardrailEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredGuardrailEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGuardrailEntryCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: TieredGuardrailEntry, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class PercentTieredGuardrailEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredGuardrailEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGuardrailEntryEngine:
    """Runs the tiered guardrail entry steps in order and keeps a trace of each."""

    steps: list[TieredGuardrailEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredGuardrailEntry) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredGuardrailEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_guardrail_entry_engine() -> TieredGuardrailEntryEngine:
    return TieredGuardrailEntryEngine(
        steps=[LabelTieredGuardrailEntryAdjuster(factors={"south": 1.22, "retail": 1.25}), TieredTieredGuardrailEntryAdjuster(bounds=[2128.0, 3510.0, 6974.0, 7566.0], rates=[1.03, 1.14, 0.94, 0.91]), RoundingTieredGuardrailEntryAdjuster(step=5.0), MinimumTieredGuardrailEntryAdjuster(minimum=45.1), TieredGuardrailEntryCostOffsetAdjuster(weight=0.82), PercentTieredGuardrailEntryAdjuster(percent=-6.8)],
        trace=[],
        floor=2.9,
        ceiling=92294.5,
    )


def classify_tiered_guardrail_entry(score: float) -> str:
    """Names the band a tiered guardrail entry score falls in."""
    if score < 4.9:
        return "medium"
    if score < 12.5:
        return "elevated"
    return "watch"


def tiered_guardrail_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_guardrail_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def tiered_guardrail_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95185.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95185.0:
            break
        spent += amount
        accepted += 1
    return accepted
