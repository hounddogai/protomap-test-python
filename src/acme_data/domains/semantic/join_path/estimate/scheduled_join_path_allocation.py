"""Scheduled join path allocations: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.metric.rolling_dimension_metric import (
    RollingDimensionMetric,
    classify_rolling_dimension_metric,
)
from acme_data.domains.semantic.query_plan.plan_checkpoint.capped_query_plan_manifest import (
    capped_query_plan_manifest_weight,
)
from acme_data.domains.semantic.query_plan.plan_checkpoint.scheduled_query_plan_checkpoint import (
    ScheduledQueryPlanCheckpoint,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ScheduledJoinPathAllocationStatus(StrEnum):
    """Where a scheduled join path allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledJoinPathAllocation:
    """A scheduled join path allocation. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    active: bool
    unit: str
    bytes_scanned: int
    status: ScheduledJoinPathAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledJoinPathAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledJoinPathAllocationStatus) -> bool:
        match self.status:
            case ScheduledJoinPathAllocationStatus.PLANNED:
                return next_ == ScheduledJoinPathAllocationStatus.IN_PROGRESS
            case ScheduledJoinPathAllocationStatus.SCHEDULED:
                return next_ == ScheduledJoinPathAllocationStatus.COMPLETED or next_ == ScheduledJoinPathAllocationStatus.CANCELLED
            case ScheduledJoinPathAllocationStatus.IN_PROGRESS:
                match next_:
                    case ScheduledJoinPathAllocationStatus.COMPLETED:
                        return True
                return False
            case ScheduledJoinPathAllocationStatus.COMPLETED:
                return next_ == ScheduledJoinPathAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledJoinPathAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled join path allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> ScheduledJoinPathAllocation:
        return ScheduledJoinPathAllocation(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            active=self.active,
            unit=self.unit,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_join_path_allocation(code: str, title: str) -> ScheduledJoinPathAllocation:
    """Starts a scheduled join path allocation in status planned."""
    return ScheduledJoinPathAllocation(
        code=code,
        title=title,
        attributes={},
        active=False,
        unit="",
        bytes_scanned=0,
        status=ScheduledJoinPathAllocationStatus.PLANNED,
    )


class ScheduledJoinPathAllocationRule(Protocol):
    """A rule a scheduled join path allocation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledJoinPathAllocation) -> list[str]: ...


@dataclass
class ScheduledJoinPathAllocationRequiredTitleRule:
    message: str

    def check(self, item: ScheduledJoinPathAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledJoinPathAllocationRequiredCodeRule:
    message: str

    def check(self, item: ScheduledJoinPathAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledJoinPathAllocationActiveGuardRule:
    limit: int

    def check(self, item: ScheduledJoinPathAllocation) -> list[str]:
        if item.active and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while active"]
        return []


@dataclass
class ScheduledJoinPathAllocationValidator:
    """Runs every rule of a scheduled join path allocation."""

    rules: list[ScheduledJoinPathAllocationRule]

    def validate(self, item: ScheduledJoinPathAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledJoinPathAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledJoinPathAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_join_path_allocation_validator() -> ScheduledJoinPathAllocationValidator:
    return ScheduledJoinPathAllocationValidator(
        rules=[ScheduledJoinPathAllocationRequiredTitleRule(message="scheduled join path allocation needs a value"), ScheduledJoinPathAllocationRequiredCodeRule(message="scheduled join path allocation needs this field"), ScheduledJoinPathAllocationActiveGuardRule(limit=255)],
    )


class ScheduledJoinPathAllocationStore(Protocol):
    """Keeps scheduled join path allocations by code."""

    def find(self, code: str) -> ScheduledJoinPathAllocation | None: ...

    def save(self, item: ScheduledJoinPathAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledJoinPathAllocation]: ...


@dataclass
class MemoryScheduledJoinPathAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledJoinPathAllocation]
    order: list[str]

    def find(self, code: str) -> ScheduledJoinPathAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledJoinPathAllocation) -> None:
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

    def list(self) -> list[ScheduledJoinPathAllocation]:
        out: list[ScheduledJoinPathAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_join_path_allocation_store() -> ScheduledJoinPathAllocationStore:
    return MemoryScheduledJoinPathAllocationStore(items={}, order=[])


@dataclass
class CachedScheduledJoinPathAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledJoinPathAllocationStore
    entries: dict[str, ScheduledJoinPathAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledJoinPathAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledJoinPathAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledJoinPathAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledJoinPathAllocation]:
        return self.inner.list()


def new_cached_scheduled_join_path_allocation_store(
    inner: MemoryScheduledJoinPathAllocationStore,
    ttl: int,
    clock: Clock,
) -> ScheduledJoinPathAllocationStore:
    return CachedScheduledJoinPathAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledJoinPathAllocationQuery:
    """Selects scheduled join path allocations. Empty fields match all."""

    unit: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledJoinPathAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledJoinPathAllocation]) -> list[ScheduledJoinPathAllocation]:
        matched: list[ScheduledJoinPathAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_join_path_allocations(
    store: ScheduledJoinPathAllocationStore,
    query: ScheduledJoinPathAllocationQuery,
) -> list[ScheduledJoinPathAllocation]:
    return query.apply(store.list())


class ScheduledJoinPathAllocationAdjuster(Protocol):
    """One step of the scheduled join path allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledJoinPathAllocation, value: float) -> float: ...


@dataclass
class CapScheduledJoinPathAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledJoinPathAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledJoinPathAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledJoinPathAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledJoinPathAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledJoinPathAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledJoinPathAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledJoinPathAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledJoinPathAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledJoinPathAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledJoinPathAllocationEngine:
    """Runs the scheduled join path allocation steps in order and keeps a trace of each."""

    steps: list[ScheduledJoinPathAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledJoinPathAllocation) -> float:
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

    def evaluate_all(self, items: list[ScheduledJoinPathAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_join_path_allocation_engine(flags: Registry) -> ScheduledJoinPathAllocationEngine:
    return ScheduledJoinPathAllocationEngine(
        steps=[CapScheduledJoinPathAllocationAdjuster(cap=47286.0), FlaggedScheduledJoinPathAllocationAdjuster(flags=flags, flag="scheduled-join-path-allocation-global", percent=5.8), RoundingScheduledJoinPathAllocationAdjuster(step=0.05), TieredScheduledJoinPathAllocationAdjuster(bounds=[739.0, 9377.0], rates=[1.17, 0.88]), MinimumScheduledJoinPathAllocationAdjuster(minimum=26.9)],
        trace=[],
        floor=1.1,
        ceiling=94278.1,
    )


@dataclass
class ScheduledJoinPathAllocationCoordinator:
    """Moves scheduled join path allocations through their life cycle and keeps a journal of what it did."""

    store: ScheduledJoinPathAllocationStore
    validator: ScheduledJoinPathAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledJoinPathAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled join path allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledJoinPathAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled join path allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledJoinPathAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled join path allocation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_scheduled_join_path_allocation_coordinator(
    store: ScheduledJoinPathAllocationStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledJoinPathAllocationCoordinator:
    return ScheduledJoinPathAllocationCoordinator(
        store=store,
        validator=default_scheduled_join_path_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_join_path_allocation_engine(flags),
    )


def normalize_scheduled_join_path_allocation_code(code: str) -> str:
    """Puts a scheduled join path allocation code in its canonical SJPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SJPA-"):
        return clean
    return f"SJPA-{clean.replace(' ', '-')}"


def scheduled_join_path_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_dimension_metrics_for_allocation(items: list[RollingDimensionMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_scheduled_join_path_allocations_from_metric(
    items: list[RollingDimensionMetric],
) -> list[ScheduledJoinPathAllocation]:
    out: list[ScheduledJoinPathAllocation] = []
    for item in items:
        derived = new_scheduled_join_path_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_scheduled_join_path_allocation(item: ScheduledJoinPathAllocation) -> str:
    return classify_rolling_dimension_metric(item.measured_value())


def summarize_scheduled_query_plan_checkpoints_for_allocation(
    items: list[ScheduledQueryPlanCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_scheduled_join_path_allocations_from_checkpoint(
    items: list[ScheduledQueryPlanCheckpoint],
) -> list[ScheduledJoinPathAllocation]:
    out: list[ScheduledJoinPathAllocation] = []
    for item in items:
        derived = new_scheduled_join_path_allocation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_scheduled_join_path_allocation(item: ScheduledJoinPathAllocation) -> float:
    return capped_query_plan_manifest_weight(6, True)
