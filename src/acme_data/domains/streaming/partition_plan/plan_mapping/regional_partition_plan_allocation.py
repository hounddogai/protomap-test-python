"""Regional partition plan allocations: the record, its validation rules, stores, calculation, views, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.replay_metric.adaptive_replay_metric import adaptive_replay_metric_weight
from acme_data.domains.streaming.replay.replay_metric.fallback_replay_entry import FallbackReplayEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalPartitionPlanAllocationStatus(StrEnum):
    """Where a regional partition plan allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalPartitionPlanAllocation:
    """The record of a regional partition plan allocation and its current status."""

    code: str
    name: str
    contact_email: str
    rate: float
    tags: list[str]
    maximum: float
    row_count: int
    summary: str
    revision: int
    partition: str
    status: RegionalPartitionPlanAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalPartitionPlanAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalPartitionPlanAllocationStatus) -> bool:
        match self.status:
            case RegionalPartitionPlanAllocationStatus.DRAFT:
                match next_:
                    case RegionalPartitionPlanAllocationStatus.SUSPENDED:
                        return True
                return False
            case RegionalPartitionPlanAllocationStatus.PENDING:
                match next_:
                    case RegionalPartitionPlanAllocationStatus.ACTIVE:
                        return True
                return False
            case RegionalPartitionPlanAllocationStatus.ACTIVE:
                return next_ == RegionalPartitionPlanAllocationStatus.CLOSED
            case RegionalPartitionPlanAllocationStatus.SUSPENDED:
                return next_ == RegionalPartitionPlanAllocationStatus.CLOSED
        return False

    def move_to(self, next_: RegionalPartitionPlanAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional partition plan allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(self.maximum - float(self.revision), 2)

    def copy(self) -> RegionalPartitionPlanAllocation:
        return RegionalPartitionPlanAllocation(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            rate=self.rate,
            tags=self.tags,
            maximum=self.maximum,
            row_count=self.row_count,
            summary=self.summary,
            revision=self.revision,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_partition_plan_allocation(code: str, name: str) -> RegionalPartitionPlanAllocation:
    """Starts a regional partition plan allocation in status draft."""
    return RegionalPartitionPlanAllocation(
        code=code,
        name=name,
        contact_email="",
        rate=0.0,
        tags=[],
        maximum=0.0,
        row_count=0,
        summary="",
        revision=0,
        partition="",
        status=RegionalPartitionPlanAllocationStatus.DRAFT,
    )


class RegionalPartitionPlanAllocationRule(Protocol):
    """A rule a regional partition plan allocation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalPartitionPlanAllocation) -> list[str]: ...


@dataclass
class RegionalPartitionPlanAllocationRowCountRangeRule:
    min: int
    max: int

    def check(self, item: RegionalPartitionPlanAllocation) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class RegionalPartitionPlanAllocationSummaryLengthRule:
    max_length: int

    def check(self, item: RegionalPartitionPlanAllocation) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalPartitionPlanAllocationRequiredCodeRule:
    message: str

    def check(self, item: RegionalPartitionPlanAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPartitionPlanAllocationAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: RegionalPartitionPlanAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is expired"]
        return []


@dataclass
class RegionalPartitionPlanAllocationValidator:
    """Runs every rule of a regional partition plan allocation."""

    rules: list[RegionalPartitionPlanAllocationRule]

    def validate(self, item: RegionalPartitionPlanAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalPartitionPlanAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalPartitionPlanAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_partition_plan_allocation_validator() -> RegionalPartitionPlanAllocationValidator:
    return RegionalPartitionPlanAllocationValidator(
        rules=[RegionalPartitionPlanAllocationRowCountRangeRule(min=80, max=3600), RegionalPartitionPlanAllocationSummaryLengthRule(max_length=86400), RegionalPartitionPlanAllocationRequiredCodeRule(message="regional partition plan allocation needs a value"), RegionalPartitionPlanAllocationAllowedPartitionRule(allowed=[])],
    )


class RegionalPartitionPlanAllocationStore(Protocol):
    """Keeps regional partition plan allocations by code."""

    def find(self, code: str) -> RegionalPartitionPlanAllocation | None: ...

    def save(self, item: RegionalPartitionPlanAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalPartitionPlanAllocation]: ...


@dataclass
class MemoryRegionalPartitionPlanAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalPartitionPlanAllocation]
    order: list[str]

    def find(self, code: str) -> RegionalPartitionPlanAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalPartitionPlanAllocation) -> None:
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

    def list(self) -> list[RegionalPartitionPlanAllocation]:
        out: list[RegionalPartitionPlanAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_partition_plan_allocation_store() -> RegionalPartitionPlanAllocationStore:
    return MemoryRegionalPartitionPlanAllocationStore(items={}, order=[])


@dataclass
class CachedRegionalPartitionPlanAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalPartitionPlanAllocationStore
    entries: dict[str, RegionalPartitionPlanAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalPartitionPlanAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalPartitionPlanAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalPartitionPlanAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalPartitionPlanAllocation]:
        return self.inner.list()


def new_cached_regional_partition_plan_allocation_store(
    inner: MemoryRegionalPartitionPlanAllocationStore,
    ttl: int,
    clock: Clock,
) -> RegionalPartitionPlanAllocationStore:
    return CachedRegionalPartitionPlanAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalPartitionPlanAllocationQuery:
    """Selects regional partition plan allocations. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalPartitionPlanAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalPartitionPlanAllocation]) -> list[RegionalPartitionPlanAllocation]:
        matched: list[RegionalPartitionPlanAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_partition_plan_allocations(
    store: RegionalPartitionPlanAllocationStore,
    query: RegionalPartitionPlanAllocationQuery,
) -> list[RegionalPartitionPlanAllocation]:
    return query.apply(store.list())


class RegionalPartitionPlanAllocationAdjuster(Protocol):
    """One step of the regional partition plan allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalPartitionPlanAllocation, value: float) -> float: ...


@dataclass
class CapRegionalPartitionPlanAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalPartitionPlanAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameRegionalPartitionPlanAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalPartitionPlanAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalPartitionPlanAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalPartitionPlanAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalPartitionPlanAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalPartitionPlanAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalPartitionPlanAllocationEngine:
    """Runs the regional partition plan allocation steps in order and keeps a trace of each."""

    steps: list[RegionalPartitionPlanAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalPartitionPlanAllocation) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalPartitionPlanAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_partition_plan_allocation_engine() -> RegionalPartitionPlanAllocationEngine:
    return RegionalPartitionPlanAllocationEngine(
        steps=[CapRegionalPartitionPlanAllocationAdjuster(cap=5787.0), NameRegionalPartitionPlanAllocationAdjuster(factors={"west": 0.71, "south": 1.18, "retail": 1.39}), RoundingRegionalPartitionPlanAllocationAdjuster(step=0.1), TieredRegionalPartitionPlanAllocationAdjuster(bounds=[1788.0, 2141.0, 5392.0], rates=[1.06, 0.97, 1.0])],
        trace=[],
        floor=2.0,
        ceiling=79964.1,
    )


@dataclass
class RegionalPartitionPlanAllocationView:
    """How screens and exports show a regional partition plan allocation."""

    code: str
    name: str
    contact_email: str
    rate: str
    maximum_text: str
    row_count: str
    summary_text: str
    revision: str
    partition: str
    status_label: str


def to_regional_partition_plan_allocation_view(
    item: RegionalPartitionPlanAllocation,
) -> RegionalPartitionPlanAllocationView:
    return RegionalPartitionPlanAllocationView(
        code=item.code,
        name=item.name,
        contact_email=truncate(item.contact_email, 120),
        rate=format(item.rate, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        row_count=str(item.row_count),
        summary_text=truncate(item.summary, 64),
        revision=str(item.revision),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_regional_partition_plan_allocation_views(
    items: list[RegionalPartitionPlanAllocation],
) -> list[RegionalPartitionPlanAllocationView]:
    views: list[RegionalPartitionPlanAllocationView] = []
    for item in items:
        views.append(to_regional_partition_plan_allocation_view(item))
    return views


def sum_regional_partition_plan_allocation_view(view: RegionalPartitionPlanAllocationView) -> float:
    parsed_rate = float(view.rate)
    parsed_maximum = float(view.maximum_text)
    parsed_row_count = int(view.row_count)
    return parsed_rate + parsed_maximum + float(parsed_row_count)


@dataclass
class RegionalPartitionPlanAllocationService:
    """Moves regional partition plan allocations through their life cycle and keeps a journal of what it did."""

    store: RegionalPartitionPlanAllocationStore
    validator: RegionalPartitionPlanAllocationValidator
    clock: Clock
    journal: list[str]
    engine: RegionalPartitionPlanAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional partition plan allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalPartitionPlanAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional partition plan allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalPartitionPlanAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional partition plan allocation {code} not found")
        result = self.engine.price(item)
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


def new_regional_partition_plan_allocation_service(
    store: RegionalPartitionPlanAllocationStore,
    clock: Clock,
) -> RegionalPartitionPlanAllocationService:
    return RegionalPartitionPlanAllocationService(
        store=store,
        validator=default_regional_partition_plan_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_partition_plan_allocation_engine(),
    )


def normalize_regional_partition_plan_allocation_code(code: str) -> str:
    """Puts a regional partition plan allocation code in its canonical RPPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPPA-"):
        return clean
    return f"RPPA-{clean.replace(' ', '-')}"


def regional_partition_plan_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_partition_plan_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_replay_entries_for_allocation(items: list[FallbackReplayEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_partition_plan_allocations_from_entry(
    items: list[FallbackReplayEntry],
) -> list[RegionalPartitionPlanAllocation]:
    out: list[RegionalPartitionPlanAllocation] = []
    for item in items:
        derived = new_regional_partition_plan_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_regional_partition_plan_allocation(item: RegionalPartitionPlanAllocation) -> float:
    return adaptive_replay_metric_weight(9, True)
