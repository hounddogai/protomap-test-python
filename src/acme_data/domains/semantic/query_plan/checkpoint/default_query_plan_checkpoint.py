"""Default query plan checkpoints: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultQueryPlanCheckpointStatus(StrEnum):
    """Where a default query plan checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultQueryPlanCheckpoint:
    """A default query plan checkpoint as the query plan team keeps it."""

    code: str
    name: str
    ends_at: int
    limit: int
    weight: float
    region: str
    currency: str
    status: DefaultQueryPlanCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryPlanCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryPlanCheckpointStatus) -> bool:
        match self.status:
            case DefaultQueryPlanCheckpointStatus.DRAFT:
                match next_:
                    case DefaultQueryPlanCheckpointStatus.SUSPENDED:
                        return True
                return False
            case DefaultQueryPlanCheckpointStatus.PENDING:
                match next_:
                    case DefaultQueryPlanCheckpointStatus.SUSPENDED:
                        return True
                return False
            case DefaultQueryPlanCheckpointStatus.ACTIVE:
                match next_:
                    case DefaultQueryPlanCheckpointStatus.SUSPENDED:
                        return True
                return False
            case DefaultQueryPlanCheckpointStatus.SUSPENDED:
                return next_ == DefaultQueryPlanCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: DefaultQueryPlanCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query plan checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'default query plan checkpoint'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.ends_at) - float(self.limit), 2)

    def copy(self) -> DefaultQueryPlanCheckpoint:
        return DefaultQueryPlanCheckpoint(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            limit=self.limit,
            weight=self.weight,
            region=self.region,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_query_plan_checkpoint(code: str, name: str) -> DefaultQueryPlanCheckpoint:
    """Starts a default query plan checkpoint in status draft."""
    return DefaultQueryPlanCheckpoint(
        code=code,
        name=name,
        ends_at=0,
        limit=0,
        weight=0.0,
        region="",
        currency="",
        status=DefaultQueryPlanCheckpointStatus.DRAFT,
    )


class DefaultQueryPlanCheckpointRule(Protocol):
    """A rule a default query plan checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQueryPlanCheckpoint) -> list[str]: ...


@dataclass
class DefaultQueryPlanCheckpointRegionLengthRule:
    max_length: int

    def check(self, item: DefaultQueryPlanCheckpoint) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryPlanCheckpointRequiredRegionRule:
    message: str

    def check(self, item: DefaultQueryPlanCheckpoint) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryPlanCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: DefaultQueryPlanCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultQueryPlanCheckpointValidator:
    """Runs every rule of a default query plan checkpoint."""

    rules: list[DefaultQueryPlanCheckpointRule]

    def validate(self, item: DefaultQueryPlanCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultQueryPlanCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQueryPlanCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_query_plan_checkpoint_validator() -> DefaultQueryPlanCheckpointValidator:
    return DefaultQueryPlanCheckpointValidator(
        rules=[DefaultQueryPlanCheckpointRegionLengthRule(max_length=16), DefaultQueryPlanCheckpointRequiredRegionRule(message="default query plan checkpoint needs an entry"), DefaultQueryPlanCheckpointCodePrefixRule(prefix="OPS")],
    )


class DefaultQueryPlanCheckpointStore(Protocol):
    """Keeps default query plan checkpoints by code."""

    def find(self, code: str) -> DefaultQueryPlanCheckpoint | None: ...

    def save(self, item: DefaultQueryPlanCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQueryPlanCheckpoint]: ...


@dataclass
class MemoryDefaultQueryPlanCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQueryPlanCheckpoint]
    order: list[str]

    def find(self, code: str) -> DefaultQueryPlanCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQueryPlanCheckpoint) -> None:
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

    def list(self) -> list[DefaultQueryPlanCheckpoint]:
        out: list[DefaultQueryPlanCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_query_plan_checkpoint_store() -> DefaultQueryPlanCheckpointStore:
    return MemoryDefaultQueryPlanCheckpointStore(items={}, order=[])


@dataclass
class CachedDefaultQueryPlanCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQueryPlanCheckpointStore
    entries: dict[str, DefaultQueryPlanCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQueryPlanCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQueryPlanCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQueryPlanCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQueryPlanCheckpoint]:
        return self.inner.list()


def new_cached_default_query_plan_checkpoint_store(
    inner: MemoryDefaultQueryPlanCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DefaultQueryPlanCheckpointStore:
    return CachedDefaultQueryPlanCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQueryPlanCheckpointQuery:
    """Selects default query plan checkpoints. Empty fields match all."""

    region: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQueryPlanCheckpoint) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQueryPlanCheckpoint]) -> list[DefaultQueryPlanCheckpoint]:
        matched: list[DefaultQueryPlanCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_query_plan_checkpoints(
    store: DefaultQueryPlanCheckpointStore,
    query: DefaultQueryPlanCheckpointQuery,
) -> list[DefaultQueryPlanCheckpoint]:
    return query.apply(store.list())


@dataclass
class DefaultQueryPlanCheckpointReport:
    """Totals of default query plan checkpoints by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_default_query_plan_checkpoint_report(
    title: str,
    items: list[DefaultQueryPlanCheckpoint],
    clock: Clock,
) -> DefaultQueryPlanCheckpointReport:
    groups: dict[str, list[DefaultQueryPlanCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultQueryPlanCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return DefaultQueryPlanCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultQueryPlanCheckpointManager:
    """Moves default query plan checkpoints through their life cycle and keeps a journal of what it did."""

    store: DefaultQueryPlanCheckpointStore
    validator: DefaultQueryPlanCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query plan checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQueryPlanCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query plan checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQueryPlanCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_default_query_plan_checkpoint_manager(
    store: DefaultQueryPlanCheckpointStore,
    clock: Clock,
) -> DefaultQueryPlanCheckpointManager:
    return DefaultQueryPlanCheckpointManager(
        store=store,
        validator=default_default_query_plan_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def default_query_plan_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_default_query_plan_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_query_plan_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
