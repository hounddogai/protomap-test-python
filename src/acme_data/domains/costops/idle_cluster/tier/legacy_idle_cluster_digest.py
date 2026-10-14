"""Legacy idle cluster digests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class LegacyIdleClusterDigestStatus(StrEnum):
    """Where a legacy idle cluster digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyIdleClusterDigest:
    """The record of a legacy idle cluster digest and its current status."""

    code: str
    title: str
    window_days: int
    unit: str
    description: str
    accuracy: float
    model_id: str
    bytes_scanned: int
    ratio: float
    updated_at: int
    attempts: int
    status: LegacyIdleClusterDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIdleClusterDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyIdleClusterDigestStatus) -> bool:
        match self.status:
            case LegacyIdleClusterDigestStatus.PLANNED:
                return next_ == LegacyIdleClusterDigestStatus.IN_PROGRESS or next_ == LegacyIdleClusterDigestStatus.COMPLETED
            case LegacyIdleClusterDigestStatus.SCHEDULED:
                return next_ == LegacyIdleClusterDigestStatus.IN_PROGRESS
            case LegacyIdleClusterDigestStatus.IN_PROGRESS:
                return next_ == LegacyIdleClusterDigestStatus.COMPLETED or next_ == LegacyIdleClusterDigestStatus.CANCELLED
            case LegacyIdleClusterDigestStatus.COMPLETED:
                match next_:
                    case LegacyIdleClusterDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyIdleClusterDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy idle cluster digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy idle cluster digest'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.window_days) + float(self.bytes_scanned), 2)

    def copy(self) -> LegacyIdleClusterDigest:
        return LegacyIdleClusterDigest(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            unit=self.unit,
            description=self.description,
            accuracy=self.accuracy,
            model_id=self.model_id,
            bytes_scanned=self.bytes_scanned,
            ratio=self.ratio,
            updated_at=self.updated_at,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_idle_cluster_digest(code: str, title: str) -> LegacyIdleClusterDigest:
    """Starts a legacy idle cluster digest in status planned."""
    return LegacyIdleClusterDigest(
        code=code,
        title=title,
        window_days=0,
        unit="",
        description="",
        accuracy=0.0,
        model_id="",
        bytes_scanned=0,
        ratio=0.0,
        updated_at=0,
        attempts=0,
        status=LegacyIdleClusterDigestStatus.PLANNED,
    )


class LegacyIdleClusterDigestRule(Protocol):
    """A rule a legacy idle cluster digest must pass. Check returns its problems, or none."""

    def check(self, item: LegacyIdleClusterDigest) -> list[str]: ...


@dataclass
class LegacyIdleClusterDigestTitleLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterDigestAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LegacyIdleClusterDigest) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyIdleClusterDigestRequiredUnitRule:
    message: str

    def check(self, item: LegacyIdleClusterDigest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyIdleClusterDigestBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LegacyIdleClusterDigest) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class LegacyIdleClusterDigestCodePrefixRule:
    prefix: str

    def check(self, item: LegacyIdleClusterDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyIdleClusterDigestRequiredTitleRule:
    message: str

    def check(self, item: LegacyIdleClusterDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyIdleClusterDigestValidator:
    """Runs every rule of a legacy idle cluster digest."""

    rules: list[LegacyIdleClusterDigestRule]

    def validate(self, item: LegacyIdleClusterDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyIdleClusterDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyIdleClusterDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_idle_cluster_digest_validator() -> LegacyIdleClusterDigestValidator:
    return LegacyIdleClusterDigestValidator(
        rules=[LegacyIdleClusterDigestTitleLengthRule(max_length=80), LegacyIdleClusterDigestAccuracyRangeRule(min=5.7, max=1819.2), LegacyIdleClusterDigestRequiredUnitRule(message="legacy idle cluster digest needs this field"), LegacyIdleClusterDigestBytesScannedRangeRule(min=120, max=1000), LegacyIdleClusterDigestCodePrefixRule(prefix="OPS"), LegacyIdleClusterDigestRequiredTitleRule(message="legacy idle cluster digest needs this field")],
    )


class LegacyIdleClusterDigestStore(Protocol):
    """Keeps legacy idle cluster digests by code."""

    def find(self, code: str) -> LegacyIdleClusterDigest | None: ...

    def save(self, item: LegacyIdleClusterDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyIdleClusterDigest]: ...


@dataclass
class MemoryLegacyIdleClusterDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyIdleClusterDigest]
    order: list[str]

    def find(self, code: str) -> LegacyIdleClusterDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyIdleClusterDigest) -> None:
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

    def list(self) -> list[LegacyIdleClusterDigest]:
        out: list[LegacyIdleClusterDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_idle_cluster_digest_store() -> LegacyIdleClusterDigestStore:
    return MemoryLegacyIdleClusterDigestStore(items={}, order=[])


@dataclass
class CachedLegacyIdleClusterDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyIdleClusterDigestStore
    entries: dict[str, LegacyIdleClusterDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyIdleClusterDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyIdleClusterDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyIdleClusterDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyIdleClusterDigest]:
        return self.inner.list()


def new_cached_legacy_idle_cluster_digest_store(
    inner: MemoryLegacyIdleClusterDigestStore,
    ttl: int,
    clock: Clock,
) -> LegacyIdleClusterDigestStore:
    return CachedLegacyIdleClusterDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyIdleClusterDigestQuery:
    """Selects legacy idle cluster digests. Empty fields match all."""

    unit: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyIdleClusterDigest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyIdleClusterDigest]) -> list[LegacyIdleClusterDigest]:
        matched: list[LegacyIdleClusterDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_idle_cluster_digests(
    store: LegacyIdleClusterDigestStore,
    query: LegacyIdleClusterDigestQuery,
) -> list[LegacyIdleClusterDigest]:
    return query.apply(store.list())


@dataclass
class LegacyIdleClusterDigestService:
    """Moves legacy idle cluster digests through their life cycle and keeps a journal of what it did."""

    store: LegacyIdleClusterDigestStore
    validator: LegacyIdleClusterDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyIdleClusterDigestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyIdleClusterDigestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_idle_cluster_digest_service(
    store: LegacyIdleClusterDigestStore,
    clock: Clock,
) -> LegacyIdleClusterDigestService:
    return LegacyIdleClusterDigestService(
        store=store,
        validator=default_legacy_idle_cluster_digest_validator(),
        clock=clock,
        journal=[],
    )


def legacy_idle_cluster_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_legacy_idle_cluster_digest_code(code: str) -> str:
    """Puts a legacy idle cluster digest code in its canonical LICD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LICD-"):
        return clean
    return f"LICD-{clean.replace(' ', '-')}"


def legacy_idle_cluster_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
