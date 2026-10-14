"""Expectation ledgers: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationLedgerStatus(StrEnum):
    """Where a expectation ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExpectationLedger:
    """A expectation ledger as the expectation team keeps it."""

    code: str
    label: str
    minimum: float
    reviewer: str
    currency: str
    status: ExpectationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationLedgerStatus) -> bool:
        match self.status:
            case ExpectationLedgerStatus.CREATED:
                return next_ == ExpectationLedgerStatus.PUBLISHED
            case ExpectationLedgerStatus.VALIDATED:
                match next_:
                    case ExpectationLedgerStatus.PUBLISHED:
                        return True
                return False
            case ExpectationLedgerStatus.PUBLISHED:
                match next_:
                    case ExpectationLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'expectation ledger'} {self.code}"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> ExpectationLedger:
        return ExpectationLedger(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            reviewer=self.reviewer,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_expectation_ledger(code: str, label: str) -> ExpectationLedger:
    """Starts a expectation ledger in status created."""
    return ExpectationLedger(
        code=code,
        label=label,
        minimum=0.0,
        reviewer="",
        currency="",
        status=ExpectationLedgerStatus.CREATED,
    )


class ExpectationLedgerRule(Protocol):
    """A rule a expectation ledger must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationLedger) -> list[str]: ...


@dataclass
class ExpectationLedgerRequiredCurrencyRule:
    message: str

    def check(self, item: ExpectationLedger) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationLedgerCurrencyLengthRule:
    max_length: int

    def check(self, item: ExpectationLedger) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationLedgerMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationLedger) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationLedgerLabelLengthRule:
    max_length: int

    def check(self, item: ExpectationLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationLedgerValidator:
    """Runs every rule of a expectation ledger."""

    rules: list[ExpectationLedgerRule]

    def validate(self, item: ExpectationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_ledger_validator() -> ExpectationLedgerValidator:
    return ExpectationLedgerValidator(
        rules=[ExpectationLedgerRequiredCurrencyRule(message="expectation ledger needs a value"), ExpectationLedgerCurrencyLengthRule(max_length=80), ExpectationLedgerMinimumRangeRule(min=6.3, max=3149.9), ExpectationLedgerLabelLengthRule(max_length=120)],
    )


class ExpectationLedgerAdjuster(Protocol):
    """One step of the expectation ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationLedger, value: float) -> float: ...


@dataclass
class MinimumExpectationLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExpectationLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExpectationLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExpectationLedgerMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: ExpectationLedger, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class RoundingExpectationLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationLedgerEngine:
    """Runs the expectation ledger steps in order and keeps a trace of each."""

    steps: list[ExpectationLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExpectationLedger) -> float:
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

    def evaluate_all(self, items: list[ExpectationLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_expectation_ledger_engine() -> ExpectationLedgerEngine:
    return ExpectationLedgerEngine(
        steps=[MinimumExpectationLedgerAdjuster(minimum=1.2), CapExpectationLedgerAdjuster(cap=44952.0), TieredExpectationLedgerAdjuster(bounds=[2745.0, 6865.0, 7748.0], rates=[1.14, 1.1, 0.87]), ExpectationLedgerMinimumOffsetAdjuster(weight=0.42), RoundingExpectationLedgerAdjuster(step=0.1)],
        trace=[],
        floor=1.5,
        ceiling=97650.1,
    )


@dataclass
class ExpectationLedgerView:
    """How screens and exports show a expectation ledger."""

    code: str
    label_text: str
    minimum: str
    reviewer: str
    currency_text: str
    status_label: str


def to_expectation_ledger_view(item: ExpectationLedger) -> ExpectationLedgerView:
    return ExpectationLedgerView(
        code=item.code,
        label_text=item.label,
        minimum=format(item.minimum, ".2f"),
        reviewer=item.reviewer,
        currency_text=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_expectation_ledger_views(items: list[ExpectationLedger]) -> list[ExpectationLedgerView]:
    views: list[ExpectationLedgerView] = []
    for item in items:
        views.append(to_expectation_ledger_view(item))
    return views


def sum_expectation_ledger_view(view: ExpectationLedgerView) -> float:
    parsed_minimum = float(view.minimum)
    return parsed_minimum


@dataclass
class ExpectationLedgerReport:
    """Totals of expectation ledgers by label."""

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


def build_expectation_ledger_report(
    title: str,
    items: list[ExpectationLedger],
    clock: Clock,
) -> ExpectationLedgerReport:
    groups: dict[str, list[ExpectationLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExpectationLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ExpectationLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def expectation_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47054.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47054.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_expectation_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_expectation_ledger(score: float) -> str:
    """Names the band a expectation ledger score falls in."""
    if score < 31.8:
        return "low"
    if score < 39.0:
        return "watch"
    return "minimal"
