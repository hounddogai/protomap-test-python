"""Lenient deployment entries: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientDeploymentEntryStatus(StrEnum):
    """Where a lenient deployment entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientDeploymentEntry:
    """A lenient deployment entry as the deployment team keeps it."""

    code: str
    title: str
    source: str
    watermark: int
    sequence: int
    capacity: int
    channel: str
    version: int
    status: LenientDeploymentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeploymentEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientDeploymentEntryStatus) -> bool:
        match self.status:
            case LenientDeploymentEntryStatus.PLANNED:
                match next_:
                    case LenientDeploymentEntryStatus.IN_PROGRESS | LenientDeploymentEntryStatus.COMPLETED:
                        return True
                return False
            case LenientDeploymentEntryStatus.SCHEDULED:
                match next_:
                    case LenientDeploymentEntryStatus.IN_PROGRESS | LenientDeploymentEntryStatus.COMPLETED:
                        return True
                return False
            case LenientDeploymentEntryStatus.IN_PROGRESS:
                return next_ == LenientDeploymentEntryStatus.CANCELLED
            case LenientDeploymentEntryStatus.COMPLETED:
                match next_:
                    case LenientDeploymentEntryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDeploymentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient deployment entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(float(self.watermark) + float(self.capacity), 2)

    def copy(self) -> LenientDeploymentEntry:
        return LenientDeploymentEntry(
            code=self.code,
            title=self.title,
            source=self.source,
            watermark=self.watermark,
            sequence=self.sequence,
            capacity=self.capacity,
            channel=self.channel,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_deployment_entry(code: str, title: str) -> LenientDeploymentEntry:
    """Starts a lenient deployment entry in status planned."""
    return LenientDeploymentEntry(
        code=code,
        title=title,
        source="",
        watermark=0,
        sequence=0,
        capacity=0,
        channel="",
        version=0,
        status=LenientDeploymentEntryStatus.PLANNED,
    )


class LenientDeploymentEntryRule(Protocol):
    """A rule a lenient deployment entry must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeploymentEntry) -> list[str]: ...


@dataclass
class LenientDeploymentEntrySourceLengthRule:
    max_length: int

    def check(self, item: LenientDeploymentEntry) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeploymentEntryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeploymentEntry) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class LenientDeploymentEntryVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeploymentEntry) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDeploymentEntryChannelLengthRule:
    max_length: int

    def check(self, item: LenientDeploymentEntry) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeploymentEntryValidator:
    """Runs every rule of a lenient deployment entry."""

    rules: list[LenientDeploymentEntryRule]

    def validate(self, item: LenientDeploymentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientDeploymentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeploymentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_deployment_entry_validator() -> LenientDeploymentEntryValidator:
    return LenientDeploymentEntryValidator(
        rules=[LenientDeploymentEntrySourceLengthRule(max_length=255), LenientDeploymentEntryCapacityRangeRule(min=64, max=64), LenientDeploymentEntryVersionRangeRule(min=16, max=120), LenientDeploymentEntryChannelLengthRule(max_length=1000)],
    )


class LenientDeploymentEntryStore(Protocol):
    """Keeps lenient deployment entries by code."""

    def find(self, code: str) -> LenientDeploymentEntry | None: ...

    def save(self, item: LenientDeploymentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeploymentEntry]: ...


@dataclass
class MemoryLenientDeploymentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeploymentEntry]
    order: list[str]

    def find(self, code: str) -> LenientDeploymentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeploymentEntry) -> None:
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

    def list(self) -> list[LenientDeploymentEntry]:
        out: list[LenientDeploymentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_deployment_entry_store() -> LenientDeploymentEntryStore:
    return MemoryLenientDeploymentEntryStore(items={}, order=[])


@dataclass
class CachedLenientDeploymentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeploymentEntryStore
    entries: dict[str, LenientDeploymentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeploymentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeploymentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeploymentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeploymentEntry]:
        return self.inner.list()


def new_cached_lenient_deployment_entry_store(
    inner: MemoryLenientDeploymentEntryStore,
    ttl: int,
    clock: Clock,
) -> LenientDeploymentEntryStore:
    return CachedLenientDeploymentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeploymentEntryQuery:
    """Selects lenient deployment entries. Empty fields match all."""

    source: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeploymentEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeploymentEntry]) -> list[LenientDeploymentEntry]:
        matched: list[LenientDeploymentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_deployment_entries(
    store: LenientDeploymentEntryStore,
    query: LenientDeploymentEntryQuery,
) -> list[LenientDeploymentEntry]:
    return query.apply(store.list())


def normalize_lenient_deployment_entry_code(code: str) -> str:
    """Puts a lenient deployment entry code in its canonical LDE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDE-"):
        return clean
    return f"LDE-{clean.replace(' ', '-')}"


def probe_lenient_deployment_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-deployment-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_deployment_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_deployment_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
