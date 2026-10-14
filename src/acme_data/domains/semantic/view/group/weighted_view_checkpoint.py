"""Weighted view checkpoints: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_digest.adaptive_dimension_window import (
    normalize_adaptive_dimension_window_code,
)
from acme_data.domains.semantic.dimension.dimension_digest.regional_dimension_audit import RegionalDimensionAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class WeightedViewCheckpointStatus(StrEnum):
    """Where a weighted view checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedViewCheckpoint:
    """A weighted view checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    discount: float
    accuracy: float
    partition: str
    status: WeightedViewCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewCheckpointStatus) -> bool:
        match self.status:
            case WeightedViewCheckpointStatus.DRAFT:
                return next_ == WeightedViewCheckpointStatus.ACTIVE or next_ == WeightedViewCheckpointStatus.CLOSED
            case WeightedViewCheckpointStatus.PENDING:
                return next_ == WeightedViewCheckpointStatus.CLOSED
            case WeightedViewCheckpointStatus.ACTIVE:
                return next_ == WeightedViewCheckpointStatus.SUSPENDED or next_ == WeightedViewCheckpointStatus.CLOSED
            case WeightedViewCheckpointStatus.SUSPENDED:
                match next_:
                    case WeightedViewCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedViewCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(self.discount * self.accuracy, 2)

    def copy(self) -> WeightedViewCheckpoint:
        return WeightedViewCheckpoint(
            code=self.code,
            label=self.label,
            discount=self.discount,
            accuracy=self.accuracy,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_view_checkpoint(code: str, label: str) -> WeightedViewCheckpoint:
    """Starts a weighted view checkpoint in status draft."""
    return WeightedViewCheckpoint(
        code=code,
        label=label,
        discount=0.0,
        accuracy=0.0,
        partition="",
        status=WeightedViewCheckpointStatus.DRAFT,
    )


class WeightedViewCheckpointRule(Protocol):
    """A rule a weighted view checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewCheckpoint) -> list[str]: ...


@dataclass
class WeightedViewCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: WeightedViewCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewCheckpointDiscountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedViewCheckpoint) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewCheckpointAllowedLabelRule:
    allowed: list[str]

    def check(self, item: WeightedViewCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class WeightedViewCheckpointPartitionLengthRule:
    max_length: int

    def check(self, item: WeightedViewCheckpoint) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewCheckpointAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: WeightedViewCheckpoint) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewCheckpointValidator:
    """Runs every rule of a weighted view checkpoint."""

    rules: list[WeightedViewCheckpointRule]

    def validate(self, item: WeightedViewCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedViewCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_checkpoint_validator() -> WeightedViewCheckpointValidator:
    return WeightedViewCheckpointValidator(
        rules=[WeightedViewCheckpointLabelLengthRule(max_length=86400), WeightedViewCheckpointDiscountRangeRule(min=3.2, max=3500.0), WeightedViewCheckpointAllowedLabelRule(allowed=[]), WeightedViewCheckpointPartitionLengthRule(max_length=120), WeightedViewCheckpointAccuracyRangeRule(min=0.4, max=4740.9)],
    )


class WeightedViewCheckpointStore(Protocol):
    """Keeps weighted view checkpoints by code."""

    def find(self, code: str) -> WeightedViewCheckpoint | None: ...

    def save(self, item: WeightedViewCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedViewCheckpoint]: ...


@dataclass
class MemoryWeightedViewCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedViewCheckpoint]
    order: list[str]

    def find(self, code: str) -> WeightedViewCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedViewCheckpoint) -> None:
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

    def list(self) -> list[WeightedViewCheckpoint]:
        out: list[WeightedViewCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_view_checkpoint_store() -> WeightedViewCheckpointStore:
    return MemoryWeightedViewCheckpointStore(items={}, order=[])


@dataclass
class CachedWeightedViewCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedViewCheckpointStore
    entries: dict[str, WeightedViewCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedViewCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedViewCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedViewCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedViewCheckpoint]:
        return self.inner.list()


def new_cached_weighted_view_checkpoint_store(
    inner: MemoryWeightedViewCheckpointStore,
    ttl: int,
    clock: Clock,
) -> WeightedViewCheckpointStore:
    return CachedWeightedViewCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedViewCheckpointQuery:
    """Selects weighted view checkpoints. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedViewCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedViewCheckpoint]) -> list[WeightedViewCheckpoint]:
        matched: list[WeightedViewCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_view_checkpoints(
    store: WeightedViewCheckpointStore,
    query: WeightedViewCheckpointQuery,
) -> list[WeightedViewCheckpoint]:
    return query.apply(store.list())


class WeightedViewCheckpointStep(Protocol):
    """One step of the weighted view checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedViewCheckpoint, value: float) -> float: ...


@dataclass
class MinimumWeightedViewCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedViewCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWeightedViewCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedViewCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedViewCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedViewCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedViewCheckpointEngine:
    """Runs the weighted view checkpoint steps in order and keeps a trace of each."""

    steps: list[WeightedViewCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedViewCheckpoint) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedViewCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_view_checkpoint_engine() -> WeightedViewCheckpointEngine:
    return WeightedViewCheckpointEngine(
        steps=[MinimumWeightedViewCheckpointAdjuster(minimum=34.3), PercentWeightedViewCheckpointAdjuster(percent=-20.8), CapWeightedViewCheckpointAdjuster(cap=4802.0)],
        trace=[],
        floor=0.5,
        ceiling=66410.2,
    )


@dataclass
class WeightedViewCheckpointView:
    """How screens and exports show a weighted view checkpoint."""

    code_text: str
    label: str
    discount: str
    accuracy: str
    partition: str
    status_label: str


def to_weighted_view_checkpoint_view(item: WeightedViewCheckpoint) -> WeightedViewCheckpointView:
    return WeightedViewCheckpointView(
        code_text=item.code,
        label=item.label,
        discount=format(item.discount, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_view_checkpoint_views(items: list[WeightedViewCheckpoint]) -> list[WeightedViewCheckpointView]:
    views: list[WeightedViewCheckpointView] = []
    for item in items:
        views.append(to_weighted_view_checkpoint_view(item))
    return views


def sum_weighted_view_checkpoint_view(view: WeightedViewCheckpointView) -> float:
    parsed_discount = float(view.discount)
    parsed_accuracy = float(view.accuracy)
    return parsed_discount + parsed_accuracy


@dataclass
class WeightedViewCheckpointCoordinator:
    """Moves weighted view checkpoints through their life cycle and keeps a journal of what it did."""

    store: WeightedViewCheckpointStore
    validator: WeightedViewCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: WeightedViewCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedViewCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedViewCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view checkpoint {code} not found")
        result = self.engine.evaluate(item)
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


def new_weighted_view_checkpoint_coordinator(
    store: WeightedViewCheckpointStore,
    clock: Clock,
) -> WeightedViewCheckpointCoordinator:
    return WeightedViewCheckpointCoordinator(
        store=store,
        validator=default_weighted_view_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_view_checkpoint_engine(),
    )


def normalize_weighted_view_checkpoint_code(code: str) -> str:
    """Puts a weighted view checkpoint code in its canonical WVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WVC-"):
        return clean
    return f"WVC-{clean.replace(' ', '-')}"


def weighted_view_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_dimension_audits_for_checkpoint(items: list[RegionalDimensionAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_view_checkpoints_from_audit(
    items: list[RegionalDimensionAudit],
) -> list[WeightedViewCheckpoint]:
    out: list[WeightedViewCheckpoint] = []
    for item in items:
        derived = new_weighted_view_checkpoint(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_weighted_view_checkpoint(item: WeightedViewCheckpoint) -> str:
    return normalize_adaptive_dimension_window_code(item.code)
