"""Strict parameter budgets: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.run_snapshot.global_cell_run_snapshot import (
    GlobalCellRunSnapshot,
    global_cell_run_snapshot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictParameterBudgetStatus(StrEnum):
    """Where a strict parameter budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictParameterBudget:
    """The record of a strict parameter budget and its current status."""

    code: str
    label: str
    ratio: float
    ceiling: float
    sample_rate: float
    attempts: int
    reviewer: str
    region: str
    status: StrictParameterBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictParameterBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictParameterBudgetStatus) -> bool:
        match self.status:
            case StrictParameterBudgetStatus.DRAFT:
                return next_ == StrictParameterBudgetStatus.ACTIVE or next_ == StrictParameterBudgetStatus.SUSPENDED
            case StrictParameterBudgetStatus.PENDING:
                return next_ == StrictParameterBudgetStatus.ACTIVE or next_ == StrictParameterBudgetStatus.SUSPENDED
            case StrictParameterBudgetStatus.ACTIVE:
                return next_ == StrictParameterBudgetStatus.SUSPENDED or next_ == StrictParameterBudgetStatus.CLOSED
            case StrictParameterBudgetStatus.SUSPENDED:
                match next_:
                    case StrictParameterBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictParameterBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict parameter budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(self.sample_rate + self.ceiling, 2)

    def copy(self) -> StrictParameterBudget:
        return StrictParameterBudget(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            ceiling=self.ceiling,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            reviewer=self.reviewer,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_parameter_budget(code: str, label: str) -> StrictParameterBudget:
    """Starts a strict parameter budget in status draft."""
    return StrictParameterBudget(
        code=code,
        label=label,
        ratio=0.0,
        ceiling=0.0,
        sample_rate=0.0,
        attempts=0,
        reviewer="",
        region="",
        status=StrictParameterBudgetStatus.DRAFT,
    )


class StrictParameterBudgetRule(Protocol):
    """A rule a strict parameter budget must pass. Check returns its problems, or none."""

    def check(self, item: StrictParameterBudget) -> list[str]: ...


@dataclass
class StrictParameterBudgetRequiredRegionRule:
    message: str

    def check(self, item: StrictParameterBudget) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictParameterBudgetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: StrictParameterBudget) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class StrictParameterBudgetRegionLengthRule:
    max_length: int

    def check(self, item: StrictParameterBudget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictParameterBudgetValidator:
    """Runs every rule of a strict parameter budget."""

    rules: list[StrictParameterBudgetRule]

    def validate(self, item: StrictParameterBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictParameterBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictParameterBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_parameter_budget_validator() -> StrictParameterBudgetValidator:
    return StrictParameterBudgetValidator(
        rules=[StrictParameterBudgetRequiredRegionRule(message="strict parameter budget needs a value"), StrictParameterBudgetAttemptsRangeRule(min=32, max=255), StrictParameterBudgetRegionLengthRule(max_length=1000)],
    )


class StrictParameterBudgetStore(Protocol):
    """Keeps strict parameter budgets by code."""

    def find(self, code: str) -> StrictParameterBudget | None: ...

    def save(self, item: StrictParameterBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictParameterBudget]: ...


@dataclass
class MemoryStrictParameterBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictParameterBudget]
    order: list[str]

    def find(self, code: str) -> StrictParameterBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictParameterBudget) -> None:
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

    def list(self) -> list[StrictParameterBudget]:
        out: list[StrictParameterBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_parameter_budget_store() -> StrictParameterBudgetStore:
    return MemoryStrictParameterBudgetStore(items={}, order=[])


@dataclass
class CachedStrictParameterBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictParameterBudgetStore
    entries: dict[str, StrictParameterBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictParameterBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictParameterBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictParameterBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictParameterBudget]:
        return self.inner.list()


def new_cached_strict_parameter_budget_store(
    inner: MemoryStrictParameterBudgetStore,
    ttl: int,
    clock: Clock,
) -> StrictParameterBudgetStore:
    return CachedStrictParameterBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictParameterBudgetQuery:
    """Selects strict parameter budgets. Empty fields match all."""

    region: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictParameterBudget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictParameterBudget]) -> list[StrictParameterBudget]:
        matched: list[StrictParameterBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_parameter_budgets(
    store: StrictParameterBudgetStore,
    query: StrictParameterBudgetQuery,
) -> list[StrictParameterBudget]:
    return query.apply(store.list())


class StrictParameterBudgetModifier(Protocol):
    """One step of the strict parameter budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictParameterBudget, value: float) -> float: ...


@dataclass
class MinimumStrictParameterBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictParameterBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStrictParameterBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictParameterBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStrictParameterBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictParameterBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictParameterBudgetRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: StrictParameterBudget, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class RegionStrictParameterBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: StrictParameterBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedStrictParameterBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictParameterBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictParameterBudgetEngine:
    """Runs the strict parameter budget steps in order and keeps a trace of each."""

    steps: list[StrictParameterBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictParameterBudget) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictParameterBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_parameter_budget_engine(flags: Registry) -> StrictParameterBudgetEngine:
    return StrictParameterBudgetEngine(
        steps=[MinimumStrictParameterBudgetAdjuster(minimum=48.0), TieredStrictParameterBudgetAdjuster(bounds=[3851.0, 4451.0, 5003.0, 5393.0], rates=[1.05, 1.17, 0.98, 0.86]), PercentStrictParameterBudgetAdjuster(percent=-2.7), StrictParameterBudgetRatioOffsetAdjuster(weight=0.3), RegionStrictParameterBudgetAdjuster(factors={"central": 1.03, "north": 1.31, "east": 0.71}), FlaggedStrictParameterBudgetAdjuster(flags=flags, flag="strict-parameter-budget-rolling", percent=-1.5)],
        trace=[],
        floor=2.9,
        ceiling=96440.8,
    )


@dataclass
class StrictParameterBudgetView:
    """How screens and exports show a strict parameter budget."""

    code: str
    label_text: str
    ratio: str
    ceiling: str
    sample_rate_text: str
    attempts: str
    reviewer_text: str
    region_text: str
    status_label: str


def to_strict_parameter_budget_view(item: StrictParameterBudget) -> StrictParameterBudgetView:
    return StrictParameterBudgetView(
        code=item.code,
        label_text=truncate(item.label, 64),
        ratio=format(item.ratio, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        attempts=str(item.attempts),
        reviewer_text=truncate(item.reviewer, 80),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_strict_parameter_budget_views(items: list[StrictParameterBudget]) -> list[StrictParameterBudgetView]:
    views: list[StrictParameterBudgetView] = []
    for item in items:
        views.append(to_strict_parameter_budget_view(item))
    return views


def sum_strict_parameter_budget_view(view: StrictParameterBudgetView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_ceiling = float(view.ceiling)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_ratio + parsed_ceiling + parsed_sample_rate


@dataclass
class StrictParameterBudgetCoordinator:
    """Moves strict parameter budgets through their life cycle and keeps a journal of what it did."""

    store: StrictParameterBudgetStore
    validator: StrictParameterBudgetValidator
    clock: Clock
    journal: list[str]
    engine: StrictParameterBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictParameterBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictParameterBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter budget {code} not found")
        result = self.engine.compute(item)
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


def new_strict_parameter_budget_coordinator(
    store: StrictParameterBudgetStore,
    clock: Clock,
    flags: Registry,
) -> StrictParameterBudgetCoordinator:
    return StrictParameterBudgetCoordinator(
        store=store,
        validator=default_strict_parameter_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_parameter_budget_engine(flags),
    )


def strict_parameter_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def strict_parameter_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_strict_parameter_budget_code(code: str) -> str:
    """Puts a strict parameter budget code in its canonical SPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPB-"):
        return clean
    return f"SPB-{clean.replace(' ', '-')}"


def strict_parameter_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78233.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78233.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_cell_run_snapshots_for_budget(items: list[GlobalCellRunSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_strict_parameter_budgets_from_snapshot(
    items: list[GlobalCellRunSnapshot],
) -> list[StrictParameterBudget]:
    out: list[StrictParameterBudget] = []
    for item in items:
        derived = new_strict_parameter_budget(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_strict_parameter_budget(item: StrictParameterBudget) -> float:
    return global_cell_run_snapshot_weight(7, True)
