"""Dimension baselines: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.batched_measure_budget.primary_measure_checkpoint import (
    normalize_primary_measure_checkpoint_code,
)
from acme_data.domains.semantic.measure.batched_measure_budget.regional_measure_budget import RegionalMeasureBudget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionBaselineStatus(StrEnum):
    """Where a dimension baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DimensionBaseline:
    """A dimension baseline as the dimension team keeps it."""

    code: str
    title: str
    active: bool
    budget: float
    sequence: int
    capacity: int
    quantity: int
    external_ref: str
    status: DimensionBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DimensionBaselineStatus) -> bool:
        match self.status:
            case DimensionBaselineStatus.PROPOSED:
                match next_:
                    case DimensionBaselineStatus.WITHDRAWN:
                        return True
                return False
            case DimensionBaselineStatus.APPROVED:
                match next_:
                    case DimensionBaselineStatus.WITHDRAWN:
                        return True
                return False
            case DimensionBaselineStatus.REJECTED:
                match next_:
                    case DimensionBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(self.budget - float(self.sequence), 2)

    def copy(self) -> DimensionBaseline:
        return DimensionBaseline(
            code=self.code,
            title=self.title,
            active=self.active,
            budget=self.budget,
            sequence=self.sequence,
            capacity=self.capacity,
            quantity=self.quantity,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dimension_baseline(code: str, title: str) -> DimensionBaseline:
    """Starts a dimension baseline in status proposed."""
    return DimensionBaseline(
        code=code,
        title=title,
        active=False,
        budget=0.0,
        sequence=0,
        capacity=0,
        quantity=0,
        external_ref="",
        status=DimensionBaselineStatus.PROPOSED,
    )


class DimensionBaselineRule(Protocol):
    """A rule a dimension baseline must pass. Check returns its problems, or none."""

    def check(self, item: DimensionBaseline) -> list[str]: ...


@dataclass
class DimensionBaselineCodePrefixRule:
    prefix: str

    def check(self, item: DimensionBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionBaselineSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DimensionBaseline) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DimensionBaselineTitleLengthRule:
    max_length: int

    def check(self, item: DimensionBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionBaselineValidator:
    """Runs every rule of a dimension baseline."""

    rules: list[DimensionBaselineRule]

    def validate(self, item: DimensionBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_baseline_validator() -> DimensionBaselineValidator:
    return DimensionBaselineValidator(
        rules=[DimensionBaselineCodePrefixRule(prefix="OPS"), DimensionBaselineSequenceRangeRule(min=120, max=1000), DimensionBaselineTitleLengthRule(max_length=255)],
    )


class DimensionBaselineStore(Protocol):
    """Keeps dimension baselines by code."""

    def find(self, code: str) -> DimensionBaseline | None: ...

    def save(self, item: DimensionBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionBaseline]: ...


@dataclass
class MemoryDimensionBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionBaseline]
    order: list[str]

    def find(self, code: str) -> DimensionBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionBaseline) -> None:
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

    def list(self) -> list[DimensionBaseline]:
        out: list[DimensionBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_baseline_store() -> DimensionBaselineStore:
    return MemoryDimensionBaselineStore(items={}, order=[])


@dataclass
class CachedDimensionBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionBaselineStore
    entries: dict[str, DimensionBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionBaseline]:
        return self.inner.list()


def new_cached_dimension_baseline_store(
    inner: MemoryDimensionBaselineStore,
    ttl: int,
    clock: Clock,
) -> DimensionBaselineStore:
    return CachedDimensionBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionBaselineQuery:
    """Selects dimension baselines. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionBaseline]) -> list[DimensionBaseline]:
        matched: list[DimensionBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_baselines(
    store: DimensionBaselineStore,
    query: DimensionBaselineQuery,
) -> list[DimensionBaseline]:
    return query.apply(store.list())


class DimensionBaselineModifier(Protocol):
    """One step of the dimension baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionBaseline, value: float) -> float: ...


@dataclass
class RoundingDimensionBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDimensionBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDimensionBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DimensionBaselineEngine:
    """Runs the dimension baseline steps in order and keeps a trace of each."""

    steps: list[DimensionBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DimensionBaseline) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dimension_baseline_engine(flags: Registry) -> DimensionBaselineEngine:
    return DimensionBaselineEngine(
        steps=[RoundingDimensionBaselineAdjuster(step=1.0), FlaggedDimensionBaselineAdjuster(flags=flags, flag="dimension-baseline-strict", percent=-3.6), TieredDimensionBaselineAdjuster(bounds=[5570.0, 7746.0], rates=[0.9, 1.05])],
        trace=[],
        floor=1.6,
        ceiling=36551.4,
    )


@dataclass
class DimensionBaselineView:
    """How screens and exports show a dimension baseline."""

    code_text: str
    title: str
    active_text: str
    budget: str
    sequence_text: str
    capacity_text: str
    quantity_text: str
    external_ref: str
    status_label: str


def to_dimension_baseline_view(item: DimensionBaseline) -> DimensionBaselineView:
    return DimensionBaselineView(
        code_text=item.code,
        title=item.title,
        active_text=f"{item.active}",
        budget=format(item.budget, ".2f"),
        sequence_text=str(item.sequence),
        capacity_text=str(item.capacity),
        quantity_text=str(item.quantity),
        external_ref=truncate(item.external_ref, 64),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_baseline_views(items: list[DimensionBaseline]) -> list[DimensionBaselineView]:
    views: list[DimensionBaselineView] = []
    for item in items:
        views.append(to_dimension_baseline_view(item))
    return views


def sum_dimension_baseline_view(view: DimensionBaselineView) -> float:
    parsed_budget = float(view.budget)
    parsed_sequence = int(view.sequence_text)
    parsed_capacity = int(view.capacity_text)
    return parsed_budget + float(parsed_sequence) + float(parsed_capacity)


@dataclass
class DimensionBaselineReport:
    """Totals of dimension baselines by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_dimension_baseline_report(
    title: str,
    items: list[DimensionBaseline],
    clock: Clock,
) -> DimensionBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return DimensionBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionBaselineService:
    """Moves dimension baselines through their life cycle and keeps a journal of what it did."""

    store: DimensionBaselineStore
    validator: DimensionBaselineValidator
    clock: Clock
    journal: list[str]
    engine: DimensionBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionBaselineStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionBaselineStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_dimension_baseline_service(
    store: DimensionBaselineStore,
    clock: Clock,
    flags: Registry,
) -> DimensionBaselineService:
    return DimensionBaselineService(
        store=store,
        validator=default_dimension_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_baseline_engine(flags),
    )


def dimension_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_dimension_baseline(score: float) -> str:
    """Names the band a dimension baseline score falls in."""
    if score < 14.5:
        return "critical"
    if score < 38.6:
        return "ok"
    if score < 84.9:
        return "low"
    return "high"


def dimension_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_dimension_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_measure_budgets_for_baseline(items: list[RegionalMeasureBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_dimension_baselines_from_budget(items: list[RegionalMeasureBudget]) -> list[DimensionBaseline]:
    out: list[DimensionBaseline] = []
    for item in items:
        derived = new_dimension_baseline(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_dimension_baseline(item: DimensionBaseline) -> str:
    return normalize_primary_measure_checkpoint_code(item.code)
