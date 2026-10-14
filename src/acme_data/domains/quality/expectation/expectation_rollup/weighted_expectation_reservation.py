"""Weighted expectation reservations: the record, its validation rules, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.summary.profile_summary import ProfileSummary
from acme_data.domains.quality.profile.summary.rolling_profile_segment import rolling_profile_segment_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedExpectationReservationStatus(StrEnum):
    """Where a weighted expectation reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedExpectationReservation:
    """A weighted expectation reservation as the expectation team keeps it."""

    code: str
    name: str
    drift: float
    sequence: int
    row_count: int
    limit: int
    status: WeightedExpectationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExpectationReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedExpectationReservationStatus) -> bool:
        match self.status:
            case WeightedExpectationReservationStatus.DRAFT:
                return next_ == WeightedExpectationReservationStatus.SUSPENDED
            case WeightedExpectationReservationStatus.PENDING:
                return next_ == WeightedExpectationReservationStatus.ACTIVE
            case WeightedExpectationReservationStatus.ACTIVE:
                return next_ == WeightedExpectationReservationStatus.SUSPENDED
            case WeightedExpectationReservationStatus.SUSPENDED:
                match next_:
                    case WeightedExpectationReservationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExpectationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted expectation reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(float(self.sequence) - float(self.limit), 2)

    def copy(self) -> WeightedExpectationReservation:
        return WeightedExpectationReservation(
            code=self.code,
            name=self.name,
            drift=self.drift,
            sequence=self.sequence,
            row_count=self.row_count,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_expectation_reservation(code: str, name: str) -> WeightedExpectationReservation:
    """Starts a weighted expectation reservation in status draft."""
    return WeightedExpectationReservation(
        code=code,
        name=name,
        drift=0.0,
        sequence=0,
        row_count=0,
        limit=0,
        status=WeightedExpectationReservationStatus.DRAFT,
    )


class WeightedExpectationReservationRule(Protocol):
    """A rule a weighted expectation reservation must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExpectationReservation) -> list[str]: ...


@dataclass
class WeightedExpectationReservationCodeLengthRule:
    max_length: int

    def check(self, item: WeightedExpectationReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExpectationReservationRequiredCodeRule:
    message: str

    def check(self, item: WeightedExpectationReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExpectationReservationLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExpectationReservation) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class WeightedExpectationReservationValidator:
    """Runs every rule of a weighted expectation reservation."""

    rules: list[WeightedExpectationReservationRule]

    def validate(self, item: WeightedExpectationReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedExpectationReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExpectationReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_expectation_reservation_validator() -> WeightedExpectationReservationValidator:
    return WeightedExpectationReservationValidator(
        rules=[WeightedExpectationReservationCodeLengthRule(max_length=255), WeightedExpectationReservationRequiredCodeRule(message="weighted expectation reservation needs a value"), WeightedExpectationReservationLimitRangeRule(min=120, max=86400)],
    )


@dataclass
class WeightedExpectationReservationView:
    """How screens and exports show a weighted expectation reservation."""

    code: str
    name_text: str
    drift: str
    sequence: str
    row_count: str
    limit: str
    status_label: str


def to_weighted_expectation_reservation_view(
    item: WeightedExpectationReservation,
) -> WeightedExpectationReservationView:
    return WeightedExpectationReservationView(
        code=item.code,
        name_text=item.name,
        drift=format(item.drift, ".2f"),
        sequence=str(item.sequence),
        row_count=str(item.row_count),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_expectation_reservation_views(
    items: list[WeightedExpectationReservation],
) -> list[WeightedExpectationReservationView]:
    views: list[WeightedExpectationReservationView] = []
    for item in items:
        views.append(to_weighted_expectation_reservation_view(item))
    return views


def sum_weighted_expectation_reservation_view(view: WeightedExpectationReservationView) -> float:
    parsed_drift = float(view.drift)
    parsed_sequence = int(view.sequence)
    parsed_row_count = int(view.row_count)
    return parsed_drift + float(parsed_sequence) + float(parsed_row_count)


@dataclass
class WeightedExpectationReservationReport:
    """Totals of weighted expectation reservations by name."""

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


def build_weighted_expectation_reservation_report(
    title: str,
    items: list[WeightedExpectationReservation],
    clock: Clock,
) -> WeightedExpectationReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedExpectationReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_expectation_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_weighted_expectation_reservation_code(code: str) -> str:
    """Puts a weighted expectation reservation code in its canonical WER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WER-"):
        return clean
    return f"WER-{clean.replace(' ', '-')}"


def classify_weighted_expectation_reservation(score: float) -> str:
    """Names the band a weighted expectation reservation score falls in."""
    if score < 34.3:
        return "minimal"
    if score < 79.4:
        return "high"
    if score < 84.9:
        return "elevated"
    if score < 85.0:
        return "watch"
    return "medium"


def summarize_profile_summaries_for_reservation(items: list[ProfileSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_expectation_reservations_from_summary(
    items: list[ProfileSummary],
) -> list[WeightedExpectationReservation]:
    out: list[WeightedExpectationReservation] = []
    for item in items:
        derived = new_weighted_expectation_reservation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_weighted_expectation_reservation(item: WeightedExpectationReservation) -> float:
    return rolling_profile_segment_weight(9, True)
