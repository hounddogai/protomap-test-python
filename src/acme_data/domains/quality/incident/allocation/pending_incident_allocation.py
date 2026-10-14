"""Pending incident allocations: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingIncidentAllocationStatus(StrEnum):
    """Where a pending incident allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingIncidentAllocation:
    """A pending incident allocation as the incident team keeps it."""

    code: str
    label: str
    margin: float
    owner_id: str
    amount: float
    status: PendingIncidentAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIncidentAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingIncidentAllocationStatus) -> bool:
        match self.status:
            case PendingIncidentAllocationStatus.NEW:
                return next_ == PendingIncidentAllocationStatus.RUNNING or next_ == PendingIncidentAllocationStatus.DONE
            case PendingIncidentAllocationStatus.QUEUED:
                return next_ == PendingIncidentAllocationStatus.RUNNING or next_ == PendingIncidentAllocationStatus.FAILED
            case PendingIncidentAllocationStatus.RUNNING:
                match next_:
                    case PendingIncidentAllocationStatus.DONE:
                        return True
                return False
            case PendingIncidentAllocationStatus.DONE:
                match next_:
                    case PendingIncidentAllocationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingIncidentAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending incident allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(self.margin - self.amount, 2)

    def copy(self) -> PendingIncidentAllocation:
        return PendingIncidentAllocation(
            code=self.code,
            label=self.label,
            margin=self.margin,
            owner_id=self.owner_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_incident_allocation(code: str, label: str) -> PendingIncidentAllocation:
    """Starts a pending incident allocation in status new."""
    return PendingIncidentAllocation(
        code=code,
        label=label,
        margin=0.0,
        owner_id="",
        amount=0.0,
        status=PendingIncidentAllocationStatus.NEW,
    )


class PendingIncidentAllocationRule(Protocol):
    """A rule a pending incident allocation must pass. Check returns its problems, or none."""

    def check(self, item: PendingIncidentAllocation) -> list[str]: ...


@dataclass
class PendingIncidentAllocationRequiredCodeRule:
    message: str

    def check(self, item: PendingIncidentAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentAllocationRequiredLabelRule:
    message: str

    def check(self, item: PendingIncidentAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentAllocationCodeLengthRule:
    max_length: int

    def check(self, item: PendingIncidentAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingIncidentAllocationOwnerIdLengthRule:
    max_length: int

    def check(self, item: PendingIncidentAllocation) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingIncidentAllocationMarginRangeRule:
    min: float
    max: float

    def check(self, item: PendingIncidentAllocation) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingIncidentAllocationValidator:
    """Runs every rule of a pending incident allocation."""

    rules: list[PendingIncidentAllocationRule]

    def validate(self, item: PendingIncidentAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingIncidentAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingIncidentAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_incident_allocation_validator() -> PendingIncidentAllocationValidator:
    return PendingIncidentAllocationValidator(
        rules=[PendingIncidentAllocationRequiredCodeRule(message="pending incident allocation needs this field"), PendingIncidentAllocationRequiredLabelRule(message="pending incident allocation needs this field"), PendingIncidentAllocationCodeLengthRule(max_length=86400), PendingIncidentAllocationOwnerIdLengthRule(max_length=3600), PendingIncidentAllocationMarginRangeRule(min=6.6, max=4882.8)],
    )


class PendingIncidentAllocationStore(Protocol):
    """Keeps pending incident allocations by code."""

    def find(self, code: str) -> PendingIncidentAllocation | None: ...

    def save(self, item: PendingIncidentAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingIncidentAllocation]: ...


@dataclass
class MemoryPendingIncidentAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingIncidentAllocation]
    order: list[str]

    def find(self, code: str) -> PendingIncidentAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingIncidentAllocation) -> None:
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

    def list(self) -> list[PendingIncidentAllocation]:
        out: list[PendingIncidentAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_incident_allocation_store() -> PendingIncidentAllocationStore:
    return MemoryPendingIncidentAllocationStore(items={}, order=[])


@dataclass
class CachedPendingIncidentAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingIncidentAllocationStore
    entries: dict[str, PendingIncidentAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingIncidentAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingIncidentAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingIncidentAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingIncidentAllocation]:
        return self.inner.list()


def new_cached_pending_incident_allocation_store(
    inner: MemoryPendingIncidentAllocationStore,
    ttl: int,
    clock: Clock,
) -> PendingIncidentAllocationStore:
    return CachedPendingIncidentAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingIncidentAllocationQuery:
    """Selects pending incident allocations. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingIncidentAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingIncidentAllocation]) -> list[PendingIncidentAllocation]:
        matched: list[PendingIncidentAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_incident_allocations(
    store: PendingIncidentAllocationStore,
    query: PendingIncidentAllocationQuery,
) -> list[PendingIncidentAllocation]:
    return query.apply(store.list())


class PendingIncidentAllocationStep(Protocol):
    """One step of the pending incident allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingIncidentAllocation, value: float) -> float: ...


@dataclass
class RoundingPendingIncidentAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingIncidentAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingIncidentAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingIncidentAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingIncidentAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingIncidentAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingIncidentAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingIncidentAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingIncidentAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingIncidentAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingIncidentAllocationEngine:
    """Runs the pending incident allocation steps in order and keeps a trace of each."""

    steps: list[PendingIncidentAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingIncidentAllocation) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[PendingIncidentAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_incident_allocation_engine() -> PendingIncidentAllocationEngine:
    return PendingIncidentAllocationEngine(
        steps=[RoundingPendingIncidentAllocationAdjuster(step=0.1), CapPendingIncidentAllocationAdjuster(cap=39048.0), TieredPendingIncidentAllocationAdjuster(bounds=[2501.0, 3230.0, 5889.0, 7929.0], rates=[0.9, 0.81, 1.12, 0.86]), PercentPendingIncidentAllocationAdjuster(percent=-22.8), MinimumPendingIncidentAllocationAdjuster(minimum=3.8)],
        trace=[],
        floor=1.2,
        ceiling=38664.4,
    )


@dataclass
class PendingIncidentAllocationView:
    """How screens and exports show a pending incident allocation."""

    code: str
    label: str
    margin_text: str
    owner_id_text: str
    amount_text: str
    status_label: str


def to_pending_incident_allocation_view(item: PendingIncidentAllocation) -> PendingIncidentAllocationView:
    return PendingIncidentAllocationView(
        code=item.code,
        label=item.label,
        margin_text=format(item.margin, ".2f"),
        owner_id_text=item.owner_id,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_incident_allocation_views(
    items: list[PendingIncidentAllocation],
) -> list[PendingIncidentAllocationView]:
    views: list[PendingIncidentAllocationView] = []
    for item in items:
        views.append(to_pending_incident_allocation_view(item))
    return views


def sum_pending_incident_allocation_view(view: PendingIncidentAllocationView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_amount = float(view.amount_text)
    return parsed_margin + parsed_amount


@dataclass
class PendingIncidentAllocationReport:
    """Totals of pending incident allocations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_pending_incident_allocation_report(
    title: str,
    items: list[PendingIncidentAllocation],
    clock: Clock,
) -> PendingIncidentAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingIncidentAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingIncidentAllocationWorkflow:
    """Moves pending incident allocations through their life cycle and keeps a journal of what it did."""

    store: PendingIncidentAllocationStore
    validator: PendingIncidentAllocationValidator
    clock: Clock
    journal: list[str]
    engine: PendingIncidentAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingIncidentAllocationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingIncidentAllocationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident allocation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_pending_incident_allocation_workflow(
    store: PendingIncidentAllocationStore,
    clock: Clock,
) -> PendingIncidentAllocationWorkflow:
    return PendingIncidentAllocationWorkflow(
        store=store,
        validator=default_pending_incident_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_incident_allocation_engine(),
    )


def normalize_pending_incident_allocation_code(code: str) -> str:
    """Puts a pending incident allocation code in its canonical PIA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PIA-"):
        return clean
    return f"PIA-{clean.replace(' ', '-')}"


def classify_pending_incident_allocation(score: float) -> str:
    """Names the band a pending incident allocation score falls in."""
    if score < 14.6:
        return "critical"
    if score < 66.8:
        return "low"
    if score < 98.3:
        return "minimal"
    return "medium"


def pending_incident_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93760.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93760.0:
            break
        spent += amount
        accepted += 1
    return accepted
