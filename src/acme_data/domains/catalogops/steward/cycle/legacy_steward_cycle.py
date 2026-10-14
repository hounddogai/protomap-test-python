"""Legacy steward cycles: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyStewardCycleStatus(StrEnum):
    """Where a legacy steward cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyStewardCycle:
    """One legacy steward cycle, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    region: str
    sample_rate: float
    status: LegacyStewardCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyStewardCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyStewardCycleStatus) -> bool:
        match self.status:
            case LegacyStewardCycleStatus.PLANNED:
                match next_:
                    case LegacyStewardCycleStatus.SCHEDULED | LegacyStewardCycleStatus.COMPLETED:
                        return True
                return False
            case LegacyStewardCycleStatus.SCHEDULED:
                return next_ == LegacyStewardCycleStatus.CANCELLED
            case LegacyStewardCycleStatus.IN_PROGRESS:
                return next_ == LegacyStewardCycleStatus.COMPLETED
            case LegacyStewardCycleStatus.COMPLETED:
                return next_ == LegacyStewardCycleStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyStewardCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy steward cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(float(self.quantity) * self.sample_rate, 2)

    def copy(self) -> LegacyStewardCycle:
        return LegacyStewardCycle(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            region=self.region,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_steward_cycle(code: str, title: str) -> LegacyStewardCycle:
    """Starts a legacy steward cycle in status planned."""
    return LegacyStewardCycle(
        code=code,
        title=title,
        quantity=0,
        region="",
        sample_rate=0.0,
        status=LegacyStewardCycleStatus.PLANNED,
    )


class LegacyStewardCycleRule(Protocol):
    """A rule a legacy steward cycle must pass. Check returns its problems, or none."""

    def check(self, item: LegacyStewardCycle) -> list[str]: ...


@dataclass
class LegacyStewardCycleCodePrefixRule:
    prefix: str

    def check(self, item: LegacyStewardCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyStewardCycleRequiredCodeRule:
    message: str

    def check(self, item: LegacyStewardCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyStewardCycleTitleLengthRule:
    max_length: int

    def check(self, item: LegacyStewardCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyStewardCycleValidator:
    """Runs every rule of a legacy steward cycle."""

    rules: list[LegacyStewardCycleRule]

    def validate(self, item: LegacyStewardCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyStewardCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyStewardCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_steward_cycle_validator() -> LegacyStewardCycleValidator:
    return LegacyStewardCycleValidator(
        rules=[LegacyStewardCycleCodePrefixRule(prefix="Q"), LegacyStewardCycleRequiredCodeRule(message="legacy steward cycle needs this field"), LegacyStewardCycleTitleLengthRule(max_length=1000)],
    )


class LegacyStewardCycleStore(Protocol):
    """Keeps legacy steward cycles by code."""

    def find(self, code: str) -> LegacyStewardCycle | None: ...

    def save(self, item: LegacyStewardCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyStewardCycle]: ...


@dataclass
class MemoryLegacyStewardCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyStewardCycle]
    order: list[str]

    def find(self, code: str) -> LegacyStewardCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyStewardCycle) -> None:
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

    def list(self) -> list[LegacyStewardCycle]:
        out: list[LegacyStewardCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_steward_cycle_store() -> LegacyStewardCycleStore:
    return MemoryLegacyStewardCycleStore(items={}, order=[])


@dataclass
class CachedLegacyStewardCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyStewardCycleStore
    entries: dict[str, LegacyStewardCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyStewardCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyStewardCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyStewardCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyStewardCycle]:
        return self.inner.list()


def new_cached_legacy_steward_cycle_store(
    inner: MemoryLegacyStewardCycleStore,
    ttl: int,
    clock: Clock,
) -> LegacyStewardCycleStore:
    return CachedLegacyStewardCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyStewardCycleQuery:
    """Selects legacy steward cycles. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyStewardCycle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyStewardCycle]) -> list[LegacyStewardCycle]:
        matched: list[LegacyStewardCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_steward_cycles(
    store: LegacyStewardCycleStore,
    query: LegacyStewardCycleQuery,
) -> list[LegacyStewardCycle]:
    return query.apply(store.list())


@dataclass
class LegacyStewardCycleManager:
    """Moves legacy steward cycles through their life cycle and keeps a journal of what it did."""

    store: LegacyStewardCycleStore
    validator: LegacyStewardCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy steward cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyStewardCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy steward cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyStewardCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_legacy_steward_cycle_manager(store: LegacyStewardCycleStore, clock: Clock) -> LegacyStewardCycleManager:
    return LegacyStewardCycleManager(
        store=store,
        validator=default_legacy_steward_cycle_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_steward_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-steward-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_steward_cycle_code(code: str) -> str:
    """Puts a legacy steward cycle code in its canonical LSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSC-"):
        return clean
    return f"LSC-{clean.replace(' ', '-')}"


def classify_legacy_steward_cycle(score: float) -> str:
    """Names the band a legacy steward cycle score falls in."""
    if score < 23.3:
        return "high"
    if score < 64.6:
        return "elevated"
    if score < 78.3:
        return "medium"
    return "ok"


def legacy_steward_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
