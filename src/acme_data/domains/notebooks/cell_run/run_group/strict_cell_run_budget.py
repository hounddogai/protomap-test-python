"""Strict cell run budgets: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.record_item.legacy_schedule_record import (
    LegacyScheduleRecord,
    legacy_schedule_record_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictCellRunBudgetStatus(StrEnum):
    """Where a strict cell run budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictCellRunBudget:
    """One strict cell run budget, with what the planners need to act on it."""

    code: str
    title: str
    sequence: int
    weight: float
    created_at: int
    partition: str
    expires_at: int
    floor_value: float
    ends_at: int
    status: StrictCellRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCellRunBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictCellRunBudgetStatus) -> bool:
        match self.status:
            case StrictCellRunBudgetStatus.PROPOSED:
                match next_:
                    case StrictCellRunBudgetStatus.WITHDRAWN:
                        return True
                return False
            case StrictCellRunBudgetStatus.APPROVED:
                return next_ == StrictCellRunBudgetStatus.WITHDRAWN
            case StrictCellRunBudgetStatus.REJECTED:
                match next_:
                    case StrictCellRunBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCellRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cell run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(self.floor_value + self.weight, 2)

    def copy(self) -> StrictCellRunBudget:
        return StrictCellRunBudget(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            weight=self.weight,
            created_at=self.created_at,
            partition=self.partition,
            expires_at=self.expires_at,
            floor_value=self.floor_value,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_cell_run_budget(code: str, title: str) -> StrictCellRunBudget:
    """Starts a strict cell run budget in status proposed."""
    return StrictCellRunBudget(
        code=code,
        title=title,
        sequence=0,
        weight=0.0,
        created_at=0,
        partition="",
        expires_at=0,
        floor_value=0.0,
        ends_at=0,
        status=StrictCellRunBudgetStatus.PROPOSED,
    )


class StrictCellRunBudgetRule(Protocol):
    """A rule a strict cell run budget must pass. Check returns its problems, or none."""

    def check(self, item: StrictCellRunBudget) -> list[str]: ...


@dataclass
class StrictCellRunBudgetPartitionLengthRule:
    max_length: int

    def check(self, item: StrictCellRunBudget) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCellRunBudgetWeightRangeRule:
    min: float
    max: float

    def check(self, item: StrictCellRunBudget) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictCellRunBudgetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: StrictCellRunBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class StrictCellRunBudgetRequiredTitleRule:
    message: str

    def check(self, item: StrictCellRunBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCellRunBudgetValidator:
    """Runs every rule of a strict cell run budget."""

    rules: list[StrictCellRunBudgetRule]

    def validate(self, item: StrictCellRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCellRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCellRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_cell_run_budget_validator() -> StrictCellRunBudgetValidator:
    return StrictCellRunBudgetValidator(
        rules=[StrictCellRunBudgetPartitionLengthRule(max_length=1000), StrictCellRunBudgetWeightRangeRule(min=8.1, max=4714.9), StrictCellRunBudgetAllowedTitleRule(allowed=["strict", "regional", "scheduled"]), StrictCellRunBudgetRequiredTitleRule(message="strict cell run budget needs an entry")],
    )


class StrictCellRunBudgetStore(Protocol):
    """Keeps strict cell run budgets by code."""

    def find(self, code: str) -> StrictCellRunBudget | None: ...

    def save(self, item: StrictCellRunBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCellRunBudget]: ...


@dataclass
class MemoryStrictCellRunBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCellRunBudget]
    order: list[str]

    def find(self, code: str) -> StrictCellRunBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCellRunBudget) -> None:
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

    def list(self) -> list[StrictCellRunBudget]:
        out: list[StrictCellRunBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cell_run_budget_store() -> StrictCellRunBudgetStore:
    return MemoryStrictCellRunBudgetStore(items={}, order=[])


@dataclass
class CachedStrictCellRunBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCellRunBudgetStore
    entries: dict[str, StrictCellRunBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCellRunBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCellRunBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCellRunBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCellRunBudget]:
        return self.inner.list()


def new_cached_strict_cell_run_budget_store(
    inner: MemoryStrictCellRunBudgetStore,
    ttl: int,
    clock: Clock,
) -> StrictCellRunBudgetStore:
    return CachedStrictCellRunBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCellRunBudgetQuery:
    """Selects strict cell run budgets. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCellRunBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCellRunBudget]) -> list[StrictCellRunBudget]:
        matched: list[StrictCellRunBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cell_run_budgets(
    store: StrictCellRunBudgetStore,
    query: StrictCellRunBudgetQuery,
) -> list[StrictCellRunBudget]:
    return query.apply(store.list())


class StrictCellRunBudgetStep(Protocol):
    """One step of the strict cell run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictCellRunBudget, value: float) -> float: ...


@dataclass
class StrictCellRunBudgetFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: StrictCellRunBudget, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class TieredStrictCellRunBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictCellRunBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictCellRunBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictCellRunBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictCellRunBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictCellRunBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictCellRunBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictCellRunBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStrictCellRunBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictCellRunBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictCellRunBudgetEngine:
    """Runs the strict cell run budget steps in order and keeps a trace of each."""

    steps: list[StrictCellRunBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictCellRunBudget) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictCellRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_cell_run_budget_engine(flags: Registry) -> StrictCellRunBudgetEngine:
    return StrictCellRunBudgetEngine(
        steps=[StrictCellRunBudgetFloorValueOffsetAdjuster(weight=1.54), TieredStrictCellRunBudgetAdjuster(bounds=[222.0, 257.0, 4466.0, 5391.0], rates=[1.18, 1.13, 1.1, 1.19]), MinimumStrictCellRunBudgetAdjuster(minimum=13.2), PercentStrictCellRunBudgetAdjuster(percent=18.1), CapStrictCellRunBudgetAdjuster(cap=34109.0), FlaggedStrictCellRunBudgetAdjuster(flags=flags, flag="strict-cell-run-budget-manual", percent=8.3)],
        trace=[],
        floor=3.3,
        ceiling=49519.0,
    )


@dataclass
class StrictCellRunBudgetView:
    """How screens and exports show a strict cell run budget."""

    code: str
    title: str
    sequence_text: str
    weight: str
    created_at_text: str
    partition: str
    expires_at_text: str
    floor_value: str
    ends_at: str
    status_label: str


def to_strict_cell_run_budget_view(item: StrictCellRunBudget) -> StrictCellRunBudgetView:
    return StrictCellRunBudgetView(
        code=item.code,
        title=item.title,
        sequence_text=str(item.sequence),
        weight=format(item.weight, ".2f"),
        created_at_text=str(item.created_at),
        partition=item.partition,
        expires_at_text=str(item.expires_at),
        floor_value=format(item.floor_value, ".2f"),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_strict_cell_run_budget_views(items: list[StrictCellRunBudget]) -> list[StrictCellRunBudgetView]:
    views: list[StrictCellRunBudgetView] = []
    for item in items:
        views.append(to_strict_cell_run_budget_view(item))
    return views


def sum_strict_cell_run_budget_view(view: StrictCellRunBudgetView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_weight = float(view.weight)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_sequence) + parsed_weight + float(parsed_created_at)


@dataclass
class StrictCellRunBudgetReport:
    """Totals of strict cell run budgets by title."""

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


def build_strict_cell_run_budget_report(
    title: str,
    items: list[StrictCellRunBudget],
    clock: Clock,
) -> StrictCellRunBudgetReport:
    groups: dict[str, list[StrictCellRunBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictCellRunBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return StrictCellRunBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_cell_run_budget_code(code: str) -> str:
    """Puts a strict cell run budget code in its canonical SCRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRB-"):
        return clean
    return f"SCRB-{clean.replace(' ', '-')}"


def strict_cell_run_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12537.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12537.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_strict_cell_run_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_schedule_records_for_budget(items: list[LegacyScheduleRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_strict_cell_run_budgets_from_record(items: list[LegacyScheduleRecord]) -> list[StrictCellRunBudget]:
    out: list[StrictCellRunBudget] = []
    for item in items:
        derived = new_strict_cell_run_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_strict_cell_run_budget(item: StrictCellRunBudget) -> float:
    return legacy_schedule_record_weight(5, True)
