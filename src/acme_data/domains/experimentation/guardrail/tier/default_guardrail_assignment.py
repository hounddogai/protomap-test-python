"""Default guardrail assignments: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultGuardrailAssignmentStatus(StrEnum):
    """Where a default guardrail assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultGuardrailAssignment:
    """A default guardrail assignment as the guardrail team keeps it."""

    code: str
    name: str
    source: str
    starts_at: int
    priority: int
    cost: float
    pinned: bool
    title: str
    reviewer: str
    window_days: int
    budget: float
    status: DefaultGuardrailAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultGuardrailAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultGuardrailAssignmentStatus) -> bool:
        match self.status:
            case DefaultGuardrailAssignmentStatus.CREATED:
                return next_ == DefaultGuardrailAssignmentStatus.VALIDATED or next_ == DefaultGuardrailAssignmentStatus.PUBLISHED
            case DefaultGuardrailAssignmentStatus.VALIDATED:
                match next_:
                    case DefaultGuardrailAssignmentStatus.PUBLISHED | DefaultGuardrailAssignmentStatus.RETIRED:
                        return True
                return False
            case DefaultGuardrailAssignmentStatus.PUBLISHED:
                return next_ == DefaultGuardrailAssignmentStatus.RETIRED
        return False

    def move_to(self, next_: DefaultGuardrailAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default guardrail assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.starts_at) * self.budget, 2)

    def copy(self) -> DefaultGuardrailAssignment:
        return DefaultGuardrailAssignment(
            code=self.code,
            name=self.name,
            source=self.source,
            starts_at=self.starts_at,
            priority=self.priority,
            cost=self.cost,
            pinned=self.pinned,
            title=self.title,
            reviewer=self.reviewer,
            window_days=self.window_days,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_guardrail_assignment(code: str, name: str) -> DefaultGuardrailAssignment:
    """Starts a default guardrail assignment in status created."""
    return DefaultGuardrailAssignment(
        code=code,
        name=name,
        source="",
        starts_at=0,
        priority=0,
        cost=0.0,
        pinned=False,
        title="",
        reviewer="",
        window_days=0,
        budget=0.0,
        status=DefaultGuardrailAssignmentStatus.CREATED,
    )


class DefaultGuardrailAssignmentStore(Protocol):
    """Keeps default guardrail assignments by code."""

    def find(self, code: str) -> DefaultGuardrailAssignment | None: ...

    def save(self, item: DefaultGuardrailAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultGuardrailAssignment]: ...


@dataclass
class MemoryDefaultGuardrailAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultGuardrailAssignment]
    order: list[str]

    def find(self, code: str) -> DefaultGuardrailAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultGuardrailAssignment) -> None:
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

    def list(self) -> list[DefaultGuardrailAssignment]:
        out: list[DefaultGuardrailAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_guardrail_assignment_store() -> DefaultGuardrailAssignmentStore:
    return MemoryDefaultGuardrailAssignmentStore(items={}, order=[])


@dataclass
class CachedDefaultGuardrailAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultGuardrailAssignmentStore
    entries: dict[str, DefaultGuardrailAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultGuardrailAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultGuardrailAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultGuardrailAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultGuardrailAssignment]:
        return self.inner.list()


def new_cached_default_guardrail_assignment_store(
    inner: MemoryDefaultGuardrailAssignmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultGuardrailAssignmentStore:
    return CachedDefaultGuardrailAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultGuardrailAssignmentQuery:
    """Selects default guardrail assignments. Empty fields match all."""

    source: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultGuardrailAssignment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultGuardrailAssignment]) -> list[DefaultGuardrailAssignment]:
        matched: list[DefaultGuardrailAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_guardrail_assignments(
    store: DefaultGuardrailAssignmentStore,
    query: DefaultGuardrailAssignmentQuery,
) -> list[DefaultGuardrailAssignment]:
    return query.apply(store.list())


class DefaultGuardrailAssignmentModifier(Protocol):
    """One step of the default guardrail assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultGuardrailAssignment, value: float) -> float: ...


@dataclass
class MinimumDefaultGuardrailAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultGuardrailAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultGuardrailAssignmentPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: DefaultGuardrailAssignment, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class CapDefaultGuardrailAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultGuardrailAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultGuardrailAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultGuardrailAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultGuardrailAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultGuardrailAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultGuardrailAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultGuardrailAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultGuardrailAssignmentEngine:
    """Runs the default guardrail assignment steps in order and keeps a trace of each."""

    steps: list[DefaultGuardrailAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultGuardrailAssignment) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultGuardrailAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_guardrail_assignment_engine(flags: Registry) -> DefaultGuardrailAssignmentEngine:
    return DefaultGuardrailAssignmentEngine(
        steps=[MinimumDefaultGuardrailAssignmentAdjuster(minimum=4.3), DefaultGuardrailAssignmentPriorityOffsetAdjuster(weight=0.36), CapDefaultGuardrailAssignmentAdjuster(cap=14605.0), RoundingDefaultGuardrailAssignmentAdjuster(step=5.0), FlaggedDefaultGuardrailAssignmentAdjuster(flags=flags, flag="default-guardrail-assignment-global", percent=-8.2), TieredDefaultGuardrailAssignmentAdjuster(bounds=[130.0, 2061.0], rates=[0.83, 0.87])],
        trace=[],
        floor=3.1,
        ceiling=78467.5,
    )


def normalize_default_guardrail_assignment_code(code: str) -> str:
    """Puts a default guardrail assignment code in its canonical DGA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DGA-"):
        return clean
    return f"DGA-{clean.replace(' ', '-')}"


def classify_default_guardrail_assignment(score: float) -> str:
    """Names the band a default guardrail assignment score falls in."""
    if score < 1.8:
        return "low"
    if score < 9.1:
        return "minimal"
    if score < 57.4:
        return "watch"
    return "high"
