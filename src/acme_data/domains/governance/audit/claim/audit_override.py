"""Audit overrides: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AuditOverrideStatus(StrEnum):
    """Where a audit override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AuditOverride:
    """One audit override, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    summary: str
    unit: str
    batch_size: int
    description: str
    duration_minutes: int
    label: str
    status: AuditOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AuditOverrideStatus) -> bool:
        match self.status:
            case AuditOverrideStatus.REQUESTED:
                match next_:
                    case AuditOverrideStatus.GRANTED | AuditOverrideStatus.REVOKED:
                        return True
                return False
            case AuditOverrideStatus.GRANTED:
                match next_:
                    case AuditOverrideStatus.REVOKED | AuditOverrideStatus.EXPIRED:
                        return True
                return False
            case AuditOverrideStatus.REVOKED:
                return next_ == AuditOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: AuditOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(float(self.duration_minutes) + float(self.batch_size), 2)

    def copy(self) -> AuditOverride:
        return AuditOverride(
            code=self.code,
            name=self.name,
            partition=self.partition,
            summary=self.summary,
            unit=self.unit,
            batch_size=self.batch_size,
            description=self.description,
            duration_minutes=self.duration_minutes,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_audit_override(code: str, name: str) -> AuditOverride:
    """Starts a audit override in status requested."""
    return AuditOverride(
        code=code,
        name=name,
        partition="",
        summary="",
        unit="",
        batch_size=0,
        description="",
        duration_minutes=0,
        label="",
        status=AuditOverrideStatus.REQUESTED,
    )


class AuditOverrideRule(Protocol):
    """A rule a audit override must pass. Check returns its problems, or none."""

    def check(self, item: AuditOverride) -> list[str]: ...


@dataclass
class AuditOverrideRequiredPartitionRule:
    message: str

    def check(self, item: AuditOverride) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditOverrideRequiredCodeRule:
    message: str

    def check(self, item: AuditOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditOverrideBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AuditOverride) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class AuditOverrideValidator:
    """Runs every rule of a audit override."""

    rules: list[AuditOverrideRule]

    def validate(self, item: AuditOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_override_validator() -> AuditOverrideValidator:
    return AuditOverrideValidator(
        rules=[AuditOverrideRequiredPartitionRule(message="audit override needs an entry"), AuditOverrideRequiredCodeRule(message="audit override needs an entry"), AuditOverrideBatchSizeRangeRule(min=3600, max=86400)],
    )


class AuditOverrideStore(Protocol):
    """Keeps audit overrides by code."""

    def find(self, code: str) -> AuditOverride | None: ...

    def save(self, item: AuditOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditOverride]: ...


@dataclass
class MemoryAuditOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditOverride]
    order: list[str]

    def find(self, code: str) -> AuditOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditOverride) -> None:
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

    def list(self) -> list[AuditOverride]:
        out: list[AuditOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_override_store() -> AuditOverrideStore:
    return MemoryAuditOverrideStore(items={}, order=[])


@dataclass
class CachedAuditOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditOverrideStore
    entries: dict[str, AuditOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditOverride]:
        return self.inner.list()


def new_cached_audit_override_store(inner: MemoryAuditOverrideStore, ttl: int, clock: Clock) -> AuditOverrideStore:
    return CachedAuditOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditOverrideQuery:
    """Selects audit overrides. Empty fields match all."""

    unit: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditOverride) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditOverride]) -> list[AuditOverride]:
        matched: list[AuditOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_overrides(store: AuditOverrideStore, query: AuditOverrideQuery) -> list[AuditOverride]:
    return query.apply(store.list())


def audit_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def audit_override_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_audit_override(score: float) -> str:
    """Names the band a audit override score falls in."""
    if score < 21.2:
        return "minimal"
    if score < 87.2:
        return "elevated"
    return "medium"
