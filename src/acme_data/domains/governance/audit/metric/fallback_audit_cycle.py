"""Fallback audit cycles: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class FallbackAuditCycleStatus(StrEnum):
    """Where a fallback audit cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackAuditCycle:
    """A fallback audit cycle as the audit team keeps it."""

    code: str
    name: str
    window_days: int
    feature_name: str
    source: str
    quantity: int
    status: FallbackAuditCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAuditCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackAuditCycleStatus) -> bool:
        match self.status:
            case FallbackAuditCycleStatus.OPEN:
                match next_:
                    case FallbackAuditCycleStatus.RESOLVED | FallbackAuditCycleStatus.REOPENED:
                        return True
                return False
            case FallbackAuditCycleStatus.IN_REVIEW:
                return next_ == FallbackAuditCycleStatus.ARCHIVED
            case FallbackAuditCycleStatus.RESOLVED:
                match next_:
                    case FallbackAuditCycleStatus.REOPENED | FallbackAuditCycleStatus.ARCHIVED:
                        return True
                return False
            case FallbackAuditCycleStatus.REOPENED:
                return next_ == FallbackAuditCycleStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackAuditCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback audit cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.quantity) - float(self.window_days), 2)

    def copy(self) -> FallbackAuditCycle:
        return FallbackAuditCycle(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            feature_name=self.feature_name,
            source=self.source,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_audit_cycle(code: str, name: str) -> FallbackAuditCycle:
    """Starts a fallback audit cycle in status open."""
    return FallbackAuditCycle(
        code=code,
        name=name,
        window_days=0,
        feature_name="",
        source="",
        quantity=0,
        status=FallbackAuditCycleStatus.OPEN,
    )


class FallbackAuditCycleRule(Protocol):
    """A rule a fallback audit cycle must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAuditCycle) -> list[str]: ...


@dataclass
class FallbackAuditCycleRequiredFeatureNameRule:
    message: str

    def check(self, item: FallbackAuditCycle) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAuditCycleRequiredNameRule:
    message: str

    def check(self, item: FallbackAuditCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAuditCycleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAuditCycle) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class FallbackAuditCycleAllowedSourceRule:
    allowed: list[str]

    def check(self, item: FallbackAuditCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is inconsistent"]
        return []


@dataclass
class FallbackAuditCycleRequiredCodeRule:
    message: str

    def check(self, item: FallbackAuditCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAuditCycleSourceLengthRule:
    max_length: int

    def check(self, item: FallbackAuditCycle) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAuditCycleValidator:
    """Runs every rule of a fallback audit cycle."""

    rules: list[FallbackAuditCycleRule]

    def validate(self, item: FallbackAuditCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackAuditCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAuditCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_audit_cycle_validator() -> FallbackAuditCycleValidator:
    return FallbackAuditCycleValidator(
        rules=[FallbackAuditCycleRequiredFeatureNameRule(message="fallback audit cycle needs a value"), FallbackAuditCycleRequiredNameRule(message="fallback audit cycle needs a value"), FallbackAuditCycleQuantityRangeRule(min=80, max=1000), FallbackAuditCycleAllowedSourceRule(allowed=["strict", "manual", "rolling"]), FallbackAuditCycleRequiredCodeRule(message="fallback audit cycle needs a value"), FallbackAuditCycleSourceLengthRule(max_length=86400)],
    )


class FallbackAuditCycleStore(Protocol):
    """Keeps fallback audit cycles by code."""

    def find(self, code: str) -> FallbackAuditCycle | None: ...

    def save(self, item: FallbackAuditCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAuditCycle]: ...


@dataclass
class MemoryFallbackAuditCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAuditCycle]
    order: list[str]

    def find(self, code: str) -> FallbackAuditCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAuditCycle) -> None:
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

    def list(self) -> list[FallbackAuditCycle]:
        out: list[FallbackAuditCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_audit_cycle_store() -> FallbackAuditCycleStore:
    return MemoryFallbackAuditCycleStore(items={}, order=[])


@dataclass
class CachedFallbackAuditCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAuditCycleStore
    entries: dict[str, FallbackAuditCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAuditCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAuditCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAuditCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAuditCycle]:
        return self.inner.list()


def new_cached_fallback_audit_cycle_store(
    inner: MemoryFallbackAuditCycleStore,
    ttl: int,
    clock: Clock,
) -> FallbackAuditCycleStore:
    return CachedFallbackAuditCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAuditCycleQuery:
    """Selects fallback audit cycles. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAuditCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAuditCycle]) -> list[FallbackAuditCycle]:
        matched: list[FallbackAuditCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_audit_cycles(
    store: FallbackAuditCycleStore,
    query: FallbackAuditCycleQuery,
) -> list[FallbackAuditCycle]:
    return query.apply(store.list())


@dataclass
class FallbackAuditCycleManager:
    """Moves fallback audit cycles through their life cycle and keeps a journal of what it did."""

    store: FallbackAuditCycleStore
    validator: FallbackAuditCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback audit cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAuditCycleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback audit cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAuditCycleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_fallback_audit_cycle_manager(store: FallbackAuditCycleStore, clock: Clock) -> FallbackAuditCycleManager:
    return FallbackAuditCycleManager(
        store=store,
        validator=default_fallback_audit_cycle_validator(),
        clock=clock,
        journal=[],
    )


def normalize_fallback_audit_cycle_code(code: str) -> str:
    """Puts a fallback audit cycle code in its canonical FAC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FAC-"):
        return clean
    return f"FAC-{clean.replace(' ', '-')}"


def fallback_audit_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76304.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76304.0:
            break
        spent += amount
        accepted += 1
    return accepted
