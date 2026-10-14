"""Rolling storage tier entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingStorageTierEntryStatus(StrEnum):
    """Where a rolling storage tier entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingStorageTierEntry:
    """The record of a rolling storage tier entry and its current status."""

    code: str
    name: str
    column: str
    locale: str
    expires_at: int
    discount: float
    contact_email: str
    limit: int
    budget: float
    segment: str
    archived: bool
    status: RollingStorageTierEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingStorageTierEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingStorageTierEntryStatus) -> bool:
        match self.status:
            case RollingStorageTierEntryStatus.PLANNED:
                return next_ == RollingStorageTierEntryStatus.CANCELLED
            case RollingStorageTierEntryStatus.SCHEDULED:
                return next_ == RollingStorageTierEntryStatus.COMPLETED
            case RollingStorageTierEntryStatus.IN_PROGRESS:
                match next_:
                    case RollingStorageTierEntryStatus.CANCELLED:
                        return True
                return False
            case RollingStorageTierEntryStatus.COMPLETED:
                return next_ == RollingStorageTierEntryStatus.CANCELLED
        return False

    def move_to(self, next_: RollingStorageTierEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling storage tier entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(self.discount * self.budget, 2)

    def copy(self) -> RollingStorageTierEntry:
        return RollingStorageTierEntry(
            code=self.code,
            name=self.name,
            column=self.column,
            locale=self.locale,
            expires_at=self.expires_at,
            discount=self.discount,
            contact_email=self.contact_email,
            limit=self.limit,
            budget=self.budget,
            segment=self.segment,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_storage_tier_entry(code: str, name: str) -> RollingStorageTierEntry:
    """Starts a rolling storage tier entry in status planned."""
    return RollingStorageTierEntry(
        code=code,
        name=name,
        column="",
        locale="",
        expires_at=0,
        discount=0.0,
        contact_email="",
        limit=0,
        budget=0.0,
        segment="",
        archived=False,
        status=RollingStorageTierEntryStatus.PLANNED,
    )


class RollingStorageTierEntryRule(Protocol):
    """A rule a rolling storage tier entry must pass. Check returns its problems, or none."""

    def check(self, item: RollingStorageTierEntry) -> list[str]: ...


@dataclass
class RollingStorageTierEntryExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingStorageTierEntry) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class RollingStorageTierEntryLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingStorageTierEntry) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingStorageTierEntryAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingStorageTierEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class RollingStorageTierEntryValidator:
    """Runs every rule of a rolling storage tier entry."""

    rules: list[RollingStorageTierEntryRule]

    def validate(self, item: RollingStorageTierEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingStorageTierEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingStorageTierEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_storage_tier_entry_validator() -> RollingStorageTierEntryValidator:
    return RollingStorageTierEntryValidator(
        rules=[RollingStorageTierEntryExpiresAtRangeRule(min=16, max=80), RollingStorageTierEntryLimitRangeRule(min=32, max=120), RollingStorageTierEntryAllowedNameRule(allowed=["seasonal", "strict", "capped"])],
    )


class RollingStorageTierEntryStore(Protocol):
    """Keeps rolling storage tier entries by code."""

    def find(self, code: str) -> RollingStorageTierEntry | None: ...

    def save(self, item: RollingStorageTierEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingStorageTierEntry]: ...


@dataclass
class MemoryRollingStorageTierEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingStorageTierEntry]
    order: list[str]

    def find(self, code: str) -> RollingStorageTierEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingStorageTierEntry) -> None:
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

    def list(self) -> list[RollingStorageTierEntry]:
        out: list[RollingStorageTierEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_storage_tier_entry_store() -> RollingStorageTierEntryStore:
    return MemoryRollingStorageTierEntryStore(items={}, order=[])


@dataclass
class CachedRollingStorageTierEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingStorageTierEntryStore
    entries: dict[str, RollingStorageTierEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingStorageTierEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingStorageTierEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingStorageTierEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingStorageTierEntry]:
        return self.inner.list()


def new_cached_rolling_storage_tier_entry_store(
    inner: MemoryRollingStorageTierEntryStore,
    ttl: int,
    clock: Clock,
) -> RollingStorageTierEntryStore:
    return CachedRollingStorageTierEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingStorageTierEntryQuery:
    """Selects rolling storage tier entries. Empty fields match all."""

    locale: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingStorageTierEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingStorageTierEntry]) -> list[RollingStorageTierEntry]:
        matched: list[RollingStorageTierEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_storage_tier_entries(
    store: RollingStorageTierEntryStore,
    query: RollingStorageTierEntryQuery,
) -> list[RollingStorageTierEntry]:
    return query.apply(store.list())


class RollingStorageTierEntryAdjuster(Protocol):
    """One step of the rolling storage tier entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingStorageTierEntry, value: float) -> float: ...


@dataclass
class MinimumRollingStorageTierEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingStorageTierEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollingStorageTierEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingStorageTierEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRollingStorageTierEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingStorageTierEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingStorageTierEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingStorageTierEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingStorageTierEntryEngine:
    """Runs the rolling storage tier entry steps in order and keeps a trace of each."""

    steps: list[RollingStorageTierEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingStorageTierEntry) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingStorageTierEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_storage_tier_entry_engine() -> RollingStorageTierEntryEngine:
    return RollingStorageTierEntryEngine(
        steps=[MinimumRollingStorageTierEntryAdjuster(minimum=45.9), CapRollingStorageTierEntryAdjuster(cap=1033.0), PercentRollingStorageTierEntryAdjuster(percent=16.5), RoundingRollingStorageTierEntryAdjuster(step=0.5)],
        trace=[],
        floor=0.6,
        ceiling=21403.0,
    )


@dataclass
class RollingStorageTierEntryService:
    """Moves rolling storage tier entries through their life cycle and keeps a journal of what it did."""

    store: RollingStorageTierEntryStore
    validator: RollingStorageTierEntryValidator
    clock: Clock
    journal: list[str]
    engine: RollingStorageTierEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling storage tier entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingStorageTierEntryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling storage tier entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingStorageTierEntryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling storage tier entry {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_storage_tier_entry_service(
    store: RollingStorageTierEntryStore,
    clock: Clock,
) -> RollingStorageTierEntryService:
    return RollingStorageTierEntryService(
        store=store,
        validator=default_rolling_storage_tier_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_storage_tier_entry_engine(),
    )


def normalize_rolling_storage_tier_entry_code(code: str) -> str:
    """Puts a rolling storage tier entry code in its canonical RSTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSTE-"):
        return clean
    return f"RSTE-{clean.replace(' ', '-')}"


def probe_rolling_storage_tier_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-storage-tier-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
