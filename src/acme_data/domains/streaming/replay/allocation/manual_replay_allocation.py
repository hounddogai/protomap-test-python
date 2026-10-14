"""Manual replay allocations: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.replay_manifest.adaptive_replay_manifest import (
    normalize_adaptive_replay_manifest_code,
)
from acme_data.domains.streaming.replay.replay_manifest.regional_replay_profile import RegionalReplayProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualReplayAllocationStatus(StrEnum):
    """Where a manual replay allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualReplayAllocation:
    """The record of a manual replay allocation and its current status."""

    code: str
    title: str
    version: int
    updated_at: int
    column: str
    status: ManualReplayAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualReplayAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualReplayAllocationStatus) -> bool:
        match self.status:
            case ManualReplayAllocationStatus.OPEN:
                return next_ == ManualReplayAllocationStatus.RESOLVED or next_ == ManualReplayAllocationStatus.REOPENED
            case ManualReplayAllocationStatus.IN_REVIEW:
                match next_:
                    case ManualReplayAllocationStatus.RESOLVED | ManualReplayAllocationStatus.ARCHIVED:
                        return True
                return False
            case ManualReplayAllocationStatus.RESOLVED:
                match next_:
                    case ManualReplayAllocationStatus.REOPENED | ManualReplayAllocationStatus.ARCHIVED:
                        return True
                return False
            case ManualReplayAllocationStatus.REOPENED:
                match next_:
                    case ManualReplayAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualReplayAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual replay allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(float(self.updated_at) * float(self.version), 2)

    def copy(self) -> ManualReplayAllocation:
        return ManualReplayAllocation(
            code=self.code,
            title=self.title,
            version=self.version,
            updated_at=self.updated_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_replay_allocation(code: str, title: str) -> ManualReplayAllocation:
    """Starts a manual replay allocation in status open."""
    return ManualReplayAllocation(
        code=code,
        title=title,
        version=0,
        updated_at=0,
        column="",
        status=ManualReplayAllocationStatus.OPEN,
    )


class ManualReplayAllocationRule(Protocol):
    """A rule a manual replay allocation must pass. Check returns its problems, or none."""

    def check(self, item: ManualReplayAllocation) -> list[str]: ...


@dataclass
class ManualReplayAllocationAllowedColumnRule:
    allowed: list[str]

    def check(self, item: ManualReplayAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is below minimum"]
        return []


@dataclass
class ManualReplayAllocationCodePrefixRule:
    prefix: str

    def check(self, item: ManualReplayAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualReplayAllocationTitleLengthRule:
    max_length: int

    def check(self, item: ManualReplayAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualReplayAllocationRequiredTitleRule:
    message: str

    def check(self, item: ManualReplayAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayAllocationColumnLengthRule:
    max_length: int

    def check(self, item: ManualReplayAllocation) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualReplayAllocationValidator:
    """Runs every rule of a manual replay allocation."""

    rules: list[ManualReplayAllocationRule]

    def validate(self, item: ManualReplayAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualReplayAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualReplayAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_replay_allocation_validator() -> ManualReplayAllocationValidator:
    return ManualReplayAllocationValidator(
        rules=[ManualReplayAllocationAllowedColumnRule(allowed=["batched"]), ManualReplayAllocationCodePrefixRule(prefix="OPS"), ManualReplayAllocationTitleLengthRule(max_length=64), ManualReplayAllocationRequiredTitleRule(message="manual replay allocation needs an entry"), ManualReplayAllocationColumnLengthRule(max_length=255)],
    )


class ManualReplayAllocationStore(Protocol):
    """Keeps manual replay allocations by code."""

    def find(self, code: str) -> ManualReplayAllocation | None: ...

    def save(self, item: ManualReplayAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualReplayAllocation]: ...


@dataclass
class MemoryManualReplayAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualReplayAllocation]
    order: list[str]

    def find(self, code: str) -> ManualReplayAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualReplayAllocation) -> None:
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

    def list(self) -> list[ManualReplayAllocation]:
        out: list[ManualReplayAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_replay_allocation_store() -> ManualReplayAllocationStore:
    return MemoryManualReplayAllocationStore(items={}, order=[])


@dataclass
class CachedManualReplayAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualReplayAllocationStore
    entries: dict[str, ManualReplayAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualReplayAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualReplayAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualReplayAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualReplayAllocation]:
        return self.inner.list()


def new_cached_manual_replay_allocation_store(
    inner: MemoryManualReplayAllocationStore,
    ttl: int,
    clock: Clock,
) -> ManualReplayAllocationStore:
    return CachedManualReplayAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualReplayAllocationQuery:
    """Selects manual replay allocations. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualReplayAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualReplayAllocation]) -> list[ManualReplayAllocation]:
        matched: list[ManualReplayAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_replay_allocations(
    store: ManualReplayAllocationStore,
    query: ManualReplayAllocationQuery,
) -> list[ManualReplayAllocation]:
    return query.apply(store.list())


@dataclass
class ManualReplayAllocationReport:
    """Totals of manual replay allocations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_replay_allocation_report(
    title: str,
    items: list[ManualReplayAllocation],
    clock: Clock,
) -> ManualReplayAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualReplayAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_replay_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_manual_replay_allocation(score: float) -> str:
    """Names the band a manual replay allocation score falls in."""
    if score < 10.6:
        return "elevated"
    if score < 25.2:
        return "watch"
    if score < 46.7:
        return "medium"
    return "critical"


def normalize_manual_replay_allocation_code(code: str) -> str:
    """Puts a manual replay allocation code in its canonical MRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRA-"):
        return clean
    return f"MRA-{clean.replace(' ', '-')}"


def summarize_regional_replay_profiles_for_allocation(items: list[RegionalReplayProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_manual_replay_allocations_from_profile(
    items: list[RegionalReplayProfile],
) -> list[ManualReplayAllocation]:
    out: list[ManualReplayAllocation] = []
    for item in items:
        derived = new_manual_replay_allocation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_manual_replay_allocation(item: ManualReplayAllocation) -> str:
    return normalize_adaptive_replay_manifest_code(item.code)
