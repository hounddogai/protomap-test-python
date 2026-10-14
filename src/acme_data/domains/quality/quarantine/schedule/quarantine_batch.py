"""Quarantine batches: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QuarantineBatchStatus(StrEnum):
    """Where a quarantine batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QuarantineBatch:
    """The record of a quarantine batch and its current status."""

    code: str
    label: str
    country: str
    bytes_scanned: int
    priority: int
    cost: float
    checksum: str
    contact_email: str
    ceiling: float
    owner_team: str
    status: QuarantineBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantineBatchStatus) -> bool:
        match self.status:
            case QuarantineBatchStatus.REQUESTED:
                match next_:
                    case QuarantineBatchStatus.EXPIRED:
                        return True
                return False
            case QuarantineBatchStatus.GRANTED:
                match next_:
                    case QuarantineBatchStatus.REVOKED:
                        return True
                return False
            case QuarantineBatchStatus.REVOKED:
                return next_ == QuarantineBatchStatus.EXPIRED
        return False

    def move_to(self, next_: QuarantineBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.bytes_scanned) * float(self.priority), 2)

    def copy(self) -> QuarantineBatch:
        return QuarantineBatch(
            code=self.code,
            label=self.label,
            country=self.country,
            bytes_scanned=self.bytes_scanned,
            priority=self.priority,
            cost=self.cost,
            checksum=self.checksum,
            contact_email=self.contact_email,
            ceiling=self.ceiling,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_quarantine_batch(code: str, label: str) -> QuarantineBatch:
    """Starts a quarantine batch in status requested."""
    return QuarantineBatch(
        code=code,
        label=label,
        country="",
        bytes_scanned=0,
        priority=0,
        cost=0.0,
        checksum="",
        contact_email="",
        ceiling=0.0,
        owner_team="",
        status=QuarantineBatchStatus.REQUESTED,
    )


class QuarantineBatchStore(Protocol):
    """Keeps quarantine batches by code."""

    def find(self, code: str) -> QuarantineBatch | None: ...

    def save(self, item: QuarantineBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineBatch]: ...


@dataclass
class MemoryQuarantineBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineBatch]
    order: list[str]

    def find(self, code: str) -> QuarantineBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineBatch) -> None:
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

    def list(self) -> list[QuarantineBatch]:
        out: list[QuarantineBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_batch_store() -> QuarantineBatchStore:
    return MemoryQuarantineBatchStore(items={}, order=[])


@dataclass
class CachedQuarantineBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineBatchStore
    entries: dict[str, QuarantineBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineBatch]:
        return self.inner.list()


def new_cached_quarantine_batch_store(
    inner: MemoryQuarantineBatchStore,
    ttl: int,
    clock: Clock,
) -> QuarantineBatchStore:
    return CachedQuarantineBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineBatchQuery:
    """Selects quarantine batches. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineBatch) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineBatch]) -> list[QuarantineBatch]:
        matched: list[QuarantineBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_batches(store: QuarantineBatchStore, query: QuarantineBatchQuery) -> list[QuarantineBatch]:
    return query.apply(store.list())


class QuarantineBatchAdjuster(Protocol):
    """One step of the quarantine batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineBatch, value: float) -> float: ...


@dataclass
class PercentQuarantineBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryQuarantineBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: QuarantineBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapQuarantineBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QuarantineBatchPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: QuarantineBatch, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class QuarantineBatchEngine:
    """Runs the quarantine batch steps in order and keeps a trace of each."""

    steps: list[QuarantineBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineBatch) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_batch_engine() -> QuarantineBatchEngine:
    return QuarantineBatchEngine(
        steps=[PercentQuarantineBatchAdjuster(percent=-8.4), CountryQuarantineBatchAdjuster(factors={"east": 0.73, "north": 1.13, "south": 0.84}), CapQuarantineBatchAdjuster(cap=8462.0), QuarantineBatchPriorityOffsetAdjuster(weight=1.94)],
        trace=[],
        floor=3.6,
        ceiling=16717.3,
    )


@dataclass
class QuarantineBatchView:
    """How screens and exports show a quarantine batch."""

    code_text: str
    label_text: str
    country_text: str
    bytes_scanned: str
    priority_text: str
    cost_text: str
    checksum: str
    contact_email_text: str
    ceiling: str
    owner_team_text: str
    status_label: str


def to_quarantine_batch_view(item: QuarantineBatch) -> QuarantineBatchView:
    return QuarantineBatchView(
        code_text=item.code,
        label_text=truncate(item.label, 40),
        country_text=item.country,
        bytes_scanned=str(item.bytes_scanned),
        priority_text=str(item.priority),
        cost_text=format(item.cost, ".2f"),
        checksum=truncate(item.checksum, 40),
        contact_email_text=item.contact_email,
        ceiling=format(item.ceiling, ".2f"),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_batch_views(items: list[QuarantineBatch]) -> list[QuarantineBatchView]:
    views: list[QuarantineBatchView] = []
    for item in items:
        views.append(to_quarantine_batch_view(item))
    return views


def sum_quarantine_batch_view(view: QuarantineBatchView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_priority = int(view.priority_text)
    parsed_cost = float(view.cost_text)
    return float(parsed_bytes_scanned) + float(parsed_priority) + parsed_cost


def quarantine_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_quarantine_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def quarantine_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def quarantine_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
