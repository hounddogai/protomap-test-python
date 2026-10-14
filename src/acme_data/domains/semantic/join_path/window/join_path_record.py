"""Join path records: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.tier.join_path_budget import join_path_budget_bucket
from acme_data.domains.semantic.join_path.tier.join_path_tier import JoinPathTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class JoinPathRecordStatus(StrEnum):
    """Where a join path record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class JoinPathRecord:
    """The record of a join path record and its current status."""

    code: str
    label: str
    channel: str
    maximum: float
    checksum: str
    attributes: dict[str, str]
    timezone: str
    status: JoinPathRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: JoinPathRecordStatus) -> bool:
        match self.status:
            case JoinPathRecordStatus.NEW:
                return next_ == JoinPathRecordStatus.FAILED
            case JoinPathRecordStatus.QUEUED:
                match next_:
                    case JoinPathRecordStatus.RUNNING | JoinPathRecordStatus.FAILED:
                        return True
                return False
            case JoinPathRecordStatus.RUNNING:
                return next_ == JoinPathRecordStatus.FAILED
            case JoinPathRecordStatus.DONE:
                match next_:
                    case JoinPathRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> JoinPathRecord:
        return JoinPathRecord(
            code=self.code,
            label=self.label,
            channel=self.channel,
            maximum=self.maximum,
            checksum=self.checksum,
            attributes=self.attributes,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_join_path_record(code: str, label: str) -> JoinPathRecord:
    """Starts a join path record in status new."""
    return JoinPathRecord(
        code=code,
        label=label,
        channel="",
        maximum=0.0,
        checksum="",
        attributes={},
        timezone="",
        status=JoinPathRecordStatus.NEW,
    )


class JoinPathRecordStore(Protocol):
    """Keeps join path records by code."""

    def find(self, code: str) -> JoinPathRecord | None: ...

    def save(self, item: JoinPathRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathRecord]: ...


@dataclass
class MemoryJoinPathRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathRecord]
    order: list[str]

    def find(self, code: str) -> JoinPathRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathRecord) -> None:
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

    def list(self) -> list[JoinPathRecord]:
        out: list[JoinPathRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_record_store() -> JoinPathRecordStore:
    return MemoryJoinPathRecordStore(items={}, order=[])


@dataclass
class CachedJoinPathRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathRecordStore
    entries: dict[str, JoinPathRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathRecord]:
        return self.inner.list()


def new_cached_join_path_record_store(
    inner: MemoryJoinPathRecordStore,
    ttl: int,
    clock: Clock,
) -> JoinPathRecordStore:
    return CachedJoinPathRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathRecordQuery:
    """Selects join path records. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathRecord]) -> list[JoinPathRecord]:
        matched: list[JoinPathRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_records(store: JoinPathRecordStore, query: JoinPathRecordQuery) -> list[JoinPathRecord]:
    return query.apply(store.list())


class JoinPathRecordAdjuster(Protocol):
    """One step of the join path record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathRecord, value: float) -> float: ...


@dataclass
class RoundingJoinPathRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelJoinPathRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: JoinPathRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapJoinPathRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class JoinPathRecordEngine:
    """Runs the join path record steps in order and keeps a trace of each."""

    steps: list[JoinPathRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathRecord) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[JoinPathRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_record_engine() -> JoinPathRecordEngine:
    return JoinPathRecordEngine(
        steps=[RoundingJoinPathRecordAdjuster(step=0.1), ChannelJoinPathRecordAdjuster(factors={"central": 1.32, "east": 0.71}), CapJoinPathRecordAdjuster(cap=36588.0)],
        trace=[],
        floor=3.1,
        ceiling=33151.0,
    )


@dataclass
class JoinPathRecordView:
    """How screens and exports show a join path record."""

    code: str
    label: str
    channel_text: str
    maximum: str
    checksum: str
    timezone_text: str
    status_label: str


def to_join_path_record_view(item: JoinPathRecord) -> JoinPathRecordView:
    return JoinPathRecordView(
        code=truncate(item.code, 64),
        label=item.label,
        channel_text=item.channel,
        maximum=format(item.maximum, ".2f"),
        checksum=item.checksum,
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_join_path_record_views(items: list[JoinPathRecord]) -> list[JoinPathRecordView]:
    views: list[JoinPathRecordView] = []
    for item in items:
        views.append(to_join_path_record_view(item))
    return views


def sum_join_path_record_view(view: JoinPathRecordView) -> float:
    parsed_maximum = float(view.maximum)
    return parsed_maximum


def classify_join_path_record(score: float) -> str:
    """Names the band a join path record score falls in."""
    if score < 29.3:
        return "low"
    if score < 49.0:
        return "watch"
    return "critical"


def probe_join_path_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_join_path_tiers_for_record(items: list[JoinPathTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_join_path_records_from_tier(items: list[JoinPathTier]) -> list[JoinPathRecord]:
    out: list[JoinPathRecord] = []
    for item in items:
        derived = new_join_path_record(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_join_path_record(item: JoinPathRecord) -> str:
    return join_path_budget_bucket(item.measured_value())
