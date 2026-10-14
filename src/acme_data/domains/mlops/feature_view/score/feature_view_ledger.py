"""Feature view ledgers: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FeatureViewLedgerStatus(StrEnum):
    """Where a feature view ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FeatureViewLedger:
    """A feature view ledger. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    threshold: float
    discount: float
    feature_name: str
    amount: float
    category: str
    budget: float
    updated_at: int
    channel: str
    status: FeatureViewLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewLedgerStatus) -> bool:
        match self.status:
            case FeatureViewLedgerStatus.OPEN:
                return next_ == FeatureViewLedgerStatus.IN_REVIEW or next_ == FeatureViewLedgerStatus.ARCHIVED
            case FeatureViewLedgerStatus.IN_REVIEW:
                return next_ == FeatureViewLedgerStatus.RESOLVED or next_ == FeatureViewLedgerStatus.REOPENED
            case FeatureViewLedgerStatus.RESOLVED:
                match next_:
                    case FeatureViewLedgerStatus.REOPENED | FeatureViewLedgerStatus.ARCHIVED:
                        return True
                return False
            case FeatureViewLedgerStatus.REOPENED:
                return next_ == FeatureViewLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: FeatureViewLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(self.discount + self.threshold, 2)

    def copy(self) -> FeatureViewLedger:
        return FeatureViewLedger(
            code=self.code,
            title=self.title,
            notes=self.notes,
            threshold=self.threshold,
            discount=self.discount,
            feature_name=self.feature_name,
            amount=self.amount,
            category=self.category,
            budget=self.budget,
            updated_at=self.updated_at,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_feature_view_ledger(code: str, title: str) -> FeatureViewLedger:
    """Starts a feature view ledger in status open."""
    return FeatureViewLedger(
        code=code,
        title=title,
        notes="",
        threshold=0.0,
        discount=0.0,
        feature_name="",
        amount=0.0,
        category="",
        budget=0.0,
        updated_at=0,
        channel="",
        status=FeatureViewLedgerStatus.OPEN,
    )


class FeatureViewLedgerRule(Protocol):
    """A rule a feature view ledger must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewLedger) -> list[str]: ...


@dataclass
class FeatureViewLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FeatureViewLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class FeatureViewLedgerThresholdRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewLedger) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewLedgerDiscountRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewLedger) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewLedgerNotesLengthRule:
    max_length: int

    def check(self, item: FeatureViewLedger) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewLedgerValidator:
    """Runs every rule of a feature view ledger."""

    rules: list[FeatureViewLedgerRule]

    def validate(self, item: FeatureViewLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_ledger_validator() -> FeatureViewLedgerValidator:
    return FeatureViewLedgerValidator(
        rules=[FeatureViewLedgerAllowedCodeRule(allowed=["rolling", "lenient"]), FeatureViewLedgerThresholdRangeRule(min=8.8, max=295.7), FeatureViewLedgerDiscountRangeRule(min=2.9, max=3683.7), FeatureViewLedgerNotesLengthRule(max_length=32)],
    )


class FeatureViewLedgerAdjuster(Protocol):
    """One step of the feature view ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewLedger, value: float) -> float: ...


@dataclass
class FeatureViewLedgerUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: FeatureViewLedger, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RoundingFeatureViewLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryFeatureViewLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: FeatureViewLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FeatureViewLedgerEngine:
    """Runs the feature view ledger steps in order and keeps a trace of each."""

    steps: list[FeatureViewLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FeatureViewLedger) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[FeatureViewLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_feature_view_ledger_engine() -> FeatureViewLedgerEngine:
    return FeatureViewLedgerEngine(
        steps=[FeatureViewLedgerUpdatedAtOffsetAdjuster(weight=0.77), RoundingFeatureViewLedgerAdjuster(step=5.0), CategoryFeatureViewLedgerAdjuster(factors={"online": 1.3, "west": 1.39, "east": 0.72})],
        trace=[],
        floor=2.9,
        ceiling=74853.8,
    )


@dataclass
class FeatureViewLedgerView:
    """How screens and exports show a feature view ledger."""

    code: str
    title: str
    notes: str
    threshold: str
    discount_text: str
    feature_name_text: str
    amount: str
    category: str
    budget: str
    updated_at: str
    channel: str
    status_label: str


def to_feature_view_ledger_view(item: FeatureViewLedger) -> FeatureViewLedgerView:
    return FeatureViewLedgerView(
        code=item.code,
        title=item.title,
        notes=truncate(item.notes, 40),
        threshold=format(item.threshold, ".2f"),
        discount_text=format(item.discount, ".2f"),
        feature_name_text=truncate(item.feature_name, 80),
        amount=format(item.amount, ".2f"),
        category=truncate(item.category, 120),
        budget=format(item.budget, ".2f"),
        updated_at=str(item.updated_at),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_ledger_views(items: list[FeatureViewLedger]) -> list[FeatureViewLedgerView]:
    views: list[FeatureViewLedgerView] = []
    for item in items:
        views.append(to_feature_view_ledger_view(item))
    return views


def sum_feature_view_ledger_view(view: FeatureViewLedgerView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_discount = float(view.discount_text)
    parsed_amount = float(view.amount)
    return parsed_threshold + parsed_discount + parsed_amount


@dataclass
class FeatureViewLedgerReport:
    """Totals of feature view ledgers by category."""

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


def build_feature_view_ledger_report(
    title: str,
    items: list[FeatureViewLedger],
    clock: Clock,
) -> FeatureViewLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def feature_view_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_feature_view_ledger(score: float) -> str:
    """Names the band a feature view ledger score falls in."""
    if score < 24.5:
        return "low"
    if score < 89.6:
        return "minimal"
    if score < 93.6:
        return "elevated"
    if score < 98.6:
        return "high"
    return "medium"


def normalize_feature_view_ledger_code(code: str) -> str:
    """Puts a feature view ledger code in its canonical FVL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVL-"):
        return clean
    return f"FVL-{clean.replace(' ', '-')}"
