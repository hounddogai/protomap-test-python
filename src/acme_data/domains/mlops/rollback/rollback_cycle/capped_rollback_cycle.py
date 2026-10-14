"""Capped rollback cycles: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedRollbackCycleStatus(StrEnum):
    """Where a capped rollback cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedRollbackCycle:
    """A capped rollback cycle. Its code is unique within a tenant."""

    code: str
    name: str
    source: str
    created_at: int
    feature_name: str
    phone: str
    sample_rate: float
    owner_id: str
    status: CappedRollbackCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRollbackCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedRollbackCycleStatus) -> bool:
        match self.status:
            case CappedRollbackCycleStatus.CREATED:
                match next_:
                    case CappedRollbackCycleStatus.VALIDATED | CappedRollbackCycleStatus.RETIRED:
                        return True
                return False
            case CappedRollbackCycleStatus.VALIDATED:
                match next_:
                    case CappedRollbackCycleStatus.RETIRED:
                        return True
                return False
            case CappedRollbackCycleStatus.PUBLISHED:
                match next_:
                    case CappedRollbackCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRollbackCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rollback cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'capped rollback cycle'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.created_at) * self.sample_rate, 2)

    def copy(self) -> CappedRollbackCycle:
        return CappedRollbackCycle(
            code=self.code,
            name=self.name,
            source=self.source,
            created_at=self.created_at,
            feature_name=self.feature_name,
            phone=self.phone,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_capped_rollback_cycle(code: str, name: str) -> CappedRollbackCycle:
    """Starts a capped rollback cycle in status created."""
    return CappedRollbackCycle(
        code=code,
        name=name,
        source="",
        created_at=0,
        feature_name="",
        phone="",
        sample_rate=0.0,
        owner_id="",
        status=CappedRollbackCycleStatus.CREATED,
    )


class CappedRollbackCycleRule(Protocol):
    """A rule a capped rollback cycle must pass. Check returns its problems, or none."""

    def check(self, item: CappedRollbackCycle) -> list[str]: ...


@dataclass
class CappedRollbackCycleAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: CappedRollbackCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is blocked"]
        return []


@dataclass
class CappedRollbackCycleFeatureNameLengthRule:
    max_length: int

    def check(self, item: CappedRollbackCycle) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRollbackCycleSourceLengthRule:
    max_length: int

    def check(self, item: CappedRollbackCycle) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRollbackCycleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedRollbackCycle) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class CappedRollbackCycleRequiredNameRule:
    message: str

    def check(self, item: CappedRollbackCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRollbackCycleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedRollbackCycle) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class CappedRollbackCycleValidator:
    """Runs every rule of a capped rollback cycle."""

    rules: list[CappedRollbackCycleRule]

    def validate(self, item: CappedRollbackCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedRollbackCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRollbackCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rollback_cycle_validator() -> CappedRollbackCycleValidator:
    return CappedRollbackCycleValidator(
        rules=[CappedRollbackCycleAllowedPhoneRule(allowed=["pending"]), CappedRollbackCycleFeatureNameLengthRule(max_length=80), CappedRollbackCycleSourceLengthRule(max_length=255), CappedRollbackCycleSampleRateRangeRule(min=4.7, max=3999.4), CappedRollbackCycleRequiredNameRule(message="capped rollback cycle needs this field"), CappedRollbackCycleCreatedAtRangeRule(min=16, max=64)],
    )


class CappedRollbackCycleStore(Protocol):
    """Keeps capped rollback cycles by code."""

    def find(self, code: str) -> CappedRollbackCycle | None: ...

    def save(self, item: CappedRollbackCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRollbackCycle]: ...


@dataclass
class MemoryCappedRollbackCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRollbackCycle]
    order: list[str]

    def find(self, code: str) -> CappedRollbackCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRollbackCycle) -> None:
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

    def list(self) -> list[CappedRollbackCycle]:
        out: list[CappedRollbackCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rollback_cycle_store() -> CappedRollbackCycleStore:
    return MemoryCappedRollbackCycleStore(items={}, order=[])


@dataclass
class CachedCappedRollbackCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRollbackCycleStore
    entries: dict[str, CappedRollbackCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRollbackCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRollbackCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRollbackCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRollbackCycle]:
        return self.inner.list()


def new_cached_capped_rollback_cycle_store(
    inner: MemoryCappedRollbackCycleStore,
    ttl: int,
    clock: Clock,
) -> CappedRollbackCycleStore:
    return CachedCappedRollbackCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRollbackCycleQuery:
    """Selects capped rollback cycles. Empty fields match all."""

    source: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRollbackCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRollbackCycle]) -> list[CappedRollbackCycle]:
        matched: list[CappedRollbackCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rollback_cycles(
    store: CappedRollbackCycleStore,
    query: CappedRollbackCycleQuery,
) -> list[CappedRollbackCycle]:
    return query.apply(store.list())


@dataclass
class CappedRollbackCycleView:
    """How screens and exports show a capped rollback cycle."""

    code_text: str
    name: str
    source: str
    created_at: str
    feature_name: str
    phone: str
    sample_rate: str
    owner_id: str
    status_label: str


def to_capped_rollback_cycle_view(item: CappedRollbackCycle) -> CappedRollbackCycleView:
    return CappedRollbackCycleView(
        code_text=item.code,
        name=item.name,
        source=item.source,
        created_at=str(item.created_at),
        feature_name=truncate(item.feature_name, 80),
        phone=item.phone,
        sample_rate=format(item.sample_rate, ".2f"),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_capped_rollback_cycle_views(items: list[CappedRollbackCycle]) -> list[CappedRollbackCycleView]:
    views: list[CappedRollbackCycleView] = []
    for item in items:
        views.append(to_capped_rollback_cycle_view(item))
    return views


def sum_capped_rollback_cycle_view(view: CappedRollbackCycleView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_created_at) + parsed_sample_rate


def capped_rollback_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85977.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85977.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_capped_rollback_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-rollback-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_rollback_cycle_code(code: str) -> str:
    """Puts a capped rollback cycle code in its canonical CRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRC-"):
        return clean
    return f"CRC-{clean.replace(' ', '-')}"


def capped_rollback_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
