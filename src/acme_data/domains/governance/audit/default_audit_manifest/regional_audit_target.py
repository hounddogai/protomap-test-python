"""Regional audit targets: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalAuditTargetStatus(StrEnum):
    """Where a regional audit target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalAuditTarget:
    """One regional audit target, with what the planners need to act on it."""

    code: str
    name: str
    row_count: int
    tags: list[str]
    partition: str
    floor_value: float
    description: str
    duration_minutes: int
    status: RegionalAuditTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAuditTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalAuditTargetStatus) -> bool:
        match self.status:
            case RegionalAuditTargetStatus.IDLE:
                return next_ == RegionalAuditTargetStatus.WARMING or next_ == RegionalAuditTargetStatus.READY
            case RegionalAuditTargetStatus.WARMING:
                match next_:
                    case RegionalAuditTargetStatus.DRAINING:
                        return True
                return False
            case RegionalAuditTargetStatus.READY:
                match next_:
                    case RegionalAuditTargetStatus.DRAINING | RegionalAuditTargetStatus.STOPPED:
                        return True
                return False
            case RegionalAuditTargetStatus.DRAINING:
                return next_ == RegionalAuditTargetStatus.STOPPED
        return False

    def move_to(self, next_: RegionalAuditTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional audit target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(self.floor_value + float(self.row_count), 2)

    def copy(self) -> RegionalAuditTarget:
        return RegionalAuditTarget(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            tags=self.tags,
            partition=self.partition,
            floor_value=self.floor_value,
            description=self.description,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_audit_target(code: str, name: str) -> RegionalAuditTarget:
    """Starts a regional audit target in status idle."""
    return RegionalAuditTarget(
        code=code,
        name=name,
        row_count=0,
        tags=[],
        partition="",
        floor_value=0.0,
        description="",
        duration_minutes=0,
        status=RegionalAuditTargetStatus.IDLE,
    )


class RegionalAuditTargetStore(Protocol):
    """Keeps regional audit targets by code."""

    def find(self, code: str) -> RegionalAuditTarget | None: ...

    def save(self, item: RegionalAuditTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAuditTarget]: ...


@dataclass
class MemoryRegionalAuditTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAuditTarget]
    order: list[str]

    def find(self, code: str) -> RegionalAuditTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAuditTarget) -> None:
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

    def list(self) -> list[RegionalAuditTarget]:
        out: list[RegionalAuditTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_audit_target_store() -> RegionalAuditTargetStore:
    return MemoryRegionalAuditTargetStore(items={}, order=[])


@dataclass
class CachedRegionalAuditTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAuditTargetStore
    entries: dict[str, RegionalAuditTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAuditTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAuditTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAuditTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAuditTarget]:
        return self.inner.list()


def new_cached_regional_audit_target_store(
    inner: MemoryRegionalAuditTargetStore,
    ttl: int,
    clock: Clock,
) -> RegionalAuditTargetStore:
    return CachedRegionalAuditTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalAuditTargetQuery:
    """Selects regional audit targets. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAuditTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAuditTarget]) -> list[RegionalAuditTarget]:
        matched: list[RegionalAuditTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_audit_targets(
    store: RegionalAuditTargetStore,
    query: RegionalAuditTargetQuery,
) -> list[RegionalAuditTarget]:
    return query.apply(store.list())


class RegionalAuditTargetAdjuster(Protocol):
    """One step of the regional audit target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalAuditTarget, value: float) -> float: ...


@dataclass
class RegionalAuditTargetDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: RegionalAuditTarget, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapRegionalAuditTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalAuditTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameRegionalAuditTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalAuditTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRegionalAuditTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalAuditTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRegionalAuditTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalAuditTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalAuditTargetEngine:
    """Runs the regional audit target steps in order and keeps a trace of each."""

    steps: list[RegionalAuditTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalAuditTarget) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[RegionalAuditTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_audit_target_engine() -> RegionalAuditTargetEngine:
    return RegionalAuditTargetEngine(
        steps=[RegionalAuditTargetDurationMinutesOffsetAdjuster(weight=0.25), CapRegionalAuditTargetAdjuster(cap=42364.0), NameRegionalAuditTargetAdjuster(factors={"south": 0.89}), MinimumRegionalAuditTargetAdjuster(minimum=47.5), RoundingRegionalAuditTargetAdjuster(step=0.5)],
        trace=[],
        floor=1.9,
        ceiling=38414.8,
    )


@dataclass
class RegionalAuditTargetView:
    """How screens and exports show a regional audit target."""

    code: str
    name: str
    row_count: str
    partition_text: str
    floor_value: str
    description: str
    duration_minutes: str
    status_label: str


def to_regional_audit_target_view(item: RegionalAuditTarget) -> RegionalAuditTargetView:
    return RegionalAuditTargetView(
        code=item.code,
        name=truncate(item.name, 40),
        row_count=str(item.row_count),
        partition_text=truncate(item.partition, 40),
        floor_value=format(item.floor_value, ".2f"),
        description=item.description,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_regional_audit_target_views(items: list[RegionalAuditTarget]) -> list[RegionalAuditTargetView]:
    views: list[RegionalAuditTargetView] = []
    for item in items:
        views.append(to_regional_audit_target_view(item))
    return views


def sum_regional_audit_target_view(view: RegionalAuditTargetView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_floor_value = float(view.floor_value)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_row_count) + parsed_floor_value + float(parsed_duration_minutes)


def regional_audit_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53972.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53972.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_audit_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-audit-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_audit_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_regional_audit_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
