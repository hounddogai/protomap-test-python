"""Pending query plan baselines: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PendingQueryPlanBaselineStatus(StrEnum):
    """Where a pending query plan baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingQueryPlanBaseline:
    """A pending query plan baseline as the query plan team keeps it."""

    code: str
    name: str
    timezone: str
    contact_email: str
    phone: str
    owner_id: str
    cost: float
    column: str
    priority: int
    freshness_hours: int
    starts_at: int
    status: PendingQueryPlanBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanBaselineStatus) -> bool:
        match self.status:
            case PendingQueryPlanBaselineStatus.IDLE:
                return next_ == PendingQueryPlanBaselineStatus.READY or next_ == PendingQueryPlanBaselineStatus.STOPPED
            case PendingQueryPlanBaselineStatus.WARMING:
                match next_:
                    case PendingQueryPlanBaselineStatus.READY | PendingQueryPlanBaselineStatus.DRAINING:
                        return True
                return False
            case PendingQueryPlanBaselineStatus.READY:
                match next_:
                    case PendingQueryPlanBaselineStatus.DRAINING:
                        return True
                return False
            case PendingQueryPlanBaselineStatus.DRAINING:
                match next_:
                    case PendingQueryPlanBaselineStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingQueryPlanBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(float(self.starts_at) * float(self.freshness_hours), 2)

    def copy(self) -> PendingQueryPlanBaseline:
        return PendingQueryPlanBaseline(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            contact_email=self.contact_email,
            phone=self.phone,
            owner_id=self.owner_id,
            cost=self.cost,
            column=self.column,
            priority=self.priority,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_query_plan_baseline(code: str, name: str) -> PendingQueryPlanBaseline:
    """Starts a pending query plan baseline in status idle."""
    return PendingQueryPlanBaseline(
        code=code,
        name=name,
        timezone="",
        contact_email="",
        phone="",
        owner_id="",
        cost=0.0,
        column="",
        priority=0,
        freshness_hours=0,
        starts_at=0,
        status=PendingQueryPlanBaselineStatus.IDLE,
    )


class PendingQueryPlanBaselineRule(Protocol):
    """A rule a pending query plan baseline must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryPlanBaseline) -> list[str]: ...


@dataclass
class PendingQueryPlanBaselineRequiredTimezoneRule:
    message: str

    def check(self, item: PendingQueryPlanBaseline) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanBaselineNameLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanBaselineRequiredNameRule:
    message: str

    def check(self, item: PendingQueryPlanBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanBaselineStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingQueryPlanBaseline) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class PendingQueryPlanBaselineValidator:
    """Runs every rule of a pending query plan baseline."""

    rules: list[PendingQueryPlanBaselineRule]

    def validate(self, item: PendingQueryPlanBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingQueryPlanBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryPlanBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_plan_baseline_validator() -> PendingQueryPlanBaselineValidator:
    return PendingQueryPlanBaselineValidator(
        rules=[PendingQueryPlanBaselineRequiredTimezoneRule(message="pending query plan baseline needs a value"), PendingQueryPlanBaselineNameLengthRule(max_length=80), PendingQueryPlanBaselineRequiredNameRule(message="pending query plan baseline needs a value"), PendingQueryPlanBaselineStartsAtRangeRule(min=16, max=255)],
    )


class PendingQueryPlanBaselineStore(Protocol):
    """Keeps pending query plan baselines by code."""

    def find(self, code: str) -> PendingQueryPlanBaseline | None: ...

    def save(self, item: PendingQueryPlanBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanBaseline]: ...


@dataclass
class MemoryPendingQueryPlanBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanBaseline]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanBaseline) -> None:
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

    def list(self) -> list[PendingQueryPlanBaseline]:
        out: list[PendingQueryPlanBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_baseline_store() -> PendingQueryPlanBaselineStore:
    return MemoryPendingQueryPlanBaselineStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanBaselineStore
    entries: dict[str, PendingQueryPlanBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanBaseline]:
        return self.inner.list()


def new_cached_pending_query_plan_baseline_store(
    inner: MemoryPendingQueryPlanBaselineStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanBaselineStore:
    return CachedPendingQueryPlanBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanBaselineQuery:
    """Selects pending query plan baselines. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanBaseline]) -> list[PendingQueryPlanBaseline]:
        matched: list[PendingQueryPlanBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_baselines(
    store: PendingQueryPlanBaselineStore,
    query: PendingQueryPlanBaselineQuery,
) -> list[PendingQueryPlanBaseline]:
    return query.apply(store.list())


class PendingQueryPlanBaselineStep(Protocol):
    """One step of the pending query plan baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryPlanBaseline, value: float) -> float: ...


@dataclass
class TieredPendingQueryPlanBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingQueryPlanBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPendingQueryPlanBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingQueryPlanBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingQueryPlanBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingQueryPlanBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingQueryPlanBaselineEngine:
    """Runs the pending query plan baseline steps in order and keeps a trace of each."""

    steps: list[PendingQueryPlanBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingQueryPlanBaseline) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[PendingQueryPlanBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_query_plan_baseline_engine(flags: Registry) -> PendingQueryPlanBaselineEngine:
    return PendingQueryPlanBaselineEngine(
        steps=[TieredPendingQueryPlanBaselineAdjuster(bounds=[2950.0, 6152.0, 8224.0, 9512.0], rates=[1.04, 0.81, 0.88, 0.99]), FlaggedPendingQueryPlanBaselineAdjuster(flags=flags, flag="pending-query-plan-baseline-default", percent=0.8), MinimumPendingQueryPlanBaselineAdjuster(minimum=40.1)],
        trace=[],
        floor=3.9,
        ceiling=34426.3,
    )


@dataclass
class PendingQueryPlanBaselineView:
    """How screens and exports show a pending query plan baseline."""

    code: str
    name: str
    timezone: str
    contact_email: str
    phone_text: str
    owner_id: str
    cost: str
    column_text: str
    priority_text: str
    freshness_hours_text: str
    starts_at: str
    status_label: str


def to_pending_query_plan_baseline_view(item: PendingQueryPlanBaseline) -> PendingQueryPlanBaselineView:
    return PendingQueryPlanBaselineView(
        code=item.code,
        name=truncate(item.name, 40),
        timezone=item.timezone,
        contact_email=item.contact_email,
        phone_text=item.phone,
        owner_id=item.owner_id,
        cost=format(item.cost, ".2f"),
        column_text=item.column,
        priority_text=str(item.priority),
        freshness_hours_text=str(item.freshness_hours),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_query_plan_baseline_views(
    items: list[PendingQueryPlanBaseline],
) -> list[PendingQueryPlanBaselineView]:
    views: list[PendingQueryPlanBaselineView] = []
    for item in items:
        views.append(to_pending_query_plan_baseline_view(item))
    return views


def sum_pending_query_plan_baseline_view(view: PendingQueryPlanBaselineView) -> float:
    parsed_cost = float(view.cost)
    parsed_priority = int(view.priority_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_cost + float(parsed_priority) + float(parsed_freshness_hours)


@dataclass
class PendingQueryPlanBaselineManager:
    """Moves pending query plan baselines through their life cycle and keeps a journal of what it did."""

    store: PendingQueryPlanBaselineStore
    validator: PendingQueryPlanBaselineValidator
    clock: Clock
    journal: list[str]
    engine: PendingQueryPlanBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQueryPlanBaselineStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQueryPlanBaselineStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan baseline {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_pending_query_plan_baseline_manager(
    store: PendingQueryPlanBaselineStore,
    clock: Clock,
    flags: Registry,
) -> PendingQueryPlanBaselineManager:
    return PendingQueryPlanBaselineManager(
        store=store,
        validator=default_pending_query_plan_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_query_plan_baseline_engine(flags),
    )


def pending_query_plan_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_query_plan_baseline(score: float) -> str:
    """Names the band a pending query plan baseline score falls in."""
    if score < 16.6:
        return "critical"
    if score < 19.2:
        return "medium"
    if score < 59.8:
        return "elevated"
    if score < 77.6:
        return "watch"
    return "ok"
