"""Weighted variant checkpoints: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedVariantCheckpointStatus(StrEnum):
    """Where a weighted variant checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedVariantCheckpoint:
    """The record of a weighted variant checkpoint and its current status."""

    code: str
    label: str
    ends_at: int
    limit: int
    duration_minutes: int
    title: str
    status: WeightedVariantCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedVariantCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedVariantCheckpointStatus) -> bool:
        match self.status:
            case WeightedVariantCheckpointStatus.DRAFT:
                return next_ == WeightedVariantCheckpointStatus.CLOSED
            case WeightedVariantCheckpointStatus.PENDING:
                return next_ == WeightedVariantCheckpointStatus.ACTIVE
            case WeightedVariantCheckpointStatus.ACTIVE:
                return next_ == WeightedVariantCheckpointStatus.SUSPENDED or next_ == WeightedVariantCheckpointStatus.CLOSED
            case WeightedVariantCheckpointStatus.SUSPENDED:
                match next_:
                    case WeightedVariantCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedVariantCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted variant checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted variant checkpoint'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.duration_minutes) - float(self.limit), 2)

    def copy(self) -> WeightedVariantCheckpoint:
        return WeightedVariantCheckpoint(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_variant_checkpoint(code: str, label: str) -> WeightedVariantCheckpoint:
    """Starts a weighted variant checkpoint in status draft."""
    return WeightedVariantCheckpoint(
        code=code,
        label=label,
        ends_at=0,
        limit=0,
        duration_minutes=0,
        title="",
        status=WeightedVariantCheckpointStatus.DRAFT,
    )


class WeightedVariantCheckpointRule(Protocol):
    """A rule a weighted variant checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: WeightedVariantCheckpoint) -> list[str]: ...


@dataclass
class WeightedVariantCheckpointRequiredCodeRule:
    message: str

    def check(self, item: WeightedVariantCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantCheckpointDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedVariantCheckpoint) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedVariantCheckpointRequiredTitleRule:
    message: str

    def check(self, item: WeightedVariantCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantCheckpointValidator:
    """Runs every rule of a weighted variant checkpoint."""

    rules: list[WeightedVariantCheckpointRule]

    def validate(self, item: WeightedVariantCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedVariantCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedVariantCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_variant_checkpoint_validator() -> WeightedVariantCheckpointValidator:
    return WeightedVariantCheckpointValidator(
        rules=[WeightedVariantCheckpointRequiredCodeRule(message="weighted variant checkpoint needs this field"), WeightedVariantCheckpointDurationMinutesRangeRule(min=3600, max=86400), WeightedVariantCheckpointRequiredTitleRule(message="weighted variant checkpoint needs this field")],
    )


class WeightedVariantCheckpointStore(Protocol):
    """Keeps weighted variant checkpoints by code."""

    def find(self, code: str) -> WeightedVariantCheckpoint | None: ...

    def save(self, item: WeightedVariantCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedVariantCheckpoint]: ...


@dataclass
class MemoryWeightedVariantCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedVariantCheckpoint]
    order: list[str]

    def find(self, code: str) -> WeightedVariantCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedVariantCheckpoint) -> None:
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

    def list(self) -> list[WeightedVariantCheckpoint]:
        out: list[WeightedVariantCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_variant_checkpoint_store() -> WeightedVariantCheckpointStore:
    return MemoryWeightedVariantCheckpointStore(items={}, order=[])


@dataclass
class CachedWeightedVariantCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedVariantCheckpointStore
    entries: dict[str, WeightedVariantCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedVariantCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedVariantCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedVariantCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedVariantCheckpoint]:
        return self.inner.list()


def new_cached_weighted_variant_checkpoint_store(
    inner: MemoryWeightedVariantCheckpointStore,
    ttl: int,
    clock: Clock,
) -> WeightedVariantCheckpointStore:
    return CachedWeightedVariantCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedVariantCheckpointQuery:
    """Selects weighted variant checkpoints. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedVariantCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedVariantCheckpoint]) -> list[WeightedVariantCheckpoint]:
        matched: list[WeightedVariantCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_variant_checkpoints(
    store: WeightedVariantCheckpointStore,
    query: WeightedVariantCheckpointQuery,
) -> list[WeightedVariantCheckpoint]:
    return query.apply(store.list())


@dataclass
class WeightedVariantCheckpointReport:
    """Totals of weighted variant checkpoints by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_variant_checkpoint_report(
    title: str,
    items: list[WeightedVariantCheckpoint],
    clock: Clock,
) -> WeightedVariantCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedVariantCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedVariantCheckpointManager:
    """Moves weighted variant checkpoints through their life cycle and keeps a journal of what it did."""

    store: WeightedVariantCheckpointStore
    validator: WeightedVariantCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedVariantCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedVariantCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_weighted_variant_checkpoint_manager(
    store: WeightedVariantCheckpointStore,
    clock: Clock,
) -> WeightedVariantCheckpointManager:
    return WeightedVariantCheckpointManager(
        store=store,
        validator=default_weighted_variant_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def weighted_variant_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def weighted_variant_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50063.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50063.0:
            break
        spent += amount
        accepted += 1
    return accepted
