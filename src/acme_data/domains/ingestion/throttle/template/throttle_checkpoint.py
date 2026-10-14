"""Throttle checkpoints: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ThrottleCheckpointStatus(StrEnum):
    """Where a throttle checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ThrottleCheckpoint:
    """One throttle checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    source: str
    window_days: int
    amount: float
    dataset_id: str
    summary: str
    status: ThrottleCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ThrottleCheckpointStatus) -> bool:
        match self.status:
            case ThrottleCheckpointStatus.PROPOSED:
                match next_:
                    case ThrottleCheckpointStatus.APPROVED | ThrottleCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case ThrottleCheckpointStatus.APPROVED:
                match next_:
                    case ThrottleCheckpointStatus.REJECTED | ThrottleCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case ThrottleCheckpointStatus.REJECTED:
                match next_:
                    case ThrottleCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(float(self.window_days) + self.amount, 2)

    def copy(self) -> ThrottleCheckpoint:
        return ThrottleCheckpoint(
            code=self.code,
            name=self.name,
            source=self.source,
            window_days=self.window_days,
            amount=self.amount,
            dataset_id=self.dataset_id,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_throttle_checkpoint(code: str, name: str) -> ThrottleCheckpoint:
    """Starts a throttle checkpoint in status proposed."""
    return ThrottleCheckpoint(
        code=code,
        name=name,
        source="",
        window_days=0,
        amount=0.0,
        dataset_id="",
        summary="",
        status=ThrottleCheckpointStatus.PROPOSED,
    )


class ThrottleCheckpointRule(Protocol):
    """A rule a throttle checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleCheckpoint) -> list[str]: ...


@dataclass
class ThrottleCheckpointRequiredNameRule:
    message: str

    def check(self, item: ThrottleCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleCheckpointRequiredDatasetIdRule:
    message: str

    def check(self, item: ThrottleCheckpoint) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleCheckpointNameLengthRule:
    max_length: int

    def check(self, item: ThrottleCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleCheckpointRequiredCodeRule:
    message: str

    def check(self, item: ThrottleCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: ThrottleCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class ThrottleCheckpointAmountRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleCheckpoint) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ThrottleCheckpointValidator:
    """Runs every rule of a throttle checkpoint."""

    rules: list[ThrottleCheckpointRule]

    def validate(self, item: ThrottleCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_checkpoint_validator() -> ThrottleCheckpointValidator:
    return ThrottleCheckpointValidator(
        rules=[ThrottleCheckpointRequiredNameRule(message="throttle checkpoint needs this field"), ThrottleCheckpointRequiredDatasetIdRule(message="throttle checkpoint needs a value"), ThrottleCheckpointNameLengthRule(max_length=16), ThrottleCheckpointRequiredCodeRule(message="throttle checkpoint needs this field"), ThrottleCheckpointAllowedNameRule(allowed=["global"]), ThrottleCheckpointAmountRangeRule(min=2.8, max=3847.7)],
    )


class ThrottleCheckpointStore(Protocol):
    """Keeps throttle checkpoints by code."""

    def find(self, code: str) -> ThrottleCheckpoint | None: ...

    def save(self, item: ThrottleCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleCheckpoint]: ...


@dataclass
class MemoryThrottleCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleCheckpoint]
    order: list[str]

    def find(self, code: str) -> ThrottleCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleCheckpoint) -> None:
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

    def list(self) -> list[ThrottleCheckpoint]:
        out: list[ThrottleCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_checkpoint_store() -> ThrottleCheckpointStore:
    return MemoryThrottleCheckpointStore(items={}, order=[])


@dataclass
class CachedThrottleCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleCheckpointStore
    entries: dict[str, ThrottleCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleCheckpoint]:
        return self.inner.list()


def new_cached_throttle_checkpoint_store(
    inner: MemoryThrottleCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ThrottleCheckpointStore:
    return CachedThrottleCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ThrottleCheckpointQuery:
    """Selects throttle checkpoints. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleCheckpoint) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleCheckpoint]) -> list[ThrottleCheckpoint]:
        matched: list[ThrottleCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_checkpoints(
    store: ThrottleCheckpointStore,
    query: ThrottleCheckpointQuery,
) -> list[ThrottleCheckpoint]:
    return query.apply(store.list())


@dataclass
class ThrottleCheckpointService:
    """Moves throttle checkpoints through their life cycle and keeps a journal of what it did."""

    store: ThrottleCheckpointStore
    validator: ThrottleCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleCheckpointStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleCheckpointStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_throttle_checkpoint_service(store: ThrottleCheckpointStore, clock: Clock) -> ThrottleCheckpointService:
    return ThrottleCheckpointService(
        store=store,
        validator=default_throttle_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def throttle_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_throttle_checkpoint(score: float) -> str:
    """Names the band a throttle checkpoint score falls in."""
    if score < 68.9:
        return "minimal"
    if score < 80.0:
        return "elevated"
    return "critical"
