"""Batched topic cycles: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.profile.dead_letter_profile import classify_dead_letter_profile
from acme_data.domains.streaming.dead_letter.profile.legacy_dead_letter_entry import LegacyDeadLetterEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedTopicCycleStatus(StrEnum):
    """Where a batched topic cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedTopicCycle:
    """One batched topic cycle, with what the planners need to act on it."""

    code: str
    label: str
    name: str
    job_id: str
    dataset_id: str
    amount: float
    status: BatchedTopicCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTopicCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedTopicCycleStatus) -> bool:
        match self.status:
            case BatchedTopicCycleStatus.IDLE:
                return next_ == BatchedTopicCycleStatus.WARMING or next_ == BatchedTopicCycleStatus.READY
            case BatchedTopicCycleStatus.WARMING:
                match next_:
                    case BatchedTopicCycleStatus.STOPPED:
                        return True
                return False
            case BatchedTopicCycleStatus.READY:
                match next_:
                    case BatchedTopicCycleStatus.DRAINING | BatchedTopicCycleStatus.STOPPED:
                        return True
                return False
            case BatchedTopicCycleStatus.DRAINING:
                return next_ == BatchedTopicCycleStatus.STOPPED
        return False

    def move_to(self, next_: BatchedTopicCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched topic cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> BatchedTopicCycle:
        return BatchedTopicCycle(
            code=self.code,
            label=self.label,
            name=self.name,
            job_id=self.job_id,
            dataset_id=self.dataset_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_topic_cycle(code: str, label: str) -> BatchedTopicCycle:
    """Starts a batched topic cycle in status idle."""
    return BatchedTopicCycle(
        code=code,
        label=label,
        name="",
        job_id="",
        dataset_id="",
        amount=0.0,
        status=BatchedTopicCycleStatus.IDLE,
    )


class BatchedTopicCycleStore(Protocol):
    """Keeps batched topic cycles by code."""

    def find(self, code: str) -> BatchedTopicCycle | None: ...

    def save(self, item: BatchedTopicCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTopicCycle]: ...


@dataclass
class MemoryBatchedTopicCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTopicCycle]
    order: list[str]

    def find(self, code: str) -> BatchedTopicCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTopicCycle) -> None:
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

    def list(self) -> list[BatchedTopicCycle]:
        out: list[BatchedTopicCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_topic_cycle_store() -> BatchedTopicCycleStore:
    return MemoryBatchedTopicCycleStore(items={}, order=[])


@dataclass
class CachedBatchedTopicCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTopicCycleStore
    entries: dict[str, BatchedTopicCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTopicCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTopicCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTopicCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTopicCycle]:
        return self.inner.list()


def new_cached_batched_topic_cycle_store(
    inner: MemoryBatchedTopicCycleStore,
    ttl: int,
    clock: Clock,
) -> BatchedTopicCycleStore:
    return CachedBatchedTopicCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BatchedTopicCycleQuery:
    """Selects batched topic cycles. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTopicCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTopicCycle]) -> list[BatchedTopicCycle]:
        matched: list[BatchedTopicCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_topic_cycles(
    store: BatchedTopicCycleStore,
    query: BatchedTopicCycleQuery,
) -> list[BatchedTopicCycle]:
    return query.apply(store.list())


@dataclass
class BatchedTopicCycleReport:
    """Totals of batched topic cycles by label."""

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


def build_batched_topic_cycle_report(
    title: str,
    items: list[BatchedTopicCycle],
    clock: Clock,
) -> BatchedTopicCycleReport:
    groups: dict[str, list[BatchedTopicCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedTopicCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedTopicCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_topic_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_topic_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_batched_topic_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-topic-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_dead_letter_entries_for_cycle(items: list[LegacyDeadLetterEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_batched_topic_cycles_from_entry(items: list[LegacyDeadLetterEntry]) -> list[BatchedTopicCycle]:
    out: list[BatchedTopicCycle] = []
    for item in items:
        derived = new_batched_topic_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_batched_topic_cycle(item: BatchedTopicCycle) -> str:
    return classify_dead_letter_profile(item.measured_value())
