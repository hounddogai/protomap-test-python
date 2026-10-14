"""Exposure rollups: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExposureRollupStatus(StrEnum):
    """Where a exposure rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExposureRollup:
    """The record of a exposure rollup and its current status."""

    code: str
    name: str
    owner_id: str
    owner_team: str
    sample_rate: float
    approved: bool
    capacity: int
    job_id: str
    status: ExposureRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExposureRollupStatus) -> bool:
        match self.status:
            case ExposureRollupStatus.DRAFT:
                match next_:
                    case ExposureRollupStatus.CLOSED:
                        return True
                return False
            case ExposureRollupStatus.PENDING:
                match next_:
                    case ExposureRollupStatus.ACTIVE:
                        return True
                return False
            case ExposureRollupStatus.ACTIVE:
                match next_:
                    case ExposureRollupStatus.CLOSED:
                        return True
                return False
            case ExposureRollupStatus.SUSPENDED:
                return next_ == ExposureRollupStatus.CLOSED
        return False

    def move_to(self, next_: ExposureRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(self.sample_rate + float(self.capacity), 2)

    def copy(self) -> ExposureRollup:
        return ExposureRollup(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            sample_rate=self.sample_rate,
            approved=self.approved,
            capacity=self.capacity,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_exposure_rollup(code: str, name: str) -> ExposureRollup:
    """Starts a exposure rollup in status draft."""
    return ExposureRollup(
        code=code,
        name=name,
        owner_id="",
        owner_team="",
        sample_rate=0.0,
        approved=False,
        capacity=0,
        job_id="",
        status=ExposureRollupStatus.DRAFT,
    )


class ExposureRollupRule(Protocol):
    """A rule a exposure rollup must pass. Check returns its problems, or none."""

    def check(self, item: ExposureRollup) -> list[str]: ...


@dataclass
class ExposureRollupAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExposureRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class ExposureRollupSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ExposureRollup) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ExposureRollupCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ExposureRollup) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ExposureRollupCodePrefixRule:
    prefix: str

    def check(self, item: ExposureRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureRollupOwnerIdLengthRule:
    max_length: int

    def check(self, item: ExposureRollup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureRollupRequiredCodeRule:
    message: str

    def check(self, item: ExposureRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureRollupValidator:
    """Runs every rule of a exposure rollup."""

    rules: list[ExposureRollupRule]

    def validate(self, item: ExposureRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_rollup_validator() -> ExposureRollupValidator:
    return ExposureRollupValidator(
        rules=[ExposureRollupAllowedNameRule(allowed=[]), ExposureRollupSampleRateRangeRule(min=6.0, max=4745.4), ExposureRollupCapacityRangeRule(min=32, max=255), ExposureRollupCodePrefixRule(prefix="REF"), ExposureRollupOwnerIdLengthRule(max_length=80), ExposureRollupRequiredCodeRule(message="exposure rollup needs an entry")],
    )


class ExposureRollupStore(Protocol):
    """Keeps exposure rollups by code."""

    def find(self, code: str) -> ExposureRollup | None: ...

    def save(self, item: ExposureRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureRollup]: ...


@dataclass
class MemoryExposureRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureRollup]
    order: list[str]

    def find(self, code: str) -> ExposureRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureRollup) -> None:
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

    def list(self) -> list[ExposureRollup]:
        out: list[ExposureRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_rollup_store() -> ExposureRollupStore:
    return MemoryExposureRollupStore(items={}, order=[])


@dataclass
class CachedExposureRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureRollupStore
    entries: dict[str, ExposureRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureRollup]:
        return self.inner.list()


def new_cached_exposure_rollup_store(
    inner: MemoryExposureRollupStore,
    ttl: int,
    clock: Clock,
) -> ExposureRollupStore:
    return CachedExposureRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureRollupQuery:
    """Selects exposure rollups. Empty fields match all."""

    owner_team: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureRollup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureRollup]) -> list[ExposureRollup]:
        matched: list[ExposureRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_rollups(store: ExposureRollupStore, query: ExposureRollupQuery) -> list[ExposureRollup]:
    return query.apply(store.list())


@dataclass
class ExposureRollupManager:
    """Moves exposure rollups through their life cycle and keeps a journal of what it did."""

    store: ExposureRollupStore
    validator: ExposureRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_exposure_rollup_manager(store: ExposureRollupStore, clock: Clock) -> ExposureRollupManager:
    return ExposureRollupManager(
        store=store,
        validator=default_exposure_rollup_validator(),
        clock=clock,
        journal=[],
    )


def exposure_rollup_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_exposure_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
