"""Scheduled cell run allocations: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.forecast.export_forecast import ExportForecast
from acme_data.domains.notebooks.export_item.forecast.seasonal_export_segment import (
    classify_seasonal_export_segment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledCellRunAllocationStatus(StrEnum):
    """Where a scheduled cell run allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledCellRunAllocation:
    """One scheduled cell run allocation, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    margin: float
    starts_at: int
    weight: float
    status: ScheduledCellRunAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCellRunAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCellRunAllocationStatus) -> bool:
        match self.status:
            case ScheduledCellRunAllocationStatus.DRAFT:
                return next_ == ScheduledCellRunAllocationStatus.PENDING or next_ == ScheduledCellRunAllocationStatus.CLOSED
            case ScheduledCellRunAllocationStatus.PENDING:
                match next_:
                    case ScheduledCellRunAllocationStatus.SUSPENDED | ScheduledCellRunAllocationStatus.CLOSED:
                        return True
                return False
            case ScheduledCellRunAllocationStatus.ACTIVE:
                match next_:
                    case ScheduledCellRunAllocationStatus.SUSPENDED | ScheduledCellRunAllocationStatus.CLOSED:
                        return True
                return False
            case ScheduledCellRunAllocationStatus.SUSPENDED:
                match next_:
                    case ScheduledCellRunAllocationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCellRunAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cell run allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(float(self.starts_at) * self.weight, 2)

    def copy(self) -> ScheduledCellRunAllocation:
        return ScheduledCellRunAllocation(
            code=self.code,
            label=self.label,
            description=self.description,
            margin=self.margin,
            starts_at=self.starts_at,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_cell_run_allocation(code: str, label: str) -> ScheduledCellRunAllocation:
    """Starts a scheduled cell run allocation in status draft."""
    return ScheduledCellRunAllocation(
        code=code,
        label=label,
        description="",
        margin=0.0,
        starts_at=0,
        weight=0.0,
        status=ScheduledCellRunAllocationStatus.DRAFT,
    )


class ScheduledCellRunAllocationRule(Protocol):
    """A rule a scheduled cell run allocation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCellRunAllocation) -> list[str]: ...


@dataclass
class ScheduledCellRunAllocationCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCellRunAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCellRunAllocationLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledCellRunAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCellRunAllocationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCellRunAllocation) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCellRunAllocationWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCellRunAllocation) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCellRunAllocationRequiredLabelRule:
    message: str

    def check(self, item: ScheduledCellRunAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCellRunAllocationRequiredDescriptionRule:
    message: str

    def check(self, item: ScheduledCellRunAllocation) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCellRunAllocationValidator:
    """Runs every rule of a scheduled cell run allocation."""

    rules: list[ScheduledCellRunAllocationRule]

    def validate(self, item: ScheduledCellRunAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCellRunAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCellRunAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cell_run_allocation_validator() -> ScheduledCellRunAllocationValidator:
    return ScheduledCellRunAllocationValidator(
        rules=[ScheduledCellRunAllocationCodeLengthRule(max_length=86400), ScheduledCellRunAllocationLabelLengthRule(max_length=16), ScheduledCellRunAllocationStartsAtRangeRule(min=120, max=1000), ScheduledCellRunAllocationWeightRangeRule(min=1.8, max=3809.6), ScheduledCellRunAllocationRequiredLabelRule(message="scheduled cell run allocation needs an entry"), ScheduledCellRunAllocationRequiredDescriptionRule(message="scheduled cell run allocation needs a value")],
    )


class ScheduledCellRunAllocationStore(Protocol):
    """Keeps scheduled cell run allocations by code."""

    def find(self, code: str) -> ScheduledCellRunAllocation | None: ...

    def save(self, item: ScheduledCellRunAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCellRunAllocation]: ...


@dataclass
class MemoryScheduledCellRunAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCellRunAllocation]
    order: list[str]

    def find(self, code: str) -> ScheduledCellRunAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCellRunAllocation) -> None:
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

    def list(self) -> list[ScheduledCellRunAllocation]:
        out: list[ScheduledCellRunAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cell_run_allocation_store() -> ScheduledCellRunAllocationStore:
    return MemoryScheduledCellRunAllocationStore(items={}, order=[])


@dataclass
class CachedScheduledCellRunAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCellRunAllocationStore
    entries: dict[str, ScheduledCellRunAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCellRunAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCellRunAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCellRunAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCellRunAllocation]:
        return self.inner.list()


def new_cached_scheduled_cell_run_allocation_store(
    inner: MemoryScheduledCellRunAllocationStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCellRunAllocationStore:
    return CachedScheduledCellRunAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCellRunAllocationQuery:
    """Selects scheduled cell run allocations. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCellRunAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCellRunAllocation]) -> list[ScheduledCellRunAllocation]:
        matched: list[ScheduledCellRunAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cell_run_allocations(
    store: ScheduledCellRunAllocationStore,
    query: ScheduledCellRunAllocationQuery,
) -> list[ScheduledCellRunAllocation]:
    return query.apply(store.list())


class ScheduledCellRunAllocationFactor(Protocol):
    """One step of the scheduled cell run allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCellRunAllocation, value: float) -> float: ...


@dataclass
class LabelScheduledCellRunAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledCellRunAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedScheduledCellRunAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCellRunAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduledCellRunAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledCellRunAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledCellRunAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledCellRunAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledCellRunAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledCellRunAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledCellRunAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledCellRunAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledCellRunAllocationEngine:
    """Runs the scheduled cell run allocation steps in order and keeps a trace of each."""

    steps: list[ScheduledCellRunAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledCellRunAllocation) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledCellRunAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_cell_run_allocation_engine(flags: Registry) -> ScheduledCellRunAllocationEngine:
    return ScheduledCellRunAllocationEngine(
        steps=[LabelScheduledCellRunAllocationAdjuster(factors={"east": 1.12}), FlaggedScheduledCellRunAllocationAdjuster(flags=flags, flag="scheduled-cell-run-allocation-strict", percent=8.7), PercentScheduledCellRunAllocationAdjuster(percent=18.7), RoundingScheduledCellRunAllocationAdjuster(step=0.05), CapScheduledCellRunAllocationAdjuster(cap=23279.0), TieredScheduledCellRunAllocationAdjuster(bounds=[5024.0, 9286.0], rates=[1.02, 0.86])],
        trace=[],
        floor=3.6,
        ceiling=22612.2,
    )


@dataclass
class ScheduledCellRunAllocationView:
    """How screens and exports show a scheduled cell run allocation."""

    code: str
    label: str
    description: str
    margin_text: str
    starts_at: str
    weight_text: str
    status_label: str


def to_scheduled_cell_run_allocation_view(item: ScheduledCellRunAllocation) -> ScheduledCellRunAllocationView:
    return ScheduledCellRunAllocationView(
        code=item.code,
        label=item.label,
        description=item.description,
        margin_text=format(item.margin, ".2f"),
        starts_at=str(item.starts_at),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cell_run_allocation_views(
    items: list[ScheduledCellRunAllocation],
) -> list[ScheduledCellRunAllocationView]:
    views: list[ScheduledCellRunAllocationView] = []
    for item in items:
        views.append(to_scheduled_cell_run_allocation_view(item))
    return views


def sum_scheduled_cell_run_allocation_view(view: ScheduledCellRunAllocationView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_starts_at = int(view.starts_at)
    parsed_weight = float(view.weight_text)
    return parsed_margin + float(parsed_starts_at) + parsed_weight


@dataclass
class ScheduledCellRunAllocationDesk:
    """Moves scheduled cell run allocations through their life cycle and keeps a journal of what it did."""

    store: ScheduledCellRunAllocationStore
    validator: ScheduledCellRunAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledCellRunAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cell run allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCellRunAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cell run allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCellRunAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cell run allocation {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_cell_run_allocation_desk(
    store: ScheduledCellRunAllocationStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledCellRunAllocationDesk:
    return ScheduledCellRunAllocationDesk(
        store=store,
        validator=default_scheduled_cell_run_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_cell_run_allocation_engine(flags),
    )


def scheduled_cell_run_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def scheduled_cell_run_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_scheduled_cell_run_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cell-run-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_cell_run_allocation(score: float) -> str:
    """Names the band a scheduled cell run allocation score falls in."""
    if score < 2.9:
        return "critical"
    if score < 48.8:
        return "high"
    if score < 68.3:
        return "minimal"
    return "watch"


def summarize_export_forecasts_for_allocation(items: list[ExportForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_scheduled_cell_run_allocations_from_forecast(
    items: list[ExportForecast],
) -> list[ScheduledCellRunAllocation]:
    out: list[ScheduledCellRunAllocation] = []
    for item in items:
        derived = new_scheduled_cell_run_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_scheduled_cell_run_allocation(item: ScheduledCellRunAllocation) -> str:
    return classify_seasonal_export_segment(item.adjusted_total())
