"""Adaptive backfill summaries: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveBackfillSummaryStatus(StrEnum):
    """Where a adaptive backfill summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveBackfillSummary:
    """A adaptive backfill summary as the backfill team keeps it."""

    code: str
    name: str
    priority: int
    quantity: int
    contact_email: str
    freshness_hours: int
    attributes: dict[str, str]
    weight: float
    description: str
    schema_version: int
    status: AdaptiveBackfillSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveBackfillSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveBackfillSummaryStatus) -> bool:
        match self.status:
            case AdaptiveBackfillSummaryStatus.PLANNED:
                match next_:
                    case AdaptiveBackfillSummaryStatus.CANCELLED:
                        return True
                return False
            case AdaptiveBackfillSummaryStatus.SCHEDULED:
                match next_:
                    case AdaptiveBackfillSummaryStatus.IN_PROGRESS | AdaptiveBackfillSummaryStatus.CANCELLED:
                        return True
                return False
            case AdaptiveBackfillSummaryStatus.IN_PROGRESS:
                return next_ == AdaptiveBackfillSummaryStatus.COMPLETED or next_ == AdaptiveBackfillSummaryStatus.CANCELLED
            case AdaptiveBackfillSummaryStatus.COMPLETED:
                match next_:
                    case AdaptiveBackfillSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveBackfillSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive backfill summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.schema_version) + float(self.quantity), 2)

    def copy(self) -> AdaptiveBackfillSummary:
        return AdaptiveBackfillSummary(
            code=self.code,
            name=self.name,
            priority=self.priority,
            quantity=self.quantity,
            contact_email=self.contact_email,
            freshness_hours=self.freshness_hours,
            attributes=self.attributes,
            weight=self.weight,
            description=self.description,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_backfill_summary(code: str, name: str) -> AdaptiveBackfillSummary:
    """Starts a adaptive backfill summary in status planned."""
    return AdaptiveBackfillSummary(
        code=code,
        name=name,
        priority=0,
        quantity=0,
        contact_email="",
        freshness_hours=0,
        attributes={},
        weight=0.0,
        description="",
        schema_version=0,
        status=AdaptiveBackfillSummaryStatus.PLANNED,
    )


class AdaptiveBackfillSummaryRule(Protocol):
    """A rule a adaptive backfill summary must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveBackfillSummary) -> list[str]: ...


@dataclass
class AdaptiveBackfillSummaryRequiredContactEmailRule:
    message: str

    def check(self, item: AdaptiveBackfillSummary) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveBackfillSummaryNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveBackfillSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveBackfillSummaryFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveBackfillSummary) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveBackfillSummaryCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveBackfillSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveBackfillSummaryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveBackfillSummary) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveBackfillSummaryRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveBackfillSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveBackfillSummaryValidator:
    """Runs every rule of a adaptive backfill summary."""

    rules: list[AdaptiveBackfillSummaryRule]

    def validate(self, item: AdaptiveBackfillSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveBackfillSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveBackfillSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_backfill_summary_validator() -> AdaptiveBackfillSummaryValidator:
    return AdaptiveBackfillSummaryValidator(
        rules=[AdaptiveBackfillSummaryRequiredContactEmailRule(message="adaptive backfill summary needs an entry"), AdaptiveBackfillSummaryNameLengthRule(max_length=1000), AdaptiveBackfillSummaryFreshnessHoursRangeRule(min=32, max=80), AdaptiveBackfillSummaryCodeLengthRule(max_length=16), AdaptiveBackfillSummaryQuantityRangeRule(min=1000, max=3600), AdaptiveBackfillSummaryRequiredCodeRule(message="adaptive backfill summary needs this field")],
    )


class AdaptiveBackfillSummaryModifier(Protocol):
    """One step of the adaptive backfill summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveBackfillSummary, value: float) -> float: ...


@dataclass
class TieredAdaptiveBackfillSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveBackfillSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveBackfillSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveBackfillSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveBackfillSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveBackfillSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveBackfillSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveBackfillSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveBackfillSummaryEngine:
    """Runs the adaptive backfill summary steps in order and keeps a trace of each."""

    steps: list[AdaptiveBackfillSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveBackfillSummary) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[AdaptiveBackfillSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_backfill_summary_engine() -> AdaptiveBackfillSummaryEngine:
    return AdaptiveBackfillSummaryEngine(
        steps=[TieredAdaptiveBackfillSummaryAdjuster(bounds=[526.0, 3542.0, 4247.0], rates=[1.14, 0.94, 1.17]), PercentAdaptiveBackfillSummaryAdjuster(percent=11.5), MinimumAdaptiveBackfillSummaryAdjuster(minimum=9.9), RoundingAdaptiveBackfillSummaryAdjuster(step=5.0)],
        trace=[],
        floor=4.2,
        ceiling=64845.7,
    )


@dataclass
class AdaptiveBackfillSummaryView:
    """How screens and exports show a adaptive backfill summary."""

    code: str
    name: str
    priority: str
    quantity_text: str
    contact_email: str
    freshness_hours: str
    weight: str
    description_text: str
    schema_version: str
    status_label: str


def to_adaptive_backfill_summary_view(item: AdaptiveBackfillSummary) -> AdaptiveBackfillSummaryView:
    return AdaptiveBackfillSummaryView(
        code=item.code,
        name=item.name,
        priority=str(item.priority),
        quantity_text=str(item.quantity),
        contact_email=item.contact_email,
        freshness_hours=str(item.freshness_hours),
        weight=format(item.weight, ".2f"),
        description_text=item.description,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_backfill_summary_views(items: list[AdaptiveBackfillSummary]) -> list[AdaptiveBackfillSummaryView]:
    views: list[AdaptiveBackfillSummaryView] = []
    for item in items:
        views.append(to_adaptive_backfill_summary_view(item))
    return views


def sum_adaptive_backfill_summary_view(view: AdaptiveBackfillSummaryView) -> float:
    parsed_priority = int(view.priority)
    parsed_quantity = int(view.quantity_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_priority) + float(parsed_quantity) + float(parsed_freshness_hours)


@dataclass
class AdaptiveBackfillSummaryReport:
    """Totals of adaptive backfill summaries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_adaptive_backfill_summary_report(
    title: str,
    items: list[AdaptiveBackfillSummary],
    clock: Clock,
) -> AdaptiveBackfillSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveBackfillSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_backfill_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_adaptive_backfill_summary(score: float) -> str:
    """Names the band a adaptive backfill summary score falls in."""
    if score < 2.4:
        return "ok"
    if score < 42.0:
        return "low"
    if score < 54.3:
        return "minimal"
    return "watch"
