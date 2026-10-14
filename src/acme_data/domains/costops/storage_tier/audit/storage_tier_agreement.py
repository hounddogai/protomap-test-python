"""Storage tier agreements: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StorageTierAgreementStatus(StrEnum):
    """Where a storage tier agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StorageTierAgreement:
    """A storage tier agreement as the storage tier team keeps it."""

    code: str
    title: str
    schema_version: int
    expires_at: int
    ceiling: float
    floor_value: float
    pinned: bool
    threshold: float
    status: StorageTierAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StorageTierAgreementStatus) -> bool:
        match self.status:
            case StorageTierAgreementStatus.OPEN:
                match next_:
                    case StorageTierAgreementStatus.ARCHIVED:
                        return True
                return False
            case StorageTierAgreementStatus.IN_REVIEW:
                match next_:
                    case StorageTierAgreementStatus.ARCHIVED:
                        return True
                return False
            case StorageTierAgreementStatus.RESOLVED:
                return next_ == StorageTierAgreementStatus.REOPENED or next_ == StorageTierAgreementStatus.ARCHIVED
            case StorageTierAgreementStatus.REOPENED:
                match next_:
                    case StorageTierAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.expires_at) * float(self.schema_version), 2)

    def copy(self) -> StorageTierAgreement:
        return StorageTierAgreement(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            floor_value=self.floor_value,
            pinned=self.pinned,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_storage_tier_agreement(code: str, title: str) -> StorageTierAgreement:
    """Starts a storage tier agreement in status open."""
    return StorageTierAgreement(
        code=code,
        title=title,
        schema_version=0,
        expires_at=0,
        ceiling=0.0,
        floor_value=0.0,
        pinned=False,
        threshold=0.0,
        status=StorageTierAgreementStatus.OPEN,
    )


class StorageTierAgreementRule(Protocol):
    """A rule a storage tier agreement must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierAgreement) -> list[str]: ...


@dataclass
class StorageTierAgreementCeilingRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierAgreement) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierAgreementPinnedGuardRule:
    limit: int

    def check(self, item: StorageTierAgreement) -> list[str]:
        if item.pinned and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while pinned"]
        return []


@dataclass
class StorageTierAgreementCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierAgreementValidator:
    """Runs every rule of a storage tier agreement."""

    rules: list[StorageTierAgreementRule]

    def validate(self, item: StorageTierAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_agreement_validator() -> StorageTierAgreementValidator:
    return StorageTierAgreementValidator(
        rules=[StorageTierAgreementCeilingRangeRule(min=8.2, max=3320.0), StorageTierAgreementPinnedGuardRule(limit=3600), StorageTierAgreementCodeLengthRule(max_length=80)],
    )


class StorageTierAgreementStore(Protocol):
    """Keeps storage tier agreements by code."""

    def find(self, code: str) -> StorageTierAgreement | None: ...

    def save(self, item: StorageTierAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierAgreement]: ...


@dataclass
class MemoryStorageTierAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierAgreement]
    order: list[str]

    def find(self, code: str) -> StorageTierAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierAgreement) -> None:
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

    def list(self) -> list[StorageTierAgreement]:
        out: list[StorageTierAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_agreement_store() -> StorageTierAgreementStore:
    return MemoryStorageTierAgreementStore(items={}, order=[])


@dataclass
class CachedStorageTierAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierAgreementStore
    entries: dict[str, StorageTierAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierAgreement]:
        return self.inner.list()


def new_cached_storage_tier_agreement_store(
    inner: MemoryStorageTierAgreementStore,
    ttl: int,
    clock: Clock,
) -> StorageTierAgreementStore:
    return CachedStorageTierAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierAgreementQuery:
    """Selects storage tier agreements. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierAgreement]) -> list[StorageTierAgreement]:
        matched: list[StorageTierAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_agreements(
    store: StorageTierAgreementStore,
    query: StorageTierAgreementQuery,
) -> list[StorageTierAgreement]:
    return query.apply(store.list())


class StorageTierAgreementStep(Protocol):
    """One step of the storage tier agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierAgreement, value: float) -> float: ...


@dataclass
class PercentStorageTierAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierAgreementFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: StorageTierAgreement, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class TitleStorageTierAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StorageTierAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStorageTierAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StorageTierAgreementEngine:
    """Runs the storage tier agreement steps in order and keeps a trace of each."""

    steps: list[StorageTierAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StorageTierAgreement) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_storage_tier_agreement_engine() -> StorageTierAgreementEngine:
    return StorageTierAgreementEngine(
        steps=[PercentStorageTierAgreementAdjuster(percent=-19.7), StorageTierAgreementFloorValueOffsetAdjuster(weight=0.71), TitleStorageTierAgreementAdjuster(factors={"retail": 0.89}), CapStorageTierAgreementAdjuster(cap=10993.0)],
        trace=[],
        floor=3.1,
        ceiling=73414.6,
    )


def classify_storage_tier_agreement(score: float) -> str:
    """Names the band a storage tier agreement score falls in."""
    if score < 4.5:
        return "watch"
    if score < 55.5:
        return "ok"
    return "minimal"


def merge_storage_tier_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def storage_tier_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
