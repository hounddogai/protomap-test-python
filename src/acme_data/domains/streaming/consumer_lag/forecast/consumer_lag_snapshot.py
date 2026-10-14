"""Consumer lag snapshots: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.review.consumer_lag_profile import (
    ConsumerLagProfile,
    normalize_consumer_lag_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ConsumerLagSnapshotStatus(StrEnum):
    """Where a consumer lag snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsumerLagSnapshot:
    """The record of a consumer lag snapshot and its current status."""

    code: str
    name: str
    sequence: int
    segment: str
    version: int
    cost: float
    ceiling: float
    notes: str
    duration_minutes: int
    owner_id: str
    status: ConsumerLagSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagSnapshotStatus) -> bool:
        match self.status:
            case ConsumerLagSnapshotStatus.DRAFT:
                match next_:
                    case ConsumerLagSnapshotStatus.ACTIVE:
                        return True
                return False
            case ConsumerLagSnapshotStatus.PENDING:
                return next_ == ConsumerLagSnapshotStatus.SUSPENDED
            case ConsumerLagSnapshotStatus.ACTIVE:
                return next_ == ConsumerLagSnapshotStatus.CLOSED
            case ConsumerLagSnapshotStatus.SUSPENDED:
                return next_ == ConsumerLagSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: ConsumerLagSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.duration_minutes) - self.cost, 2)

    def copy(self) -> ConsumerLagSnapshot:
        return ConsumerLagSnapshot(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            segment=self.segment,
            version=self.version,
            cost=self.cost,
            ceiling=self.ceiling,
            notes=self.notes,
            duration_minutes=self.duration_minutes,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_consumer_lag_snapshot(code: str, name: str) -> ConsumerLagSnapshot:
    """Starts a consumer lag snapshot in status draft."""
    return ConsumerLagSnapshot(
        code=code,
        name=name,
        sequence=0,
        segment="",
        version=0,
        cost=0.0,
        ceiling=0.0,
        notes="",
        duration_minutes=0,
        owner_id="",
        status=ConsumerLagSnapshotStatus.DRAFT,
    )


class ConsumerLagSnapshotRule(Protocol):
    """A rule a consumer lag snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagSnapshot) -> list[str]: ...


@dataclass
class ConsumerLagSnapshotRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagSnapshotVersionRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagSnapshot) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsumerLagSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagSnapshotNotesLengthRule:
    max_length: int

    def check(self, item: ConsumerLagSnapshot) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagSnapshotValidator:
    """Runs every rule of a consumer lag snapshot."""

    rules: list[ConsumerLagSnapshotRule]

    def validate(self, item: ConsumerLagSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_snapshot_validator() -> ConsumerLagSnapshotValidator:
    return ConsumerLagSnapshotValidator(
        rules=[ConsumerLagSnapshotRequiredCodeRule(message="consumer lag snapshot needs this field"), ConsumerLagSnapshotVersionRangeRule(min=32, max=255), ConsumerLagSnapshotCodePrefixRule(prefix="ACM"), ConsumerLagSnapshotNotesLengthRule(max_length=255)],
    )


class ConsumerLagSnapshotStore(Protocol):
    """Keeps consumer lag snapshots by code."""

    def find(self, code: str) -> ConsumerLagSnapshot | None: ...

    def save(self, item: ConsumerLagSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagSnapshot]: ...


@dataclass
class MemoryConsumerLagSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagSnapshot]
    order: list[str]

    def find(self, code: str) -> ConsumerLagSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagSnapshot) -> None:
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

    def list(self) -> list[ConsumerLagSnapshot]:
        out: list[ConsumerLagSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_snapshot_store() -> ConsumerLagSnapshotStore:
    return MemoryConsumerLagSnapshotStore(items={}, order=[])


@dataclass
class CachedConsumerLagSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagSnapshotStore
    entries: dict[str, ConsumerLagSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagSnapshot]:
        return self.inner.list()


def new_cached_consumer_lag_snapshot_store(
    inner: MemoryConsumerLagSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagSnapshotStore:
    return CachedConsumerLagSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagSnapshotQuery:
    """Selects consumer lag snapshots. Empty fields match all."""

    segment: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagSnapshot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagSnapshot]) -> list[ConsumerLagSnapshot]:
        matched: list[ConsumerLagSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_snapshots(
    store: ConsumerLagSnapshotStore,
    query: ConsumerLagSnapshotQuery,
) -> list[ConsumerLagSnapshot]:
    return query.apply(store.list())


class ConsumerLagSnapshotFactor(Protocol):
    """One step of the consumer lag snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagSnapshot, value: float) -> float: ...


@dataclass
class RoundingConsumerLagSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredConsumerLagSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedConsumerLagSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapConsumerLagSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentConsumerLagSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagSnapshotVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ConsumerLagSnapshot, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class ConsumerLagSnapshotEngine:
    """Runs the consumer lag snapshot steps in order and keeps a trace of each."""

    steps: list[ConsumerLagSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsumerLagSnapshot) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consumer_lag_snapshot_engine(flags: Registry) -> ConsumerLagSnapshotEngine:
    return ConsumerLagSnapshotEngine(
        steps=[RoundingConsumerLagSnapshotAdjuster(step=0.5), TieredConsumerLagSnapshotAdjuster(bounds=[2973.0, 3274.0, 7455.0, 7695.0], rates=[1.01, 0.86, 1.19, 0.92]), FlaggedConsumerLagSnapshotAdjuster(flags=flags, flag="consumer-lag-snapshot-scheduled", percent=2.7), CapConsumerLagSnapshotAdjuster(cap=1530.0), PercentConsumerLagSnapshotAdjuster(percent=-5.5), ConsumerLagSnapshotVersionOffsetAdjuster(weight=1.58)],
        trace=[],
        floor=5.0,
        ceiling=70325.7,
    )


@dataclass
class ConsumerLagSnapshotView:
    """How screens and exports show a consumer lag snapshot."""

    code: str
    name: str
    sequence: str
    segment: str
    version_text: str
    cost: str
    ceiling_text: str
    notes: str
    duration_minutes: str
    owner_id: str
    status_label: str


def to_consumer_lag_snapshot_view(item: ConsumerLagSnapshot) -> ConsumerLagSnapshotView:
    return ConsumerLagSnapshotView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 80),
        sequence=str(item.sequence),
        segment=item.segment,
        version_text=str(item.version),
        cost=format(item.cost, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        notes=truncate(item.notes, 80),
        duration_minutes=str(item.duration_minutes),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_snapshot_views(items: list[ConsumerLagSnapshot]) -> list[ConsumerLagSnapshotView]:
    views: list[ConsumerLagSnapshotView] = []
    for item in items:
        views.append(to_consumer_lag_snapshot_view(item))
    return views


def sum_consumer_lag_snapshot_view(view: ConsumerLagSnapshotView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_version = int(view.version_text)
    parsed_cost = float(view.cost)
    return float(parsed_sequence) + float(parsed_version) + parsed_cost


@dataclass
class ConsumerLagSnapshotManager:
    """Moves consumer lag snapshots through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagSnapshotStore
    validator: ConsumerLagSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagSnapshotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagSnapshotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag snapshot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_consumer_lag_snapshot_manager(
    store: ConsumerLagSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> ConsumerLagSnapshotManager:
    return ConsumerLagSnapshotManager(
        store=store,
        validator=default_consumer_lag_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_snapshot_engine(flags),
    )


def classify_consumer_lag_snapshot(score: float) -> str:
    """Names the band a consumer lag snapshot score falls in."""
    if score < 36.3:
        return "ok"
    if score < 45.3:
        return "high"
    if score < 63.1:
        return "elevated"
    return "watch"


def consumer_lag_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_consumer_lag_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_consumer_lag_profiles_for_snapshot(items: list[ConsumerLagProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_consumer_lag_snapshots_from_profile(items: list[ConsumerLagProfile]) -> list[ConsumerLagSnapshot]:
    out: list[ConsumerLagSnapshot] = []
    for item in items:
        derived = new_consumer_lag_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_consumer_lag_snapshot(item: ConsumerLagSnapshot) -> str:
    return normalize_consumer_lag_profile_code(item.code)
