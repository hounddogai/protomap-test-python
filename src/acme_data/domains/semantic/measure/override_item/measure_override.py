"""Measure overrides: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MeasureOverrideStatus(StrEnum):
    """Where a measure override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MeasureOverride:
    """The record of a measure override and its current status."""

    code: str
    label: str
    source: str
    archived: bool
    sequence: int
    partition: str
    amount: float
    ends_at: int
    job_id: str
    duration_minutes: int
    status: MeasureOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MeasureOverrideStatus) -> bool:
        match self.status:
            case MeasureOverrideStatus.OPEN:
                return next_ == MeasureOverrideStatus.RESOLVED or next_ == MeasureOverrideStatus.REOPENED
            case MeasureOverrideStatus.IN_REVIEW:
                match next_:
                    case MeasureOverrideStatus.REOPENED | MeasureOverrideStatus.ARCHIVED:
                        return True
                return False
            case MeasureOverrideStatus.RESOLVED:
                match next_:
                    case MeasureOverrideStatus.ARCHIVED:
                        return True
                return False
            case MeasureOverrideStatus.REOPENED:
                match next_:
                    case MeasureOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_exposure(self) -> float:
        return round(self.amount * float(self.ends_at), 2)

    def copy(self) -> MeasureOverride:
        return MeasureOverride(
            code=self.code,
            label=self.label,
            source=self.source,
            archived=self.archived,
            sequence=self.sequence,
            partition=self.partition,
            amount=self.amount,
            ends_at=self.ends_at,
            job_id=self.job_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_measure_override(code: str, label: str) -> MeasureOverride:
    """Starts a measure override in status open."""
    return MeasureOverride(
        code=code,
        label=label,
        source="",
        archived=False,
        sequence=0,
        partition="",
        amount=0.0,
        ends_at=0,
        job_id="",
        duration_minutes=0,
        status=MeasureOverrideStatus.OPEN,
    )


class MeasureOverrideRule(Protocol):
    """A rule a measure override must pass. Check returns its problems, or none."""

    def check(self, item: MeasureOverride) -> list[str]: ...


@dataclass
class MeasureOverrideRequiredCodeRule:
    message: str

    def check(self, item: MeasureOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureOverrideSourceLengthRule:
    max_length: int

    def check(self, item: MeasureOverride) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureOverridePartitionLengthRule:
    max_length: int

    def check(self, item: MeasureOverride) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureOverrideEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: MeasureOverride) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class MeasureOverrideRequiredLabelRule:
    message: str

    def check(self, item: MeasureOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureOverrideSequenceRangeRule:
    min: int
    max: int

    def check(self, item: MeasureOverride) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class MeasureOverrideValidator:
    """Runs every rule of a measure override."""

    rules: list[MeasureOverrideRule]

    def validate(self, item: MeasureOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_override_validator() -> MeasureOverrideValidator:
    return MeasureOverrideValidator(
        rules=[MeasureOverrideRequiredCodeRule(message="measure override needs an entry"), MeasureOverrideSourceLengthRule(max_length=32), MeasureOverridePartitionLengthRule(max_length=3600), MeasureOverrideEndsAtRangeRule(min=32, max=1000), MeasureOverrideRequiredLabelRule(message="measure override needs a value"), MeasureOverrideSequenceRangeRule(min=120, max=86400)],
    )


class MeasureOverrideStore(Protocol):
    """Keeps measure overrides by code."""

    def find(self, code: str) -> MeasureOverride | None: ...

    def save(self, item: MeasureOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureOverride]: ...


@dataclass
class MemoryMeasureOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureOverride]
    order: list[str]

    def find(self, code: str) -> MeasureOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureOverride) -> None:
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

    def list(self) -> list[MeasureOverride]:
        out: list[MeasureOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_override_store() -> MeasureOverrideStore:
    return MemoryMeasureOverrideStore(items={}, order=[])


@dataclass
class CachedMeasureOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureOverrideStore
    entries: dict[str, MeasureOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureOverride]:
        return self.inner.list()


def new_cached_measure_override_store(
    inner: MemoryMeasureOverrideStore,
    ttl: int,
    clock: Clock,
) -> MeasureOverrideStore:
    return CachedMeasureOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureOverrideQuery:
    """Selects measure overrides. Empty fields match all."""

    source: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureOverride) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureOverride]) -> list[MeasureOverride]:
        matched: list[MeasureOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_overrides(store: MeasureOverrideStore, query: MeasureOverrideQuery) -> list[MeasureOverride]:
    return query.apply(store.list())


@dataclass
class MeasureOverrideView:
    """How screens and exports show a measure override."""

    code_text: str
    label: str
    source_text: str
    archived: str
    sequence: str
    partition: str
    amount: str
    ends_at_text: str
    job_id_text: str
    duration_minutes_text: str
    status_label: str


def to_measure_override_view(item: MeasureOverride) -> MeasureOverrideView:
    return MeasureOverrideView(
        code_text=truncate(item.code, 120),
        label=item.label,
        source_text=truncate(item.source, 120),
        archived=f"{item.archived}",
        sequence=str(item.sequence),
        partition=truncate(item.partition, 80),
        amount=format(item.amount, ".2f"),
        ends_at_text=str(item.ends_at),
        job_id_text=item.job_id,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_measure_override_views(items: list[MeasureOverride]) -> list[MeasureOverrideView]:
    views: list[MeasureOverrideView] = []
    for item in items:
        views.append(to_measure_override_view(item))
    return views


def sum_measure_override_view(view: MeasureOverrideView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_amount = float(view.amount)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_sequence) + parsed_amount + float(parsed_ends_at)


@dataclass
class MeasureOverrideReport:
    """Totals of measure overrides by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_measure_override_report(title: str, items: list[MeasureOverride], clock: Clock) -> MeasureOverrideReport:
    groups: dict[str, list[MeasureOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MeasureOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return MeasureOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureOverrideService:
    """Moves measure overrides through their life cycle and keeps a journal of what it did."""

    store: MeasureOverrideStore
    validator: MeasureOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure override {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_measure_override_service(store: MeasureOverrideStore, clock: Clock) -> MeasureOverrideService:
    return MeasureOverrideService(
        store=store,
        validator=default_measure_override_validator(),
        clock=clock,
        journal=[],
    )


def measure_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28821.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28821.0:
            break
        spent += amount
        accepted += 1
    return accepted


def measure_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def measure_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
