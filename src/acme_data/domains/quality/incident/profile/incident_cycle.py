"""Incident cycles: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.allocation.global_quarantine_allocation import GlobalQuarantineAllocation
from acme_data.domains.quality.quarantine.allocation.quarantine_allocation import quarantine_allocation_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentCycleStatus(StrEnum):
    """Where a incident cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IncidentCycle:
    """A incident cycle as the incident team keeps it."""

    code: str
    label: str
    budget: float
    description: str
    visible: bool
    title: str
    amount: float
    status: IncidentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentCycleStatus) -> bool:
        match self.status:
            case IncidentCycleStatus.REQUESTED:
                match next_:
                    case IncidentCycleStatus.GRANTED:
                        return True
                return False
            case IncidentCycleStatus.GRANTED:
                match next_:
                    case IncidentCycleStatus.REVOKED:
                        return True
                return False
            case IncidentCycleStatus.REVOKED:
                return next_ == IncidentCycleStatus.EXPIRED
        return False

    def move_to(self, next_: IncidentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'incident cycle'} {self.code}"

    def effective_load(self) -> float:
        return round(self.budget * self.amount, 2)

    def copy(self) -> IncidentCycle:
        return IncidentCycle(
            code=self.code,
            label=self.label,
            budget=self.budget,
            description=self.description,
            visible=self.visible,
            title=self.title,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_cycle(code: str, label: str) -> IncidentCycle:
    """Starts a incident cycle in status requested."""
    return IncidentCycle(
        code=code,
        label=label,
        budget=0.0,
        description="",
        visible=False,
        title="",
        amount=0.0,
        status=IncidentCycleStatus.REQUESTED,
    )


class IncidentCycleRule(Protocol):
    """A rule a incident cycle must pass. Check returns its problems, or none."""

    def check(self, item: IncidentCycle) -> list[str]: ...


@dataclass
class IncidentCycleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: IncidentCycle) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentCycleRequiredLabelRule:
    message: str

    def check(self, item: IncidentCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentCycleCodePrefixRule:
    prefix: str

    def check(self, item: IncidentCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentCycleAmountRangeRule:
    min: float
    max: float

    def check(self, item: IncidentCycle) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentCycleVisibleGuardRule:
    limit: float

    def check(self, item: IncidentCycle) -> list[str]:
        if item.visible and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while visible"]
        return []


@dataclass
class IncidentCycleValidator:
    """Runs every rule of a incident cycle."""

    rules: list[IncidentCycleRule]

    def validate(self, item: IncidentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_cycle_validator() -> IncidentCycleValidator:
    return IncidentCycleValidator(
        rules=[IncidentCycleBudgetRangeRule(min=9.3, max=982.8), IncidentCycleRequiredLabelRule(message="incident cycle needs a value"), IncidentCycleCodePrefixRule(prefix="OPS"), IncidentCycleAmountRangeRule(min=5.1, max=1484.1), IncidentCycleVisibleGuardRule(limit=7.1)],
    )


class IncidentCycleStore(Protocol):
    """Keeps incident cycles by code."""

    def find(self, code: str) -> IncidentCycle | None: ...

    def save(self, item: IncidentCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentCycle]: ...


@dataclass
class MemoryIncidentCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentCycle]
    order: list[str]

    def find(self, code: str) -> IncidentCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentCycle) -> None:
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

    def list(self) -> list[IncidentCycle]:
        out: list[IncidentCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_cycle_store() -> IncidentCycleStore:
    return MemoryIncidentCycleStore(items={}, order=[])


@dataclass
class CachedIncidentCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentCycleStore
    entries: dict[str, IncidentCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentCycle]:
        return self.inner.list()


def new_cached_incident_cycle_store(inner: MemoryIncidentCycleStore, ttl: int, clock: Clock) -> IncidentCycleStore:
    return CachedIncidentCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentCycleQuery:
    """Selects incident cycles. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentCycle]) -> list[IncidentCycle]:
        matched: list[IncidentCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_cycles(store: IncidentCycleStore, query: IncidentCycleQuery) -> list[IncidentCycle]:
    return query.apply(store.list())


class IncidentCycleModifier(Protocol):
    """One step of the incident cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentCycle, value: float) -> float: ...


@dataclass
class TieredIncidentCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IncidentCycleBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: IncidentCycle, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class FlaggedIncidentCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentCycleEngine:
    """Runs the incident cycle steps in order and keeps a trace of each."""

    steps: list[IncidentCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentCycle) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_cycle_engine(flags: Registry) -> IncidentCycleEngine:
    return IncidentCycleEngine(
        steps=[TieredIncidentCycleAdjuster(bounds=[1292.0, 5864.0, 8393.0, 8496.0], rates=[1.2, 1.03, 0.87, 0.8]), IncidentCycleBudgetOffsetAdjuster(weight=0.07), FlaggedIncidentCycleAdjuster(flags=flags, flag="incident-cycle-regional", percent=8.0)],
        trace=[],
        floor=3.7,
        ceiling=84332.6,
    )


@dataclass
class IncidentCycleView:
    """How screens and exports show a incident cycle."""

    code_text: str
    label: str
    budget: str
    description_text: str
    visible: str
    title_text: str
    amount: str
    status_label: str


def to_incident_cycle_view(item: IncidentCycle) -> IncidentCycleView:
    return IncidentCycleView(
        code_text=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        description_text=item.description,
        visible=f"{item.visible}",
        title_text=item.title,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_incident_cycle_views(items: list[IncidentCycle]) -> list[IncidentCycleView]:
    views: list[IncidentCycleView] = []
    for item in items:
        views.append(to_incident_cycle_view(item))
    return views


def sum_incident_cycle_view(view: IncidentCycleView) -> float:
    parsed_budget = float(view.budget)
    parsed_amount = float(view.amount)
    return parsed_budget + parsed_amount


@dataclass
class IncidentCycleReport:
    """Totals of incident cycles by label."""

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


def build_incident_cycle_report(title: str, items: list[IncidentCycle], clock: Clock) -> IncidentCycleReport:
    groups: dict[str, list[IncidentCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return IncidentCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentCycleWorkflow:
    """Moves incident cycles through their life cycle and keeps a journal of what it did."""

    store: IncidentCycleStore
    validator: IncidentCycleValidator
    clock: Clock
    journal: list[str]
    engine: IncidentCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentCycleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentCycleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident cycle {code} not found")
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


def new_incident_cycle_workflow(store: IncidentCycleStore, clock: Clock, flags: Registry) -> IncidentCycleWorkflow:
    return IncidentCycleWorkflow(
        store=store,
        validator=default_incident_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_cycle_engine(flags),
    )


def incident_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24091.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24091.0:
            break
        spent += amount
        accepted += 1
    return accepted


def incident_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_incident_cycle(score: float) -> str:
    """Names the band a incident cycle score falls in."""
    if score < 27.2:
        return "critical"
    if score < 64.6:
        return "medium"
    return "ok"


def merge_incident_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_quarantine_allocations_for_cycle(items: list[GlobalQuarantineAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_incident_cycles_from_allocation(items: list[GlobalQuarantineAllocation]) -> list[IncidentCycle]:
    out: list[IncidentCycle] = []
    for item in items:
        derived = new_incident_cycle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_incident_cycle(item: IncidentCycle) -> str:
    return quarantine_allocation_bucket(item.effective_load())
