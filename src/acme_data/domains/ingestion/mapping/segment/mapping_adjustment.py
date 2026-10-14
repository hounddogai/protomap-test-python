"""Mapping adjustments: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MappingAdjustmentStatus(StrEnum):
    """Where a mapping adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MappingAdjustment:
    """A mapping adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    visible: bool
    quantity: int
    reviewer: str
    created_at: int
    maximum: float
    feature_name: str
    timezone: str
    version: int
    status: MappingAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MappingAdjustmentStatus) -> bool:
        match self.status:
            case MappingAdjustmentStatus.REQUESTED:
                return next_ == MappingAdjustmentStatus.REVOKED or next_ == MappingAdjustmentStatus.EXPIRED
            case MappingAdjustmentStatus.GRANTED:
                match next_:
                    case MappingAdjustmentStatus.REVOKED | MappingAdjustmentStatus.EXPIRED:
                        return True
                return False
            case MappingAdjustmentStatus.REVOKED:
                match next_:
                    case MappingAdjustmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(self.maximum - float(self.created_at), 2)

    def copy(self) -> MappingAdjustment:
        return MappingAdjustment(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            visible=self.visible,
            quantity=self.quantity,
            reviewer=self.reviewer,
            created_at=self.created_at,
            maximum=self.maximum,
            feature_name=self.feature_name,
            timezone=self.timezone,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_mapping_adjustment(code: str, name: str) -> MappingAdjustment:
    """Starts a mapping adjustment in status requested."""
    return MappingAdjustment(
        code=code,
        name=name,
        window_days=0,
        visible=False,
        quantity=0,
        reviewer="",
        created_at=0,
        maximum=0.0,
        feature_name="",
        timezone="",
        version=0,
        status=MappingAdjustmentStatus.REQUESTED,
    )


class MappingAdjustmentRule(Protocol):
    """A rule a mapping adjustment must pass. Check returns its problems, or none."""

    def check(self, item: MappingAdjustment) -> list[str]: ...


@dataclass
class MappingAdjustmentRequiredReviewerRule:
    message: str

    def check(self, item: MappingAdjustment) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingAdjustmentVisibleGuardRule:
    limit: int

    def check(self, item: MappingAdjustment) -> list[str]:
        if item.visible and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while visible"]
        return []


@dataclass
class MappingAdjustmentCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MappingAdjustment) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: MappingAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingAdjustmentRequiredNameRule:
    message: str

    def check(self, item: MappingAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingAdjustmentValidator:
    """Runs every rule of a mapping adjustment."""

    rules: list[MappingAdjustmentRule]

    def validate(self, item: MappingAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_adjustment_validator() -> MappingAdjustmentValidator:
    return MappingAdjustmentValidator(
        rules=[MappingAdjustmentRequiredReviewerRule(message="mapping adjustment needs an entry"), MappingAdjustmentVisibleGuardRule(limit=80), MappingAdjustmentCreatedAtRangeRule(min=64, max=86400), MappingAdjustmentCodeLengthRule(max_length=80), MappingAdjustmentRequiredNameRule(message="mapping adjustment needs this field")],
    )


class MappingAdjustmentStore(Protocol):
    """Keeps mapping adjustments by code."""

    def find(self, code: str) -> MappingAdjustment | None: ...

    def save(self, item: MappingAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingAdjustment]: ...


@dataclass
class MemoryMappingAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingAdjustment]
    order: list[str]

    def find(self, code: str) -> MappingAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingAdjustment) -> None:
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

    def list(self) -> list[MappingAdjustment]:
        out: list[MappingAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_adjustment_store() -> MappingAdjustmentStore:
    return MemoryMappingAdjustmentStore(items={}, order=[])


@dataclass
class CachedMappingAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingAdjustmentStore
    entries: dict[str, MappingAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingAdjustment]:
        return self.inner.list()


def new_cached_mapping_adjustment_store(
    inner: MemoryMappingAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> MappingAdjustmentStore:
    return CachedMappingAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingAdjustmentQuery:
    """Selects mapping adjustments. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingAdjustment]) -> list[MappingAdjustment]:
        matched: list[MappingAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_adjustments(
    store: MappingAdjustmentStore,
    query: MappingAdjustmentQuery,
) -> list[MappingAdjustment]:
    return query.apply(store.list())


def classify_mapping_adjustment(score: float) -> str:
    """Names the band a mapping adjustment score falls in."""
    if score < 8.3:
        return "elevated"
    if score < 15.2:
        return "minimal"
    return "watch"


def normalize_mapping_adjustment_code(code: str) -> str:
    """Puts a mapping adjustment code in its canonical MA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MA-"):
        return clean
    return f"MA-{clean.replace(' ', '-')}"


def probe_mapping_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
