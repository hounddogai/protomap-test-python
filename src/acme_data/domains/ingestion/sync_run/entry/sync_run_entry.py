"""Sync run entries: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.digest.backfill_checkpoint import backfill_checkpoint_weight
from acme_data.domains.ingestion.backfill.digest.backfill_schedule import BackfillSchedule
from acme_data.domains.ingestion.connector.connector_ledger.connector_threshold import ConnectorThreshold
from acme_data.domains.ingestion.connector.connector_ledger.fallback_connector_summary import (
    classify_fallback_connector_summary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SyncRunEntryStatus(StrEnum):
    """Where a sync run entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SyncRunEntry:
    """A sync run entry. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    segment: str
    partition: str
    column: str
    status: SyncRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SyncRunEntryStatus) -> bool:
        match self.status:
            case SyncRunEntryStatus.CREATED:
                return next_ == SyncRunEntryStatus.VALIDATED
            case SyncRunEntryStatus.VALIDATED:
                match next_:
                    case SyncRunEntryStatus.PUBLISHED | SyncRunEntryStatus.RETIRED:
                        return True
                return False
            case SyncRunEntryStatus.PUBLISHED:
                match next_:
                    case SyncRunEntryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'sync run entry'} {self.code}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> SyncRunEntry:
        return SyncRunEntry(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            segment=self.segment,
            partition=self.partition,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_sync_run_entry(code: str, name: str) -> SyncRunEntry:
    """Starts a sync run entry in status created."""
    return SyncRunEntry(
        code=code,
        name=name,
        expires_at=0,
        segment="",
        partition="",
        column="",
        status=SyncRunEntryStatus.CREATED,
    )


class SyncRunEntryRule(Protocol):
    """A rule a sync run entry must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunEntry) -> list[str]: ...


@dataclass
class SyncRunEntryCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunEntryNameLengthRule:
    max_length: int

    def check(self, item: SyncRunEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunEntryRequiredSegmentRule:
    message: str

    def check(self, item: SyncRunEntry) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunEntryPartitionLengthRule:
    max_length: int

    def check(self, item: SyncRunEntry) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SyncRunEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class SyncRunEntryRequiredNameRule:
    message: str

    def check(self, item: SyncRunEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunEntryValidator:
    """Runs every rule of a sync run entry."""

    rules: list[SyncRunEntryRule]

    def validate(self, item: SyncRunEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_entry_validator() -> SyncRunEntryValidator:
    return SyncRunEntryValidator(
        rules=[SyncRunEntryCodeLengthRule(max_length=64), SyncRunEntryNameLengthRule(max_length=3600), SyncRunEntryRequiredSegmentRule(message="sync run entry needs this field"), SyncRunEntryPartitionLengthRule(max_length=16), SyncRunEntryAllowedCodeRule(allowed=["strict"]), SyncRunEntryRequiredNameRule(message="sync run entry needs an entry")],
    )


class SyncRunEntryAdjuster(Protocol):
    """One step of the sync run entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunEntry, value: float) -> float: ...


@dataclass
class TieredSyncRunEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentSyncRunEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SyncRunEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSyncRunEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunEntryEngine:
    """Runs the sync run entry steps in order and keeps a trace of each."""

    steps: list[SyncRunEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_entry_engine(flags: Registry) -> SyncRunEntryEngine:
    return SyncRunEntryEngine(
        steps=[TieredSyncRunEntryAdjuster(bounds=[1189.0, 5589.0], rates=[1.17, 1.05]), SegmentSyncRunEntryAdjuster(factors={"online": 1.15}), FlaggedSyncRunEntryAdjuster(flags=flags, flag="sync-run-entry-capped", percent=-4.8)],
        trace=[],
        floor=2.1,
        ceiling=97078.6,
    )


@dataclass
class SyncRunEntryView:
    """How screens and exports show a sync run entry."""

    code_text: str
    name: str
    expires_at_text: str
    segment: str
    partition: str
    column_text: str
    status_label: str


def to_sync_run_entry_view(item: SyncRunEntry) -> SyncRunEntryView:
    return SyncRunEntryView(
        code_text=truncate(item.code, 80),
        name=item.name,
        expires_at_text=str(item.expires_at),
        segment=item.segment,
        partition=item.partition,
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_entry_views(items: list[SyncRunEntry]) -> list[SyncRunEntryView]:
    views: list[SyncRunEntryView] = []
    for item in items:
        views.append(to_sync_run_entry_view(item))
    return views


def sum_sync_run_entry_view(view: SyncRunEntryView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_expires_at)


@dataclass
class SyncRunEntryReport:
    """Totals of sync run entries by segment."""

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


def build_sync_run_entry_report(title: str, items: list[SyncRunEntry], clock: Clock) -> SyncRunEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def sync_run_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86732.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86732.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_sync_run_entry(score: float) -> str:
    """Names the band a sync run entry score falls in."""
    if score < 7.5:
        return "elevated"
    if score < 40.9:
        return "ok"
    if score < 59.4:
        return "medium"
    if score < 76.2:
        return "high"
    return "critical"


def sync_run_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_connector_thresholds_for_entry(items: list[ConnectorThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_sync_run_entries_from_threshold(items: list[ConnectorThreshold]) -> list[SyncRunEntry]:
    out: list[SyncRunEntry] = []
    for item in items:
        derived = new_sync_run_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_sync_run_entry(item: SyncRunEntry) -> str:
    return classify_fallback_connector_summary(item.measured_value())


def summarize_backfill_schedules_for_entry(items: list[BackfillSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_sync_run_entries_from_schedule(items: list[BackfillSchedule]) -> list[SyncRunEntry]:
    out: list[SyncRunEntry] = []
    for item in items:
        derived = new_sync_run_entry(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_sync_run_entry(item: SyncRunEntry) -> float:
    return backfill_checkpoint_weight(1, True)
