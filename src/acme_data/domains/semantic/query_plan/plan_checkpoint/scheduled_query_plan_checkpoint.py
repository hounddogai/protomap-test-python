"""Scheduled query plan checkpoints: the record, its validation rules, stores, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.checkpoint.legacy_query_plan_target import (
    classify_legacy_query_plan_target,
)
from acme_data.domains.semantic.query_plan.checkpoint.seasonal_query_plan_agreement import (
    SeasonalQueryPlanAgreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledQueryPlanCheckpointStatus(StrEnum):
    """Where a scheduled query plan checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledQueryPlanCheckpoint:
    """The record of a scheduled query plan checkpoint and its current status."""

    code: str
    name: str
    segment: str
    schema_version: int
    archived: bool
    checksum: str
    duration_minutes: int
    column: str
    category: str
    margin: float
    status: ScheduledQueryPlanCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryPlanCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryPlanCheckpointStatus) -> bool:
        match self.status:
            case ScheduledQueryPlanCheckpointStatus.NEW:
                return next_ == ScheduledQueryPlanCheckpointStatus.QUEUED
            case ScheduledQueryPlanCheckpointStatus.QUEUED:
                match next_:
                    case ScheduledQueryPlanCheckpointStatus.DONE:
                        return True
                return False
            case ScheduledQueryPlanCheckpointStatus.RUNNING:
                match next_:
                    case ScheduledQueryPlanCheckpointStatus.DONE | ScheduledQueryPlanCheckpointStatus.FAILED:
                        return True
                return False
            case ScheduledQueryPlanCheckpointStatus.DONE:
                return next_ == ScheduledQueryPlanCheckpointStatus.FAILED
        return False

    def move_to(self, next_: ScheduledQueryPlanCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query plan checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.schema_version) - self.margin, 2)

    def copy(self) -> ScheduledQueryPlanCheckpoint:
        return ScheduledQueryPlanCheckpoint(
            code=self.code,
            name=self.name,
            segment=self.segment,
            schema_version=self.schema_version,
            archived=self.archived,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            column=self.column,
            category=self.category,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_query_plan_checkpoint(code: str, name: str) -> ScheduledQueryPlanCheckpoint:
    """Starts a scheduled query plan checkpoint in status new."""
    return ScheduledQueryPlanCheckpoint(
        code=code,
        name=name,
        segment="",
        schema_version=0,
        archived=False,
        checksum="",
        duration_minutes=0,
        column="",
        category="",
        margin=0.0,
        status=ScheduledQueryPlanCheckpointStatus.NEW,
    )


class ScheduledQueryPlanCheckpointRule(Protocol):
    """A rule a scheduled query plan checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQueryPlanCheckpoint) -> list[str]: ...


@dataclass
class ScheduledQueryPlanCheckpointArchivedGuardRule:
    limit: int

    def check(self, item: ScheduledQueryPlanCheckpoint) -> list[str]:
        if item.archived and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while archived"]
        return []


@dataclass
class ScheduledQueryPlanCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledQueryPlanCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledQueryPlanCheckpointRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledQueryPlanCheckpoint) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQueryPlanCheckpointDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledQueryPlanCheckpoint) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledQueryPlanCheckpointValidator:
    """Runs every rule of a scheduled query plan checkpoint."""

    rules: list[ScheduledQueryPlanCheckpointRule]

    def validate(self, item: ScheduledQueryPlanCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledQueryPlanCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQueryPlanCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_query_plan_checkpoint_validator() -> ScheduledQueryPlanCheckpointValidator:
    return ScheduledQueryPlanCheckpointValidator(
        rules=[ScheduledQueryPlanCheckpointArchivedGuardRule(limit=3600), ScheduledQueryPlanCheckpointCodePrefixRule(prefix="Q"), ScheduledQueryPlanCheckpointRequiredChecksumRule(message="scheduled query plan checkpoint needs an entry"), ScheduledQueryPlanCheckpointDurationMinutesRangeRule(min=120, max=86400)],
    )


class ScheduledQueryPlanCheckpointStore(Protocol):
    """Keeps scheduled query plan checkpoints by code."""

    def find(self, code: str) -> ScheduledQueryPlanCheckpoint | None: ...

    def save(self, item: ScheduledQueryPlanCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQueryPlanCheckpoint]: ...


@dataclass
class MemoryScheduledQueryPlanCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQueryPlanCheckpoint]
    order: list[str]

    def find(self, code: str) -> ScheduledQueryPlanCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQueryPlanCheckpoint) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ScheduledQueryPlanCheckpoint]:
        out: list[ScheduledQueryPlanCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_query_plan_checkpoint_store() -> ScheduledQueryPlanCheckpointStore:
    return MemoryScheduledQueryPlanCheckpointStore(items={}, order=[])


@dataclass
class CachedScheduledQueryPlanCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQueryPlanCheckpointStore
    entries: dict[str, ScheduledQueryPlanCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQueryPlanCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQueryPlanCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQueryPlanCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQueryPlanCheckpoint]:
        return self.inner.list()


def new_cached_scheduled_query_plan_checkpoint_store(
    inner: MemoryScheduledQueryPlanCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQueryPlanCheckpointStore:
    return CachedScheduledQueryPlanCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQueryPlanCheckpointQuery:
    """Selects scheduled query plan checkpoints. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQueryPlanCheckpoint) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQueryPlanCheckpoint]) -> list[ScheduledQueryPlanCheckpoint]:
        matched: list[ScheduledQueryPlanCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_query_plan_checkpoints(
    store: ScheduledQueryPlanCheckpointStore,
    query: ScheduledQueryPlanCheckpointQuery,
) -> list[ScheduledQueryPlanCheckpoint]:
    return query.apply(store.list())


@dataclass
class ScheduledQueryPlanCheckpointReport:
    """Totals of scheduled query plan checkpoints by segment."""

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


def build_scheduled_query_plan_checkpoint_report(
    title: str,
    items: list[ScheduledQueryPlanCheckpoint],
    clock: Clock,
) -> ScheduledQueryPlanCheckpointReport:
    groups: dict[str, list[ScheduledQueryPlanCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledQueryPlanCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return ScheduledQueryPlanCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_query_plan_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9615.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9615.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_query_plan_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_query_plan_checkpoint_code(code: str) -> str:
    """Puts a scheduled query plan checkpoint code in its canonical SQPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQPC-"):
        return clean
    return f"SQPC-{clean.replace(' ', '-')}"


def classify_scheduled_query_plan_checkpoint(score: float) -> str:
    """Names the band a scheduled query plan checkpoint score falls in."""
    if score < 12.2:
        return "elevated"
    if score < 76.3:
        return "critical"
    if score < 90.8:
        return "minimal"
    if score < 95.9:
        return "low"
    return "high"


def summarize_seasonal_query_plan_agreements_for_checkpoint(
    items: list[SeasonalQueryPlanAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_scheduled_query_plan_checkpoints_from_agreement(
    items: list[SeasonalQueryPlanAgreement],
) -> list[ScheduledQueryPlanCheckpoint]:
    out: list[ScheduledQueryPlanCheckpoint] = []
    for item in items:
        derived = new_scheduled_query_plan_checkpoint(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_scheduled_query_plan_checkpoint(item: ScheduledQueryPlanCheckpoint) -> str:
    return classify_legacy_query_plan_target(item.projected_value())
