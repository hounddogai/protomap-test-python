"""Capped rollback profiles: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.adjustment.adaptive_deployment_allocation import (
    AdaptiveDeploymentAllocation,
)
from acme_data.domains.mlops.deployment.adjustment.rolling_deployment_adjustment import (
    normalize_rolling_deployment_adjustment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedRollbackProfileStatus(StrEnum):
    """Where a capped rollback profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedRollbackProfile:
    """One capped rollback profile, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    sequence: int
    pinned: bool
    minimum: float
    reviewer: str
    active: bool
    grace_days: int
    version: int
    status: CappedRollbackProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRollbackProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedRollbackProfileStatus) -> bool:
        match self.status:
            case CappedRollbackProfileStatus.DRAFT:
                return next_ == CappedRollbackProfileStatus.PENDING or next_ == CappedRollbackProfileStatus.CLOSED
            case CappedRollbackProfileStatus.PENDING:
                return next_ == CappedRollbackProfileStatus.ACTIVE or next_ == CappedRollbackProfileStatus.CLOSED
            case CappedRollbackProfileStatus.ACTIVE:
                match next_:
                    case CappedRollbackProfileStatus.SUSPENDED | CappedRollbackProfileStatus.CLOSED:
                        return True
                return False
            case CappedRollbackProfileStatus.SUSPENDED:
                return next_ == CappedRollbackProfileStatus.CLOSED
        return False

    def move_to(self, next_: CappedRollbackProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rollback profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(self.minimum * float(self.sequence), 2)

    def copy(self) -> CappedRollbackProfile:
        return CappedRollbackProfile(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            sequence=self.sequence,
            pinned=self.pinned,
            minimum=self.minimum,
            reviewer=self.reviewer,
            active=self.active,
            grace_days=self.grace_days,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_rollback_profile(code: str, name: str) -> CappedRollbackProfile:
    """Starts a capped rollback profile in status draft."""
    return CappedRollbackProfile(
        code=code,
        name=name,
        dataset_id="",
        sequence=0,
        pinned=False,
        minimum=0.0,
        reviewer="",
        active=False,
        grace_days=0,
        version=0,
        status=CappedRollbackProfileStatus.DRAFT,
    )


class CappedRollbackProfileRule(Protocol):
    """A rule a capped rollback profile must pass. Check returns its problems, or none."""

    def check(self, item: CappedRollbackProfile) -> list[str]: ...


@dataclass
class CappedRollbackProfileCodeLengthRule:
    max_length: int

    def check(self, item: CappedRollbackProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRollbackProfileCodePrefixRule:
    prefix: str

    def check(self, item: CappedRollbackProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedRollbackProfileGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedRollbackProfile) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class CappedRollbackProfileValidator:
    """Runs every rule of a capped rollback profile."""

    rules: list[CappedRollbackProfileRule]

    def validate(self, item: CappedRollbackProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedRollbackProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRollbackProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rollback_profile_validator() -> CappedRollbackProfileValidator:
    return CappedRollbackProfileValidator(
        rules=[CappedRollbackProfileCodeLengthRule(max_length=16), CappedRollbackProfileCodePrefixRule(prefix="OPS"), CappedRollbackProfileGraceDaysRangeRule(min=120, max=255)],
    )


class CappedRollbackProfileStore(Protocol):
    """Keeps capped rollback profiles by code."""

    def find(self, code: str) -> CappedRollbackProfile | None: ...

    def save(self, item: CappedRollbackProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRollbackProfile]: ...


@dataclass
class MemoryCappedRollbackProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRollbackProfile]
    order: list[str]

    def find(self, code: str) -> CappedRollbackProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRollbackProfile) -> None:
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

    def list(self) -> list[CappedRollbackProfile]:
        out: list[CappedRollbackProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rollback_profile_store() -> CappedRollbackProfileStore:
    return MemoryCappedRollbackProfileStore(items={}, order=[])


@dataclass
class CachedCappedRollbackProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRollbackProfileStore
    entries: dict[str, CappedRollbackProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRollbackProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRollbackProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRollbackProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRollbackProfile]:
        return self.inner.list()


def new_cached_capped_rollback_profile_store(
    inner: MemoryCappedRollbackProfileStore,
    ttl: int,
    clock: Clock,
) -> CappedRollbackProfileStore:
    return CachedCappedRollbackProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRollbackProfileQuery:
    """Selects capped rollback profiles. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRollbackProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRollbackProfile]) -> list[CappedRollbackProfile]:
        matched: list[CappedRollbackProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rollback_profiles(
    store: CappedRollbackProfileStore,
    query: CappedRollbackProfileQuery,
) -> list[CappedRollbackProfile]:
    return query.apply(store.list())


class CappedRollbackProfileFactor(Protocol):
    """One step of the capped rollback profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRollbackProfile, value: float) -> float: ...


@dataclass
class NameCappedRollbackProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedRollbackProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedRollbackProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedRollbackProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedRollbackProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedRollbackProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedRollbackProfileSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: CappedRollbackProfile, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CapCappedRollbackProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedRollbackProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedRollbackProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedRollbackProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedRollbackProfileEngine:
    """Runs the capped rollback profile steps in order and keeps a trace of each."""

    steps: list[CappedRollbackProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedRollbackProfile) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[CappedRollbackProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_rollback_profile_engine() -> CappedRollbackProfileEngine:
    return CappedRollbackProfileEngine(
        steps=[NameCappedRollbackProfileAdjuster(factors={"retail": 1.06}), TieredCappedRollbackProfileAdjuster(bounds=[1501.0, 7910.0], rates=[0.99, 0.88]), MinimumCappedRollbackProfileAdjuster(minimum=37.4), CappedRollbackProfileSequenceOffsetAdjuster(weight=1.01), CapCappedRollbackProfileAdjuster(cap=27639.0), PercentCappedRollbackProfileAdjuster(percent=22.1)],
        trace=[],
        floor=1.8,
        ceiling=16429.9,
    )


def classify_capped_rollback_profile(score: float) -> str:
    """Names the band a capped rollback profile score falls in."""
    if score < 2.3:
        return "critical"
    if score < 6.4:
        return "minimal"
    if score < 38.0:
        return "medium"
    return "watch"


def capped_rollback_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_adaptive_deployment_allocations_for_profile(
    items: list[AdaptiveDeploymentAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_capped_rollback_profiles_from_allocation(
    items: list[AdaptiveDeploymentAllocation],
) -> list[CappedRollbackProfile]:
    out: list[CappedRollbackProfile] = []
    for item in items:
        derived = new_capped_rollback_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_capped_rollback_profile(item: CappedRollbackProfile) -> str:
    return normalize_rolling_deployment_adjustment_code(item.code)
