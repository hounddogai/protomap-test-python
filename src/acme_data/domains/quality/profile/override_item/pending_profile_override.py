"""Pending profile overrides: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingProfileOverrideStatus(StrEnum):
    """Where a pending profile override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingProfileOverride:
    """One pending profile override, with what the planners need to act on it."""

    code: str
    title: str
    attempts: int
    quantity: int
    sequence: int
    region: str
    accuracy: float
    approved: bool
    partition: str
    budget: float
    status: PendingProfileOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingProfileOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingProfileOverrideStatus) -> bool:
        match self.status:
            case PendingProfileOverrideStatus.REQUESTED:
                return next_ == PendingProfileOverrideStatus.GRANTED
            case PendingProfileOverrideStatus.GRANTED:
                return next_ == PendingProfileOverrideStatus.REVOKED or next_ == PendingProfileOverrideStatus.EXPIRED
            case PendingProfileOverrideStatus.REVOKED:
                return next_ == PendingProfileOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: PendingProfileOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending profile override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(self.budget + float(self.quantity), 2)

    def copy(self) -> PendingProfileOverride:
        return PendingProfileOverride(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            quantity=self.quantity,
            sequence=self.sequence,
            region=self.region,
            accuracy=self.accuracy,
            approved=self.approved,
            partition=self.partition,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_profile_override(code: str, title: str) -> PendingProfileOverride:
    """Starts a pending profile override in status requested."""
    return PendingProfileOverride(
        code=code,
        title=title,
        attempts=0,
        quantity=0,
        sequence=0,
        region="",
        accuracy=0.0,
        approved=False,
        partition="",
        budget=0.0,
        status=PendingProfileOverrideStatus.REQUESTED,
    )


class PendingProfileOverrideRule(Protocol):
    """A rule a pending profile override must pass. Check returns its problems, or none."""

    def check(self, item: PendingProfileOverride) -> list[str]: ...


@dataclass
class PendingProfileOverrideRequiredTitleRule:
    message: str

    def check(self, item: PendingProfileOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingProfileOverrideRequiredRegionRule:
    message: str

    def check(self, item: PendingProfileOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingProfileOverrideApprovedGuardRule:
    limit: int

    def check(self, item: PendingProfileOverride) -> list[str]:
        if item.approved and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while approved"]
        return []


@dataclass
class PendingProfileOverrideAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PendingProfileOverride) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class PendingProfileOverrideValidator:
    """Runs every rule of a pending profile override."""

    rules: list[PendingProfileOverrideRule]

    def validate(self, item: PendingProfileOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingProfileOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingProfileOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_profile_override_validator() -> PendingProfileOverrideValidator:
    return PendingProfileOverrideValidator(
        rules=[PendingProfileOverrideRequiredTitleRule(message="pending profile override needs a value"), PendingProfileOverrideRequiredRegionRule(message="pending profile override needs this field"), PendingProfileOverrideApprovedGuardRule(limit=255), PendingProfileOverrideAccuracyRangeRule(min=7.5, max=2724.0)],
    )


class PendingProfileOverrideStore(Protocol):
    """Keeps pending profile overrides by code."""

    def find(self, code: str) -> PendingProfileOverride | None: ...

    def save(self, item: PendingProfileOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingProfileOverride]: ...


@dataclass
class MemoryPendingProfileOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingProfileOverride]
    order: list[str]

    def find(self, code: str) -> PendingProfileOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingProfileOverride) -> None:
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

    def list(self) -> list[PendingProfileOverride]:
        out: list[PendingProfileOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_profile_override_store() -> PendingProfileOverrideStore:
    return MemoryPendingProfileOverrideStore(items={}, order=[])


@dataclass
class CachedPendingProfileOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingProfileOverrideStore
    entries: dict[str, PendingProfileOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingProfileOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingProfileOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingProfileOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingProfileOverride]:
        return self.inner.list()


def new_cached_pending_profile_override_store(
    inner: MemoryPendingProfileOverrideStore,
    ttl: int,
    clock: Clock,
) -> PendingProfileOverrideStore:
    return CachedPendingProfileOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingProfileOverrideQuery:
    """Selects pending profile overrides. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingProfileOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingProfileOverride]) -> list[PendingProfileOverride]:
        matched: list[PendingProfileOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_profile_overrides(
    store: PendingProfileOverrideStore,
    query: PendingProfileOverrideQuery,
) -> list[PendingProfileOverride]:
    return query.apply(store.list())


def classify_pending_profile_override(score: float) -> str:
    """Names the band a pending profile override score falls in."""
    if score < 42.5:
        return "low"
    if score < 42.9:
        return "high"
    if score < 69.5:
        return "watch"
    if score < 81.6:
        return "minimal"
    return "elevated"


def pending_profile_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_profile_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-profile-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_profile_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33364.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33364.0:
            break
        spent += amount
        accepted += 1
    return accepted
