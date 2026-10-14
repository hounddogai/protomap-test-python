"""Capped variant reservations: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.mapping.adaptive_analysis_mapping import (
    classify_adaptive_analysis_mapping,
)
from acme_data.domains.experimentation.analysis.mapping.seasonal_analysis_policy import SeasonalAnalysisPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedVariantReservationStatus(StrEnum):
    """Where a capped variant reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedVariantReservation:
    """The record of a capped variant reservation and its current status."""

    code: str
    title: str
    limit: int
    freshness_hours: int
    discount: float
    starts_at: int
    pinned: bool
    timezone: str
    channel: str
    reviewer: str
    status: CappedVariantReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedVariantReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedVariantReservationStatus) -> bool:
        match self.status:
            case CappedVariantReservationStatus.DRAFT:
                match next_:
                    case CappedVariantReservationStatus.CLOSED:
                        return True
                return False
            case CappedVariantReservationStatus.PENDING:
                return next_ == CappedVariantReservationStatus.ACTIVE
            case CappedVariantReservationStatus.ACTIVE:
                return next_ == CappedVariantReservationStatus.SUSPENDED or next_ == CappedVariantReservationStatus.CLOSED
            case CappedVariantReservationStatus.SUSPENDED:
                return next_ == CappedVariantReservationStatus.CLOSED
        return False

    def move_to(self, next_: CappedVariantReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped variant reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'capped variant reservation'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.starts_at) - self.discount, 2)

    def copy(self) -> CappedVariantReservation:
        return CappedVariantReservation(
            code=self.code,
            title=self.title,
            limit=self.limit,
            freshness_hours=self.freshness_hours,
            discount=self.discount,
            starts_at=self.starts_at,
            pinned=self.pinned,
            timezone=self.timezone,
            channel=self.channel,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_variant_reservation(code: str, title: str) -> CappedVariantReservation:
    """Starts a capped variant reservation in status draft."""
    return CappedVariantReservation(
        code=code,
        title=title,
        limit=0,
        freshness_hours=0,
        discount=0.0,
        starts_at=0,
        pinned=False,
        timezone="",
        channel="",
        reviewer="",
        status=CappedVariantReservationStatus.DRAFT,
    )


class CappedVariantReservationRule(Protocol):
    """A rule a capped variant reservation must pass. Check returns its problems, or none."""

    def check(self, item: CappedVariantReservation) -> list[str]: ...


@dataclass
class CappedVariantReservationAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: CappedVariantReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is blocked"]
        return []


@dataclass
class CappedVariantReservationLimitRangeRule:
    min: int
    max: int

    def check(self, item: CappedVariantReservation) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedVariantReservationFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CappedVariantReservation) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class CappedVariantReservationTitleLengthRule:
    max_length: int

    def check(self, item: CappedVariantReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedVariantReservationValidator:
    """Runs every rule of a capped variant reservation."""

    rules: list[CappedVariantReservationRule]

    def validate(self, item: CappedVariantReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedVariantReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedVariantReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_variant_reservation_validator() -> CappedVariantReservationValidator:
    return CappedVariantReservationValidator(
        rules=[CappedVariantReservationAllowedTimezoneRule(allowed=["primary"]), CappedVariantReservationLimitRangeRule(min=16, max=86400), CappedVariantReservationFreshnessHoursRangeRule(min=1000, max=86400), CappedVariantReservationTitleLengthRule(max_length=120)],
    )


class CappedVariantReservationModifier(Protocol):
    """One step of the capped variant reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedVariantReservation, value: float) -> float: ...


@dataclass
class TieredCappedVariantReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedVariantReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedVariantReservationStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: CappedVariantReservation, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class RoundingCappedVariantReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedVariantReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCappedVariantReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedVariantReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedVariantReservationEngine:
    """Runs the capped variant reservation steps in order and keeps a trace of each."""

    steps: list[CappedVariantReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedVariantReservation) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[CappedVariantReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_variant_reservation_engine() -> CappedVariantReservationEngine:
    return CappedVariantReservationEngine(
        steps=[TieredCappedVariantReservationAdjuster(bounds=[502.0, 2300.0, 4108.0, 9151.0], rates=[0.96, 0.98, 1.0, 0.89]), CappedVariantReservationStartsAtOffsetAdjuster(weight=1.24), RoundingCappedVariantReservationAdjuster(step=1.0), PercentCappedVariantReservationAdjuster(percent=-1.2)],
        trace=[],
        floor=2.4,
        ceiling=63906.0,
    )


@dataclass
class CappedVariantReservationView:
    """How screens and exports show a capped variant reservation."""

    code: str
    title_text: str
    limit_text: str
    freshness_hours: str
    discount: str
    starts_at: str
    pinned: str
    timezone_text: str
    channel: str
    reviewer: str
    status_label: str


def to_capped_variant_reservation_view(item: CappedVariantReservation) -> CappedVariantReservationView:
    return CappedVariantReservationView(
        code=item.code,
        title_text=item.title,
        limit_text=str(item.limit),
        freshness_hours=str(item.freshness_hours),
        discount=format(item.discount, ".2f"),
        starts_at=str(item.starts_at),
        pinned=f"{item.pinned}",
        timezone_text=truncate(item.timezone, 64),
        channel=item.channel,
        reviewer=truncate(item.reviewer, 64),
        status_label=f"{item.status}".upper(),
    )


def to_capped_variant_reservation_views(
    items: list[CappedVariantReservation],
) -> list[CappedVariantReservationView]:
    views: list[CappedVariantReservationView] = []
    for item in items:
        views.append(to_capped_variant_reservation_view(item))
    return views


def sum_capped_variant_reservation_view(view: CappedVariantReservationView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_discount = float(view.discount)
    return float(parsed_limit) + float(parsed_freshness_hours) + parsed_discount


@dataclass
class CappedVariantReservationReport:
    """Totals of capped variant reservations by channel."""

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


def build_capped_variant_reservation_report(
    title: str,
    items: list[CappedVariantReservation],
    clock: Clock,
) -> CappedVariantReservationReport:
    groups: dict[str, list[CappedVariantReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedVariantReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return CappedVariantReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_capped_variant_reservation_code(code: str) -> str:
    """Puts a capped variant reservation code in its canonical CVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CVR-"):
        return clean
    return f"CVR-{clean.replace(' ', '-')}"


def capped_variant_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_seasonal_analysis_policies_for_reservation(items: list[SeasonalAnalysisPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_variant_reservations_from_policy(
    items: list[SeasonalAnalysisPolicy],
) -> list[CappedVariantReservation]:
    out: list[CappedVariantReservation] = []
    for item in items:
        derived = new_capped_variant_reservation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_capped_variant_reservation(item: CappedVariantReservation) -> str:
    return classify_adaptive_analysis_mapping(item.adjusted_total())
