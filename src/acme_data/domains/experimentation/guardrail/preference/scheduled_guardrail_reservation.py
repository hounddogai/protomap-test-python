"""Scheduled guardrail reservations: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledGuardrailReservationStatus(StrEnum):
    """Where a scheduled guardrail reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledGuardrailReservation:
    """A scheduled guardrail reservation. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    column: str
    starts_at: int
    cost: float
    revision: int
    status: ScheduledGuardrailReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledGuardrailReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledGuardrailReservationStatus) -> bool:
        match self.status:
            case ScheduledGuardrailReservationStatus.CREATED:
                match next_:
                    case ScheduledGuardrailReservationStatus.RETIRED:
                        return True
                return False
            case ScheduledGuardrailReservationStatus.VALIDATED:
                match next_:
                    case ScheduledGuardrailReservationStatus.PUBLISHED | ScheduledGuardrailReservationStatus.RETIRED:
                        return True
                return False
            case ScheduledGuardrailReservationStatus.PUBLISHED:
                match next_:
                    case ScheduledGuardrailReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledGuardrailReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled guardrail reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(self.cost * float(self.revision), 2)

    def copy(self) -> ScheduledGuardrailReservation:
        return ScheduledGuardrailReservation(
            code=self.code,
            label=self.label,
            segment=self.segment,
            column=self.column,
            starts_at=self.starts_at,
            cost=self.cost,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_guardrail_reservation(code: str, label: str) -> ScheduledGuardrailReservation:
    """Starts a scheduled guardrail reservation in status created."""
    return ScheduledGuardrailReservation(
        code=code,
        label=label,
        segment="",
        column="",
        starts_at=0,
        cost=0.0,
        revision=0,
        status=ScheduledGuardrailReservationStatus.CREATED,
    )


class ScheduledGuardrailReservationRule(Protocol):
    """A rule a scheduled guardrail reservation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledGuardrailReservation) -> list[str]: ...


@dataclass
class ScheduledGuardrailReservationRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledGuardrailReservation) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledGuardrailReservationSegmentLengthRule:
    max_length: int

    def check(self, item: ScheduledGuardrailReservation) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledGuardrailReservationAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: ScheduledGuardrailReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is too long"]
        return []


@dataclass
class ScheduledGuardrailReservationValidator:
    """Runs every rule of a scheduled guardrail reservation."""

    rules: list[ScheduledGuardrailReservationRule]

    def validate(self, item: ScheduledGuardrailReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledGuardrailReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledGuardrailReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_guardrail_reservation_validator() -> ScheduledGuardrailReservationValidator:
    return ScheduledGuardrailReservationValidator(
        rules=[ScheduledGuardrailReservationRevisionRangeRule(min=80, max=1000), ScheduledGuardrailReservationSegmentLengthRule(max_length=255), ScheduledGuardrailReservationAllowedSegmentRule(allowed=["global", "rolling", "tiered"])],
    )


class ScheduledGuardrailReservationAdjuster(Protocol):
    """One step of the scheduled guardrail reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledGuardrailReservation, value: float) -> float: ...


@dataclass
class TieredScheduledGuardrailReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledGuardrailReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledGuardrailReservationRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ScheduledGuardrailReservation, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CapScheduledGuardrailReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledGuardrailReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledGuardrailReservationEngine:
    """Runs the scheduled guardrail reservation steps in order and keeps a trace of each."""

    steps: list[ScheduledGuardrailReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledGuardrailReservation) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledGuardrailReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_guardrail_reservation_engine() -> ScheduledGuardrailReservationEngine:
    return ScheduledGuardrailReservationEngine(
        steps=[TieredScheduledGuardrailReservationAdjuster(bounds=[21.0, 3016.0, 7878.0, 8841.0], rates=[1.01, 0.98, 0.94, 0.96]), ScheduledGuardrailReservationRevisionOffsetAdjuster(weight=1.83), CapScheduledGuardrailReservationAdjuster(cap=13561.0)],
        trace=[],
        floor=1.6,
        ceiling=2033.7,
    )


@dataclass
class ScheduledGuardrailReservationView:
    """How screens and exports show a scheduled guardrail reservation."""

    code_text: str
    label: str
    segment: str
    column_text: str
    starts_at_text: str
    cost: str
    revision: str
    status_label: str


def to_scheduled_guardrail_reservation_view(
    item: ScheduledGuardrailReservation,
) -> ScheduledGuardrailReservationView:
    return ScheduledGuardrailReservationView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 80),
        segment=item.segment,
        column_text=item.column,
        starts_at_text=str(item.starts_at),
        cost=format(item.cost, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_guardrail_reservation_views(
    items: list[ScheduledGuardrailReservation],
) -> list[ScheduledGuardrailReservationView]:
    views: list[ScheduledGuardrailReservationView] = []
    for item in items:
        views.append(to_scheduled_guardrail_reservation_view(item))
    return views


def sum_scheduled_guardrail_reservation_view(view: ScheduledGuardrailReservationView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_cost = float(view.cost)
    parsed_revision = int(view.revision)
    return float(parsed_starts_at) + parsed_cost + float(parsed_revision)


@dataclass
class ScheduledGuardrailReservationReport:
    """Totals of scheduled guardrail reservations by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_scheduled_guardrail_reservation_report(
    title: str,
    items: list[ScheduledGuardrailReservation],
    clock: Clock,
) -> ScheduledGuardrailReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledGuardrailReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_guardrail_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_scheduled_guardrail_reservation_code(code: str) -> str:
    """Puts a scheduled guardrail reservation code in its canonical SGR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SGR-"):
        return clean
    return f"SGR-{clean.replace(' ', '-')}"


def scheduled_guardrail_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
