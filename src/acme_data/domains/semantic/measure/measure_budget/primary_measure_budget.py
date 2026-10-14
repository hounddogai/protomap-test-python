"""Primary measure budgets: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryMeasureBudgetStatus(StrEnum):
    """Where a primary measure budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryMeasureBudget:
    """A primary measure budget. Its code is unique within a tenant."""

    code: str
    title: str
    source: str
    approved: bool
    margin: float
    sequence: int
    feature_name: str
    archived: bool
    amount: float
    quantity: int
    updated_at: int
    status: PrimaryMeasureBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMeasureBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMeasureBudgetStatus) -> bool:
        match self.status:
            case PrimaryMeasureBudgetStatus.DRAFT:
                return next_ == PrimaryMeasureBudgetStatus.SUSPENDED
            case PrimaryMeasureBudgetStatus.PENDING:
                match next_:
                    case PrimaryMeasureBudgetStatus.ACTIVE:
                        return True
                return False
            case PrimaryMeasureBudgetStatus.ACTIVE:
                match next_:
                    case PrimaryMeasureBudgetStatus.CLOSED:
                        return True
                return False
            case PrimaryMeasureBudgetStatus.SUSPENDED:
                return next_ == PrimaryMeasureBudgetStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryMeasureBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary measure budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(self.amount + self.margin, 2)

    def copy(self) -> PrimaryMeasureBudget:
        return PrimaryMeasureBudget(
            code=self.code,
            title=self.title,
            source=self.source,
            approved=self.approved,
            margin=self.margin,
            sequence=self.sequence,
            feature_name=self.feature_name,
            archived=self.archived,
            amount=self.amount,
            quantity=self.quantity,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_measure_budget(code: str, title: str) -> PrimaryMeasureBudget:
    """Starts a primary measure budget in status draft."""
    return PrimaryMeasureBudget(
        code=code,
        title=title,
        source="",
        approved=False,
        margin=0.0,
        sequence=0,
        feature_name="",
        archived=False,
        amount=0.0,
        quantity=0,
        updated_at=0,
        status=PrimaryMeasureBudgetStatus.DRAFT,
    )


class PrimaryMeasureBudgetRule(Protocol):
    """A rule a primary measure budget must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryMeasureBudget) -> list[str]: ...


@dataclass
class PrimaryMeasureBudgetRequiredCodeRule:
    message: str

    def check(self, item: PrimaryMeasureBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMeasureBudgetRequiredSourceRule:
    message: str

    def check(self, item: PrimaryMeasureBudget) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMeasureBudgetMarginRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryMeasureBudget) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class PrimaryMeasureBudgetSequenceRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryMeasureBudget) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class PrimaryMeasureBudgetRequiredFeatureNameRule:
    message: str

    def check(self, item: PrimaryMeasureBudget) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMeasureBudgetQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryMeasureBudget) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryMeasureBudgetValidator:
    """Runs every rule of a primary measure budget."""

    rules: list[PrimaryMeasureBudgetRule]

    def validate(self, item: PrimaryMeasureBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryMeasureBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryMeasureBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_measure_budget_validator() -> PrimaryMeasureBudgetValidator:
    return PrimaryMeasureBudgetValidator(
        rules=[PrimaryMeasureBudgetRequiredCodeRule(message="primary measure budget needs this field"), PrimaryMeasureBudgetRequiredSourceRule(message="primary measure budget needs an entry"), PrimaryMeasureBudgetMarginRangeRule(min=9.9, max=1059.5), PrimaryMeasureBudgetSequenceRangeRule(min=32, max=86400), PrimaryMeasureBudgetRequiredFeatureNameRule(message="primary measure budget needs this field"), PrimaryMeasureBudgetQuantityRangeRule(min=80, max=3600)],
    )


class PrimaryMeasureBudgetStore(Protocol):
    """Keeps primary measure budgets by code."""

    def find(self, code: str) -> PrimaryMeasureBudget | None: ...

    def save(self, item: PrimaryMeasureBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryMeasureBudget]: ...


@dataclass
class MemoryPrimaryMeasureBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryMeasureBudget]
    order: list[str]

    def find(self, code: str) -> PrimaryMeasureBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryMeasureBudget) -> None:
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

    def list(self) -> list[PrimaryMeasureBudget]:
        out: list[PrimaryMeasureBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_measure_budget_store() -> PrimaryMeasureBudgetStore:
    return MemoryPrimaryMeasureBudgetStore(items={}, order=[])


@dataclass
class CachedPrimaryMeasureBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryMeasureBudgetStore
    entries: dict[str, PrimaryMeasureBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryMeasureBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryMeasureBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryMeasureBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryMeasureBudget]:
        return self.inner.list()


def new_cached_primary_measure_budget_store(
    inner: MemoryPrimaryMeasureBudgetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryMeasureBudgetStore:
    return CachedPrimaryMeasureBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryMeasureBudgetQuery:
    """Selects primary measure budgets. Empty fields match all."""

    source: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryMeasureBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryMeasureBudget]) -> list[PrimaryMeasureBudget]:
        matched: list[PrimaryMeasureBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_measure_budgets(
    store: PrimaryMeasureBudgetStore,
    query: PrimaryMeasureBudgetQuery,
) -> list[PrimaryMeasureBudget]:
    return query.apply(store.list())


class PrimaryMeasureBudgetAdjuster(Protocol):
    """One step of the primary measure budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryMeasureBudget, value: float) -> float: ...


@dataclass
class CapPrimaryMeasureBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryMeasureBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourcePrimaryMeasureBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimaryMeasureBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryMeasureBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryMeasureBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryMeasureBudgetSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: PrimaryMeasureBudget, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class TieredPrimaryMeasureBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryMeasureBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryMeasureBudgetEngine:
    """Runs the primary measure budget steps in order and keeps a trace of each."""

    steps: list[PrimaryMeasureBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryMeasureBudget) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[PrimaryMeasureBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_measure_budget_engine() -> PrimaryMeasureBudgetEngine:
    return PrimaryMeasureBudgetEngine(
        steps=[CapPrimaryMeasureBudgetAdjuster(cap=20701.0), SourcePrimaryMeasureBudgetAdjuster(factors={"east": 0.88, "west": 0.93}), RoundingPrimaryMeasureBudgetAdjuster(step=5.0), PrimaryMeasureBudgetSequenceOffsetAdjuster(weight=1.89), TieredPrimaryMeasureBudgetAdjuster(bounds=[2958.0, 8408.0, 8912.0], rates=[1.01, 1.18, 0.94])],
        trace=[],
        floor=1.8,
        ceiling=50913.2,
    )


@dataclass
class PrimaryMeasureBudgetReport:
    """Totals of primary measure budgets by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_primary_measure_budget_report(
    title: str,
    items: list[PrimaryMeasureBudget],
    clock: Clock,
) -> PrimaryMeasureBudgetReport:
    groups: dict[str, list[PrimaryMeasureBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryMeasureBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return PrimaryMeasureBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryMeasureBudgetManager:
    """Moves primary measure budgets through their life cycle and keeps a journal of what it did."""

    store: PrimaryMeasureBudgetStore
    validator: PrimaryMeasureBudgetValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryMeasureBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary measure budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryMeasureBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary measure budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryMeasureBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary measure budget {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_measure_budget_manager(
    store: PrimaryMeasureBudgetStore,
    clock: Clock,
) -> PrimaryMeasureBudgetManager:
    return PrimaryMeasureBudgetManager(
        store=store,
        validator=default_primary_measure_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_measure_budget_engine(),
    )


def primary_measure_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_measure_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-measure-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_measure_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
