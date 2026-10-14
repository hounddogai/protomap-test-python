"""Snapshot profiles: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SnapshotProfileStatus(StrEnum):
    """Where a snapshot profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SnapshotProfile:
    """A snapshot profile as the snapshot team keeps it."""

    code: str
    name: str
    capacity: int
    external_ref: str
    weight: float
    currency: str
    summary: str
    status: SnapshotProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SnapshotProfileStatus) -> bool:
        match self.status:
            case SnapshotProfileStatus.DRAFT:
                match next_:
                    case SnapshotProfileStatus.CLOSED:
                        return True
                return False
            case SnapshotProfileStatus.PENDING:
                match next_:
                    case SnapshotProfileStatus.SUSPENDED:
                        return True
                return False
            case SnapshotProfileStatus.ACTIVE:
                return next_ == SnapshotProfileStatus.CLOSED
            case SnapshotProfileStatus.SUSPENDED:
                match next_:
                    case SnapshotProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'snapshot profile'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.weight + float(self.capacity), 2)

    def copy(self) -> SnapshotProfile:
        return SnapshotProfile(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            external_ref=self.external_ref,
            weight=self.weight,
            currency=self.currency,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_snapshot_profile(code: str, name: str) -> SnapshotProfile:
    """Starts a snapshot profile in status draft."""
    return SnapshotProfile(
        code=code,
        name=name,
        capacity=0,
        external_ref="",
        weight=0.0,
        currency="",
        summary="",
        status=SnapshotProfileStatus.DRAFT,
    )


class SnapshotProfileRule(Protocol):
    """A rule a snapshot profile must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotProfile) -> list[str]: ...


@dataclass
class SnapshotProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SnapshotProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class SnapshotProfileNameLengthRule:
    max_length: int

    def check(self, item: SnapshotProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotProfileWeightRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotProfile) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class SnapshotProfileRequiredExternalRefRule:
    message: str

    def check(self, item: SnapshotProfile) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotProfileCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotProfileValidator:
    """Runs every rule of a snapshot profile."""

    rules: list[SnapshotProfileRule]

    def validate(self, item: SnapshotProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_profile_validator() -> SnapshotProfileValidator:
    return SnapshotProfileValidator(
        rules=[SnapshotProfileAllowedCodeRule(allowed=["batched", "capped"]), SnapshotProfileNameLengthRule(max_length=32), SnapshotProfileWeightRangeRule(min=6.0, max=2004.0), SnapshotProfileRequiredExternalRefRule(message="snapshot profile needs an entry"), SnapshotProfileCodeLengthRule(max_length=64)],
    )


class SnapshotProfileStore(Protocol):
    """Keeps snapshot profiles by code."""

    def find(self, code: str) -> SnapshotProfile | None: ...

    def save(self, item: SnapshotProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotProfile]: ...


@dataclass
class MemorySnapshotProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotProfile]
    order: list[str]

    def find(self, code: str) -> SnapshotProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotProfile) -> None:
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

    def list(self) -> list[SnapshotProfile]:
        out: list[SnapshotProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_profile_store() -> SnapshotProfileStore:
    return MemorySnapshotProfileStore(items={}, order=[])


@dataclass
class CachedSnapshotProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotProfileStore
    entries: dict[str, SnapshotProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotProfile]:
        return self.inner.list()


def new_cached_snapshot_profile_store(
    inner: MemorySnapshotProfileStore,
    ttl: int,
    clock: Clock,
) -> SnapshotProfileStore:
    return CachedSnapshotProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotProfileQuery:
    """Selects snapshot profiles. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotProfile]) -> list[SnapshotProfile]:
        matched: list[SnapshotProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_profiles(store: SnapshotProfileStore, query: SnapshotProfileQuery) -> list[SnapshotProfile]:
    return query.apply(store.list())


def normalize_snapshot_profile_code(code: str) -> str:
    """Puts a snapshot profile code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"


def classify_snapshot_profile(score: float) -> str:
    """Names the band a snapshot profile score falls in."""
    if score < 52.8:
        return "high"
    if score < 83.5:
        return "ok"
    if score < 89.0:
        return "low"
    return "minimal"


def snapshot_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73592.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73592.0:
            break
        spent += amount
        accepted += 1
    return accepted


def snapshot_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
