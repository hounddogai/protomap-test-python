"""Default evaluation bundles: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultEvaluationBundleStatus(StrEnum):
    """Where a default evaluation bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultEvaluationBundle:
    """The record of a default evaluation bundle and its current status."""

    code: str
    label: str
    row_count: int
    checksum: str
    duration_minutes: int
    capacity: int
    amount: float
    country: str
    status: DefaultEvaluationBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultEvaluationBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultEvaluationBundleStatus) -> bool:
        match self.status:
            case DefaultEvaluationBundleStatus.PROPOSED:
                return next_ == DefaultEvaluationBundleStatus.REJECTED
            case DefaultEvaluationBundleStatus.APPROVED:
                match next_:
                    case DefaultEvaluationBundleStatus.REJECTED | DefaultEvaluationBundleStatus.WITHDRAWN:
                        return True
                return False
            case DefaultEvaluationBundleStatus.REJECTED:
                match next_:
                    case DefaultEvaluationBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultEvaluationBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default evaluation bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(self.amount + float(self.duration_minutes), 2)

    def copy(self) -> DefaultEvaluationBundle:
        return DefaultEvaluationBundle(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            amount=self.amount,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_evaluation_bundle(code: str, label: str) -> DefaultEvaluationBundle:
    """Starts a default evaluation bundle in status proposed."""
    return DefaultEvaluationBundle(
        code=code,
        label=label,
        row_count=0,
        checksum="",
        duration_minutes=0,
        capacity=0,
        amount=0.0,
        country="",
        status=DefaultEvaluationBundleStatus.PROPOSED,
    )


class DefaultEvaluationBundleRule(Protocol):
    """A rule a default evaluation bundle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultEvaluationBundle) -> list[str]: ...


@dataclass
class DefaultEvaluationBundleRequiredLabelRule:
    message: str

    def check(self, item: DefaultEvaluationBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationBundleRequiredChecksumRule:
    message: str

    def check(self, item: DefaultEvaluationBundle) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationBundleLabelLengthRule:
    max_length: int

    def check(self, item: DefaultEvaluationBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultEvaluationBundleRequiredCountryRule:
    message: str

    def check(self, item: DefaultEvaluationBundle) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationBundleChecksumLengthRule:
    max_length: int

    def check(self, item: DefaultEvaluationBundle) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultEvaluationBundleCountryLengthRule:
    max_length: int

    def check(self, item: DefaultEvaluationBundle) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultEvaluationBundleValidator:
    """Runs every rule of a default evaluation bundle."""

    rules: list[DefaultEvaluationBundleRule]

    def validate(self, item: DefaultEvaluationBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultEvaluationBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultEvaluationBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_evaluation_bundle_validator() -> DefaultEvaluationBundleValidator:
    return DefaultEvaluationBundleValidator(
        rules=[DefaultEvaluationBundleRequiredLabelRule(message="default evaluation bundle needs a value"), DefaultEvaluationBundleRequiredChecksumRule(message="default evaluation bundle needs a value"), DefaultEvaluationBundleLabelLengthRule(max_length=80), DefaultEvaluationBundleRequiredCountryRule(message="default evaluation bundle needs this field"), DefaultEvaluationBundleChecksumLengthRule(max_length=32), DefaultEvaluationBundleCountryLengthRule(max_length=1000)],
    )


@dataclass
class DefaultEvaluationBundleView:
    """How screens and exports show a default evaluation bundle."""

    code: str
    label: str
    row_count_text: str
    checksum: str
    duration_minutes: str
    capacity_text: str
    amount: str
    country: str
    status_label: str


def to_default_evaluation_bundle_view(item: DefaultEvaluationBundle) -> DefaultEvaluationBundleView:
    return DefaultEvaluationBundleView(
        code=truncate(item.code, 40),
        label=item.label,
        row_count_text=str(item.row_count),
        checksum=item.checksum,
        duration_minutes=str(item.duration_minutes),
        capacity_text=str(item.capacity),
        amount=format(item.amount, ".2f"),
        country=truncate(item.country, 80),
        status_label=f"{item.status}".upper(),
    )


def to_default_evaluation_bundle_views(items: list[DefaultEvaluationBundle]) -> list[DefaultEvaluationBundleView]:
    views: list[DefaultEvaluationBundleView] = []
    for item in items:
        views.append(to_default_evaluation_bundle_view(item))
    return views


def sum_default_evaluation_bundle_view(view: DefaultEvaluationBundleView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_row_count) + float(parsed_duration_minutes) + float(parsed_capacity)


@dataclass
class DefaultEvaluationBundleReport:
    """Totals of default evaluation bundles by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_default_evaluation_bundle_report(
    title: str,
    items: list[DefaultEvaluationBundle],
    clock: Clock,
) -> DefaultEvaluationBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultEvaluationBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_evaluation_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_evaluation_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def default_evaluation_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6309.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6309.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_evaluation_bundle(score: float) -> str:
    """Names the band a default evaluation bundle score falls in."""
    if score < 49.1:
        return "low"
    if score < 87.0:
        return "elevated"
    return "high"
