"""Tiered experiment plans: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredExperimentPlanStatus(StrEnum):
    """Where a tiered experiment plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredExperimentPlan:
    """A tiered experiment plan as the experiment team keeps it."""

    code: str
    name: str
    unit: str
    tags: list[str]
    cost: float
    accuracy: float
    owner_id: str
    country: str
    budget: float
    job_id: str
    status: TieredExperimentPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExperimentPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredExperimentPlanStatus) -> bool:
        match self.status:
            case TieredExperimentPlanStatus.OPEN:
                return next_ == TieredExperimentPlanStatus.IN_REVIEW
            case TieredExperimentPlanStatus.IN_REVIEW:
                match next_:
                    case TieredExperimentPlanStatus.REOPENED | TieredExperimentPlanStatus.ARCHIVED:
                        return True
                return False
            case TieredExperimentPlanStatus.RESOLVED:
                return next_ == TieredExperimentPlanStatus.REOPENED
            case TieredExperimentPlanStatus.REOPENED:
                match next_:
                    case TieredExperimentPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredExperimentPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered experiment plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(self.cost - self.budget, 2)

    def copy(self) -> TieredExperimentPlan:
        return TieredExperimentPlan(
            code=self.code,
            name=self.name,
            unit=self.unit,
            tags=self.tags,
            cost=self.cost,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            country=self.country,
            budget=self.budget,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_experiment_plan(code: str, name: str) -> TieredExperimentPlan:
    """Starts a tiered experiment plan in status open."""
    return TieredExperimentPlan(
        code=code,
        name=name,
        unit="",
        tags=[],
        cost=0.0,
        accuracy=0.0,
        owner_id="",
        country="",
        budget=0.0,
        job_id="",
        status=TieredExperimentPlanStatus.OPEN,
    )


class TieredExperimentPlanStore(Protocol):
    """Keeps tiered experiment plans by code."""

    def find(self, code: str) -> TieredExperimentPlan | None: ...

    def save(self, item: TieredExperimentPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExperimentPlan]: ...


@dataclass
class MemoryTieredExperimentPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExperimentPlan]
    order: list[str]

    def find(self, code: str) -> TieredExperimentPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExperimentPlan) -> None:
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

    def list(self) -> list[TieredExperimentPlan]:
        out: list[TieredExperimentPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_experiment_plan_store() -> TieredExperimentPlanStore:
    return MemoryTieredExperimentPlanStore(items={}, order=[])


@dataclass
class CachedTieredExperimentPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExperimentPlanStore
    entries: dict[str, TieredExperimentPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExperimentPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExperimentPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExperimentPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExperimentPlan]:
        return self.inner.list()


def new_cached_tiered_experiment_plan_store(
    inner: MemoryTieredExperimentPlanStore,
    ttl: int,
    clock: Clock,
) -> TieredExperimentPlanStore:
    return CachedTieredExperimentPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExperimentPlanQuery:
    """Selects tiered experiment plans. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExperimentPlan) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExperimentPlan]) -> list[TieredExperimentPlan]:
        matched: list[TieredExperimentPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_experiment_plans(
    store: TieredExperimentPlanStore,
    query: TieredExperimentPlanQuery,
) -> list[TieredExperimentPlan]:
    return query.apply(store.list())


class TieredExperimentPlanStep(Protocol):
    """One step of the tiered experiment plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExperimentPlan, value: float) -> float: ...


@dataclass
class TieredTieredExperimentPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredExperimentPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredExperimentPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredExperimentPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTieredExperimentPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredExperimentPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredExperimentPlanEngine:
    """Runs the tiered experiment plan steps in order and keeps a trace of each."""

    steps: list[TieredExperimentPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredExperimentPlan) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredExperimentPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_experiment_plan_engine() -> TieredExperimentPlanEngine:
    return TieredExperimentPlanEngine(
        steps=[TieredTieredExperimentPlanAdjuster(bounds=[5889.0, 9090.0], rates=[1.15, 0.87]), CapTieredExperimentPlanAdjuster(cap=34143.0), MinimumTieredExperimentPlanAdjuster(minimum=48.2)],
        trace=[],
        floor=0.5,
        ceiling=17145.8,
    )


@dataclass
class TieredExperimentPlanView:
    """How screens and exports show a tiered experiment plan."""

    code_text: str
    name: str
    unit: str
    cost_text: str
    accuracy: str
    owner_id: str
    country: str
    budget: str
    job_id: str
    status_label: str


def to_tiered_experiment_plan_view(item: TieredExperimentPlan) -> TieredExperimentPlanView:
    return TieredExperimentPlanView(
        code_text=truncate(item.code, 120),
        name=truncate(item.name, 40),
        unit=item.unit,
        cost_text=format(item.cost, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        owner_id=item.owner_id,
        country=truncate(item.country, 64),
        budget=format(item.budget, ".2f"),
        job_id=truncate(item.job_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_experiment_plan_views(items: list[TieredExperimentPlan]) -> list[TieredExperimentPlanView]:
    views: list[TieredExperimentPlanView] = []
    for item in items:
        views.append(to_tiered_experiment_plan_view(item))
    return views


def sum_tiered_experiment_plan_view(view: TieredExperimentPlanView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_accuracy = float(view.accuracy)
    parsed_budget = float(view.budget)
    return parsed_cost + parsed_accuracy + parsed_budget


def merge_tiered_experiment_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tiered_experiment_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-experiment-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
