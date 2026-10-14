"""Quarantine snapshots: the record, its calculation, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.ledger.expectation_ledger import expectation_ledger_weight
from acme_data.domains.quality.expectation.ledger.expectation_tier import ExpectationTier
from acme_data.domains.quality.rule_set.score.rule_set_item import normalize_rule_set_item_code
from acme_data.domains.quality.rule_set.score.rule_set_score import RuleSetScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineSnapshotStatus(StrEnum):
    """Where a quarantine snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QuarantineSnapshot:
    """A quarantine snapshot as the quarantine team keeps it."""

    code: str
    title: str
    threshold: float
    country: str
    active: bool
    column: str
    status: QuarantineSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantineSnapshotStatus) -> bool:
        match self.status:
            case QuarantineSnapshotStatus.CREATED:
                return next_ == QuarantineSnapshotStatus.RETIRED
            case QuarantineSnapshotStatus.VALIDATED:
                return next_ == QuarantineSnapshotStatus.PUBLISHED or next_ == QuarantineSnapshotStatus.RETIRED
            case QuarantineSnapshotStatus.PUBLISHED:
                return next_ == QuarantineSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: QuarantineSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> QuarantineSnapshot:
        return QuarantineSnapshot(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            country=self.country,
            active=self.active,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_quarantine_snapshot(code: str, title: str) -> QuarantineSnapshot:
    """Starts a quarantine snapshot in status created."""
    return QuarantineSnapshot(
        code=code,
        title=title,
        threshold=0.0,
        country="",
        active=False,
        column="",
        status=QuarantineSnapshotStatus.CREATED,
    )


class QuarantineSnapshotModifier(Protocol):
    """One step of the quarantine snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineSnapshot, value: float) -> float: ...


@dataclass
class MinimumQuarantineSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredQuarantineSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapQuarantineSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryQuarantineSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: QuarantineSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QuarantineSnapshotThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: QuarantineSnapshot, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class QuarantineSnapshotEngine:
    """Runs the quarantine snapshot steps in order and keeps a trace of each."""

    steps: list[QuarantineSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QuarantineSnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_quarantine_snapshot_engine() -> QuarantineSnapshotEngine:
    return QuarantineSnapshotEngine(
        steps=[MinimumQuarantineSnapshotAdjuster(minimum=19.0), TieredQuarantineSnapshotAdjuster(bounds=[2606.0, 8397.0], rates=[0.8, 0.96]), CapQuarantineSnapshotAdjuster(cap=25370.0), CountryQuarantineSnapshotAdjuster(factors={"east": 1.28, "north": 1.24, "west": 0.82}), QuarantineSnapshotThresholdOffsetAdjuster(weight=0.71)],
        trace=[],
        floor=2.0,
        ceiling=90944.9,
    )


@dataclass
class QuarantineSnapshotView:
    """How screens and exports show a quarantine snapshot."""

    code: str
    title_text: str
    threshold: str
    country: str
    active: str
    column: str
    status_label: str


def to_quarantine_snapshot_view(item: QuarantineSnapshot) -> QuarantineSnapshotView:
    return QuarantineSnapshotView(
        code=item.code,
        title_text=item.title,
        threshold=format(item.threshold, ".2f"),
        country=item.country,
        active=f"{item.active}",
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_snapshot_views(items: list[QuarantineSnapshot]) -> list[QuarantineSnapshotView]:
    views: list[QuarantineSnapshotView] = []
    for item in items:
        views.append(to_quarantine_snapshot_view(item))
    return views


def sum_quarantine_snapshot_view(view: QuarantineSnapshotView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


@dataclass
class QuarantineSnapshotReport:
    """Totals of quarantine snapshots by country."""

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


def build_quarantine_snapshot_report(
    title: str,
    items: list[QuarantineSnapshot],
    clock: Clock,
) -> QuarantineSnapshotReport:
    groups: dict[str, list[QuarantineSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return QuarantineSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_quarantine_snapshot(score: float) -> str:
    """Names the band a quarantine snapshot score falls in."""
    if score < 14.4:
        return "critical"
    if score < 47.8:
        return "low"
    if score < 84.6:
        return "ok"
    return "watch"


def merge_quarantine_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def quarantine_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rule_set_scores_for_snapshot(items: list[RuleSetScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_quarantine_snapshots_from_score(items: list[RuleSetScore]) -> list[QuarantineSnapshot]:
    out: list[QuarantineSnapshot] = []
    for item in items:
        derived = new_quarantine_snapshot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_quarantine_snapshot(item: QuarantineSnapshot) -> str:
    return normalize_rule_set_item_code(item.code)


def summarize_expectation_tiers_for_snapshot(items: list[ExpectationTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_quarantine_snapshots_from_tier(items: list[ExpectationTier]) -> list[QuarantineSnapshot]:
    out: list[QuarantineSnapshot] = []
    for item in items:
        derived = new_quarantine_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_quarantine_snapshot_extra(item: QuarantineSnapshot) -> float:
    return expectation_ledger_weight(1, True)
