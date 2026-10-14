"""Pending schema cycles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingSchemaCycleStatus(StrEnum):
    """Where a pending schema cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingSchemaCycle:
    """The record of a pending schema cycle and its current status."""

    code: str
    title: str
    duration_minutes: int
    currency: str
    score: float
    cost: float
    status: PendingSchemaCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSchemaCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingSchemaCycleStatus) -> bool:
        match self.status:
            case PendingSchemaCycleStatus.DRAFT:
                return next_ == PendingSchemaCycleStatus.PENDING or next_ == PendingSchemaCycleStatus.ACTIVE
            case PendingSchemaCycleStatus.PENDING:
                return next_ == PendingSchemaCycleStatus.CLOSED
            case PendingSchemaCycleStatus.ACTIVE:
                return next_ == PendingSchemaCycleStatus.SUSPENDED
            case PendingSchemaCycleStatus.SUSPENDED:
                return next_ == PendingSchemaCycleStatus.CLOSED
        return False

    def move_to(self, next_: PendingSchemaCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending schema cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending schema cycle'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.score - float(self.duration_minutes), 2)

    def copy(self) -> PendingSchemaCycle:
        return PendingSchemaCycle(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            currency=self.currency,
            score=self.score,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_schema_cycle(code: str, title: str) -> PendingSchemaCycle:
    """Starts a pending schema cycle in status draft."""
    return PendingSchemaCycle(
        code=code,
        title=title,
        duration_minutes=0,
        currency="",
        score=0.0,
        cost=0.0,
        status=PendingSchemaCycleStatus.DRAFT,
    )


class PendingSchemaCycleRule(Protocol):
    """A rule a pending schema cycle must pass. Check returns its problems, or none."""

    def check(self, item: PendingSchemaCycle) -> list[str]: ...


@dataclass
class PendingSchemaCycleCostRangeRule:
    min: float
    max: float

    def check(self, item: PendingSchemaCycle) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingSchemaCycleRequiredCurrencyRule:
    message: str

    def check(self, item: PendingSchemaCycle) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingSchemaCycleCurrencyLengthRule:
    max_length: int

    def check(self, item: PendingSchemaCycle) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSchemaCycleRequiredTitleRule:
    message: str

    def check(self, item: PendingSchemaCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingSchemaCycleTitleLengthRule:
    max_length: int

    def check(self, item: PendingSchemaCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSchemaCycleValidator:
    """Runs every rule of a pending schema cycle."""

    rules: list[PendingSchemaCycleRule]

    def validate(self, item: PendingSchemaCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingSchemaCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingSchemaCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_schema_cycle_validator() -> PendingSchemaCycleValidator:
    return PendingSchemaCycleValidator(
        rules=[PendingSchemaCycleCostRangeRule(min=6.1, max=3446.8), PendingSchemaCycleRequiredCurrencyRule(message="pending schema cycle needs a value"), PendingSchemaCycleCurrencyLengthRule(max_length=255), PendingSchemaCycleRequiredTitleRule(message="pending schema cycle needs an entry"), PendingSchemaCycleTitleLengthRule(max_length=64)],
    )


class PendingSchemaCycleFactor(Protocol):
    """One step of the pending schema cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingSchemaCycle, value: float) -> float: ...


@dataclass
class RoundingPendingSchemaCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingSchemaCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPendingSchemaCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingSchemaCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitlePendingSchemaCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingSchemaCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingSchemaCycleEngine:
    """Runs the pending schema cycle steps in order and keeps a trace of each."""

    steps: list[PendingSchemaCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingSchemaCycle) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[PendingSchemaCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_schema_cycle_engine() -> PendingSchemaCycleEngine:
    return PendingSchemaCycleEngine(
        steps=[RoundingPendingSchemaCycleAdjuster(step=1.0), MinimumPendingSchemaCycleAdjuster(minimum=20.3), TitlePendingSchemaCycleAdjuster(factors={"online": 1.04, "central": 1.02, "east": 1.21})],
        trace=[],
        floor=3.4,
        ceiling=34454.9,
    )


@dataclass
class PendingSchemaCycleView:
    """How screens and exports show a pending schema cycle."""

    code: str
    title: str
    duration_minutes_text: str
    currency_text: str
    score: str
    cost: str
    status_label: str


def to_pending_schema_cycle_view(item: PendingSchemaCycle) -> PendingSchemaCycleView:
    return PendingSchemaCycleView(
        code=item.code,
        title=item.title,
        duration_minutes_text=str(item.duration_minutes),
        currency_text=item.currency,
        score=format(item.score, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_schema_cycle_views(items: list[PendingSchemaCycle]) -> list[PendingSchemaCycleView]:
    views: list[PendingSchemaCycleView] = []
    for item in items:
        views.append(to_pending_schema_cycle_view(item))
    return views


def sum_pending_schema_cycle_view(view: PendingSchemaCycleView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_score = float(view.score)
    parsed_cost = float(view.cost)
    return float(parsed_duration_minutes) + parsed_score + parsed_cost


@dataclass
class PendingSchemaCycleReport:
    """Totals of pending schema cycles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_pending_schema_cycle_report(
    title: str,
    items: list[PendingSchemaCycle],
    clock: Clock,
) -> PendingSchemaCycleReport:
    groups: dict[str, list[PendingSchemaCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingSchemaCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return PendingSchemaCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_pending_schema_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_schema_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def pending_schema_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82041.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82041.0:
            break
        spent += amount
        accepted += 1
    return accepted
