"""Warehouse credit snapshots: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class WarehouseCreditSnapshotStatus(StrEnum):
    """Where a warehouse credit snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WarehouseCreditSnapshot:
    """The record of a warehouse credit snapshot and its current status."""

    code: str
    title: str
    external_ref: str
    discount: float
    channel: str
    grace_days: int
    attempts: int
    watermark: int
    threshold: float
    owner_team: str
    status: WarehouseCreditSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditSnapshotStatus) -> bool:
        match self.status:
            case WarehouseCreditSnapshotStatus.REQUESTED:
                match next_:
                    case WarehouseCreditSnapshotStatus.REVOKED:
                        return True
                return False
            case WarehouseCreditSnapshotStatus.GRANTED:
                return next_ == WarehouseCreditSnapshotStatus.REVOKED or next_ == WarehouseCreditSnapshotStatus.EXPIRED
            case WarehouseCreditSnapshotStatus.REVOKED:
                return next_ == WarehouseCreditSnapshotStatus.EXPIRED
        return False

    def move_to(self, next_: WarehouseCreditSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'warehouse credit snapshot'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.threshold - float(self.attempts), 2)

    def copy(self) -> WarehouseCreditSnapshot:
        return WarehouseCreditSnapshot(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            discount=self.discount,
            channel=self.channel,
            grace_days=self.grace_days,
            attempts=self.attempts,
            watermark=self.watermark,
            threshold=self.threshold,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_warehouse_credit_snapshot(code: str, title: str) -> WarehouseCreditSnapshot:
    """Starts a warehouse credit snapshot in status requested."""
    return WarehouseCreditSnapshot(
        code=code,
        title=title,
        external_ref="",
        discount=0.0,
        channel="",
        grace_days=0,
        attempts=0,
        watermark=0,
        threshold=0.0,
        owner_team="",
        status=WarehouseCreditSnapshotStatus.REQUESTED,
    )


class WarehouseCreditSnapshotRule(Protocol):
    """A rule a warehouse credit snapshot must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditSnapshot) -> list[str]: ...


@dataclass
class WarehouseCreditSnapshotAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WarehouseCreditSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class WarehouseCreditSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditSnapshotExternalRefLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditSnapshot) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditSnapshotWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditSnapshot) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditSnapshotValidator:
    """Runs every rule of a warehouse credit snapshot."""

    rules: list[WarehouseCreditSnapshotRule]

    def validate(self, item: WarehouseCreditSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_snapshot_validator() -> WarehouseCreditSnapshotValidator:
    return WarehouseCreditSnapshotValidator(
        rules=[WarehouseCreditSnapshotAllowedTitleRule(allowed=["tiered", "default", "global"]), WarehouseCreditSnapshotCodeLengthRule(max_length=3600), WarehouseCreditSnapshotExternalRefLengthRule(max_length=64), WarehouseCreditSnapshotTitleLengthRule(max_length=64), WarehouseCreditSnapshotWatermarkRangeRule(min=16, max=32)],
    )


class WarehouseCreditSnapshotStore(Protocol):
    """Keeps warehouse credit snapshots by code."""

    def find(self, code: str) -> WarehouseCreditSnapshot | None: ...

    def save(self, item: WarehouseCreditSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditSnapshot]: ...


@dataclass
class MemoryWarehouseCreditSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditSnapshot]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditSnapshot) -> None:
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

    def list(self) -> list[WarehouseCreditSnapshot]:
        out: list[WarehouseCreditSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_snapshot_store() -> WarehouseCreditSnapshotStore:
    return MemoryWarehouseCreditSnapshotStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditSnapshotStore
    entries: dict[str, WarehouseCreditSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditSnapshot]:
        return self.inner.list()


def new_cached_warehouse_credit_snapshot_store(
    inner: MemoryWarehouseCreditSnapshotStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditSnapshotStore:
    return CachedWarehouseCreditSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditSnapshotQuery:
    """Selects warehouse credit snapshots. Empty fields match all."""

    channel: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditSnapshot]) -> list[WarehouseCreditSnapshot]:
        matched: list[WarehouseCreditSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_snapshots(
    store: WarehouseCreditSnapshotStore,
    query: WarehouseCreditSnapshotQuery,
) -> list[WarehouseCreditSnapshot]:
    return query.apply(store.list())


class WarehouseCreditSnapshotFactor(Protocol):
    """One step of the warehouse credit snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditSnapshot, value: float) -> float: ...


@dataclass
class MinimumWarehouseCreditSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWarehouseCreditSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWarehouseCreditSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditSnapshotEngine:
    """Runs the warehouse credit snapshot steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditSnapshot) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_snapshot_engine(flags: Registry) -> WarehouseCreditSnapshotEngine:
    return WarehouseCreditSnapshotEngine(
        steps=[MinimumWarehouseCreditSnapshotAdjuster(minimum=42.8), CapWarehouseCreditSnapshotAdjuster(cap=6444.0), FlaggedWarehouseCreditSnapshotAdjuster(flags=flags, flag="warehouse-credit-snapshot-tiered", percent=-5.8)],
        trace=[],
        floor=3.1,
        ceiling=76726.6,
    )


@dataclass
class WarehouseCreditSnapshotManager:
    """Moves warehouse credit snapshots through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditSnapshotStore
    validator: WarehouseCreditSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditSnapshotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditSnapshotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit snapshot {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_warehouse_credit_snapshot_manager(
    store: WarehouseCreditSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> WarehouseCreditSnapshotManager:
    return WarehouseCreditSnapshotManager(
        store=store,
        validator=default_warehouse_credit_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_snapshot_engine(flags),
    )


def warehouse_credit_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_warehouse_credit_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
