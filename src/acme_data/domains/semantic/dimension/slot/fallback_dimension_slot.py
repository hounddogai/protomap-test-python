"""Fallback dimension slots: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.tier.join_path_budget import join_path_budget_bucket
from acme_data.domains.semantic.join_path.tier.join_path_tier import JoinPathTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackDimensionSlotStatus(StrEnum):
    """Where a fallback dimension slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackDimensionSlot:
    """The record of a fallback dimension slot and its current status."""

    code: str
    name: str
    column: str
    title: str
    bytes_scanned: int
    approved: bool
    updated_at: int
    description: str
    revision: int
    notes: str
    floor_value: float
    status: FallbackDimensionSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDimensionSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackDimensionSlotStatus) -> bool:
        match self.status:
            case FallbackDimensionSlotStatus.DRAFT:
                match next_:
                    case FallbackDimensionSlotStatus.PENDING:
                        return True
                return False
            case FallbackDimensionSlotStatus.PENDING:
                match next_:
                    case FallbackDimensionSlotStatus.CLOSED:
                        return True
                return False
            case FallbackDimensionSlotStatus.ACTIVE:
                match next_:
                    case FallbackDimensionSlotStatus.CLOSED:
                        return True
                return False
            case FallbackDimensionSlotStatus.SUSPENDED:
                match next_:
                    case FallbackDimensionSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackDimensionSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback dimension slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.updated_at) - self.floor_value, 2)

    def copy(self) -> FallbackDimensionSlot:
        return FallbackDimensionSlot(
            code=self.code,
            name=self.name,
            column=self.column,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            approved=self.approved,
            updated_at=self.updated_at,
            description=self.description,
            revision=self.revision,
            notes=self.notes,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_dimension_slot(code: str, name: str) -> FallbackDimensionSlot:
    """Starts a fallback dimension slot in status draft."""
    return FallbackDimensionSlot(
        code=code,
        name=name,
        column="",
        title="",
        bytes_scanned=0,
        approved=False,
        updated_at=0,
        description="",
        revision=0,
        notes="",
        floor_value=0.0,
        status=FallbackDimensionSlotStatus.DRAFT,
    )


class FallbackDimensionSlotRule(Protocol):
    """A rule a fallback dimension slot must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDimensionSlot) -> list[str]: ...


@dataclass
class FallbackDimensionSlotTitleLengthRule:
    max_length: int

    def check(self, item: FallbackDimensionSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDimensionSlotColumnLengthRule:
    max_length: int

    def check(self, item: FallbackDimensionSlot) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDimensionSlotRequiredColumnRule:
    message: str

    def check(self, item: FallbackDimensionSlot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDimensionSlotRequiredTitleRule:
    message: str

    def check(self, item: FallbackDimensionSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDimensionSlotAllowedNotesRule:
    allowed: list[str]

    def check(self, item: FallbackDimensionSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is duplicated"]
        return []


@dataclass
class FallbackDimensionSlotCodeLengthRule:
    max_length: int

    def check(self, item: FallbackDimensionSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDimensionSlotValidator:
    """Runs every rule of a fallback dimension slot."""

    rules: list[FallbackDimensionSlotRule]

    def validate(self, item: FallbackDimensionSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackDimensionSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDimensionSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_dimension_slot_validator() -> FallbackDimensionSlotValidator:
    return FallbackDimensionSlotValidator(
        rules=[FallbackDimensionSlotTitleLengthRule(max_length=32), FallbackDimensionSlotColumnLengthRule(max_length=80), FallbackDimensionSlotRequiredColumnRule(message="fallback dimension slot needs this field"), FallbackDimensionSlotRequiredTitleRule(message="fallback dimension slot needs an entry"), FallbackDimensionSlotAllowedNotesRule(allowed=["regional", "regional", "adaptive"]), FallbackDimensionSlotCodeLengthRule(max_length=80)],
    )


class FallbackDimensionSlotStore(Protocol):
    """Keeps fallback dimension slots by code."""

    def find(self, code: str) -> FallbackDimensionSlot | None: ...

    def save(self, item: FallbackDimensionSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDimensionSlot]: ...


@dataclass
class MemoryFallbackDimensionSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDimensionSlot]
    order: list[str]

    def find(self, code: str) -> FallbackDimensionSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDimensionSlot) -> None:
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

    def list(self) -> list[FallbackDimensionSlot]:
        out: list[FallbackDimensionSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_dimension_slot_store() -> FallbackDimensionSlotStore:
    return MemoryFallbackDimensionSlotStore(items={}, order=[])


@dataclass
class CachedFallbackDimensionSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDimensionSlotStore
    entries: dict[str, FallbackDimensionSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDimensionSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDimensionSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDimensionSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDimensionSlot]:
        return self.inner.list()


def new_cached_fallback_dimension_slot_store(
    inner: MemoryFallbackDimensionSlotStore,
    ttl: int,
    clock: Clock,
) -> FallbackDimensionSlotStore:
    return CachedFallbackDimensionSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDimensionSlotQuery:
    """Selects fallback dimension slots. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDimensionSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDimensionSlot]) -> list[FallbackDimensionSlot]:
        matched: list[FallbackDimensionSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_dimension_slots(
    store: FallbackDimensionSlotStore,
    query: FallbackDimensionSlotQuery,
) -> list[FallbackDimensionSlot]:
    return query.apply(store.list())


@dataclass
class FallbackDimensionSlotView:
    """How screens and exports show a fallback dimension slot."""

    code_text: str
    name_text: str
    column: str
    title: str
    bytes_scanned: str
    approved: str
    updated_at: str
    description: str
    revision: str
    notes_text: str
    floor_value: str
    status_label: str


def to_fallback_dimension_slot_view(item: FallbackDimensionSlot) -> FallbackDimensionSlotView:
    return FallbackDimensionSlotView(
        code_text=item.code,
        name_text=item.name,
        column=item.column,
        title=item.title,
        bytes_scanned=str(item.bytes_scanned),
        approved=f"{item.approved}",
        updated_at=str(item.updated_at),
        description=item.description,
        revision=str(item.revision),
        notes_text=truncate(item.notes, 80),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_dimension_slot_views(items: list[FallbackDimensionSlot]) -> list[FallbackDimensionSlotView]:
    views: list[FallbackDimensionSlotView] = []
    for item in items:
        views.append(to_fallback_dimension_slot_view(item))
    return views


def sum_fallback_dimension_slot_view(view: FallbackDimensionSlotView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_updated_at = int(view.updated_at)
    parsed_revision = int(view.revision)
    return float(parsed_bytes_scanned) + float(parsed_updated_at) + float(parsed_revision)


@dataclass
class FallbackDimensionSlotReport:
    """Totals of fallback dimension slots by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_fallback_dimension_slot_report(
    title: str,
    items: list[FallbackDimensionSlot],
    clock: Clock,
) -> FallbackDimensionSlotReport:
    groups: dict[str, list[FallbackDimensionSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackDimensionSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return FallbackDimensionSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackDimensionSlotManager:
    """Moves fallback dimension slots through their life cycle and keeps a journal of what it did."""

    store: FallbackDimensionSlotStore
    validator: FallbackDimensionSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dimension slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDimensionSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dimension slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDimensionSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_dimension_slot_manager(
    store: FallbackDimensionSlotStore,
    clock: Clock,
) -> FallbackDimensionSlotManager:
    return FallbackDimensionSlotManager(
        store=store,
        validator=default_fallback_dimension_slot_validator(),
        clock=clock,
        journal=[],
    )


def probe_fallback_dimension_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-dimension-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_dimension_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_join_path_tiers_for_slot(items: list[JoinPathTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_fallback_dimension_slots_from_tier(items: list[JoinPathTier]) -> list[FallbackDimensionSlot]:
    out: list[FallbackDimensionSlot] = []
    for item in items:
        derived = new_fallback_dimension_slot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_fallback_dimension_slot(item: FallbackDimensionSlot) -> str:
    return join_path_budget_bucket(item.projected_value())
