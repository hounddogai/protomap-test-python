"""Parameter targets: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class ParameterTargetStatus(StrEnum):
    """Where a parameter target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ParameterTarget:
    """One parameter target, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    ends_at: int
    expires_at: int
    unit: str
    label: str
    notes: str
    checksum: str
    status: ParameterTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ParameterTargetStatus) -> bool:
        match self.status:
            case ParameterTargetStatus.PLANNED:
                return next_ == ParameterTargetStatus.IN_PROGRESS
            case ParameterTargetStatus.SCHEDULED:
                match next_:
                    case ParameterTargetStatus.IN_PROGRESS | ParameterTargetStatus.CANCELLED:
                        return True
                return False
            case ParameterTargetStatus.IN_PROGRESS:
                match next_:
                    case ParameterTargetStatus.CANCELLED:
                        return True
                return False
            case ParameterTargetStatus.COMPLETED:
                match next_:
                    case ParameterTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.ends_at) * float(self.expires_at), 2)

    def copy(self) -> ParameterTarget:
        return ParameterTarget(
            code=self.code,
            title=self.title,
            cost=self.cost,
            ends_at=self.ends_at,
            expires_at=self.expires_at,
            unit=self.unit,
            label=self.label,
            notes=self.notes,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_parameter_target(code: str, title: str) -> ParameterTarget:
    """Starts a parameter target in status planned."""
    return ParameterTarget(
        code=code,
        title=title,
        cost=0.0,
        ends_at=0,
        expires_at=0,
        unit="",
        label="",
        notes="",
        checksum="",
        status=ParameterTargetStatus.PLANNED,
    )


class ParameterTargetRule(Protocol):
    """A rule a parameter target must pass. Check returns its problems, or none."""

    def check(self, item: ParameterTarget) -> list[str]: ...


@dataclass
class ParameterTargetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ParameterTarget) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ParameterTargetCodeLengthRule:
    max_length: int

    def check(self, item: ParameterTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterTargetLabelLengthRule:
    max_length: int

    def check(self, item: ParameterTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterTargetRequiredLabelRule:
    message: str

    def check(self, item: ParameterTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterTargetUnitLengthRule:
    max_length: int

    def check(self, item: ParameterTarget) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterTargetTitleLengthRule:
    max_length: int

    def check(self, item: ParameterTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterTargetValidator:
    """Runs every rule of a parameter target."""

    rules: list[ParameterTargetRule]

    def validate(self, item: ParameterTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_target_validator() -> ParameterTargetValidator:
    return ParameterTargetValidator(
        rules=[ParameterTargetEndsAtRangeRule(min=120, max=86400), ParameterTargetCodeLengthRule(max_length=80), ParameterTargetLabelLengthRule(max_length=86400), ParameterTargetRequiredLabelRule(message="parameter target needs an entry"), ParameterTargetUnitLengthRule(max_length=255), ParameterTargetTitleLengthRule(max_length=64)],
    )


class ParameterTargetStore(Protocol):
    """Keeps parameter targets by code."""

    def find(self, code: str) -> ParameterTarget | None: ...

    def save(self, item: ParameterTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterTarget]: ...


@dataclass
class MemoryParameterTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterTarget]
    order: list[str]

    def find(self, code: str) -> ParameterTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterTarget) -> None:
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

    def list(self) -> list[ParameterTarget]:
        out: list[ParameterTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_target_store() -> ParameterTargetStore:
    return MemoryParameterTargetStore(items={}, order=[])


@dataclass
class CachedParameterTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterTargetStore
    entries: dict[str, ParameterTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterTarget]:
        return self.inner.list()


def new_cached_parameter_target_store(
    inner: MemoryParameterTargetStore,
    ttl: int,
    clock: Clock,
) -> ParameterTargetStore:
    return CachedParameterTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterTargetQuery:
    """Selects parameter targets. Empty fields match all."""

    unit: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterTarget) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterTarget]) -> list[ParameterTarget]:
        matched: list[ParameterTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_targets(store: ParameterTargetStore, query: ParameterTargetQuery) -> list[ParameterTarget]:
    return query.apply(store.list())


class ParameterTargetStep(Protocol):
    """One step of the parameter target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterTarget, value: float) -> float: ...


@dataclass
class UnitParameterTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ParameterTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ParameterTargetEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ParameterTarget, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentParameterTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterTargetEngine:
    """Runs the parameter target steps in order and keeps a trace of each."""

    steps: list[ParameterTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ParameterTarget) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_parameter_target_engine() -> ParameterTargetEngine:
    return ParameterTargetEngine(
        steps=[UnitParameterTargetAdjuster(factors={"north": 1.09}), ParameterTargetEndsAtOffsetAdjuster(weight=0.98), PercentParameterTargetAdjuster(percent=7.9)],
        trace=[],
        floor=4.9,
        ceiling=92902.8,
    )


def parameter_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22022.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22022.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_parameter_target_code(code: str) -> str:
    """Puts a parameter target code in its canonical PT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PT-"):
        return clean
    return f"PT-{clean.replace(' ', '-')}"


def parameter_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
