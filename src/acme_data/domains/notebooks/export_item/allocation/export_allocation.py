"""Export allocations: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.window.snapshot_mapping import (
    SnapshotMapping,
    normalize_snapshot_mapping_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportAllocationStatus(StrEnum):
    """Where a export allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExportAllocation:
    """The record of a export allocation and its current status."""

    code: str
    label: str
    cost: float
    owner_team: str
    row_count: int
    rate: float
    status: ExportAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExportAllocationStatus) -> bool:
        match self.status:
            case ExportAllocationStatus.CREATED:
                match next_:
                    case ExportAllocationStatus.VALIDATED | ExportAllocationStatus.RETIRED:
                        return True
                return False
            case ExportAllocationStatus.VALIDATED:
                return next_ == ExportAllocationStatus.PUBLISHED or next_ == ExportAllocationStatus.RETIRED
            case ExportAllocationStatus.PUBLISHED:
                match next_:
                    case ExportAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'export allocation'} {self.code}"

    def effective_load(self) -> float:
        return round(self.rate * float(self.row_count), 2)

    def copy(self) -> ExportAllocation:
        return ExportAllocation(
            code=self.code,
            label=self.label,
            cost=self.cost,
            owner_team=self.owner_team,
            row_count=self.row_count,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_export_allocation(code: str, label: str) -> ExportAllocation:
    """Starts a export allocation in status created."""
    return ExportAllocation(
        code=code,
        label=label,
        cost=0.0,
        owner_team="",
        row_count=0,
        rate=0.0,
        status=ExportAllocationStatus.CREATED,
    )


class ExportAllocationRule(Protocol):
    """A rule a export allocation must pass. Check returns its problems, or none."""

    def check(self, item: ExportAllocation) -> list[str]: ...


@dataclass
class ExportAllocationAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: ExportAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is expired"]
        return []


@dataclass
class ExportAllocationRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ExportAllocation) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ExportAllocationRequiredCodeRule:
    message: str

    def check(self, item: ExportAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportAllocationValidator:
    """Runs every rule of a export allocation."""

    rules: list[ExportAllocationRule]

    def validate(self, item: ExportAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_allocation_validator() -> ExportAllocationValidator:
    return ExportAllocationValidator(
        rules=[ExportAllocationAllowedOwnerTeamRule(allowed=[]), ExportAllocationRowCountRangeRule(min=255, max=86400), ExportAllocationRequiredCodeRule(message="export allocation needs this field")],
    )


class ExportAllocationStore(Protocol):
    """Keeps export allocations by code."""

    def find(self, code: str) -> ExportAllocation | None: ...

    def save(self, item: ExportAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportAllocation]: ...


@dataclass
class MemoryExportAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportAllocation]
    order: list[str]

    def find(self, code: str) -> ExportAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportAllocation) -> None:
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

    def list(self) -> list[ExportAllocation]:
        out: list[ExportAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_allocation_store() -> ExportAllocationStore:
    return MemoryExportAllocationStore(items={}, order=[])


@dataclass
class CachedExportAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportAllocationStore
    entries: dict[str, ExportAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportAllocation]:
        return self.inner.list()


def new_cached_export_allocation_store(
    inner: MemoryExportAllocationStore,
    ttl: int,
    clock: Clock,
) -> ExportAllocationStore:
    return CachedExportAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportAllocationQuery:
    """Selects export allocations. Empty fields match all."""

    owner_team: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportAllocation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportAllocation]) -> list[ExportAllocation]:
        matched: list[ExportAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_allocations(store: ExportAllocationStore, query: ExportAllocationQuery) -> list[ExportAllocation]:
    return query.apply(store.list())


class ExportAllocationAdjuster(Protocol):
    """One step of the export allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportAllocation, value: float) -> float: ...


@dataclass
class RoundingExportAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamExportAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ExportAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentExportAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExportAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExportAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExportAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportAllocationEngine:
    """Runs the export allocation steps in order and keeps a trace of each."""

    steps: list[ExportAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExportAllocation) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ExportAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_export_allocation_engine(flags: Registry) -> ExportAllocationEngine:
    return ExportAllocationEngine(
        steps=[RoundingExportAllocationAdjuster(step=0.05), OwnerTeamExportAllocationAdjuster(factors={"south": 1.01, "north": 1.3, "central": 1.08}), PercentExportAllocationAdjuster(percent=-24.3), CapExportAllocationAdjuster(cap=38009.0), TieredExportAllocationAdjuster(bounds=[7086.0, 8536.0], rates=[0.95, 0.81]), FlaggedExportAllocationAdjuster(flags=flags, flag="export-allocation-scheduled", percent=-9.5)],
        trace=[],
        floor=3.1,
        ceiling=96456.1,
    )


@dataclass
class ExportAllocationView:
    """How screens and exports show a export allocation."""

    code_text: str
    label_text: str
    cost: str
    owner_team: str
    row_count: str
    rate: str
    status_label: str


def to_export_allocation_view(item: ExportAllocation) -> ExportAllocationView:
    return ExportAllocationView(
        code_text=item.code,
        label_text=item.label,
        cost=format(item.cost, ".2f"),
        owner_team=item.owner_team,
        row_count=str(item.row_count),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_allocation_views(items: list[ExportAllocation]) -> list[ExportAllocationView]:
    views: list[ExportAllocationView] = []
    for item in items:
        views.append(to_export_allocation_view(item))
    return views


def sum_export_allocation_view(view: ExportAllocationView) -> float:
    parsed_cost = float(view.cost)
    parsed_row_count = int(view.row_count)
    parsed_rate = float(view.rate)
    return parsed_cost + float(parsed_row_count) + parsed_rate


@dataclass
class ExportAllocationReport:
    """Totals of export allocations by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_export_allocation_report(
    title: str,
    items: list[ExportAllocation],
    clock: Clock,
) -> ExportAllocationReport:
    groups: dict[str, list[ExportAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExportAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ExportAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportAllocationWorkflow:
    """Moves export allocations through their life cycle and keeps a journal of what it did."""

    store: ExportAllocationStore
    validator: ExportAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ExportAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportAllocationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportAllocationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export allocation {code} not found")
        result = self.engine.price(item)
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


def new_export_allocation_workflow(
    store: ExportAllocationStore,
    clock: Clock,
    flags: Registry,
) -> ExportAllocationWorkflow:
    return ExportAllocationWorkflow(
        store=store,
        validator=default_export_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_export_allocation_engine(flags),
    )


def export_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1567.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1567.0:
            break
        spent += amount
        accepted += 1
    return accepted


def export_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def export_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def export_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_snapshot_mappings_for_allocation(items: list[SnapshotMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_export_allocations_from_mapping(items: list[SnapshotMapping]) -> list[ExportAllocation]:
    out: list[ExportAllocation] = []
    for item in items:
        derived = new_export_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_export_allocation(item: ExportAllocation) -> str:
    return normalize_snapshot_mapping_code(item.code)
