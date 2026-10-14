"""Legacy budget segments: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_assignment.adaptive_idle_cluster_request import (
    normalize_adaptive_idle_cluster_request_code,
)
from acme_data.domains.costops.idle_cluster.cluster_assignment.fallback_idle_cluster_forecast import (
    FallbackIdleClusterForecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyBudgetSegmentStatus(StrEnum):
    """Where a legacy budget segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyBudgetSegment:
    """A legacy budget segment as the budget team keeps it."""

    code: str
    name: str
    contact_email: str
    approved: bool
    checksum: str
    quantity: int
    status: LegacyBudgetSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBudgetSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyBudgetSegmentStatus) -> bool:
        match self.status:
            case LegacyBudgetSegmentStatus.NEW:
                return next_ == LegacyBudgetSegmentStatus.QUEUED
            case LegacyBudgetSegmentStatus.QUEUED:
                return next_ == LegacyBudgetSegmentStatus.RUNNING
            case LegacyBudgetSegmentStatus.RUNNING:
                match next_:
                    case LegacyBudgetSegmentStatus.DONE:
                        return True
                return False
            case LegacyBudgetSegmentStatus.DONE:
                return next_ == LegacyBudgetSegmentStatus.FAILED
        return False

    def move_to(self, next_: LegacyBudgetSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy budget segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> LegacyBudgetSegment:
        return LegacyBudgetSegment(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            approved=self.approved,
            checksum=self.checksum,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_budget_segment(code: str, name: str) -> LegacyBudgetSegment:
    """Starts a legacy budget segment in status new."""
    return LegacyBudgetSegment(
        code=code,
        name=name,
        contact_email="",
        approved=False,
        checksum="",
        quantity=0,
        status=LegacyBudgetSegmentStatus.NEW,
    )


class LegacyBudgetSegmentRule(Protocol):
    """A rule a legacy budget segment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyBudgetSegment) -> list[str]: ...


@dataclass
class LegacyBudgetSegmentRequiredChecksumRule:
    message: str

    def check(self, item: LegacyBudgetSegment) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBudgetSegmentNameLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetSegmentRequiredContactEmailRule:
    message: str

    def check(self, item: LegacyBudgetSegment) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBudgetSegmentRequiredCodeRule:
    message: str

    def check(self, item: LegacyBudgetSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBudgetSegmentValidator:
    """Runs every rule of a legacy budget segment."""

    rules: list[LegacyBudgetSegmentRule]

    def validate(self, item: LegacyBudgetSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyBudgetSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyBudgetSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_budget_segment_validator() -> LegacyBudgetSegmentValidator:
    return LegacyBudgetSegmentValidator(
        rules=[LegacyBudgetSegmentRequiredChecksumRule(message="legacy budget segment needs a value"), LegacyBudgetSegmentNameLengthRule(max_length=120), LegacyBudgetSegmentRequiredContactEmailRule(message="legacy budget segment needs this field"), LegacyBudgetSegmentRequiredCodeRule(message="legacy budget segment needs an entry")],
    )


class LegacyBudgetSegmentStore(Protocol):
    """Keeps legacy budget segments by code."""

    def find(self, code: str) -> LegacyBudgetSegment | None: ...

    def save(self, item: LegacyBudgetSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyBudgetSegment]: ...


@dataclass
class MemoryLegacyBudgetSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyBudgetSegment]
    order: list[str]

    def find(self, code: str) -> LegacyBudgetSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyBudgetSegment) -> None:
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

    def list(self) -> list[LegacyBudgetSegment]:
        out: list[LegacyBudgetSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_budget_segment_store() -> LegacyBudgetSegmentStore:
    return MemoryLegacyBudgetSegmentStore(items={}, order=[])


@dataclass
class CachedLegacyBudgetSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyBudgetSegmentStore
    entries: dict[str, LegacyBudgetSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyBudgetSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyBudgetSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyBudgetSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyBudgetSegment]:
        return self.inner.list()


def new_cached_legacy_budget_segment_store(
    inner: MemoryLegacyBudgetSegmentStore,
    ttl: int,
    clock: Clock,
) -> LegacyBudgetSegmentStore:
    return CachedLegacyBudgetSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyBudgetSegmentQuery:
    """Selects legacy budget segments. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyBudgetSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyBudgetSegment]) -> list[LegacyBudgetSegment]:
        matched: list[LegacyBudgetSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_budget_segments(
    store: LegacyBudgetSegmentStore,
    query: LegacyBudgetSegmentQuery,
) -> list[LegacyBudgetSegment]:
    return query.apply(store.list())


@dataclass
class LegacyBudgetSegmentCoordinator:
    """Moves legacy budget segments through their life cycle and keeps a journal of what it did."""

    store: LegacyBudgetSegmentStore
    validator: LegacyBudgetSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy budget segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyBudgetSegmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy budget segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyBudgetSegmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_legacy_budget_segment_coordinator(
    store: LegacyBudgetSegmentStore,
    clock: Clock,
) -> LegacyBudgetSegmentCoordinator:
    return LegacyBudgetSegmentCoordinator(
        store=store,
        validator=default_legacy_budget_segment_validator(),
        clock=clock,
        journal=[],
    )


def legacy_budget_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_budget_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61092.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61092.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_budget_segment(score: float) -> str:
    """Names the band a legacy budget segment score falls in."""
    if score < 11.5:
        return "watch"
    if score < 67.1:
        return "minimal"
    return "ok"


def probe_legacy_budget_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-budget-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_idle_cluster_forecasts_for_segment(
    items: list[FallbackIdleClusterForecast],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_legacy_budget_segments_from_forecast(
    items: list[FallbackIdleClusterForecast],
) -> list[LegacyBudgetSegment]:
    out: list[LegacyBudgetSegment] = []
    for item in items:
        derived = new_legacy_budget_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_legacy_budget_segment(item: LegacyBudgetSegment) -> str:
    return normalize_adaptive_idle_cluster_request_code(item.code)
