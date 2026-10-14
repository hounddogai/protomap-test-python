"""Fallback chargeback reservations: the record, its validation rules, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.chargeback_batch.adaptive_chargeback_batch import AdaptiveChargebackBatch
from acme_data.domains.costops.chargeback.chargeback_batch.manual_chargeback_estimate import (
    classify_manual_chargeback_estimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackChargebackReservationStatus(StrEnum):
    """Where a fallback chargeback reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackChargebackReservation:
    """A fallback chargeback reservation as the chargeback team keeps it."""

    code: str
    title: str
    amount: float
    revision: int
    margin: float
    status: FallbackChargebackReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackChargebackReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackChargebackReservationStatus) -> bool:
        match self.status:
            case FallbackChargebackReservationStatus.NEW:
                match next_:
                    case FallbackChargebackReservationStatus.QUEUED | FallbackChargebackReservationStatus.FAILED:
                        return True
                return False
            case FallbackChargebackReservationStatus.QUEUED:
                return next_ == FallbackChargebackReservationStatus.DONE
            case FallbackChargebackReservationStatus.RUNNING:
                return next_ == FallbackChargebackReservationStatus.DONE or next_ == FallbackChargebackReservationStatus.FAILED
            case FallbackChargebackReservationStatus.DONE:
                return next_ == FallbackChargebackReservationStatus.FAILED
        return False

    def move_to(self, next_: FallbackChargebackReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback chargeback reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(self.margin + self.amount, 2)

    def copy(self) -> FallbackChargebackReservation:
        return FallbackChargebackReservation(
            code=self.code,
            title=self.title,
            amount=self.amount,
            revision=self.revision,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_chargeback_reservation(code: str, title: str) -> FallbackChargebackReservation:
    """Starts a fallback chargeback reservation in status new."""
    return FallbackChargebackReservation(
        code=code,
        title=title,
        amount=0.0,
        revision=0,
        margin=0.0,
        status=FallbackChargebackReservationStatus.NEW,
    )


class FallbackChargebackReservationRule(Protocol):
    """A rule a fallback chargeback reservation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackChargebackReservation) -> list[str]: ...


@dataclass
class FallbackChargebackReservationCodeLengthRule:
    max_length: int

    def check(self, item: FallbackChargebackReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackChargebackReservationRequiredTitleRule:
    message: str

    def check(self, item: FallbackChargebackReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackChargebackReservationRevisionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackChargebackReservation) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackChargebackReservationTitleLengthRule:
    max_length: int

    def check(self, item: FallbackChargebackReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackChargebackReservationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackChargebackReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class FallbackChargebackReservationValidator:
    """Runs every rule of a fallback chargeback reservation."""

    rules: list[FallbackChargebackReservationRule]

    def validate(self, item: FallbackChargebackReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackChargebackReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackChargebackReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_chargeback_reservation_validator() -> FallbackChargebackReservationValidator:
    return FallbackChargebackReservationValidator(
        rules=[FallbackChargebackReservationCodeLengthRule(max_length=120), FallbackChargebackReservationRequiredTitleRule(message="fallback chargeback reservation needs an entry"), FallbackChargebackReservationRevisionRangeRule(min=64, max=3600), FallbackChargebackReservationTitleLengthRule(max_length=16), FallbackChargebackReservationAllowedTitleRule(allowed=["tiered"])],
    )


class FallbackChargebackReservationModifier(Protocol):
    """One step of the fallback chargeback reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackChargebackReservation, value: float) -> float: ...


@dataclass
class TieredFallbackChargebackReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackChargebackReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackChargebackReservationRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: FallbackChargebackReservation, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class TitleFallbackChargebackReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackChargebackReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackChargebackReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackChargebackReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackChargebackReservationEngine:
    """Runs the fallback chargeback reservation steps in order and keeps a trace of each."""

    steps: list[FallbackChargebackReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackChargebackReservation) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[FallbackChargebackReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_chargeback_reservation_engine() -> FallbackChargebackReservationEngine:
    return FallbackChargebackReservationEngine(
        steps=[TieredFallbackChargebackReservationAdjuster(bounds=[3136.0, 9093.0], rates=[1.17, 1.16]), FallbackChargebackReservationRevisionOffsetAdjuster(weight=0.65), TitleFallbackChargebackReservationAdjuster(factors={"north": 1.18, "retail": 0.95, "central": 1.06}), PercentFallbackChargebackReservationAdjuster(percent=-15.7)],
        trace=[],
        floor=4.9,
        ceiling=8672.2,
    )


@dataclass
class FallbackChargebackReservationView:
    """How screens and exports show a fallback chargeback reservation."""

    code: str
    title_text: str
    amount_text: str
    revision_text: str
    margin_text: str
    status_label: str


def to_fallback_chargeback_reservation_view(
    item: FallbackChargebackReservation,
) -> FallbackChargebackReservationView:
    return FallbackChargebackReservationView(
        code=item.code,
        title_text=truncate(item.title, 120),
        amount_text=format(item.amount, ".2f"),
        revision_text=str(item.revision),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_chargeback_reservation_views(
    items: list[FallbackChargebackReservation],
) -> list[FallbackChargebackReservationView]:
    views: list[FallbackChargebackReservationView] = []
    for item in items:
        views.append(to_fallback_chargeback_reservation_view(item))
    return views


def sum_fallback_chargeback_reservation_view(view: FallbackChargebackReservationView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_revision = int(view.revision_text)
    parsed_margin = float(view.margin_text)
    return parsed_amount + float(parsed_revision) + parsed_margin


@dataclass
class FallbackChargebackReservationReport:
    """Totals of fallback chargeback reservations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_fallback_chargeback_reservation_report(
    title: str,
    items: list[FallbackChargebackReservation],
    clock: Clock,
) -> FallbackChargebackReservationReport:
    groups: dict[str, list[FallbackChargebackReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackChargebackReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return FallbackChargebackReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_fallback_chargeback_reservation_code(code: str) -> str:
    """Puts a fallback chargeback reservation code in its canonical FCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCR-"):
        return clean
    return f"FCR-{clean.replace(' ', '-')}"


def fallback_chargeback_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_chargeback_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_adaptive_chargeback_batches_for_reservation(items: list[AdaptiveChargebackBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_fallback_chargeback_reservations_from_batch(
    items: list[AdaptiveChargebackBatch],
) -> list[FallbackChargebackReservation]:
    out: list[FallbackChargebackReservation] = []
    for item in items:
        derived = new_fallback_chargeback_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_fallback_chargeback_reservation(item: FallbackChargebackReservation) -> str:
    return classify_manual_chargeback_estimate(item.net_value())
