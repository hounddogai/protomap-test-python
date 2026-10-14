"""Legacy rollback profiles: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyRollbackProfileStatus(StrEnum):
    """Where a legacy rollback profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyRollbackProfile:
    """A legacy rollback profile as the rollback team keeps it."""

    code: str
    label: str
    owner_team: str
    row_count: int
    currency: str
    score: float
    quantity: int
    status: LegacyRollbackProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRollbackProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyRollbackProfileStatus) -> bool:
        match self.status:
            case LegacyRollbackProfileStatus.IDLE:
                return next_ == LegacyRollbackProfileStatus.WARMING or next_ == LegacyRollbackProfileStatus.STOPPED
            case LegacyRollbackProfileStatus.WARMING:
                match next_:
                    case LegacyRollbackProfileStatus.STOPPED:
                        return True
                return False
            case LegacyRollbackProfileStatus.READY:
                return next_ == LegacyRollbackProfileStatus.DRAINING or next_ == LegacyRollbackProfileStatus.STOPPED
            case LegacyRollbackProfileStatus.DRAINING:
                match next_:
                    case LegacyRollbackProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyRollbackProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy rollback profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy rollback profile'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.row_count) + float(self.quantity), 2)

    def copy(self) -> LegacyRollbackProfile:
        return LegacyRollbackProfile(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            row_count=self.row_count,
            currency=self.currency,
            score=self.score,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_rollback_profile(code: str, label: str) -> LegacyRollbackProfile:
    """Starts a legacy rollback profile in status idle."""
    return LegacyRollbackProfile(
        code=code,
        label=label,
        owner_team="",
        row_count=0,
        currency="",
        score=0.0,
        quantity=0,
        status=LegacyRollbackProfileStatus.IDLE,
    )


class LegacyRollbackProfileRule(Protocol):
    """A rule a legacy rollback profile must pass. Check returns its problems, or none."""

    def check(self, item: LegacyRollbackProfile) -> list[str]: ...


@dataclass
class LegacyRollbackProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LegacyRollbackProfile) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyRollbackProfileCodeLengthRule:
    max_length: int

    def check(self, item: LegacyRollbackProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRollbackProfileRequiredLabelRule:
    message: str

    def check(self, item: LegacyRollbackProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyRollbackProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyRollbackProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class LegacyRollbackProfileQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyRollbackProfile) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyRollbackProfileValidator:
    """Runs every rule of a legacy rollback profile."""

    rules: list[LegacyRollbackProfileRule]

    def validate(self, item: LegacyRollbackProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyRollbackProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyRollbackProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_rollback_profile_validator() -> LegacyRollbackProfileValidator:
    return LegacyRollbackProfileValidator(
        rules=[LegacyRollbackProfileRowCountRangeRule(min=32, max=80), LegacyRollbackProfileCodeLengthRule(max_length=255), LegacyRollbackProfileRequiredLabelRule(message="legacy rollback profile needs this field"), LegacyRollbackProfileAllowedCodeRule(allowed=["tiered", "tiered"]), LegacyRollbackProfileQuantityRangeRule(min=120, max=255)],
    )


class LegacyRollbackProfileStore(Protocol):
    """Keeps legacy rollback profiles by code."""

    def find(self, code: str) -> LegacyRollbackProfile | None: ...

    def save(self, item: LegacyRollbackProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyRollbackProfile]: ...


@dataclass
class MemoryLegacyRollbackProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyRollbackProfile]
    order: list[str]

    def find(self, code: str) -> LegacyRollbackProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyRollbackProfile) -> None:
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

    def list(self) -> list[LegacyRollbackProfile]:
        out: list[LegacyRollbackProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_rollback_profile_store() -> LegacyRollbackProfileStore:
    return MemoryLegacyRollbackProfileStore(items={}, order=[])


@dataclass
class CachedLegacyRollbackProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyRollbackProfileStore
    entries: dict[str, LegacyRollbackProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyRollbackProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyRollbackProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyRollbackProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyRollbackProfile]:
        return self.inner.list()


def new_cached_legacy_rollback_profile_store(
    inner: MemoryLegacyRollbackProfileStore,
    ttl: int,
    clock: Clock,
) -> LegacyRollbackProfileStore:
    return CachedLegacyRollbackProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyRollbackProfileQuery:
    """Selects legacy rollback profiles. Empty fields match all."""

    owner_team: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyRollbackProfile) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyRollbackProfile]) -> list[LegacyRollbackProfile]:
        matched: list[LegacyRollbackProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_rollback_profiles(
    store: LegacyRollbackProfileStore,
    query: LegacyRollbackProfileQuery,
) -> list[LegacyRollbackProfile]:
    return query.apply(store.list())


@dataclass
class LegacyRollbackProfileCoordinator:
    """Moves legacy rollback profiles through their life cycle and keeps a journal of what it did."""

    store: LegacyRollbackProfileStore
    validator: LegacyRollbackProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rollback profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyRollbackProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rollback profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyRollbackProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_legacy_rollback_profile_coordinator(
    store: LegacyRollbackProfileStore,
    clock: Clock,
) -> LegacyRollbackProfileCoordinator:
    return LegacyRollbackProfileCoordinator(
        store=store,
        validator=default_legacy_rollback_profile_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_rollback_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-rollback-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_rollback_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
