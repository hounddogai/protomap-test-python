"""Batched partition plan slots: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class BatchedPartitionPlanSlotStatus(StrEnum):
    """Where a batched partition plan slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedPartitionPlanSlot:
    """One batched partition plan slot, with what the planners need to act on it."""

    code: str
    label: str
    capacity: int
    approved: bool
    null_ratio: float
    duration_minutes: int
    rate: float
    status: BatchedPartitionPlanSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPartitionPlanSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedPartitionPlanSlotStatus) -> bool:
        match self.status:
            case BatchedPartitionPlanSlotStatus.PROPOSED:
                return next_ == BatchedPartitionPlanSlotStatus.APPROVED
            case BatchedPartitionPlanSlotStatus.APPROVED:
                match next_:
                    case BatchedPartitionPlanSlotStatus.REJECTED:
                        return True
                return False
            case BatchedPartitionPlanSlotStatus.REJECTED:
                return next_ == BatchedPartitionPlanSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedPartitionPlanSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched partition plan slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(self.null_ratio * float(self.capacity), 2)

    def copy(self) -> BatchedPartitionPlanSlot:
        return BatchedPartitionPlanSlot(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            approved=self.approved,
            null_ratio=self.null_ratio,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_partition_plan_slot(code: str, label: str) -> BatchedPartitionPlanSlot:
    """Starts a batched partition plan slot in status proposed."""
    return BatchedPartitionPlanSlot(
        code=code,
        label=label,
        capacity=0,
        approved=False,
        null_ratio=0.0,
        duration_minutes=0,
        rate=0.0,
        status=BatchedPartitionPlanSlotStatus.PROPOSED,
    )


class BatchedPartitionPlanSlotRule(Protocol):
    """A rule a batched partition plan slot must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPartitionPlanSlot) -> list[str]: ...


@dataclass
class BatchedPartitionPlanSlotCapacityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedPartitionPlanSlot) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedPartitionPlanSlotNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: BatchedPartitionPlanSlot) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class BatchedPartitionPlanSlotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedPartitionPlanSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class BatchedPartitionPlanSlotApprovedGuardRule:
    limit: int

    def check(self, item: BatchedPartitionPlanSlot) -> list[str]:
        if item.approved and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while approved"]
        return []


@dataclass
class BatchedPartitionPlanSlotRequiredCodeRule:
    message: str

    def check(self, item: BatchedPartitionPlanSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPartitionPlanSlotCodeLengthRule:
    max_length: int

    def check(self, item: BatchedPartitionPlanSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPartitionPlanSlotValidator:
    """Runs every rule of a batched partition plan slot."""

    rules: list[BatchedPartitionPlanSlotRule]

    def validate(self, item: BatchedPartitionPlanSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedPartitionPlanSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPartitionPlanSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_partition_plan_slot_validator() -> BatchedPartitionPlanSlotValidator:
    return BatchedPartitionPlanSlotValidator(
        rules=[BatchedPartitionPlanSlotCapacityRangeRule(min=16, max=1000), BatchedPartitionPlanSlotNullRatioRangeRule(min=4.9, max=561.1), BatchedPartitionPlanSlotAllowedLabelRule(allowed=["seasonal"]), BatchedPartitionPlanSlotApprovedGuardRule(limit=16), BatchedPartitionPlanSlotRequiredCodeRule(message="batched partition plan slot needs a value"), BatchedPartitionPlanSlotCodeLengthRule(max_length=64)],
    )


class BatchedPartitionPlanSlotStore(Protocol):
    """Keeps batched partition plan slots by code."""

    def find(self, code: str) -> BatchedPartitionPlanSlot | None: ...

    def save(self, item: BatchedPartitionPlanSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPartitionPlanSlot]: ...


@dataclass
class MemoryBatchedPartitionPlanSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPartitionPlanSlot]
    order: list[str]

    def find(self, code: str) -> BatchedPartitionPlanSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPartitionPlanSlot) -> None:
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

    def list(self) -> list[BatchedPartitionPlanSlot]:
        out: list[BatchedPartitionPlanSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_partition_plan_slot_store() -> BatchedPartitionPlanSlotStore:
    return MemoryBatchedPartitionPlanSlotStore(items={}, order=[])


@dataclass
class CachedBatchedPartitionPlanSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPartitionPlanSlotStore
    entries: dict[str, BatchedPartitionPlanSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPartitionPlanSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPartitionPlanSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPartitionPlanSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPartitionPlanSlot]:
        return self.inner.list()


def new_cached_batched_partition_plan_slot_store(
    inner: MemoryBatchedPartitionPlanSlotStore,
    ttl: int,
    clock: Clock,
) -> BatchedPartitionPlanSlotStore:
    return CachedBatchedPartitionPlanSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPartitionPlanSlotQuery:
    """Selects batched partition plan slots. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPartitionPlanSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPartitionPlanSlot]) -> list[BatchedPartitionPlanSlot]:
        matched: list[BatchedPartitionPlanSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_partition_plan_slots(
    store: BatchedPartitionPlanSlotStore,
    query: BatchedPartitionPlanSlotQuery,
) -> list[BatchedPartitionPlanSlot]:
    return query.apply(store.list())


class BatchedPartitionPlanSlotStep(Protocol):
    """One step of the batched partition plan slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedPartitionPlanSlot, value: float) -> float: ...


@dataclass
class LabelBatchedPartitionPlanSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedPartitionPlanSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedPartitionPlanSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedPartitionPlanSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedPartitionPlanSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedPartitionPlanSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedPartitionPlanSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedPartitionPlanSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedPartitionPlanSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedPartitionPlanSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedPartitionPlanSlotEngine:
    """Runs the batched partition plan slot steps in order and keeps a trace of each."""

    steps: list[BatchedPartitionPlanSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedPartitionPlanSlot) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedPartitionPlanSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_partition_plan_slot_engine(flags: Registry) -> BatchedPartitionPlanSlotEngine:
    return BatchedPartitionPlanSlotEngine(
        steps=[LabelBatchedPartitionPlanSlotAdjuster(factors={"north": 1.01, "west": 1.38, "online": 0.7}), PercentBatchedPartitionPlanSlotAdjuster(percent=1.9), CapBatchedPartitionPlanSlotAdjuster(cap=9827.0), FlaggedBatchedPartitionPlanSlotAdjuster(flags=flags, flag="batched-partition-plan-slot-weighted", percent=9.6), TieredBatchedPartitionPlanSlotAdjuster(bounds=[708.0, 9972.0], rates=[0.81, 0.85])],
        trace=[],
        floor=4.5,
        ceiling=12218.7,
    )


@dataclass
class BatchedPartitionPlanSlotView:
    """How screens and exports show a batched partition plan slot."""

    code: str
    label: str
    capacity: str
    approved: str
    null_ratio: str
    duration_minutes: str
    rate: str
    status_label: str


def to_batched_partition_plan_slot_view(item: BatchedPartitionPlanSlot) -> BatchedPartitionPlanSlotView:
    return BatchedPartitionPlanSlotView(
        code=item.code,
        label=item.label,
        capacity=str(item.capacity),
        approved=f"{item.approved}",
        null_ratio=format(item.null_ratio, ".2f"),
        duration_minutes=str(item.duration_minutes),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_partition_plan_slot_views(
    items: list[BatchedPartitionPlanSlot],
) -> list[BatchedPartitionPlanSlotView]:
    views: list[BatchedPartitionPlanSlotView] = []
    for item in items:
        views.append(to_batched_partition_plan_slot_view(item))
    return views


def sum_batched_partition_plan_slot_view(view: BatchedPartitionPlanSlotView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_null_ratio = float(view.null_ratio)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_capacity) + parsed_null_ratio + float(parsed_duration_minutes)


@dataclass
class BatchedPartitionPlanSlotCoordinator:
    """Moves batched partition plan slots through their life cycle and keeps a journal of what it did."""

    store: BatchedPartitionPlanSlotStore
    validator: BatchedPartitionPlanSlotValidator
    clock: Clock
    journal: list[str]
    engine: BatchedPartitionPlanSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched partition plan slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedPartitionPlanSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched partition plan slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedPartitionPlanSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched partition plan slot {code} not found")
        result = self.engine.run(item)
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


def new_batched_partition_plan_slot_coordinator(
    store: BatchedPartitionPlanSlotStore,
    clock: Clock,
    flags: Registry,
) -> BatchedPartitionPlanSlotCoordinator:
    return BatchedPartitionPlanSlotCoordinator(
        store=store,
        validator=default_batched_partition_plan_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_partition_plan_slot_engine(flags),
    )


def batched_partition_plan_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def batched_partition_plan_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_partition_plan_slot_code(code: str) -> str:
    """Puts a batched partition plan slot code in its canonical BPPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BPPS-"):
        return clean
    return f"BPPS-{clean.replace(' ', '-')}"


def classify_batched_partition_plan_slot(score: float) -> str:
    """Names the band a batched partition plan slot score falls in."""
    if score < 4.4:
        return "elevated"
    if score < 98.9:
        return "watch"
    return "high"
