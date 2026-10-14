"""Capped throttle milestones: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.baseline.legacy_throttle_cycle import normalize_legacy_throttle_cycle_code
from acme_data.domains.ingestion.throttle.baseline.legacy_throttle_snapshot import LegacyThrottleSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedThrottleMilestoneStatus(StrEnum):
    """Where a capped throttle milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedThrottleMilestone:
    """A capped throttle milestone. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    notes: str
    column: str
    attempts: int
    threshold: float
    status: CappedThrottleMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedThrottleMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedThrottleMilestoneStatus) -> bool:
        match self.status:
            case CappedThrottleMilestoneStatus.PROPOSED:
                match next_:
                    case CappedThrottleMilestoneStatus.APPROVED | CappedThrottleMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case CappedThrottleMilestoneStatus.APPROVED:
                match next_:
                    case CappedThrottleMilestoneStatus.REJECTED | CappedThrottleMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case CappedThrottleMilestoneStatus.REJECTED:
                return next_ == CappedThrottleMilestoneStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedThrottleMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped throttle milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(float(self.attempts) - float(self.expires_at), 2)

    def copy(self) -> CappedThrottleMilestone:
        return CappedThrottleMilestone(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            notes=self.notes,
            column=self.column,
            attempts=self.attempts,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_throttle_milestone(code: str, name: str) -> CappedThrottleMilestone:
    """Starts a capped throttle milestone in status proposed."""
    return CappedThrottleMilestone(
        code=code,
        name=name,
        expires_at=0,
        notes="",
        column="",
        attempts=0,
        threshold=0.0,
        status=CappedThrottleMilestoneStatus.PROPOSED,
    )


class CappedThrottleMilestoneStore(Protocol):
    """Keeps capped throttle milestones by code."""

    def find(self, code: str) -> CappedThrottleMilestone | None: ...

    def save(self, item: CappedThrottleMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedThrottleMilestone]: ...


@dataclass
class MemoryCappedThrottleMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedThrottleMilestone]
    order: list[str]

    def find(self, code: str) -> CappedThrottleMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedThrottleMilestone) -> None:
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

    def list(self) -> list[CappedThrottleMilestone]:
        out: list[CappedThrottleMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_throttle_milestone_store() -> CappedThrottleMilestoneStore:
    return MemoryCappedThrottleMilestoneStore(items={}, order=[])


@dataclass
class CachedCappedThrottleMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedThrottleMilestoneStore
    entries: dict[str, CappedThrottleMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedThrottleMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedThrottleMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedThrottleMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedThrottleMilestone]:
        return self.inner.list()


def new_cached_capped_throttle_milestone_store(
    inner: MemoryCappedThrottleMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CappedThrottleMilestoneStore:
    return CachedCappedThrottleMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedThrottleMilestoneQuery:
    """Selects capped throttle milestones. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedThrottleMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedThrottleMilestone]) -> list[CappedThrottleMilestone]:
        matched: list[CappedThrottleMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_throttle_milestones(
    store: CappedThrottleMilestoneStore,
    query: CappedThrottleMilestoneQuery,
) -> list[CappedThrottleMilestone]:
    return query.apply(store.list())


@dataclass
class CappedThrottleMilestoneReport:
    """Totals of capped throttle milestones by name."""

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


def build_capped_throttle_milestone_report(
    title: str,
    items: list[CappedThrottleMilestone],
    clock: Clock,
) -> CappedThrottleMilestoneReport:
    groups: dict[str, list[CappedThrottleMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedThrottleMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return CappedThrottleMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_capped_throttle_milestone_code(code: str) -> str:
    """Puts a capped throttle milestone code in its canonical CTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CTM-"):
        return clean
    return f"CTM-{clean.replace(' ', '-')}"


def capped_throttle_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def capped_throttle_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48796.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48796.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_throttle_snapshots_for_milestone(items: list[LegacyThrottleSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_capped_throttle_milestones_from_snapshot(
    items: list[LegacyThrottleSnapshot],
) -> list[CappedThrottleMilestone]:
    out: list[CappedThrottleMilestone] = []
    for item in items:
        derived = new_capped_throttle_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_capped_throttle_milestone(item: CappedThrottleMilestone) -> str:
    return normalize_legacy_throttle_cycle_code(item.code)
