"""Adaptive warehouse credit overrides: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class AdaptiveWarehouseCreditOverrideStatus(StrEnum):
    """Where a adaptive warehouse credit override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveWarehouseCreditOverride:
    """A adaptive warehouse credit override as the warehouse credit team keeps it."""

    code: str
    label: str
    drift: float
    channel: str
    source: str
    reviewer: str
    ends_at: int
    created_at: int
    attributes: dict[str, str]
    title: str
    floor_value: float
    status: AdaptiveWarehouseCreditOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveWarehouseCreditOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveWarehouseCreditOverrideStatus) -> bool:
        match self.status:
            case AdaptiveWarehouseCreditOverrideStatus.PLANNED:
                return next_ == AdaptiveWarehouseCreditOverrideStatus.SCHEDULED
            case AdaptiveWarehouseCreditOverrideStatus.SCHEDULED:
                return next_ == AdaptiveWarehouseCreditOverrideStatus.IN_PROGRESS or next_ == AdaptiveWarehouseCreditOverrideStatus.COMPLETED
            case AdaptiveWarehouseCreditOverrideStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveWarehouseCreditOverrideStatus.COMPLETED | AdaptiveWarehouseCreditOverrideStatus.CANCELLED:
                        return True
                return False
            case AdaptiveWarehouseCreditOverrideStatus.COMPLETED:
                return next_ == AdaptiveWarehouseCreditOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveWarehouseCreditOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive warehouse credit override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive warehouse credit override'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.drift - float(self.created_at), 2)

    def copy(self) -> AdaptiveWarehouseCreditOverride:
        return AdaptiveWarehouseCreditOverride(
            code=self.code,
            label=self.label,
            drift=self.drift,
            channel=self.channel,
            source=self.source,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            created_at=self.created_at,
            attributes=self.attributes,
            title=self.title,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_warehouse_credit_override(code: str, label: str) -> AdaptiveWarehouseCreditOverride:
    """Starts a adaptive warehouse credit override in status planned."""
    return AdaptiveWarehouseCreditOverride(
        code=code,
        label=label,
        drift=0.0,
        channel="",
        source="",
        reviewer="",
        ends_at=0,
        created_at=0,
        attributes={},
        title="",
        floor_value=0.0,
        status=AdaptiveWarehouseCreditOverrideStatus.PLANNED,
    )


class AdaptiveWarehouseCreditOverrideRule(Protocol):
    """A rule a adaptive warehouse credit override must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveWarehouseCreditOverride) -> list[str]: ...


@dataclass
class AdaptiveWarehouseCreditOverrideRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveWarehouseCreditOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveWarehouseCreditOverrideAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveWarehouseCreditOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class AdaptiveWarehouseCreditOverrideFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveWarehouseCreditOverride) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveWarehouseCreditOverrideRequiredChannelRule:
    message: str

    def check(self, item: AdaptiveWarehouseCreditOverride) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveWarehouseCreditOverrideCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveWarehouseCreditOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveWarehouseCreditOverrideSourceLengthRule:
    max_length: int

    def check(self, item: AdaptiveWarehouseCreditOverride) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveWarehouseCreditOverrideValidator:
    """Runs every rule of a adaptive warehouse credit override."""

    rules: list[AdaptiveWarehouseCreditOverrideRule]

    def validate(self, item: AdaptiveWarehouseCreditOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveWarehouseCreditOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveWarehouseCreditOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_warehouse_credit_override_validator() -> AdaptiveWarehouseCreditOverrideValidator:
    return AdaptiveWarehouseCreditOverrideValidator(
        rules=[AdaptiveWarehouseCreditOverrideRequiredCodeRule(message="adaptive warehouse credit override needs this field"), AdaptiveWarehouseCreditOverrideAllowedLabelRule(allowed=["seasonal", "default"]), AdaptiveWarehouseCreditOverrideFloorValueRangeRule(min=1.3, max=2870.0), AdaptiveWarehouseCreditOverrideRequiredChannelRule(message="adaptive warehouse credit override needs a value"), AdaptiveWarehouseCreditOverrideCodePrefixRule(prefix="ACM"), AdaptiveWarehouseCreditOverrideSourceLengthRule(max_length=86400)],
    )


class AdaptiveWarehouseCreditOverrideStore(Protocol):
    """Keeps adaptive warehouse credit overrides by code."""

    def find(self, code: str) -> AdaptiveWarehouseCreditOverride | None: ...

    def save(self, item: AdaptiveWarehouseCreditOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveWarehouseCreditOverride]: ...


@dataclass
class MemoryAdaptiveWarehouseCreditOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveWarehouseCreditOverride]
    order: list[str]

    def find(self, code: str) -> AdaptiveWarehouseCreditOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveWarehouseCreditOverride) -> None:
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

    def list(self) -> list[AdaptiveWarehouseCreditOverride]:
        out: list[AdaptiveWarehouseCreditOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_warehouse_credit_override_store() -> AdaptiveWarehouseCreditOverrideStore:
    return MemoryAdaptiveWarehouseCreditOverrideStore(items={}, order=[])


@dataclass
class CachedAdaptiveWarehouseCreditOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveWarehouseCreditOverrideStore
    entries: dict[str, AdaptiveWarehouseCreditOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveWarehouseCreditOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveWarehouseCreditOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveWarehouseCreditOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveWarehouseCreditOverride]:
        return self.inner.list()


def new_cached_adaptive_warehouse_credit_override_store(
    inner: MemoryAdaptiveWarehouseCreditOverrideStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveWarehouseCreditOverrideStore:
    return CachedAdaptiveWarehouseCreditOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveWarehouseCreditOverrideQuery:
    """Selects adaptive warehouse credit overrides. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveWarehouseCreditOverride) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveWarehouseCreditOverride]) -> list[AdaptiveWarehouseCreditOverride]:
        matched: list[AdaptiveWarehouseCreditOverride] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_warehouse_credit_overrides(
    store: AdaptiveWarehouseCreditOverrideStore,
    query: AdaptiveWarehouseCreditOverrideQuery,
) -> list[AdaptiveWarehouseCreditOverride]:
    return query.apply(store.list())


class AdaptiveWarehouseCreditOverrideModifier(Protocol):
    """One step of the adaptive warehouse credit override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveWarehouseCreditOverride, value: float) -> float: ...


@dataclass
class MinimumAdaptiveWarehouseCreditOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveWarehouseCreditOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAdaptiveWarehouseCreditOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveWarehouseCreditOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveWarehouseCreditOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveWarehouseCreditOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveWarehouseCreditOverrideEngine:
    """Runs the adaptive warehouse credit override steps in order and keeps a trace of each."""

    steps: list[AdaptiveWarehouseCreditOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveWarehouseCreditOverride) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveWarehouseCreditOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_warehouse_credit_override_engine() -> AdaptiveWarehouseCreditOverrideEngine:
    return AdaptiveWarehouseCreditOverrideEngine(
        steps=[MinimumAdaptiveWarehouseCreditOverrideAdjuster(minimum=46.2), CapAdaptiveWarehouseCreditOverrideAdjuster(cap=3721.0), TieredAdaptiveWarehouseCreditOverrideAdjuster(bounds=[5437.0, 6450.0], rates=[1.09, 1.07])],
        trace=[],
        floor=1.5,
        ceiling=1070.1,
    )


def adaptive_warehouse_credit_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94946.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94946.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_warehouse_credit_override(score: float) -> str:
    """Names the band a adaptive warehouse credit override score falls in."""
    if score < 42.5:
        return "ok"
    if score < 83.6:
        return "watch"
    return "medium"
