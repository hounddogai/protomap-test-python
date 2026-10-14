"""Weighted backfill segments: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.cycle.manual_cursor_cycle import (
    ManualCursorCycle,
    manual_cursor_cycle_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedBackfillSegmentStatus(StrEnum):
    """Where a weighted backfill segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedBackfillSegment:
    """The record of a weighted backfill segment and its current status."""

    code: str
    name: str
    quantity: int
    owner_team: str
    archived: bool
    locale: str
    currency: str
    pinned: bool
    status: WeightedBackfillSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedBackfillSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedBackfillSegmentStatus) -> bool:
        match self.status:
            case WeightedBackfillSegmentStatus.REQUESTED:
                match next_:
                    case WeightedBackfillSegmentStatus.GRANTED | WeightedBackfillSegmentStatus.REVOKED:
                        return True
                return False
            case WeightedBackfillSegmentStatus.GRANTED:
                match next_:
                    case WeightedBackfillSegmentStatus.REVOKED:
                        return True
                return False
            case WeightedBackfillSegmentStatus.REVOKED:
                return next_ == WeightedBackfillSegmentStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedBackfillSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted backfill segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted backfill segment'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> WeightedBackfillSegment:
        return WeightedBackfillSegment(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            owner_team=self.owner_team,
            archived=self.archived,
            locale=self.locale,
            currency=self.currency,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_backfill_segment(code: str, name: str) -> WeightedBackfillSegment:
    """Starts a weighted backfill segment in status requested."""
    return WeightedBackfillSegment(
        code=code,
        name=name,
        quantity=0,
        owner_team="",
        archived=False,
        locale="",
        currency="",
        pinned=False,
        status=WeightedBackfillSegmentStatus.REQUESTED,
    )


class WeightedBackfillSegmentRule(Protocol):
    """A rule a weighted backfill segment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedBackfillSegment) -> list[str]: ...


@dataclass
class WeightedBackfillSegmentRequiredOwnerTeamRule:
    message: str

    def check(self, item: WeightedBackfillSegment) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedBackfillSegmentQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedBackfillSegment) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedBackfillSegmentRequiredNameRule:
    message: str

    def check(self, item: WeightedBackfillSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedBackfillSegmentValidator:
    """Runs every rule of a weighted backfill segment."""

    rules: list[WeightedBackfillSegmentRule]

    def validate(self, item: WeightedBackfillSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedBackfillSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedBackfillSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_backfill_segment_validator() -> WeightedBackfillSegmentValidator:
    return WeightedBackfillSegmentValidator(
        rules=[WeightedBackfillSegmentRequiredOwnerTeamRule(message="weighted backfill segment needs a value"), WeightedBackfillSegmentQuantityRangeRule(min=32, max=3600), WeightedBackfillSegmentRequiredNameRule(message="weighted backfill segment needs this field")],
    )


class WeightedBackfillSegmentModifier(Protocol):
    """One step of the weighted backfill segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedBackfillSegment, value: float) -> float: ...


@dataclass
class TieredWeightedBackfillSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedBackfillSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedBackfillSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedBackfillSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedBackfillSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedBackfillSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedBackfillSegmentEngine:
    """Runs the weighted backfill segment steps in order and keeps a trace of each."""

    steps: list[WeightedBackfillSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedBackfillSegment) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[WeightedBackfillSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_backfill_segment_engine(flags: Registry) -> WeightedBackfillSegmentEngine:
    return WeightedBackfillSegmentEngine(
        steps=[TieredWeightedBackfillSegmentAdjuster(bounds=[930.0, 5867.0, 9090.0], rates=[1.01, 0.97, 0.96]), FlaggedWeightedBackfillSegmentAdjuster(flags=flags, flag="weighted-backfill-segment-rolling", percent=6.1), RoundingWeightedBackfillSegmentAdjuster(step=0.1)],
        trace=[],
        floor=0.7,
        ceiling=51339.2,
    )


@dataclass
class WeightedBackfillSegmentView:
    """How screens and exports show a weighted backfill segment."""

    code: str
    name: str
    quantity: str
    owner_team: str
    archived: str
    locale: str
    currency: str
    pinned: str
    status_label: str


def to_weighted_backfill_segment_view(item: WeightedBackfillSegment) -> WeightedBackfillSegmentView:
    return WeightedBackfillSegmentView(
        code=item.code,
        name=item.name,
        quantity=str(item.quantity),
        owner_team=item.owner_team,
        archived=f"{item.archived}",
        locale=item.locale,
        currency=truncate(item.currency, 120),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_weighted_backfill_segment_views(items: list[WeightedBackfillSegment]) -> list[WeightedBackfillSegmentView]:
    views: list[WeightedBackfillSegmentView] = []
    for item in items:
        views.append(to_weighted_backfill_segment_view(item))
    return views


def sum_weighted_backfill_segment_view(view: WeightedBackfillSegmentView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class WeightedBackfillSegmentReport:
    """Totals of weighted backfill segments by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_weighted_backfill_segment_report(
    title: str,
    items: list[WeightedBackfillSegment],
    clock: Clock,
) -> WeightedBackfillSegmentReport:
    groups: dict[str, list[WeightedBackfillSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedBackfillSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return WeightedBackfillSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_backfill_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_weighted_backfill_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_backfill_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_backfill_segment_code(code: str) -> str:
    """Puts a weighted backfill segment code in its canonical WBS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WBS-"):
        return clean
    return f"WBS-{clean.replace(' ', '-')}"


def summarize_manual_cursor_cycles_for_segment(items: list[ManualCursorCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_weighted_backfill_segments_from_cycle(items: list[ManualCursorCycle]) -> list[WeightedBackfillSegment]:
    out: list[WeightedBackfillSegment] = []
    for item in items:
        derived = new_weighted_backfill_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_weighted_backfill_segment(item: WeightedBackfillSegment) -> str:
    return manual_cursor_cycle_bucket(item.measured_value())
