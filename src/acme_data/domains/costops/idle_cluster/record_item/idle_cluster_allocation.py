"""Idle cluster allocations: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.variance.regional_idle_cluster_variance import (
    RegionalIdleClusterVariance,
    regional_idle_cluster_variance_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IdleClusterAllocationStatus(StrEnum):
    """Where a idle cluster allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IdleClusterAllocation:
    """One idle cluster allocation, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    channel: str
    cost: float
    status: IdleClusterAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterAllocationStatus) -> bool:
        match self.status:
            case IdleClusterAllocationStatus.OPEN:
                return next_ == IdleClusterAllocationStatus.IN_REVIEW
            case IdleClusterAllocationStatus.IN_REVIEW:
                return next_ == IdleClusterAllocationStatus.RESOLVED or next_ == IdleClusterAllocationStatus.ARCHIVED
            case IdleClusterAllocationStatus.RESOLVED:
                return next_ == IdleClusterAllocationStatus.REOPENED
            case IdleClusterAllocationStatus.REOPENED:
                match next_:
                    case IdleClusterAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> IdleClusterAllocation:
        return IdleClusterAllocation(
            code=self.code,
            title=self.title,
            locale=self.locale,
            channel=self.channel,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_idle_cluster_allocation(code: str, title: str) -> IdleClusterAllocation:
    """Starts a idle cluster allocation in status open."""
    return IdleClusterAllocation(
        code=code,
        title=title,
        locale="",
        channel="",
        cost=0.0,
        status=IdleClusterAllocationStatus.OPEN,
    )


class IdleClusterAllocationRule(Protocol):
    """A rule a idle cluster allocation must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterAllocation) -> list[str]: ...


@dataclass
class IdleClusterAllocationRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterAllocationLocaleLengthRule:
    max_length: int

    def check(self, item: IdleClusterAllocation) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterAllocationRequiredLocaleRule:
    message: str

    def check(self, item: IdleClusterAllocation) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterAllocationChannelLengthRule:
    max_length: int

    def check(self, item: IdleClusterAllocation) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterAllocationAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: IdleClusterAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is missing"]
        return []


@dataclass
class IdleClusterAllocationRequiredChannelRule:
    message: str

    def check(self, item: IdleClusterAllocation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterAllocationValidator:
    """Runs every rule of a idle cluster allocation."""

    rules: list[IdleClusterAllocationRule]

    def validate(self, item: IdleClusterAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_allocation_validator() -> IdleClusterAllocationValidator:
    return IdleClusterAllocationValidator(
        rules=[IdleClusterAllocationRequiredCodeRule(message="idle cluster allocation needs this field"), IdleClusterAllocationLocaleLengthRule(max_length=32), IdleClusterAllocationRequiredLocaleRule(message="idle cluster allocation needs this field"), IdleClusterAllocationChannelLengthRule(max_length=86400), IdleClusterAllocationAllowedLocaleRule(allowed=["manual", "weighted"]), IdleClusterAllocationRequiredChannelRule(message="idle cluster allocation needs this field")],
    )


class IdleClusterAllocationStore(Protocol):
    """Keeps idle cluster allocations by code."""

    def find(self, code: str) -> IdleClusterAllocation | None: ...

    def save(self, item: IdleClusterAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterAllocation]: ...


@dataclass
class MemoryIdleClusterAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterAllocation]
    order: list[str]

    def find(self, code: str) -> IdleClusterAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterAllocation) -> None:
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

    def list(self) -> list[IdleClusterAllocation]:
        out: list[IdleClusterAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_allocation_store() -> IdleClusterAllocationStore:
    return MemoryIdleClusterAllocationStore(items={}, order=[])


@dataclass
class CachedIdleClusterAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterAllocationStore
    entries: dict[str, IdleClusterAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterAllocation]:
        return self.inner.list()


def new_cached_idle_cluster_allocation_store(
    inner: MemoryIdleClusterAllocationStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterAllocationStore:
    return CachedIdleClusterAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterAllocationQuery:
    """Selects idle cluster allocations. Empty fields match all."""

    locale: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterAllocation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterAllocation]) -> list[IdleClusterAllocation]:
        matched: list[IdleClusterAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_allocations(
    store: IdleClusterAllocationStore,
    query: IdleClusterAllocationQuery,
) -> list[IdleClusterAllocation]:
    return query.apply(store.list())


class IdleClusterAllocationStep(Protocol):
    """One step of the idle cluster allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterAllocation, value: float) -> float: ...


@dataclass
class LocaleIdleClusterAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: IdleClusterAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentIdleClusterAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapIdleClusterAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedIdleClusterAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIdleClusterAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterAllocationCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: IdleClusterAllocation, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class IdleClusterAllocationEngine:
    """Runs the idle cluster allocation steps in order and keeps a trace of each."""

    steps: list[IdleClusterAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IdleClusterAllocation) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[IdleClusterAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_idle_cluster_allocation_engine(flags: Registry) -> IdleClusterAllocationEngine:
    return IdleClusterAllocationEngine(
        steps=[LocaleIdleClusterAllocationAdjuster(factors={"central": 1.19, "online": 0.97, "west": 1.02}), PercentIdleClusterAllocationAdjuster(percent=12.1), CapIdleClusterAllocationAdjuster(cap=49164.0), FlaggedIdleClusterAllocationAdjuster(flags=flags, flag="idle-cluster-allocation-default", percent=-6.0), TieredIdleClusterAllocationAdjuster(bounds=[1365.0, 3418.0], rates=[0.96, 0.88]), IdleClusterAllocationCostOffsetAdjuster(weight=1.74)],
        trace=[],
        floor=1.9,
        ceiling=81609.5,
    )


@dataclass
class IdleClusterAllocationManager:
    """Moves idle cluster allocations through their life cycle and keeps a journal of what it did."""

    store: IdleClusterAllocationStore
    validator: IdleClusterAllocationValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterAllocationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterAllocationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster allocation {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_idle_cluster_allocation_manager(
    store: IdleClusterAllocationStore,
    clock: Clock,
    flags: Registry,
) -> IdleClusterAllocationManager:
    return IdleClusterAllocationManager(
        store=store,
        validator=default_idle_cluster_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_allocation_engine(flags),
    )


def probe_idle_cluster_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def idle_cluster_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_idle_cluster_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_idle_cluster_variances_for_allocation(
    items: list[RegionalIdleClusterVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_idle_cluster_allocations_from_variance(
    items: list[RegionalIdleClusterVariance],
) -> list[IdleClusterAllocation]:
    out: list[IdleClusterAllocation] = []
    for item in items:
        derived = new_idle_cluster_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_idle_cluster_allocation(item: IdleClusterAllocation) -> str:
    return regional_idle_cluster_variance_bucket(item.measured_value())
