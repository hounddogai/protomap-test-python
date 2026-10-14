"""Cell run reservations: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.review.tiered_snapshot_review import (
    TieredSnapshotReview,
    classify_tiered_snapshot_review,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunReservationStatus(StrEnum):
    """Where a cell run reservation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CellRunReservation:
    """One cell run reservation, with what the planners need to act on it."""

    code: str
    label: str
    minimum: float
    attempts: int
    version: int
    channel: str
    status: CellRunReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunReservationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CellRunReservationStatus) -> bool:
        match self.status:
            case CellRunReservationStatus.PROPOSED:
                return next_ == CellRunReservationStatus.APPROVED or next_ == CellRunReservationStatus.REJECTED
            case CellRunReservationStatus.APPROVED:
                match next_:
                    case CellRunReservationStatus.REJECTED | CellRunReservationStatus.WITHDRAWN:
                        return True
                return False
            case CellRunReservationStatus.REJECTED:
                match next_:
                    case CellRunReservationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(float(self.version) * float(self.attempts), 2)

    def copy(self) -> CellRunReservation:
        return CellRunReservation(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            attempts=self.attempts,
            version=self.version,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cell_run_reservation(code: str, label: str) -> CellRunReservation:
    """Starts a cell run reservation in status proposed."""
    return CellRunReservation(
        code=code,
        label=label,
        minimum=0.0,
        attempts=0,
        version=0,
        channel="",
        status=CellRunReservationStatus.PROPOSED,
    )


class CellRunReservationRule(Protocol):
    """A rule a cell run reservation must pass. Check returns its problems, or none."""

    def check(self, item: CellRunReservation) -> list[str]: ...


@dataclass
class CellRunReservationAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: CellRunReservation) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunReservationRequiredCodeRule:
    message: str

    def check(self, item: CellRunReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunReservationRequiredChannelRule:
    message: str

    def check(self, item: CellRunReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunReservationValidator:
    """Runs every rule of a cell run reservation."""

    rules: list[CellRunReservationRule]

    def validate(self, item: CellRunReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_reservation_validator() -> CellRunReservationValidator:
    return CellRunReservationValidator(
        rules=[CellRunReservationAttemptsRangeRule(min=64, max=86400), CellRunReservationRequiredCodeRule(message="cell run reservation needs this field"), CellRunReservationRequiredChannelRule(message="cell run reservation needs an entry")],
    )


class CellRunReservationStep(Protocol):
    """One step of the cell run reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunReservation, value: float) -> float: ...


@dataclass
class TieredCellRunReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCellRunReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCellRunReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CellRunReservationVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: CellRunReservation, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedCellRunReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCellRunReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CellRunReservationEngine:
    """Runs the cell run reservation steps in order and keeps a trace of each."""

    steps: list[CellRunReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunReservation) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[CellRunReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_reservation_engine(flags: Registry) -> CellRunReservationEngine:
    return CellRunReservationEngine(
        steps=[TieredCellRunReservationAdjuster(bounds=[1816.0, 3437.0, 6413.0, 9041.0], rates=[0.98, 1.13, 1.16, 1.19]), PercentCellRunReservationAdjuster(percent=1.7), MinimumCellRunReservationAdjuster(minimum=10.5), CellRunReservationVersionOffsetAdjuster(weight=0.5), FlaggedCellRunReservationAdjuster(flags=flags, flag="cell-run-reservation-regional", percent=-0.7), RoundingCellRunReservationAdjuster(step=5.0)],
        trace=[],
        floor=1.8,
        ceiling=14375.1,
    )


@dataclass
class CellRunReservationView:
    """How screens and exports show a cell run reservation."""

    code: str
    label: str
    minimum: str
    attempts: str
    version: str
    channel_text: str
    status_label: str


def to_cell_run_reservation_view(item: CellRunReservation) -> CellRunReservationView:
    return CellRunReservationView(
        code=item.code,
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        attempts=str(item.attempts),
        version=str(item.version),
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_reservation_views(items: list[CellRunReservation]) -> list[CellRunReservationView]:
    views: list[CellRunReservationView] = []
    for item in items:
        views.append(to_cell_run_reservation_view(item))
    return views


def sum_cell_run_reservation_view(view: CellRunReservationView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_attempts = int(view.attempts)
    parsed_version = int(view.version)
    return parsed_minimum + float(parsed_attempts) + float(parsed_version)


@dataclass
class CellRunReservationReport:
    """Totals of cell run reservations by channel."""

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


def build_cell_run_reservation_report(
    title: str,
    items: list[CellRunReservation],
    clock: Clock,
) -> CellRunReservationReport:
    groups: dict[str, list[CellRunReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return CellRunReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64052.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64052.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_cell_run_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_cell_run_reservation_code(code: str) -> str:
    """Puts a cell run reservation code in its canonical CRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRR-"):
        return clean
    return f"CRR-{clean.replace(' ', '-')}"


def classify_cell_run_reservation(score: float) -> str:
    """Names the band a cell run reservation score falls in."""
    if score < 36.0:
        return "ok"
    if score < 36.2:
        return "minimal"
    if score < 76.1:
        return "critical"
    return "medium"


def summarize_tiered_snapshot_reviews_for_reservation(items: list[TieredSnapshotReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_cell_run_reservations_from_review(items: list[TieredSnapshotReview]) -> list[CellRunReservation]:
    out: list[CellRunReservation] = []
    for item in items:
        derived = new_cell_run_reservation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_cell_run_reservation(item: CellRunReservation) -> str:
    return classify_tiered_snapshot_review(item.weighted_volume())
