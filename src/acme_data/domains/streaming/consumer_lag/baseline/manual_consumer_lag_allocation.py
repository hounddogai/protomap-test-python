"""Manual consumer lag allocations: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class ManualConsumerLagAllocationStatus(StrEnum):
    """Where a manual consumer lag allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualConsumerLagAllocation:
    """A manual consumer lag allocation as the consumer lag team keeps it."""

    code: str
    name: str
    margin: float
    active: bool
    source: str
    amount: float
    window_days: int
    status: ManualConsumerLagAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsumerLagAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualConsumerLagAllocationStatus) -> bool:
        match self.status:
            case ManualConsumerLagAllocationStatus.OPEN:
                return next_ == ManualConsumerLagAllocationStatus.IN_REVIEW or next_ == ManualConsumerLagAllocationStatus.REOPENED
            case ManualConsumerLagAllocationStatus.IN_REVIEW:
                match next_:
                    case ManualConsumerLagAllocationStatus.RESOLVED:
                        return True
                return False
            case ManualConsumerLagAllocationStatus.RESOLVED:
                match next_:
                    case ManualConsumerLagAllocationStatus.REOPENED | ManualConsumerLagAllocationStatus.ARCHIVED:
                        return True
                return False
            case ManualConsumerLagAllocationStatus.REOPENED:
                return next_ == ManualConsumerLagAllocationStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualConsumerLagAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consumer lag allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual consumer lag allocation'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.window_days) + self.margin, 2)

    def copy(self) -> ManualConsumerLagAllocation:
        return ManualConsumerLagAllocation(
            code=self.code,
            name=self.name,
            margin=self.margin,
            active=self.active,
            source=self.source,
            amount=self.amount,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_consumer_lag_allocation(code: str, name: str) -> ManualConsumerLagAllocation:
    """Starts a manual consumer lag allocation in status open."""
    return ManualConsumerLagAllocation(
        code=code,
        name=name,
        margin=0.0,
        active=False,
        source="",
        amount=0.0,
        window_days=0,
        status=ManualConsumerLagAllocationStatus.OPEN,
    )


class ManualConsumerLagAllocationRule(Protocol):
    """A rule a manual consumer lag allocation must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsumerLagAllocation) -> list[str]: ...


@dataclass
class ManualConsumerLagAllocationMarginRangeRule:
    min: float
    max: float

    def check(self, item: ManualConsumerLagAllocation) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConsumerLagAllocationWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualConsumerLagAllocation) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConsumerLagAllocationAmountRangeRule:
    min: float
    max: float

    def check(self, item: ManualConsumerLagAllocation) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConsumerLagAllocationActiveGuardRule:
    limit: float

    def check(self, item: ManualConsumerLagAllocation) -> list[str]:
        if item.active and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while active"]
        return []


@dataclass
class ManualConsumerLagAllocationNameLengthRule:
    max_length: int

    def check(self, item: ManualConsumerLagAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsumerLagAllocationRequiredCodeRule:
    message: str

    def check(self, item: ManualConsumerLagAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsumerLagAllocationValidator:
    """Runs every rule of a manual consumer lag allocation."""

    rules: list[ManualConsumerLagAllocationRule]

    def validate(self, item: ManualConsumerLagAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsumerLagAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsumerLagAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consumer_lag_allocation_validator() -> ManualConsumerLagAllocationValidator:
    return ManualConsumerLagAllocationValidator(
        rules=[ManualConsumerLagAllocationMarginRangeRule(min=7.2, max=4353.7), ManualConsumerLagAllocationWindowDaysRangeRule(min=16, max=16), ManualConsumerLagAllocationAmountRangeRule(min=6.0, max=3571.3), ManualConsumerLagAllocationActiveGuardRule(limit=2.5), ManualConsumerLagAllocationNameLengthRule(max_length=3600), ManualConsumerLagAllocationRequiredCodeRule(message="manual consumer lag allocation needs a value")],
    )


class ManualConsumerLagAllocationStore(Protocol):
    """Keeps manual consumer lag allocations by code."""

    def find(self, code: str) -> ManualConsumerLagAllocation | None: ...

    def save(self, item: ManualConsumerLagAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsumerLagAllocation]: ...


@dataclass
class MemoryManualConsumerLagAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsumerLagAllocation]
    order: list[str]

    def find(self, code: str) -> ManualConsumerLagAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsumerLagAllocation) -> None:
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

    def list(self) -> list[ManualConsumerLagAllocation]:
        out: list[ManualConsumerLagAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consumer_lag_allocation_store() -> ManualConsumerLagAllocationStore:
    return MemoryManualConsumerLagAllocationStore(items={}, order=[])


@dataclass
class CachedManualConsumerLagAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsumerLagAllocationStore
    entries: dict[str, ManualConsumerLagAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsumerLagAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsumerLagAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsumerLagAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsumerLagAllocation]:
        return self.inner.list()


def new_cached_manual_consumer_lag_allocation_store(
    inner: MemoryManualConsumerLagAllocationStore,
    ttl: int,
    clock: Clock,
) -> ManualConsumerLagAllocationStore:
    return CachedManualConsumerLagAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsumerLagAllocationQuery:
    """Selects manual consumer lag allocations. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsumerLagAllocation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsumerLagAllocation]) -> list[ManualConsumerLagAllocation]:
        matched: list[ManualConsumerLagAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consumer_lag_allocations(
    store: ManualConsumerLagAllocationStore,
    query: ManualConsumerLagAllocationQuery,
) -> list[ManualConsumerLagAllocation]:
    return query.apply(store.list())


class ManualConsumerLagAllocationFactor(Protocol):
    """One step of the manual consumer lag allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualConsumerLagAllocation, value: float) -> float: ...


@dataclass
class TieredManualConsumerLagAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualConsumerLagAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualConsumerLagAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualConsumerLagAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualConsumerLagAllocationMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ManualConsumerLagAllocation, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class PercentManualConsumerLagAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualConsumerLagAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualConsumerLagAllocationEngine:
    """Runs the manual consumer lag allocation steps in order and keeps a trace of each."""

    steps: list[ManualConsumerLagAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualConsumerLagAllocation) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualConsumerLagAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_consumer_lag_allocation_engine(flags: Registry) -> ManualConsumerLagAllocationEngine:
    return ManualConsumerLagAllocationEngine(
        steps=[TieredManualConsumerLagAllocationAdjuster(bounds=[4608.0, 4767.0, 8819.0], rates=[1.15, 1.07, 1.16]), FlaggedManualConsumerLagAllocationAdjuster(flags=flags, flag="manual-consumer-lag-allocation-fallback", percent=2.9), ManualConsumerLagAllocationMarginOffsetAdjuster(weight=0.72), PercentManualConsumerLagAllocationAdjuster(percent=8.7)],
        trace=[],
        floor=1.5,
        ceiling=66314.8,
    )


@dataclass
class ManualConsumerLagAllocationView:
    """How screens and exports show a manual consumer lag allocation."""

    code: str
    name: str
    margin: str
    active_text: str
    source: str
    amount: str
    window_days_text: str
    status_label: str


def to_manual_consumer_lag_allocation_view(item: ManualConsumerLagAllocation) -> ManualConsumerLagAllocationView:
    return ManualConsumerLagAllocationView(
        code=item.code,
        name=truncate(item.name, 64),
        margin=format(item.margin, ".2f"),
        active_text=f"{item.active}",
        source=item.source,
        amount=format(item.amount, ".2f"),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_manual_consumer_lag_allocation_views(
    items: list[ManualConsumerLagAllocation],
) -> list[ManualConsumerLagAllocationView]:
    views: list[ManualConsumerLagAllocationView] = []
    for item in items:
        views.append(to_manual_consumer_lag_allocation_view(item))
    return views


def sum_manual_consumer_lag_allocation_view(view: ManualConsumerLagAllocationView) -> float:
    parsed_margin = float(view.margin)
    parsed_amount = float(view.amount)
    parsed_window_days = int(view.window_days_text)
    return parsed_margin + parsed_amount + float(parsed_window_days)


@dataclass
class ManualConsumerLagAllocationDesk:
    """Moves manual consumer lag allocations through their life cycle and keeps a journal of what it did."""

    store: ManualConsumerLagAllocationStore
    validator: ManualConsumerLagAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ManualConsumerLagAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConsumerLagAllocationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConsumerLagAllocationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag allocation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_manual_consumer_lag_allocation_desk(
    store: ManualConsumerLagAllocationStore,
    clock: Clock,
    flags: Registry,
) -> ManualConsumerLagAllocationDesk:
    return ManualConsumerLagAllocationDesk(
        store=store,
        validator=default_manual_consumer_lag_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_consumer_lag_allocation_engine(flags),
    )


def manual_consumer_lag_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_consumer_lag_allocation_code(code: str) -> str:
    """Puts a manual consumer lag allocation code in its canonical MCLA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCLA-"):
        return clean
    return f"MCLA-{clean.replace(' ', '-')}"


def manual_consumer_lag_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
