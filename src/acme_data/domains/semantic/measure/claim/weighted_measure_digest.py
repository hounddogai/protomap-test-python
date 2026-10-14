"""Weighted measure digests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedMeasureDigestStatus(StrEnum):
    """Where a weighted measure digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedMeasureDigest:
    """A weighted measure digest as the measure team keeps it."""

    code: str
    name: str
    phone: str
    partition: str
    category: str
    quantity: int
    weight: float
    archived: bool
    status: WeightedMeasureDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMeasureDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedMeasureDigestStatus) -> bool:
        match self.status:
            case WeightedMeasureDigestStatus.NEW:
                match next_:
                    case WeightedMeasureDigestStatus.RUNNING | WeightedMeasureDigestStatus.DONE:
                        return True
                return False
            case WeightedMeasureDigestStatus.QUEUED:
                return next_ == WeightedMeasureDigestStatus.DONE or next_ == WeightedMeasureDigestStatus.FAILED
            case WeightedMeasureDigestStatus.RUNNING:
                match next_:
                    case WeightedMeasureDigestStatus.DONE | WeightedMeasureDigestStatus.FAILED:
                        return True
                return False
            case WeightedMeasureDigestStatus.DONE:
                return next_ == WeightedMeasureDigestStatus.FAILED
        return False

    def move_to(self, next_: WeightedMeasureDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted measure digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(float(self.quantity) - self.weight, 2)

    def copy(self) -> WeightedMeasureDigest:
        return WeightedMeasureDigest(
            code=self.code,
            name=self.name,
            phone=self.phone,
            partition=self.partition,
            category=self.category,
            quantity=self.quantity,
            weight=self.weight,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_measure_digest(code: str, name: str) -> WeightedMeasureDigest:
    """Starts a weighted measure digest in status new."""
    return WeightedMeasureDigest(
        code=code,
        name=name,
        phone="",
        partition="",
        category="",
        quantity=0,
        weight=0.0,
        archived=False,
        status=WeightedMeasureDigestStatus.NEW,
    )


class WeightedMeasureDigestRule(Protocol):
    """A rule a weighted measure digest must pass. Check returns its problems, or none."""

    def check(self, item: WeightedMeasureDigest) -> list[str]: ...


@dataclass
class WeightedMeasureDigestRequiredCodeRule:
    message: str

    def check(self, item: WeightedMeasureDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedMeasureDigestPartitionLengthRule:
    max_length: int

    def check(self, item: WeightedMeasureDigest) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMeasureDigestAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: WeightedMeasureDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is expired"]
        return []


@dataclass
class WeightedMeasureDigestWeightRangeRule:
    min: float
    max: float

    def check(self, item: WeightedMeasureDigest) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedMeasureDigestValidator:
    """Runs every rule of a weighted measure digest."""

    rules: list[WeightedMeasureDigestRule]

    def validate(self, item: WeightedMeasureDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedMeasureDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedMeasureDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_measure_digest_validator() -> WeightedMeasureDigestValidator:
    return WeightedMeasureDigestValidator(
        rules=[WeightedMeasureDigestRequiredCodeRule(message="weighted measure digest needs an entry"), WeightedMeasureDigestPartitionLengthRule(max_length=3600), WeightedMeasureDigestAllowedPhoneRule(allowed=["lenient"]), WeightedMeasureDigestWeightRangeRule(min=5.1, max=3843.7)],
    )


class WeightedMeasureDigestAdjuster(Protocol):
    """One step of the weighted measure digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedMeasureDigest, value: float) -> float: ...


@dataclass
class WeightedMeasureDigestQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: WeightedMeasureDigest, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapWeightedMeasureDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedMeasureDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedMeasureDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedMeasureDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedMeasureDigestEngine:
    """Runs the weighted measure digest steps in order and keeps a trace of each."""

    steps: list[WeightedMeasureDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedMeasureDigest) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedMeasureDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_measure_digest_engine() -> WeightedMeasureDigestEngine:
    return WeightedMeasureDigestEngine(
        steps=[WeightedMeasureDigestQuantityOffsetAdjuster(weight=1.02), CapWeightedMeasureDigestAdjuster(cap=2587.0), PercentWeightedMeasureDigestAdjuster(percent=16.6)],
        trace=[],
        floor=2.2,
        ceiling=32095.2,
    )


@dataclass
class WeightedMeasureDigestView:
    """How screens and exports show a weighted measure digest."""

    code: str
    name: str
    phone: str
    partition: str
    category_text: str
    quantity: str
    weight_text: str
    archived_text: str
    status_label: str


def to_weighted_measure_digest_view(item: WeightedMeasureDigest) -> WeightedMeasureDigestView:
    return WeightedMeasureDigestView(
        code=item.code,
        name=item.name,
        phone=item.phone,
        partition=item.partition,
        category_text=item.category,
        quantity=str(item.quantity),
        weight_text=format(item.weight, ".2f"),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_weighted_measure_digest_views(items: list[WeightedMeasureDigest]) -> list[WeightedMeasureDigestView]:
    views: list[WeightedMeasureDigestView] = []
    for item in items:
        views.append(to_weighted_measure_digest_view(item))
    return views


def sum_weighted_measure_digest_view(view: WeightedMeasureDigestView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_weight = float(view.weight_text)
    return float(parsed_quantity) + parsed_weight


@dataclass
class WeightedMeasureDigestReport:
    """Totals of weighted measure digests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_weighted_measure_digest_report(
    title: str,
    items: list[WeightedMeasureDigest],
    clock: Clock,
) -> WeightedMeasureDigestReport:
    groups: dict[str, list[WeightedMeasureDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedMeasureDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return WeightedMeasureDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_measure_digest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def weighted_measure_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
