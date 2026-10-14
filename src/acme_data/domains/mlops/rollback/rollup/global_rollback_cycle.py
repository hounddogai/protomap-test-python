"""Global rollback cycles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalRollbackCycleStatus(StrEnum):
    """Where a global rollback cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalRollbackCycle:
    """A global rollback cycle. Its code is unique within a tenant."""

    code: str
    title: str
    created_at: int
    floor_value: float
    column: str
    feature_name: str
    description: str
    row_count: int
    status: GlobalRollbackCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRollbackCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalRollbackCycleStatus) -> bool:
        match self.status:
            case GlobalRollbackCycleStatus.PROPOSED:
                return next_ == GlobalRollbackCycleStatus.APPROVED
            case GlobalRollbackCycleStatus.APPROVED:
                match next_:
                    case GlobalRollbackCycleStatus.REJECTED | GlobalRollbackCycleStatus.WITHDRAWN:
                        return True
                return False
            case GlobalRollbackCycleStatus.REJECTED:
                match next_:
                    case GlobalRollbackCycleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalRollbackCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rollback cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(float(self.row_count) * self.floor_value, 2)

    def copy(self) -> GlobalRollbackCycle:
        return GlobalRollbackCycle(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            floor_value=self.floor_value,
            column=self.column,
            feature_name=self.feature_name,
            description=self.description,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_rollback_cycle(code: str, title: str) -> GlobalRollbackCycle:
    """Starts a global rollback cycle in status proposed."""
    return GlobalRollbackCycle(
        code=code,
        title=title,
        created_at=0,
        floor_value=0.0,
        column="",
        feature_name="",
        description="",
        row_count=0,
        status=GlobalRollbackCycleStatus.PROPOSED,
    )


class GlobalRollbackCycleRule(Protocol):
    """A rule a global rollback cycle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRollbackCycle) -> list[str]: ...


@dataclass
class GlobalRollbackCycleColumnLengthRule:
    max_length: int

    def check(self, item: GlobalRollbackCycle) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRollbackCycleFeatureNameLengthRule:
    max_length: int

    def check(self, item: GlobalRollbackCycle) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRollbackCycleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: GlobalRollbackCycle) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalRollbackCycleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalRollbackCycle) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalRollbackCycleValidator:
    """Runs every rule of a global rollback cycle."""

    rules: list[GlobalRollbackCycleRule]

    def validate(self, item: GlobalRollbackCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalRollbackCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRollbackCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rollback_cycle_validator() -> GlobalRollbackCycleValidator:
    return GlobalRollbackCycleValidator(
        rules=[GlobalRollbackCycleColumnLengthRule(max_length=3600), GlobalRollbackCycleFeatureNameLengthRule(max_length=120), GlobalRollbackCycleFloorValueRangeRule(min=9.6, max=3079.7), GlobalRollbackCycleCreatedAtRangeRule(min=80, max=120)],
    )


class GlobalRollbackCycleStore(Protocol):
    """Keeps global rollback cycles by code."""

    def find(self, code: str) -> GlobalRollbackCycle | None: ...

    def save(self, item: GlobalRollbackCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalRollbackCycle]: ...


@dataclass
class MemoryGlobalRollbackCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalRollbackCycle]
    order: list[str]

    def find(self, code: str) -> GlobalRollbackCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalRollbackCycle) -> None:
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

    def list(self) -> list[GlobalRollbackCycle]:
        out: list[GlobalRollbackCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_rollback_cycle_store() -> GlobalRollbackCycleStore:
    return MemoryGlobalRollbackCycleStore(items={}, order=[])


@dataclass
class CachedGlobalRollbackCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalRollbackCycleStore
    entries: dict[str, GlobalRollbackCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalRollbackCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalRollbackCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalRollbackCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalRollbackCycle]:
        return self.inner.list()


def new_cached_global_rollback_cycle_store(
    inner: MemoryGlobalRollbackCycleStore,
    ttl: int,
    clock: Clock,
) -> GlobalRollbackCycleStore:
    return CachedGlobalRollbackCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalRollbackCycleQuery:
    """Selects global rollback cycles. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalRollbackCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalRollbackCycle]) -> list[GlobalRollbackCycle]:
        matched: list[GlobalRollbackCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_rollback_cycles(
    store: GlobalRollbackCycleStore,
    query: GlobalRollbackCycleQuery,
) -> list[GlobalRollbackCycle]:
    return query.apply(store.list())


class GlobalRollbackCycleStep(Protocol):
    """One step of the global rollback cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRollbackCycle, value: float) -> float: ...


@dataclass
class MinimumGlobalRollbackCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalRollbackCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalRollbackCycleRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: GlobalRollbackCycle, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TitleGlobalRollbackCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalRollbackCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalRollbackCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalRollbackCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalRollbackCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalRollbackCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalRollbackCycleEngine:
    """Runs the global rollback cycle steps in order and keeps a trace of each."""

    steps: list[GlobalRollbackCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalRollbackCycle) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[GlobalRollbackCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_rollback_cycle_engine() -> GlobalRollbackCycleEngine:
    return GlobalRollbackCycleEngine(
        steps=[MinimumGlobalRollbackCycleAdjuster(minimum=33.2), GlobalRollbackCycleRowCountOffsetAdjuster(weight=1.37), TitleGlobalRollbackCycleAdjuster(factors={"north": 0.76}), TieredGlobalRollbackCycleAdjuster(bounds=[46.0, 519.0, 2804.0, 4724.0], rates=[1.05, 1.15, 0.98, 1.2]), RoundingGlobalRollbackCycleAdjuster(step=1.0)],
        trace=[],
        floor=3.0,
        ceiling=86710.3,
    )


@dataclass
class GlobalRollbackCycleView:
    """How screens and exports show a global rollback cycle."""

    code: str
    title: str
    created_at_text: str
    floor_value: str
    column: str
    feature_name_text: str
    description: str
    row_count_text: str
    status_label: str


def to_global_rollback_cycle_view(item: GlobalRollbackCycle) -> GlobalRollbackCycleView:
    return GlobalRollbackCycleView(
        code=truncate(item.code, 40),
        title=item.title,
        created_at_text=str(item.created_at),
        floor_value=format(item.floor_value, ".2f"),
        column=item.column,
        feature_name_text=truncate(item.feature_name, 120),
        description=item.description,
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_global_rollback_cycle_views(items: list[GlobalRollbackCycle]) -> list[GlobalRollbackCycleView]:
    views: list[GlobalRollbackCycleView] = []
    for item in items:
        views.append(to_global_rollback_cycle_view(item))
    return views


def sum_global_rollback_cycle_view(view: GlobalRollbackCycleView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_floor_value = float(view.floor_value)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_created_at) + parsed_floor_value + float(parsed_row_count)


@dataclass
class GlobalRollbackCycleReport:
    """Totals of global rollback cycles by title."""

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


def build_global_rollback_cycle_report(
    title: str,
    items: list[GlobalRollbackCycle],
    clock: Clock,
) -> GlobalRollbackCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalRollbackCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalRollbackCycleWorkflow:
    """Moves global rollback cycles through their life cycle and keeps a journal of what it did."""

    store: GlobalRollbackCycleStore
    validator: GlobalRollbackCycleValidator
    clock: Clock
    journal: list[str]
    engine: GlobalRollbackCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rollback cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalRollbackCycleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rollback cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalRollbackCycleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rollback cycle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_rollback_cycle_workflow(
    store: GlobalRollbackCycleStore,
    clock: Clock,
) -> GlobalRollbackCycleWorkflow:
    return GlobalRollbackCycleWorkflow(
        store=store,
        validator=default_global_rollback_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_global_rollback_cycle_engine(),
    )


def global_rollback_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36879.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36879.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_rollback_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-rollback-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_rollback_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
