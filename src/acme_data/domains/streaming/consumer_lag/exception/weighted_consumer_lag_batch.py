"""Weighted consumer lag batches: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedConsumerLagBatchStatus(StrEnum):
    """Where a weighted consumer lag batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedConsumerLagBatch:
    """One weighted consumer lag batch, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    region: str
    currency: str
    description: str
    attributes: dict[str, str]
    quantity: int
    summary: str
    status: WeightedConsumerLagBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsumerLagBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsumerLagBatchStatus) -> bool:
        match self.status:
            case WeightedConsumerLagBatchStatus.PLANNED:
                match next_:
                    case WeightedConsumerLagBatchStatus.SCHEDULED | WeightedConsumerLagBatchStatus.CANCELLED:
                        return True
                return False
            case WeightedConsumerLagBatchStatus.SCHEDULED:
                return next_ == WeightedConsumerLagBatchStatus.CANCELLED
            case WeightedConsumerLagBatchStatus.IN_PROGRESS:
                match next_:
                    case WeightedConsumerLagBatchStatus.CANCELLED:
                        return True
                return False
            case WeightedConsumerLagBatchStatus.COMPLETED:
                return next_ == WeightedConsumerLagBatchStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedConsumerLagBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consumer lag batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted consumer lag batch'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> WeightedConsumerLagBatch:
        return WeightedConsumerLagBatch(
            code=self.code,
            title=self.title,
            source=self.source,
            region=self.region,
            currency=self.currency,
            description=self.description,
            attributes=self.attributes,
            quantity=self.quantity,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_consumer_lag_batch(code: str, title: str) -> WeightedConsumerLagBatch:
    """Starts a weighted consumer lag batch in status planned."""
    return WeightedConsumerLagBatch(
        code=code,
        title=title,
        source="",
        region="",
        currency="",
        description="",
        attributes={},
        quantity=0,
        summary="",
        status=WeightedConsumerLagBatchStatus.PLANNED,
    )


class WeightedConsumerLagBatchRule(Protocol):
    """A rule a weighted consumer lag batch must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConsumerLagBatch) -> list[str]: ...


@dataclass
class WeightedConsumerLagBatchRequiredTitleRule:
    message: str

    def check(self, item: WeightedConsumerLagBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConsumerLagBatchAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedConsumerLagBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class WeightedConsumerLagBatchQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConsumerLagBatch) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConsumerLagBatchCodePrefixRule:
    prefix: str

    def check(self, item: WeightedConsumerLagBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedConsumerLagBatchCodeLengthRule:
    max_length: int

    def check(self, item: WeightedConsumerLagBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsumerLagBatchValidator:
    """Runs every rule of a weighted consumer lag batch."""

    rules: list[WeightedConsumerLagBatchRule]

    def validate(self, item: WeightedConsumerLagBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedConsumerLagBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConsumerLagBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_consumer_lag_batch_validator() -> WeightedConsumerLagBatchValidator:
    return WeightedConsumerLagBatchValidator(
        rules=[WeightedConsumerLagBatchRequiredTitleRule(message="weighted consumer lag batch needs a value"), WeightedConsumerLagBatchAllowedCodeRule(allowed=["lenient", "tiered", "lenient"]), WeightedConsumerLagBatchQuantityRangeRule(min=64, max=64), WeightedConsumerLagBatchCodePrefixRule(prefix="ACM"), WeightedConsumerLagBatchCodeLengthRule(max_length=32)],
    )


@dataclass
class WeightedConsumerLagBatchView:
    """How screens and exports show a weighted consumer lag batch."""

    code: str
    title: str
    source: str
    region_text: str
    currency: str
    description: str
    quantity: str
    summary: str
    status_label: str


def to_weighted_consumer_lag_batch_view(item: WeightedConsumerLagBatch) -> WeightedConsumerLagBatchView:
    return WeightedConsumerLagBatchView(
        code=truncate(item.code, 40),
        title=item.title,
        source=item.source,
        region_text=item.region,
        currency=item.currency,
        description=item.description,
        quantity=str(item.quantity),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_consumer_lag_batch_views(
    items: list[WeightedConsumerLagBatch],
) -> list[WeightedConsumerLagBatchView]:
    views: list[WeightedConsumerLagBatchView] = []
    for item in items:
        views.append(to_weighted_consumer_lag_batch_view(item))
    return views


def sum_weighted_consumer_lag_batch_view(view: WeightedConsumerLagBatchView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class WeightedConsumerLagBatchReport:
    """Totals of weighted consumer lag batches by source."""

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


def build_weighted_consumer_lag_batch_report(
    title: str,
    items: list[WeightedConsumerLagBatch],
    clock: Clock,
) -> WeightedConsumerLagBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedConsumerLagBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_consumer_lag_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_weighted_consumer_lag_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_consumer_lag_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15886.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15886.0:
            break
        spent += amount
        accepted += 1
    return accepted
