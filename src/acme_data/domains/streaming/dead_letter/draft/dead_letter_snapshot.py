"""Dead letter snapshots: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DeadLetterSnapshotStatus(StrEnum):
    """Where a dead letter snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeadLetterSnapshot:
    """One dead letter snapshot, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    null_ratio: float
    window_days: int
    partition: str
    channel: str
    archived: bool
    job_id: str
    tags: list[str]
    model_id: str
    status: DeadLetterSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterSnapshotStatus) -> bool:
        match self.status:
            case DeadLetterSnapshotStatus.IDLE:
                match next_:
                    case DeadLetterSnapshotStatus.DRAINING:
                        return True
                return False
            case DeadLetterSnapshotStatus.WARMING:
                match next_:
                    case DeadLetterSnapshotStatus.READY | DeadLetterSnapshotStatus.STOPPED:
                        return True
                return False
            case DeadLetterSnapshotStatus.READY:
                return next_ == DeadLetterSnapshotStatus.DRAINING or next_ == DeadLetterSnapshotStatus.STOPPED
            case DeadLetterSnapshotStatus.DRAINING:
                match next_:
                    case DeadLetterSnapshotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(self.null_ratio + float(self.window_days), 2)

    def copy(self) -> DeadLetterSnapshot:
        return DeadLetterSnapshot(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            null_ratio=self.null_ratio,
            window_days=self.window_days,
            partition=self.partition,
            channel=self.channel,
            archived=self.archived,
            job_id=self.job_id,
            tags=self.tags,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_dead_letter_snapshot(code: str, label: str) -> DeadLetterSnapshot:
    """Starts a dead letter snapshot in status idle."""
    return DeadLetterSnapshot(
        code=code,
        label=label,
        attributes={},
        null_ratio=0.0,
        window_days=0,
        partition="",
        channel="",
        archived=False,
        job_id="",
        tags=[],
        model_id="",
        status=DeadLetterSnapshotStatus.IDLE,
    )


class DeadLetterSnapshotRule(Protocol):
    """A rule a dead letter snapshot must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterSnapshot) -> list[str]: ...


@dataclass
class DeadLetterSnapshotTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: DeadLetterSnapshot) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class DeadLetterSnapshotArchivedGuardRule:
    limit: float

    def check(self, item: DeadLetterSnapshot) -> list[str]:
        if item.archived and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while archived"]
        return []


@dataclass
class DeadLetterSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterSnapshotAllowedChannelRule:
    allowed: list[str]

    def check(self, item: DeadLetterSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is too long"]
        return []


@dataclass
class DeadLetterSnapshotRequiredPartitionRule:
    message: str

    def check(self, item: DeadLetterSnapshot) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterSnapshotValidator:
    """Runs every rule of a dead letter snapshot."""

    rules: list[DeadLetterSnapshotRule]

    def validate(self, item: DeadLetterSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_snapshot_validator() -> DeadLetterSnapshotValidator:
    return DeadLetterSnapshotValidator(
        rules=[DeadLetterSnapshotTagsLimitRule(max_count=64, banned=[]), DeadLetterSnapshotArchivedGuardRule(limit=0.4), DeadLetterSnapshotCodeLengthRule(max_length=86400), DeadLetterSnapshotAllowedChannelRule(allowed=["manual"]), DeadLetterSnapshotRequiredPartitionRule(message="dead letter snapshot needs this field")],
    )


class DeadLetterSnapshotStore(Protocol):
    """Keeps dead letter snapshots by code."""

    def find(self, code: str) -> DeadLetterSnapshot | None: ...

    def save(self, item: DeadLetterSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterSnapshot]: ...


@dataclass
class MemoryDeadLetterSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterSnapshot]
    order: list[str]

    def find(self, code: str) -> DeadLetterSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterSnapshot) -> None:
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

    def list(self) -> list[DeadLetterSnapshot]:
        out: list[DeadLetterSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_snapshot_store() -> DeadLetterSnapshotStore:
    return MemoryDeadLetterSnapshotStore(items={}, order=[])


@dataclass
class CachedDeadLetterSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterSnapshotStore
    entries: dict[str, DeadLetterSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterSnapshot]:
        return self.inner.list()


def new_cached_dead_letter_snapshot_store(
    inner: MemoryDeadLetterSnapshotStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterSnapshotStore:
    return CachedDeadLetterSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterSnapshotQuery:
    """Selects dead letter snapshots. Empty fields match all."""

    channel: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterSnapshot]) -> list[DeadLetterSnapshot]:
        matched: list[DeadLetterSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_snapshots(
    store: DeadLetterSnapshotStore,
    query: DeadLetterSnapshotQuery,
) -> list[DeadLetterSnapshot]:
    return query.apply(store.list())


class DeadLetterSnapshotAdjuster(Protocol):
    """One step of the dead letter snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterSnapshot, value: float) -> float: ...


@dataclass
class MinimumDeadLetterSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDeadLetterSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelDeadLetterSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DeadLetterSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeadLetterSnapshotNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: DeadLetterSnapshot, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingDeadLetterSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeadLetterSnapshotEngine:
    """Runs the dead letter snapshot steps in order and keeps a trace of each."""

    steps: list[DeadLetterSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterSnapshot) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_snapshot_engine() -> DeadLetterSnapshotEngine:
    return DeadLetterSnapshotEngine(
        steps=[MinimumDeadLetterSnapshotAdjuster(minimum=29.5), CapDeadLetterSnapshotAdjuster(cap=49090.0), ChannelDeadLetterSnapshotAdjuster(factors={"retail": 1.1, "north": 0.91, "online": 0.88}), DeadLetterSnapshotNullRatioOffsetAdjuster(weight=0.64), RoundingDeadLetterSnapshotAdjuster(step=0.5)],
        trace=[],
        floor=4.8,
        ceiling=2770.7,
    )


@dataclass
class DeadLetterSnapshotDesk:
    """Moves dead letter snapshots through their life cycle and keeps a journal of what it did."""

    store: DeadLetterSnapshotStore
    validator: DeadLetterSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterSnapshotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterSnapshotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter snapshot {code} not found")
        result = self.engine.price(item)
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


def new_dead_letter_snapshot_desk(store: DeadLetterSnapshotStore, clock: Clock) -> DeadLetterSnapshotDesk:
    return DeadLetterSnapshotDesk(
        store=store,
        validator=default_dead_letter_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_snapshot_engine(),
    )


def merge_dead_letter_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dead_letter_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58138.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58138.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dead_letter_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_dead_letter_snapshot(score: float) -> str:
    """Names the band a dead letter snapshot score falls in."""
    if score < 13.2:
        return "minimal"
    if score < 55.8:
        return "low"
    if score < 58.8:
        return "medium"
    if score < 88.7:
        return "ok"
    return "critical"
