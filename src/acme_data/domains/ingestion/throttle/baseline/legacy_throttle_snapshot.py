"""Legacy throttle snapshots: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.backfill_score.fallback_backfill_request import (
    fallback_backfill_request_bucket,
)
from acme_data.domains.ingestion.backfill.backfill_score.legacy_backfill_score import LegacyBackfillScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class LegacyThrottleSnapshotStatus(StrEnum):
    """Where a legacy throttle snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyThrottleSnapshot:
    """The record of a legacy throttle snapshot and its current status."""

    code: str
    name: str
    updated_at: int
    source: str
    retries: int
    maximum: float
    batch_size: int
    status: LegacyThrottleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyThrottleSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyThrottleSnapshotStatus) -> bool:
        match self.status:
            case LegacyThrottleSnapshotStatus.PLANNED:
                return next_ == LegacyThrottleSnapshotStatus.SCHEDULED
            case LegacyThrottleSnapshotStatus.SCHEDULED:
                match next_:
                    case LegacyThrottleSnapshotStatus.IN_PROGRESS | LegacyThrottleSnapshotStatus.COMPLETED:
                        return True
                return False
            case LegacyThrottleSnapshotStatus.IN_PROGRESS:
                return next_ == LegacyThrottleSnapshotStatus.COMPLETED or next_ == LegacyThrottleSnapshotStatus.CANCELLED
            case LegacyThrottleSnapshotStatus.COMPLETED:
                return next_ == LegacyThrottleSnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyThrottleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy throttle snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.batch_size) - float(self.updated_at), 2)

    def copy(self) -> LegacyThrottleSnapshot:
        return LegacyThrottleSnapshot(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            source=self.source,
            retries=self.retries,
            maximum=self.maximum,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_throttle_snapshot(code: str, name: str) -> LegacyThrottleSnapshot:
    """Starts a legacy throttle snapshot in status planned."""
    return LegacyThrottleSnapshot(
        code=code,
        name=name,
        updated_at=0,
        source="",
        retries=0,
        maximum=0.0,
        batch_size=0,
        status=LegacyThrottleSnapshotStatus.PLANNED,
    )


class LegacyThrottleSnapshotRule(Protocol):
    """A rule a legacy throttle snapshot must pass. Check returns its problems, or none."""

    def check(self, item: LegacyThrottleSnapshot) -> list[str]: ...


@dataclass
class LegacyThrottleSnapshotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyThrottleSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class LegacyThrottleSnapshotRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyThrottleSnapshot) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyThrottleSnapshotNameLengthRule:
    max_length: int

    def check(self, item: LegacyThrottleSnapshot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyThrottleSnapshotRequiredCodeRule:
    message: str

    def check(self, item: LegacyThrottleSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyThrottleSnapshotUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyThrottleSnapshot) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class LegacyThrottleSnapshotMaximumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyThrottleSnapshot) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class LegacyThrottleSnapshotValidator:
    """Runs every rule of a legacy throttle snapshot."""

    rules: list[LegacyThrottleSnapshotRule]

    def validate(self, item: LegacyThrottleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyThrottleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyThrottleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_throttle_snapshot_validator() -> LegacyThrottleSnapshotValidator:
    return LegacyThrottleSnapshotValidator(
        rules=[LegacyThrottleSnapshotAllowedCodeRule(allowed=["capped", "batched"]), LegacyThrottleSnapshotRetriesRangeRule(min=16, max=64), LegacyThrottleSnapshotNameLengthRule(max_length=16), LegacyThrottleSnapshotRequiredCodeRule(message="legacy throttle snapshot needs this field"), LegacyThrottleSnapshotUpdatedAtRangeRule(min=255, max=255), LegacyThrottleSnapshotMaximumRangeRule(min=6.8, max=3598.2)],
    )


class LegacyThrottleSnapshotStore(Protocol):
    """Keeps legacy throttle snapshots by code."""

    def find(self, code: str) -> LegacyThrottleSnapshot | None: ...

    def save(self, item: LegacyThrottleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyThrottleSnapshot]: ...


@dataclass
class MemoryLegacyThrottleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyThrottleSnapshot]
    order: list[str]

    def find(self, code: str) -> LegacyThrottleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyThrottleSnapshot) -> None:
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

    def list(self) -> list[LegacyThrottleSnapshot]:
        out: list[LegacyThrottleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_throttle_snapshot_store() -> LegacyThrottleSnapshotStore:
    return MemoryLegacyThrottleSnapshotStore(items={}, order=[])


@dataclass
class CachedLegacyThrottleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyThrottleSnapshotStore
    entries: dict[str, LegacyThrottleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyThrottleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyThrottleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyThrottleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyThrottleSnapshot]:
        return self.inner.list()


def new_cached_legacy_throttle_snapshot_store(
    inner: MemoryLegacyThrottleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> LegacyThrottleSnapshotStore:
    return CachedLegacyThrottleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyThrottleSnapshotQuery:
    """Selects legacy throttle snapshots. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyThrottleSnapshot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyThrottleSnapshot]) -> list[LegacyThrottleSnapshot]:
        matched: list[LegacyThrottleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_throttle_snapshots(
    store: LegacyThrottleSnapshotStore,
    query: LegacyThrottleSnapshotQuery,
) -> list[LegacyThrottleSnapshot]:
    return query.apply(store.list())


class LegacyThrottleSnapshotStep(Protocol):
    """One step of the legacy throttle snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyThrottleSnapshot, value: float) -> float: ...


@dataclass
class PercentLegacyThrottleSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyThrottleSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyThrottleSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyThrottleSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyThrottleSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyThrottleSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyThrottleSnapshotMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: LegacyThrottleSnapshot, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class LegacyThrottleSnapshotEngine:
    """Runs the legacy throttle snapshot steps in order and keeps a trace of each."""

    steps: list[LegacyThrottleSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyThrottleSnapshot) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyThrottleSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_throttle_snapshot_engine() -> LegacyThrottleSnapshotEngine:
    return LegacyThrottleSnapshotEngine(
        steps=[PercentLegacyThrottleSnapshotAdjuster(percent=1.6), TieredLegacyThrottleSnapshotAdjuster(bounds=[611.0, 8190.0, 9045.0], rates=[1.17, 1.16, 0.8]), RoundingLegacyThrottleSnapshotAdjuster(step=0.05), LegacyThrottleSnapshotMaximumOffsetAdjuster(weight=1.17)],
        trace=[],
        floor=1.8,
        ceiling=22968.7,
    )


@dataclass
class LegacyThrottleSnapshotDesk:
    """Moves legacy throttle snapshots through their life cycle and keeps a journal of what it did."""

    store: LegacyThrottleSnapshotStore
    validator: LegacyThrottleSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: LegacyThrottleSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy throttle snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyThrottleSnapshotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy throttle snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyThrottleSnapshotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy throttle snapshot {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_legacy_throttle_snapshot_desk(
    store: LegacyThrottleSnapshotStore,
    clock: Clock,
) -> LegacyThrottleSnapshotDesk:
    return LegacyThrottleSnapshotDesk(
        store=store,
        validator=default_legacy_throttle_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_throttle_snapshot_engine(),
    )


def legacy_throttle_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_legacy_throttle_snapshot_code(code: str) -> str:
    """Puts a legacy throttle snapshot code in its canonical LTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTS-"):
        return clean
    return f"LTS-{clean.replace(' ', '-')}"


def summarize_legacy_backfill_scores_for_snapshot(items: list[LegacyBackfillScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_throttle_snapshots_from_score(items: list[LegacyBackfillScore]) -> list[LegacyThrottleSnapshot]:
    out: list[LegacyThrottleSnapshot] = []
    for item in items:
        derived = new_legacy_throttle_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_legacy_throttle_snapshot(item: LegacyThrottleSnapshot) -> str:
    return fallback_backfill_request_bucket(item.net_exposure())
