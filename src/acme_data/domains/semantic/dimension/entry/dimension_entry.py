"""Dimension entries: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_plan.fallback_dimension_bundle import (
    normalize_fallback_dimension_bundle_code,
)
from acme_data.domains.semantic.dimension.dimension_plan.lenient_dimension_group import LenientDimensionGroup
from acme_data.domains.semantic.query_plan.batched_plan_forecast.capped_query_plan_budget import (
    normalize_capped_query_plan_budget_code,
)
from acme_data.domains.semantic.query_plan.batched_plan_forecast.tiered_query_plan_forecast import (
    TieredQueryPlanForecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DimensionEntryStatus(StrEnum):
    """Where a dimension entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionEntry:
    """One dimension entry, with what the planners need to act on it."""

    code: str
    title: str
    freshness_hours: int
    category: str
    null_ratio: float
    starts_at: int
    minimum: float
    status: DimensionEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionEntryStatus) -> bool:
        match self.status:
            case DimensionEntryStatus.PLANNED:
                return next_ == DimensionEntryStatus.IN_PROGRESS or next_ == DimensionEntryStatus.COMPLETED
            case DimensionEntryStatus.SCHEDULED:
                match next_:
                    case DimensionEntryStatus.IN_PROGRESS | DimensionEntryStatus.CANCELLED:
                        return True
                return False
            case DimensionEntryStatus.IN_PROGRESS:
                match next_:
                    case DimensionEntryStatus.COMPLETED | DimensionEntryStatus.CANCELLED:
                        return True
                return False
            case DimensionEntryStatus.COMPLETED:
                match next_:
                    case DimensionEntryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_exposure(self) -> float:
        return round(self.null_ratio * self.minimum, 2)

    def copy(self) -> DimensionEntry:
        return DimensionEntry(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            category=self.category,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_dimension_entry(code: str, title: str) -> DimensionEntry:
    """Starts a dimension entry in status planned."""
    return DimensionEntry(
        code=code,
        title=title,
        freshness_hours=0,
        category="",
        null_ratio=0.0,
        starts_at=0,
        minimum=0.0,
        status=DimensionEntryStatus.PLANNED,
    )


class DimensionEntryRule(Protocol):
    """A rule a dimension entry must pass. Check returns its problems, or none."""

    def check(self, item: DimensionEntry) -> list[str]: ...


@dataclass
class DimensionEntryRequiredCategoryRule:
    message: str

    def check(self, item: DimensionEntry) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionEntryRequiredTitleRule:
    message: str

    def check(self, item: DimensionEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionEntryCodeLengthRule:
    max_length: int

    def check(self, item: DimensionEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionEntryValidator:
    """Runs every rule of a dimension entry."""

    rules: list[DimensionEntryRule]

    def validate(self, item: DimensionEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_entry_validator() -> DimensionEntryValidator:
    return DimensionEntryValidator(
        rules=[DimensionEntryRequiredCategoryRule(message="dimension entry needs an entry"), DimensionEntryRequiredTitleRule(message="dimension entry needs an entry"), DimensionEntryCodeLengthRule(max_length=86400)],
    )


class DimensionEntryStore(Protocol):
    """Keeps dimension entries by code."""

    def find(self, code: str) -> DimensionEntry | None: ...

    def save(self, item: DimensionEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionEntry]: ...


@dataclass
class MemoryDimensionEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionEntry]
    order: list[str]

    def find(self, code: str) -> DimensionEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionEntry) -> None:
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

    def list(self) -> list[DimensionEntry]:
        out: list[DimensionEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_entry_store() -> DimensionEntryStore:
    return MemoryDimensionEntryStore(items={}, order=[])


@dataclass
class CachedDimensionEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionEntryStore
    entries: dict[str, DimensionEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionEntry]:
        return self.inner.list()


def new_cached_dimension_entry_store(
    inner: MemoryDimensionEntryStore,
    ttl: int,
    clock: Clock,
) -> DimensionEntryStore:
    return CachedDimensionEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionEntryQuery:
    """Selects dimension entries. Empty fields match all."""

    category: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionEntry) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionEntry]) -> list[DimensionEntry]:
        matched: list[DimensionEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_entries(store: DimensionEntryStore, query: DimensionEntryQuery) -> list[DimensionEntry]:
    return query.apply(store.list())


class DimensionEntryStep(Protocol):
    """One step of the dimension entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionEntry, value: float) -> float: ...


@dataclass
class TieredDimensionEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDimensionEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDimensionEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DimensionEntryEngine:
    """Runs the dimension entry steps in order and keeps a trace of each."""

    steps: list[DimensionEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DimensionEntry) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dimension_entry_engine(flags: Registry) -> DimensionEntryEngine:
    return DimensionEntryEngine(
        steps=[TieredDimensionEntryAdjuster(bounds=[1559.0, 1857.0], rates=[0.83, 1.12]), FlaggedDimensionEntryAdjuster(flags=flags, flag="dimension-entry-seasonal", percent=-7.1), MinimumDimensionEntryAdjuster(minimum=16.2)],
        trace=[],
        floor=4.0,
        ceiling=67703.1,
    )


@dataclass
class DimensionEntryView:
    """How screens and exports show a dimension entry."""

    code: str
    title: str
    freshness_hours: str
    category: str
    null_ratio: str
    starts_at: str
    minimum_text: str
    status_label: str


def to_dimension_entry_view(item: DimensionEntry) -> DimensionEntryView:
    return DimensionEntryView(
        code=item.code,
        title=truncate(item.title, 120),
        freshness_hours=str(item.freshness_hours),
        category=item.category,
        null_ratio=format(item.null_ratio, ".2f"),
        starts_at=str(item.starts_at),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_entry_views(items: list[DimensionEntry]) -> list[DimensionEntryView]:
    views: list[DimensionEntryView] = []
    for item in items:
        views.append(to_dimension_entry_view(item))
    return views


def sum_dimension_entry_view(view: DimensionEntryView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_null_ratio = float(view.null_ratio)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_freshness_hours) + parsed_null_ratio + float(parsed_starts_at)


@dataclass
class DimensionEntryService:
    """Moves dimension entries through their life cycle and keeps a journal of what it did."""

    store: DimensionEntryStore
    validator: DimensionEntryValidator
    clock: Clock
    journal: list[str]
    engine: DimensionEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionEntryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionEntryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension entry {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_dimension_entry_service(store: DimensionEntryStore, clock: Clock, flags: Registry) -> DimensionEntryService:
    return DimensionEntryService(
        store=store,
        validator=default_dimension_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_entry_engine(flags),
    )


def probe_dimension_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def dimension_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_dimension_entry(score: float) -> str:
    """Names the band a dimension entry score falls in."""
    if score < 50.2:
        return "medium"
    if score < 81.3:
        return "minimal"
    return "critical"


def summarize_tiered_query_plan_forecasts_for_entry(items: list[TieredQueryPlanForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_dimension_entries_from_forecast(items: list[TieredQueryPlanForecast]) -> list[DimensionEntry]:
    out: list[DimensionEntry] = []
    for item in items:
        derived = new_dimension_entry(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_dimension_entry(item: DimensionEntry) -> str:
    return normalize_capped_query_plan_budget_code(item.code)


def summarize_lenient_dimension_groups_for_entry(items: list[LenientDimensionGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_dimension_entries_from_group(items: list[LenientDimensionGroup]) -> list[DimensionEntry]:
    out: list[DimensionEntry] = []
    for item in items:
        derived = new_dimension_entry(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_dimension_entry(item: DimensionEntry) -> str:
    return normalize_fallback_dimension_bundle_code(item.code)
