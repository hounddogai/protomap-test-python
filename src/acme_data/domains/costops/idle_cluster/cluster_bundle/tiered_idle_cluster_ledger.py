"""Tiered idle cluster ledgers: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.assignment.budget_assignment import (
    BudgetAssignment,
    normalize_budget_assignment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredIdleClusterLedgerStatus(StrEnum):
    """Where a tiered idle cluster ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredIdleClusterLedger:
    """One tiered idle cluster ledger, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    reviewer: str
    tags: list[str]
    null_ratio: float
    category: str
    status: TieredIdleClusterLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredIdleClusterLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredIdleClusterLedgerStatus) -> bool:
        match self.status:
            case TieredIdleClusterLedgerStatus.PROPOSED:
                return next_ == TieredIdleClusterLedgerStatus.APPROVED
            case TieredIdleClusterLedgerStatus.APPROVED:
                match next_:
                    case TieredIdleClusterLedgerStatus.REJECTED | TieredIdleClusterLedgerStatus.WITHDRAWN:
                        return True
                return False
            case TieredIdleClusterLedgerStatus.REJECTED:
                return next_ == TieredIdleClusterLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredIdleClusterLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered idle cluster ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered idle cluster ledger'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> TieredIdleClusterLedger:
        return TieredIdleClusterLedger(
            code=self.code,
            label=self.label,
            channel=self.channel,
            reviewer=self.reviewer,
            tags=self.tags,
            null_ratio=self.null_ratio,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_idle_cluster_ledger(code: str, label: str) -> TieredIdleClusterLedger:
    """Starts a tiered idle cluster ledger in status proposed."""
    return TieredIdleClusterLedger(
        code=code,
        label=label,
        channel="",
        reviewer="",
        tags=[],
        null_ratio=0.0,
        category="",
        status=TieredIdleClusterLedgerStatus.PROPOSED,
    )


class TieredIdleClusterLedgerRule(Protocol):
    """A rule a tiered idle cluster ledger must pass. Check returns its problems, or none."""

    def check(self, item: TieredIdleClusterLedger) -> list[str]: ...


@dataclass
class TieredIdleClusterLedgerChannelLengthRule:
    max_length: int

    def check(self, item: TieredIdleClusterLedger) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredIdleClusterLedgerCodePrefixRule:
    prefix: str

    def check(self, item: TieredIdleClusterLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredIdleClusterLedgerNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredIdleClusterLedger) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredIdleClusterLedgerLabelLengthRule:
    max_length: int

    def check(self, item: TieredIdleClusterLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredIdleClusterLedgerRequiredChannelRule:
    message: str

    def check(self, item: TieredIdleClusterLedger) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredIdleClusterLedgerValidator:
    """Runs every rule of a tiered idle cluster ledger."""

    rules: list[TieredIdleClusterLedgerRule]

    def validate(self, item: TieredIdleClusterLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredIdleClusterLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredIdleClusterLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_idle_cluster_ledger_validator() -> TieredIdleClusterLedgerValidator:
    return TieredIdleClusterLedgerValidator(
        rules=[TieredIdleClusterLedgerChannelLengthRule(max_length=64), TieredIdleClusterLedgerCodePrefixRule(prefix="X"), TieredIdleClusterLedgerNullRatioRangeRule(min=6.1, max=1638.7), TieredIdleClusterLedgerLabelLengthRule(max_length=86400), TieredIdleClusterLedgerRequiredChannelRule(message="tiered idle cluster ledger needs an entry")],
    )


class TieredIdleClusterLedgerModifier(Protocol):
    """One step of the tiered idle cluster ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredIdleClusterLedger, value: float) -> float: ...


@dataclass
class MinimumTieredIdleClusterLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredIdleClusterLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredIdleClusterLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredIdleClusterLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTieredIdleClusterLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredIdleClusterLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredIdleClusterLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredIdleClusterLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredIdleClusterLedgerEngine:
    """Runs the tiered idle cluster ledger steps in order and keeps a trace of each."""

    steps: list[TieredIdleClusterLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredIdleClusterLedger) -> float:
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

    def evaluate_all(self, items: list[TieredIdleClusterLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_idle_cluster_ledger_engine() -> TieredIdleClusterLedgerEngine:
    return TieredIdleClusterLedgerEngine(
        steps=[MinimumTieredIdleClusterLedgerAdjuster(minimum=7.3), TieredTieredIdleClusterLedgerAdjuster(bounds=[1383.0, 4814.0, 7549.0], rates=[1.03, 0.9, 0.81]), PercentTieredIdleClusterLedgerAdjuster(percent=3.7), RoundingTieredIdleClusterLedgerAdjuster(step=0.1)],
        trace=[],
        floor=1.7,
        ceiling=58752.9,
    )


@dataclass
class TieredIdleClusterLedgerReport:
    """Totals of tiered idle cluster ledgers by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_tiered_idle_cluster_ledger_report(
    title: str,
    items: list[TieredIdleClusterLedger],
    clock: Clock,
) -> TieredIdleClusterLedgerReport:
    groups: dict[str, list[TieredIdleClusterLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredIdleClusterLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TieredIdleClusterLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_idle_cluster_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_tiered_idle_cluster_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_tiered_idle_cluster_ledger(score: float) -> str:
    """Names the band a tiered idle cluster ledger score falls in."""
    if score < 68.1:
        return "watch"
    if score < 96.2:
        return "elevated"
    return "low"


def tiered_idle_cluster_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_budget_assignments_for_ledger(items: list[BudgetAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_tiered_idle_cluster_ledgers_from_assignment(
    items: list[BudgetAssignment],
) -> list[TieredIdleClusterLedger]:
    out: list[TieredIdleClusterLedger] = []
    for item in items:
        derived = new_tiered_idle_cluster_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_tiered_idle_cluster_ledger(item: TieredIdleClusterLedger) -> str:
    return normalize_budget_assignment_code(item.code)
