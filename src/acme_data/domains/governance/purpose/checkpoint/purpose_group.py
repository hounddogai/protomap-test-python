"""Purpose groups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PurposeGroupStatus(StrEnum):
    """Where a purpose group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeGroup:
    """A purpose group as the purpose team keeps it."""

    code: str
    name: str
    partition: str
    owner_id: str
    rate: float
    description: str
    weight: float
    ceiling: float
    attempts: int
    updated_at: int
    status: PurposeGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeGroupStatus) -> bool:
        match self.status:
            case PurposeGroupStatus.OPEN:
                return next_ == PurposeGroupStatus.IN_REVIEW or next_ == PurposeGroupStatus.RESOLVED
            case PurposeGroupStatus.IN_REVIEW:
                match next_:
                    case PurposeGroupStatus.RESOLVED | PurposeGroupStatus.ARCHIVED:
                        return True
                return False
            case PurposeGroupStatus.RESOLVED:
                match next_:
                    case PurposeGroupStatus.REOPENED:
                        return True
                return False
            case PurposeGroupStatus.REOPENED:
                match next_:
                    case PurposeGroupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_exposure(self) -> float:
        return round(self.weight * self.ceiling, 2)

    def copy(self) -> PurposeGroup:
        return PurposeGroup(
            code=self.code,
            name=self.name,
            partition=self.partition,
            owner_id=self.owner_id,
            rate=self.rate,
            description=self.description,
            weight=self.weight,
            ceiling=self.ceiling,
            attempts=self.attempts,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_purpose_group(code: str, name: str) -> PurposeGroup:
    """Starts a purpose group in status open."""
    return PurposeGroup(
        code=code,
        name=name,
        partition="",
        owner_id="",
        rate=0.0,
        description="",
        weight=0.0,
        ceiling=0.0,
        attempts=0,
        updated_at=0,
        status=PurposeGroupStatus.OPEN,
    )


class PurposeGroupRule(Protocol):
    """A rule a purpose group must pass. Check returns its problems, or none."""

    def check(self, item: PurposeGroup) -> list[str]: ...


@dataclass
class PurposeGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PurposeGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class PurposeGroupRequiredCodeRule:
    message: str

    def check(self, item: PurposeGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeGroupNameLengthRule:
    max_length: int

    def check(self, item: PurposeGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeGroupPartitionLengthRule:
    max_length: int

    def check(self, item: PurposeGroup) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeGroupOwnerIdLengthRule:
    max_length: int

    def check(self, item: PurposeGroup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeGroupRequiredOwnerIdRule:
    message: str

    def check(self, item: PurposeGroup) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeGroupValidator:
    """Runs every rule of a purpose group."""

    rules: list[PurposeGroupRule]

    def validate(self, item: PurposeGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_group_validator() -> PurposeGroupValidator:
    return PurposeGroupValidator(
        rules=[PurposeGroupAllowedCodeRule(allowed=["legacy"]), PurposeGroupRequiredCodeRule(message="purpose group needs this field"), PurposeGroupNameLengthRule(max_length=32), PurposeGroupPartitionLengthRule(max_length=3600), PurposeGroupOwnerIdLengthRule(max_length=3600), PurposeGroupRequiredOwnerIdRule(message="purpose group needs a value")],
    )


class PurposeGroupStore(Protocol):
    """Keeps purpose groups by code."""

    def find(self, code: str) -> PurposeGroup | None: ...

    def save(self, item: PurposeGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeGroup]: ...


@dataclass
class MemoryPurposeGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeGroup]
    order: list[str]

    def find(self, code: str) -> PurposeGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeGroup) -> None:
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

    def list(self) -> list[PurposeGroup]:
        out: list[PurposeGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_group_store() -> PurposeGroupStore:
    return MemoryPurposeGroupStore(items={}, order=[])


@dataclass
class CachedPurposeGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeGroupStore
    entries: dict[str, PurposeGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeGroup]:
        return self.inner.list()


def new_cached_purpose_group_store(inner: MemoryPurposeGroupStore, ttl: int, clock: Clock) -> PurposeGroupStore:
    return CachedPurposeGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeGroupQuery:
    """Selects purpose groups. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeGroup]) -> list[PurposeGroup]:
        matched: list[PurposeGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_groups(store: PurposeGroupStore, query: PurposeGroupQuery) -> list[PurposeGroup]:
    return query.apply(store.list())


class PurposeGroupAdjuster(Protocol):
    """One step of the purpose group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeGroup, value: float) -> float: ...


@dataclass
class CapPurposeGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPurposeGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPurposeGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPurposeGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposeGroupEngine:
    """Runs the purpose group steps in order and keeps a trace of each."""

    steps: list[PurposeGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PurposeGroup) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_purpose_group_engine() -> PurposeGroupEngine:
    return PurposeGroupEngine(
        steps=[CapPurposeGroupAdjuster(cap=49368.0), RoundingPurposeGroupAdjuster(step=0.5), TieredPurposeGroupAdjuster(bounds=[2883.0, 3236.0, 3948.0], rates=[1.09, 1.15, 0.98]), PercentPurposeGroupAdjuster(percent=-24.3)],
        trace=[],
        floor=4.3,
        ceiling=74953.3,
    )


def purpose_group_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_purpose_group(score: float) -> str:
    """Names the band a purpose group score falls in."""
    if score < 66.4:
        return "medium"
    if score < 78.7:
        return "watch"
    return "minimal"
