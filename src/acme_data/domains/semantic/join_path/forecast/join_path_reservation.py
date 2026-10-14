"""Join path reservations: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.preference.capped_cache_entry_template import (
    capped_cache_entry_template_weight,
)
from acme_data.domains.semantic.cache_entry.preference.strict_cache_entry_target import StrictCacheEntryTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathReservationStatus(StrEnum):
    """Where a join path reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class JoinPathReservation:
    """A join path reservation as the join path team keeps it."""

    code: str
    name: str
    threshold: float
    dataset_id: str
    row_count: int
    cost: float
    attributes: dict[str, str]
    external_ref: str
    unit: str
    ceiling: float
    status: JoinPathReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: JoinPathReservationStatus) -> bool:
        match self.status:
            case JoinPathReservationStatus.DRAFT:
                return next_ == JoinPathReservationStatus.PENDING or next_ == JoinPathReservationStatus.ACTIVE
            case JoinPathReservationStatus.PENDING:
                match next_:
                    case JoinPathReservationStatus.ACTIVE:
                        return True
                return False
            case JoinPathReservationStatus.ACTIVE:
                return next_ == JoinPathReservationStatus.SUSPENDED
            case JoinPathReservationStatus.SUSPENDED:
                return next_ == JoinPathReservationStatus.CLOSED
        return False

    def move_to(self, next_: JoinPathReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(self.ceiling - self.cost, 2)

    def copy(self) -> JoinPathReservation:
        return JoinPathReservation(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            cost=self.cost,
            attributes=self.attributes,
            external_ref=self.external_ref,
            unit=self.unit,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_join_path_reservation(code: str, name: str) -> JoinPathReservation:
    """Starts a join path reservation in status draft."""
    return JoinPathReservation(
        code=code,
        name=name,
        threshold=0.0,
        dataset_id="",
        row_count=0,
        cost=0.0,
        attributes={},
        external_ref="",
        unit="",
        ceiling=0.0,
        status=JoinPathReservationStatus.DRAFT,
    )


class JoinPathReservationStep(Protocol):
    """One step of the join path reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathReservation, value: float) -> float: ...


@dataclass
class JoinPathReservationCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: JoinPathReservation, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class MinimumJoinPathReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredJoinPathReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentJoinPathReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapJoinPathReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class JoinPathReservationEngine:
    """Runs the join path reservation steps in order and keeps a trace of each."""

    steps: list[JoinPathReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: JoinPathReservation) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_join_path_reservation_engine() -> JoinPathReservationEngine:
    return JoinPathReservationEngine(
        steps=[JoinPathReservationCeilingOffsetAdjuster(weight=1.96), MinimumJoinPathReservationAdjuster(minimum=18.3), TieredJoinPathReservationAdjuster(bounds=[899.0, 2941.0, 4917.0, 8340.0], rates=[1.01, 0.93, 1.0, 1.08]), PercentJoinPathReservationAdjuster(percent=-14.2), CapJoinPathReservationAdjuster(cap=26270.0)],
        trace=[],
        floor=3.0,
        ceiling=11133.5,
    )


@dataclass
class JoinPathReservationView:
    """How screens and exports show a join path reservation."""

    code: str
    name: str
    threshold: str
    dataset_id: str
    row_count_text: str
    cost: str
    external_ref: str
    unit: str
    ceiling_text: str
    status_label: str


def to_join_path_reservation_view(item: JoinPathReservation) -> JoinPathReservationView:
    return JoinPathReservationView(
        code=item.code,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        dataset_id=item.dataset_id,
        row_count_text=str(item.row_count),
        cost=format(item.cost, ".2f"),
        external_ref=item.external_ref,
        unit=item.unit,
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_reservation_views(items: list[JoinPathReservation]) -> list[JoinPathReservationView]:
    views: list[JoinPathReservationView] = []
    for item in items:
        views.append(to_join_path_reservation_view(item))
    return views


def sum_join_path_reservation_view(view: JoinPathReservationView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_row_count = int(view.row_count_text)
    parsed_cost = float(view.cost)
    return parsed_threshold + float(parsed_row_count) + parsed_cost


@dataclass
class JoinPathReservationReport:
    """Totals of join path reservations by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_join_path_reservation_report(
    title: str,
    items: list[JoinPathReservation],
    clock: Clock,
) -> JoinPathReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def join_path_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10325.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10325.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_join_path_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_strict_cache_entry_targets_for_reservation(items: list[StrictCacheEntryTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_join_path_reservations_from_target(items: list[StrictCacheEntryTarget]) -> list[JoinPathReservation]:
    out: list[JoinPathReservation] = []
    for item in items:
        derived = new_join_path_reservation(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_join_path_reservation(item: JoinPathReservation) -> float:
    return capped_cache_entry_template_weight(9, True)
