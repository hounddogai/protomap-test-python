"""Primary shadow adjustments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryShadowAdjustmentStatus(StrEnum):
    """Where a primary shadow adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryShadowAdjustment:
    """A primary shadow adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    column: str
    job_id: str
    region: str
    attempts: int
    attributes: dict[str, str]
    status: PrimaryShadowAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryShadowAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryShadowAdjustmentStatus) -> bool:
        match self.status:
            case PrimaryShadowAdjustmentStatus.PLANNED:
                match next_:
                    case PrimaryShadowAdjustmentStatus.IN_PROGRESS:
                        return True
                return False
            case PrimaryShadowAdjustmentStatus.SCHEDULED:
                return next_ == PrimaryShadowAdjustmentStatus.CANCELLED
            case PrimaryShadowAdjustmentStatus.IN_PROGRESS:
                return next_ == PrimaryShadowAdjustmentStatus.COMPLETED
            case PrimaryShadowAdjustmentStatus.COMPLETED:
                match next_:
                    case PrimaryShadowAdjustmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryShadowAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary shadow adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary shadow adjustment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> PrimaryShadowAdjustment:
        return PrimaryShadowAdjustment(
            code=self.code,
            name=self.name,
            column=self.column,
            job_id=self.job_id,
            region=self.region,
            attempts=self.attempts,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_shadow_adjustment(code: str, name: str) -> PrimaryShadowAdjustment:
    """Starts a primary shadow adjustment in status planned."""
    return PrimaryShadowAdjustment(
        code=code,
        name=name,
        column="",
        job_id="",
        region="",
        attempts=0,
        attributes={},
        status=PrimaryShadowAdjustmentStatus.PLANNED,
    )


class PrimaryShadowAdjustmentRule(Protocol):
    """A rule a primary shadow adjustment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryShadowAdjustment) -> list[str]: ...


@dataclass
class PrimaryShadowAdjustmentRequiredJobIdRule:
    message: str

    def check(self, item: PrimaryShadowAdjustment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryShadowAdjustmentRequiredColumnRule:
    message: str

    def check(self, item: PrimaryShadowAdjustment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryShadowAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowAdjustmentAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: PrimaryShadowAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is blocked"]
        return []


@dataclass
class PrimaryShadowAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryShadowAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryShadowAdjustmentValidator:
    """Runs every rule of a primary shadow adjustment."""

    rules: list[PrimaryShadowAdjustmentRule]

    def validate(self, item: PrimaryShadowAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryShadowAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryShadowAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_shadow_adjustment_validator() -> PrimaryShadowAdjustmentValidator:
    return PrimaryShadowAdjustmentValidator(
        rules=[PrimaryShadowAdjustmentRequiredJobIdRule(message="primary shadow adjustment needs this field"), PrimaryShadowAdjustmentRequiredColumnRule(message="primary shadow adjustment needs this field"), PrimaryShadowAdjustmentCodeLengthRule(max_length=80), PrimaryShadowAdjustmentAllowedJobIdRule(allowed=["batched", "weighted", "scheduled"]), PrimaryShadowAdjustmentNameLengthRule(max_length=120), PrimaryShadowAdjustmentRequiredCodeRule(message="primary shadow adjustment needs this field")],
    )


class PrimaryShadowAdjustmentStore(Protocol):
    """Keeps primary shadow adjustments by code."""

    def find(self, code: str) -> PrimaryShadowAdjustment | None: ...

    def save(self, item: PrimaryShadowAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryShadowAdjustment]: ...


@dataclass
class MemoryPrimaryShadowAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryShadowAdjustment]
    order: list[str]

    def find(self, code: str) -> PrimaryShadowAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryShadowAdjustment) -> None:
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

    def list(self) -> list[PrimaryShadowAdjustment]:
        out: list[PrimaryShadowAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_shadow_adjustment_store() -> PrimaryShadowAdjustmentStore:
    return MemoryPrimaryShadowAdjustmentStore(items={}, order=[])


@dataclass
class CachedPrimaryShadowAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryShadowAdjustmentStore
    entries: dict[str, PrimaryShadowAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryShadowAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryShadowAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryShadowAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryShadowAdjustment]:
        return self.inner.list()


def new_cached_primary_shadow_adjustment_store(
    inner: MemoryPrimaryShadowAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryShadowAdjustmentStore:
    return CachedPrimaryShadowAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryShadowAdjustmentQuery:
    """Selects primary shadow adjustments. Empty fields match all."""

    region: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryShadowAdjustment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryShadowAdjustment]) -> list[PrimaryShadowAdjustment]:
        matched: list[PrimaryShadowAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_shadow_adjustments(
    store: PrimaryShadowAdjustmentStore,
    query: PrimaryShadowAdjustmentQuery,
) -> list[PrimaryShadowAdjustment]:
    return query.apply(store.list())


class PrimaryShadowAdjustmentModifier(Protocol):
    """One step of the primary shadow adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryShadowAdjustment, value: float) -> float: ...


@dataclass
class CapPrimaryShadowAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryShadowAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryShadowAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryShadowAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryShadowAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryShadowAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryShadowAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryShadowAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryShadowAdjustmentEngine:
    """Runs the primary shadow adjustment steps in order and keeps a trace of each."""

    steps: list[PrimaryShadowAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryShadowAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryShadowAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_shadow_adjustment_engine() -> PrimaryShadowAdjustmentEngine:
    return PrimaryShadowAdjustmentEngine(
        steps=[CapPrimaryShadowAdjustmentAdjuster(cap=33126.0), MinimumPrimaryShadowAdjustmentAdjuster(minimum=20.0), PercentPrimaryShadowAdjustmentAdjuster(percent=-24.1), RoundingPrimaryShadowAdjustmentAdjuster(step=0.05)],
        trace=[],
        floor=0.1,
        ceiling=79999.0,
    )


@dataclass
class PrimaryShadowAdjustmentView:
    """How screens and exports show a primary shadow adjustment."""

    code: str
    name: str
    column_text: str
    job_id_text: str
    region_text: str
    attempts: str
    status_label: str


def to_primary_shadow_adjustment_view(item: PrimaryShadowAdjustment) -> PrimaryShadowAdjustmentView:
    return PrimaryShadowAdjustmentView(
        code=item.code,
        name=truncate(item.name, 80),
        column_text=truncate(item.column, 40),
        job_id_text=item.job_id,
        region_text=truncate(item.region, 80),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_primary_shadow_adjustment_views(items: list[PrimaryShadowAdjustment]) -> list[PrimaryShadowAdjustmentView]:
    views: list[PrimaryShadowAdjustmentView] = []
    for item in items:
        views.append(to_primary_shadow_adjustment_view(item))
    return views


def sum_primary_shadow_adjustment_view(view: PrimaryShadowAdjustmentView) -> float:
    parsed_attempts = int(view.attempts)
    return float(parsed_attempts)


@dataclass
class PrimaryShadowAdjustmentCoordinator:
    """Moves primary shadow adjustments through their life cycle and keeps a journal of what it did."""

    store: PrimaryShadowAdjustmentStore
    validator: PrimaryShadowAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryShadowAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryShadowAdjustmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryShadowAdjustmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow adjustment {code} not found")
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


def new_primary_shadow_adjustment_coordinator(
    store: PrimaryShadowAdjustmentStore,
    clock: Clock,
) -> PrimaryShadowAdjustmentCoordinator:
    return PrimaryShadowAdjustmentCoordinator(
        store=store,
        validator=default_primary_shadow_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_shadow_adjustment_engine(),
    )


def primary_shadow_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def primary_shadow_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54219.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54219.0:
            break
        spent += amount
        accepted += 1
    return accepted
