"""Storage tier slots: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.variance.budget_variance import classify_budget_variance
from acme_data.domains.costops.budget.variance.lenient_budget_variance import LenientBudgetVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class StorageTierSlotStatus(StrEnum):
    """Where a storage tier slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StorageTierSlot:
    """A storage tier slot as the storage tier team keeps it."""

    code: str
    label: str
    limit: int
    discount: float
    channel: str
    status: StorageTierSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StorageTierSlotStatus) -> bool:
        match self.status:
            case StorageTierSlotStatus.OPEN:
                match next_:
                    case StorageTierSlotStatus.REOPENED:
                        return True
                return False
            case StorageTierSlotStatus.IN_REVIEW:
                return next_ == StorageTierSlotStatus.RESOLVED or next_ == StorageTierSlotStatus.ARCHIVED
            case StorageTierSlotStatus.RESOLVED:
                match next_:
                    case StorageTierSlotStatus.ARCHIVED:
                        return True
                return False
            case StorageTierSlotStatus.REOPENED:
                return next_ == StorageTierSlotStatus.ARCHIVED
        return False

    def move_to(self, next_: StorageTierSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(self.discount + float(self.limit), 2)

    def copy(self) -> StorageTierSlot:
        return StorageTierSlot(
            code=self.code,
            label=self.label,
            limit=self.limit,
            discount=self.discount,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_storage_tier_slot(code: str, label: str) -> StorageTierSlot:
    """Starts a storage tier slot in status open."""
    return StorageTierSlot(
        code=code,
        label=label,
        limit=0,
        discount=0.0,
        channel="",
        status=StorageTierSlotStatus.OPEN,
    )


class StorageTierSlotRule(Protocol):
    """A rule a storage tier slot must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierSlot) -> list[str]: ...


@dataclass
class StorageTierSlotRequiredChannelRule:
    message: str

    def check(self, item: StorageTierSlot) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierSlotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: StorageTierSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class StorageTierSlotCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierSlotLimitRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierSlot) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class StorageTierSlotRequiredCodeRule:
    message: str

    def check(self, item: StorageTierSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierSlotValidator:
    """Runs every rule of a storage tier slot."""

    rules: list[StorageTierSlotRule]

    def validate(self, item: StorageTierSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_slot_validator() -> StorageTierSlotValidator:
    return StorageTierSlotValidator(
        rules=[StorageTierSlotRequiredChannelRule(message="storage tier slot needs an entry"), StorageTierSlotAllowedLabelRule(allowed=["primary", "strict"]), StorageTierSlotCodeLengthRule(max_length=120), StorageTierSlotLimitRangeRule(min=16, max=255), StorageTierSlotRequiredCodeRule(message="storage tier slot needs a value")],
    )


class StorageTierSlotStore(Protocol):
    """Keeps storage tier slots by code."""

    def find(self, code: str) -> StorageTierSlot | None: ...

    def save(self, item: StorageTierSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierSlot]: ...


@dataclass
class MemoryStorageTierSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierSlot]
    order: list[str]

    def find(self, code: str) -> StorageTierSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierSlot) -> None:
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

    def list(self) -> list[StorageTierSlot]:
        out: list[StorageTierSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_slot_store() -> StorageTierSlotStore:
    return MemoryStorageTierSlotStore(items={}, order=[])


@dataclass
class CachedStorageTierSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierSlotStore
    entries: dict[str, StorageTierSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierSlot]:
        return self.inner.list()


def new_cached_storage_tier_slot_store(
    inner: MemoryStorageTierSlotStore,
    ttl: int,
    clock: Clock,
) -> StorageTierSlotStore:
    return CachedStorageTierSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierSlotQuery:
    """Selects storage tier slots. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierSlot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierSlot]) -> list[StorageTierSlot]:
        matched: list[StorageTierSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_slots(store: StorageTierSlotStore, query: StorageTierSlotQuery) -> list[StorageTierSlot]:
    return query.apply(store.list())


class StorageTierSlotStep(Protocol):
    """One step of the storage tier slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierSlot, value: float) -> float: ...


@dataclass
class StorageTierSlotDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: StorageTierSlot, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class RoundingStorageTierSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStorageTierSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStorageTierSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStorageTierSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStorageTierSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StorageTierSlotEngine:
    """Runs the storage tier slot steps in order and keeps a trace of each."""

    steps: list[StorageTierSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierSlot) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_slot_engine(flags: Registry) -> StorageTierSlotEngine:
    return StorageTierSlotEngine(
        steps=[StorageTierSlotDiscountOffsetAdjuster(weight=1.3), RoundingStorageTierSlotAdjuster(step=0.05), PercentStorageTierSlotAdjuster(percent=-13.6), FlaggedStorageTierSlotAdjuster(flags=flags, flag="storage-tier-slot-fallback", percent=-3.9), TieredStorageTierSlotAdjuster(bounds=[1864.0, 2459.0, 3549.0, 5631.0], rates=[1.2, 0.81, 1.17, 1.11]), CapStorageTierSlotAdjuster(cap=49601.0)],
        trace=[],
        floor=3.3,
        ceiling=97225.8,
    )


def storage_tier_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14177.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14177.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_storage_tier_slot(score: float) -> str:
    """Names the band a storage tier slot score falls in."""
    if score < 17.0:
        return "medium"
    if score < 25.9:
        return "ok"
    if score < 28.4:
        return "low"
    if score < 30.8:
        return "high"
    return "critical"


def summarize_lenient_budget_variances_for_slot(items: list[LenientBudgetVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_storage_tier_slots_from_variance(items: list[LenientBudgetVariance]) -> list[StorageTierSlot]:
    out: list[StorageTierSlot] = []
    for item in items:
        derived = new_storage_tier_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_storage_tier_slot(item: StorageTierSlot) -> str:
    return classify_budget_variance(item.net_exposure())
