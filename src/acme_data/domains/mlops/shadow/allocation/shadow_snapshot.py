"""Shadow snapshots: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class ShadowSnapshotStatus(StrEnum):
    """Where a shadow snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ShadowSnapshot:
    """A shadow snapshot as the shadow team keeps it."""

    code: str
    label: str
    name: str
    limit: int
    notes: str
    row_count: int
    capacity: int
    status: ShadowSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ShadowSnapshotStatus) -> bool:
        match self.status:
            case ShadowSnapshotStatus.NEW:
                match next_:
                    case ShadowSnapshotStatus.DONE:
                        return True
                return False
            case ShadowSnapshotStatus.QUEUED:
                match next_:
                    case ShadowSnapshotStatus.DONE | ShadowSnapshotStatus.FAILED:
                        return True
                return False
            case ShadowSnapshotStatus.RUNNING:
                match next_:
                    case ShadowSnapshotStatus.FAILED:
                        return True
                return False
            case ShadowSnapshotStatus.DONE:
                match next_:
                    case ShadowSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'shadow snapshot'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) + float(self.row_count), 2)

    def copy(self) -> ShadowSnapshot:
        return ShadowSnapshot(
            code=self.code,
            label=self.label,
            name=self.name,
            limit=self.limit,
            notes=self.notes,
            row_count=self.row_count,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_snapshot(code: str, label: str) -> ShadowSnapshot:
    """Starts a shadow snapshot in status new."""
    return ShadowSnapshot(
        code=code,
        label=label,
        name="",
        limit=0,
        notes="",
        row_count=0,
        capacity=0,
        status=ShadowSnapshotStatus.NEW,
    )


class ShadowSnapshotRule(Protocol):
    """A rule a shadow snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ShadowSnapshot) -> list[str]: ...


@dataclass
class ShadowSnapshotRequiredLabelRule:
    message: str

    def check(self, item: ShadowSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: ShadowSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowSnapshotNotesLengthRule:
    max_length: int

    def check(self, item: ShadowSnapshot) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowSnapshotRequiredNameRule:
    message: str

    def check(self, item: ShadowSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowSnapshotValidator:
    """Runs every rule of a shadow snapshot."""

    rules: list[ShadowSnapshotRule]

    def validate(self, item: ShadowSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_snapshot_validator() -> ShadowSnapshotValidator:
    return ShadowSnapshotValidator(
        rules=[ShadowSnapshotRequiredLabelRule(message="shadow snapshot needs this field"), ShadowSnapshotCodePrefixRule(prefix="X"), ShadowSnapshotNotesLengthRule(max_length=3600), ShadowSnapshotRequiredNameRule(message="shadow snapshot needs this field")],
    )


class ShadowSnapshotStore(Protocol):
    """Keeps shadow snapshots by code."""

    def find(self, code: str) -> ShadowSnapshot | None: ...

    def save(self, item: ShadowSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowSnapshot]: ...


@dataclass
class MemoryShadowSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowSnapshot]
    order: list[str]

    def find(self, code: str) -> ShadowSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowSnapshot) -> None:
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

    def list(self) -> list[ShadowSnapshot]:
        out: list[ShadowSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_snapshot_store() -> ShadowSnapshotStore:
    return MemoryShadowSnapshotStore(items={}, order=[])


@dataclass
class CachedShadowSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowSnapshotStore
    entries: dict[str, ShadowSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowSnapshot]:
        return self.inner.list()


def new_cached_shadow_snapshot_store(
    inner: MemoryShadowSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ShadowSnapshotStore:
    return CachedShadowSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowSnapshotQuery:
    """Selects shadow snapshots. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowSnapshot]) -> list[ShadowSnapshot]:
        matched: list[ShadowSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_snapshots(store: ShadowSnapshotStore, query: ShadowSnapshotQuery) -> list[ShadowSnapshot]:
    return query.apply(store.list())


class ShadowSnapshotAdjuster(Protocol):
    """One step of the shadow snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowSnapshot, value: float) -> float: ...


@dataclass
class CapShadowSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentShadowSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumShadowSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedShadowSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredShadowSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ShadowSnapshotCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ShadowSnapshot, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class ShadowSnapshotEngine:
    """Runs the shadow snapshot steps in order and keeps a trace of each."""

    steps: list[ShadowSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowSnapshot) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_snapshot_engine(flags: Registry) -> ShadowSnapshotEngine:
    return ShadowSnapshotEngine(
        steps=[CapShadowSnapshotAdjuster(cap=6607.0), PercentShadowSnapshotAdjuster(percent=4.6), MinimumShadowSnapshotAdjuster(minimum=11.3), FlaggedShadowSnapshotAdjuster(flags=flags, flag="shadow-snapshot-adaptive", percent=-4.2), TieredShadowSnapshotAdjuster(bounds=[4572.0, 7496.0, 8283.0], rates=[1.01, 0.97, 1.07]), ShadowSnapshotCapacityOffsetAdjuster(weight=0.13)],
        trace=[],
        floor=3.7,
        ceiling=87559.6,
    )


@dataclass
class ShadowSnapshotCoordinator:
    """Moves shadow snapshots through their life cycle and keeps a journal of what it did."""

    store: ShadowSnapshotStore
    validator: ShadowSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: ShadowSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowSnapshotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowSnapshotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow snapshot {code} not found")
        result = self.engine.run(item)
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


def new_shadow_snapshot_coordinator(
    store: ShadowSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> ShadowSnapshotCoordinator:
    return ShadowSnapshotCoordinator(
        store=store,
        validator=default_shadow_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_snapshot_engine(flags),
    )


def normalize_shadow_snapshot_code(code: str) -> str:
    """Puts a shadow snapshot code in its canonical SS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SS-"):
        return clean
    return f"SS-{clean.replace(' ', '-')}"


def shadow_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85809.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85809.0:
            break
        spent += amount
        accepted += 1
    return accepted
