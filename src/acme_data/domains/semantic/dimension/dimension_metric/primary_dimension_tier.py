"""Primary dimension tiers: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.measure_agreement.capped_measure_agreement import (
    classify_capped_measure_agreement,
)
from acme_data.domains.semantic.measure.measure_agreement.scheduled_measure_forecast import ScheduledMeasureForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryDimensionTierStatus(StrEnum):
    """Where a primary dimension tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryDimensionTier:
    """One primary dimension tier, with what the planners need to act on it."""

    code: str
    label: str
    country: str
    capacity: int
    external_ref: str
    score: float
    archived: bool
    status: PrimaryDimensionTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDimensionTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDimensionTierStatus) -> bool:
        match self.status:
            case PrimaryDimensionTierStatus.IDLE:
                match next_:
                    case PrimaryDimensionTierStatus.READY | PrimaryDimensionTierStatus.DRAINING:
                        return True
                return False
            case PrimaryDimensionTierStatus.WARMING:
                return next_ == PrimaryDimensionTierStatus.READY or next_ == PrimaryDimensionTierStatus.STOPPED
            case PrimaryDimensionTierStatus.READY:
                return next_ == PrimaryDimensionTierStatus.DRAINING or next_ == PrimaryDimensionTierStatus.STOPPED
            case PrimaryDimensionTierStatus.DRAINING:
                match next_:
                    case PrimaryDimensionTierStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDimensionTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dimension tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.capacity) * self.score, 2)

    def copy(self) -> PrimaryDimensionTier:
        return PrimaryDimensionTier(
            code=self.code,
            label=self.label,
            country=self.country,
            capacity=self.capacity,
            external_ref=self.external_ref,
            score=self.score,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_dimension_tier(code: str, label: str) -> PrimaryDimensionTier:
    """Starts a primary dimension tier in status idle."""
    return PrimaryDimensionTier(
        code=code,
        label=label,
        country="",
        capacity=0,
        external_ref="",
        score=0.0,
        archived=False,
        status=PrimaryDimensionTierStatus.IDLE,
    )


class PrimaryDimensionTierRule(Protocol):
    """A rule a primary dimension tier must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDimensionTier) -> list[str]: ...


@dataclass
class PrimaryDimensionTierCountryLengthRule:
    max_length: int

    def check(self, item: PrimaryDimensionTier) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDimensionTierRequiredLabelRule:
    message: str

    def check(self, item: PrimaryDimensionTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDimensionTierRequiredCodeRule:
    message: str

    def check(self, item: PrimaryDimensionTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDimensionTierCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryDimensionTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryDimensionTierRequiredCountryRule:
    message: str

    def check(self, item: PrimaryDimensionTier) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDimensionTierValidator:
    """Runs every rule of a primary dimension tier."""

    rules: list[PrimaryDimensionTierRule]

    def validate(self, item: PrimaryDimensionTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryDimensionTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDimensionTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_dimension_tier_validator() -> PrimaryDimensionTierValidator:
    return PrimaryDimensionTierValidator(
        rules=[PrimaryDimensionTierCountryLengthRule(max_length=255), PrimaryDimensionTierRequiredLabelRule(message="primary dimension tier needs a value"), PrimaryDimensionTierRequiredCodeRule(message="primary dimension tier needs a value"), PrimaryDimensionTierCodePrefixRule(prefix="REF"), PrimaryDimensionTierRequiredCountryRule(message="primary dimension tier needs an entry")],
    )


@dataclass
class PrimaryDimensionTierView:
    """How screens and exports show a primary dimension tier."""

    code: str
    label: str
    country: str
    capacity: str
    external_ref: str
    score_text: str
    archived: str
    status_label: str


def to_primary_dimension_tier_view(item: PrimaryDimensionTier) -> PrimaryDimensionTierView:
    return PrimaryDimensionTierView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 80),
        country=item.country,
        capacity=str(item.capacity),
        external_ref=truncate(item.external_ref, 120),
        score_text=format(item.score, ".2f"),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_primary_dimension_tier_views(items: list[PrimaryDimensionTier]) -> list[PrimaryDimensionTierView]:
    views: list[PrimaryDimensionTierView] = []
    for item in items:
        views.append(to_primary_dimension_tier_view(item))
    return views


def sum_primary_dimension_tier_view(view: PrimaryDimensionTierView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_score = float(view.score_text)
    return float(parsed_capacity) + parsed_score


@dataclass
class PrimaryDimensionTierReport:
    """Totals of primary dimension tiers by country."""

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


def build_primary_dimension_tier_report(
    title: str,
    items: list[PrimaryDimensionTier],
    clock: Clock,
) -> PrimaryDimensionTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryDimensionTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_dimension_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7854.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7854.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_dimension_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_scheduled_measure_forecasts_for_tier(items: list[ScheduledMeasureForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_dimension_tiers_from_forecast(
    items: list[ScheduledMeasureForecast],
) -> list[PrimaryDimensionTier]:
    out: list[PrimaryDimensionTier] = []
    for item in items:
        derived = new_primary_dimension_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_primary_dimension_tier(item: PrimaryDimensionTier) -> str:
    return classify_capped_measure_agreement(item.effective_total())
