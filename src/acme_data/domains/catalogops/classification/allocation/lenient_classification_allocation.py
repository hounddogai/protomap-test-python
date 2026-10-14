"""Lenient classification allocations: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientClassificationAllocationStatus(StrEnum):
    """Where a lenient classification allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientClassificationAllocation:
    """A lenient classification allocation. Its code is unique within a tenant."""

    code: str
    label: str
    feature_name: str
    watermark: int
    region: str
    freshness_hours: int
    drift: float
    sequence: int
    status: LenientClassificationAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientClassificationAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientClassificationAllocationStatus) -> bool:
        match self.status:
            case LenientClassificationAllocationStatus.IDLE:
                return next_ == LenientClassificationAllocationStatus.DRAINING or next_ == LenientClassificationAllocationStatus.STOPPED
            case LenientClassificationAllocationStatus.WARMING:
                match next_:
                    case LenientClassificationAllocationStatus.READY:
                        return True
                return False
            case LenientClassificationAllocationStatus.READY:
                match next_:
                    case LenientClassificationAllocationStatus.DRAINING | LenientClassificationAllocationStatus.STOPPED:
                        return True
                return False
            case LenientClassificationAllocationStatus.DRAINING:
                return next_ == LenientClassificationAllocationStatus.STOPPED
        return False

    def move_to(self, next_: LenientClassificationAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient classification allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.freshness_hours) * float(self.watermark), 2)

    def copy(self) -> LenientClassificationAllocation:
        return LenientClassificationAllocation(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            watermark=self.watermark,
            region=self.region,
            freshness_hours=self.freshness_hours,
            drift=self.drift,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_classification_allocation(code: str, label: str) -> LenientClassificationAllocation:
    """Starts a lenient classification allocation in status idle."""
    return LenientClassificationAllocation(
        code=code,
        label=label,
        feature_name="",
        watermark=0,
        region="",
        freshness_hours=0,
        drift=0.0,
        sequence=0,
        status=LenientClassificationAllocationStatus.IDLE,
    )


class LenientClassificationAllocationRule(Protocol):
    """A rule a lenient classification allocation must pass. Check returns its problems, or none."""

    def check(self, item: LenientClassificationAllocation) -> list[str]: ...


@dataclass
class LenientClassificationAllocationRequiredRegionRule:
    message: str

    def check(self, item: LenientClassificationAllocation) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientClassificationAllocationWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LenientClassificationAllocation) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientClassificationAllocationAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: LenientClassificationAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is out of range"]
        return []


@dataclass
class LenientClassificationAllocationFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: LenientClassificationAllocation) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientClassificationAllocationCodeLengthRule:
    max_length: int

    def check(self, item: LenientClassificationAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientClassificationAllocationValidator:
    """Runs every rule of a lenient classification allocation."""

    rules: list[LenientClassificationAllocationRule]

    def validate(self, item: LenientClassificationAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientClassificationAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientClassificationAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_classification_allocation_validator() -> LenientClassificationAllocationValidator:
    return LenientClassificationAllocationValidator(
        rules=[LenientClassificationAllocationRequiredRegionRule(message="lenient classification allocation needs this field"), LenientClassificationAllocationWatermarkRangeRule(min=86400, max=86400), LenientClassificationAllocationAllowedFeatureNameRule(allowed=["legacy"]), LenientClassificationAllocationFreshnessHoursRangeRule(min=120, max=3600), LenientClassificationAllocationCodeLengthRule(max_length=80)],
    )


class LenientClassificationAllocationStore(Protocol):
    """Keeps lenient classification allocations by code."""

    def find(self, code: str) -> LenientClassificationAllocation | None: ...

    def save(self, item: LenientClassificationAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientClassificationAllocation]: ...


@dataclass
class MemoryLenientClassificationAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientClassificationAllocation]
    order: list[str]

    def find(self, code: str) -> LenientClassificationAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientClassificationAllocation) -> None:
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

    def list(self) -> list[LenientClassificationAllocation]:
        out: list[LenientClassificationAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_classification_allocation_store() -> LenientClassificationAllocationStore:
    return MemoryLenientClassificationAllocationStore(items={}, order=[])


@dataclass
class CachedLenientClassificationAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientClassificationAllocationStore
    entries: dict[str, LenientClassificationAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientClassificationAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientClassificationAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientClassificationAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientClassificationAllocation]:
        return self.inner.list()


def new_cached_lenient_classification_allocation_store(
    inner: MemoryLenientClassificationAllocationStore,
    ttl: int,
    clock: Clock,
) -> LenientClassificationAllocationStore:
    return CachedLenientClassificationAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientClassificationAllocationQuery:
    """Selects lenient classification allocations. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientClassificationAllocation) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientClassificationAllocation]) -> list[LenientClassificationAllocation]:
        matched: list[LenientClassificationAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_classification_allocations(
    store: LenientClassificationAllocationStore,
    query: LenientClassificationAllocationQuery,
) -> list[LenientClassificationAllocation]:
    return query.apply(store.list())


@dataclass
class LenientClassificationAllocationService:
    """Moves lenient classification allocations through their life cycle and keeps a journal of what it did."""

    store: LenientClassificationAllocationStore
    validator: LenientClassificationAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient classification allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientClassificationAllocationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient classification allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientClassificationAllocationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_lenient_classification_allocation_service(
    store: LenientClassificationAllocationStore,
    clock: Clock,
) -> LenientClassificationAllocationService:
    return LenientClassificationAllocationService(
        store=store,
        validator=default_lenient_classification_allocation_validator(),
        clock=clock,
        journal=[],
    )


def lenient_classification_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def lenient_classification_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
