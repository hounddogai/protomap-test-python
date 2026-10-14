"""Default query cost checkpoints: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.mapping.budget_forecast import BudgetForecast
from acme_data.domains.costops.budget.mapping.regional_budget_forecast import classify_regional_budget_forecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultQueryCostCheckpointStatus(StrEnum):
    """Where a default query cost checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultQueryCostCheckpoint:
    """A default query cost checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    attributes: dict[str, str]
    name: str
    quantity: int
    floor_value: float
    updated_at: int
    status: DefaultQueryCostCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryCostCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryCostCheckpointStatus) -> bool:
        match self.status:
            case DefaultQueryCostCheckpointStatus.PLANNED:
                match next_:
                    case DefaultQueryCostCheckpointStatus.IN_PROGRESS | DefaultQueryCostCheckpointStatus.CANCELLED:
                        return True
                return False
            case DefaultQueryCostCheckpointStatus.SCHEDULED:
                return next_ == DefaultQueryCostCheckpointStatus.IN_PROGRESS or next_ == DefaultQueryCostCheckpointStatus.COMPLETED
            case DefaultQueryCostCheckpointStatus.IN_PROGRESS:
                match next_:
                    case DefaultQueryCostCheckpointStatus.COMPLETED:
                        return True
                return False
            case DefaultQueryCostCheckpointStatus.COMPLETED:
                return next_ == DefaultQueryCostCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultQueryCostCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query cost checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.quantity) - float(self.updated_at), 2)

    def copy(self) -> DefaultQueryCostCheckpoint:
        return DefaultQueryCostCheckpoint(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            attributes=self.attributes,
            name=self.name,
            quantity=self.quantity,
            floor_value=self.floor_value,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_query_cost_checkpoint(code: str, title: str) -> DefaultQueryCostCheckpoint:
    """Starts a default query cost checkpoint in status planned."""
    return DefaultQueryCostCheckpoint(
        code=code,
        title=title,
        pinned=False,
        attributes={},
        name="",
        quantity=0,
        floor_value=0.0,
        updated_at=0,
        status=DefaultQueryCostCheckpointStatus.PLANNED,
    )


class DefaultQueryCostCheckpointRule(Protocol):
    """A rule a default query cost checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQueryCostCheckpoint) -> list[str]: ...


@dataclass
class DefaultQueryCostCheckpointPinnedGuardRule:
    limit: int

    def check(self, item: DefaultQueryCostCheckpoint) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DefaultQueryCostCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: DefaultQueryCostCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryCostCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: DefaultQueryCostCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryCostCheckpointRequiredTitleRule:
    message: str

    def check(self, item: DefaultQueryCostCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryCostCheckpointValidator:
    """Runs every rule of a default query cost checkpoint."""

    rules: list[DefaultQueryCostCheckpointRule]

    def validate(self, item: DefaultQueryCostCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultQueryCostCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQueryCostCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_query_cost_checkpoint_validator() -> DefaultQueryCostCheckpointValidator:
    return DefaultQueryCostCheckpointValidator(
        rules=[DefaultQueryCostCheckpointPinnedGuardRule(limit=255), DefaultQueryCostCheckpointCodeLengthRule(max_length=64), DefaultQueryCostCheckpointTitleLengthRule(max_length=64), DefaultQueryCostCheckpointRequiredTitleRule(message="default query cost checkpoint needs a value")],
    )


class DefaultQueryCostCheckpointStore(Protocol):
    """Keeps default query cost checkpoints by code."""

    def find(self, code: str) -> DefaultQueryCostCheckpoint | None: ...

    def save(self, item: DefaultQueryCostCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQueryCostCheckpoint]: ...


@dataclass
class MemoryDefaultQueryCostCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQueryCostCheckpoint]
    order: list[str]

    def find(self, code: str) -> DefaultQueryCostCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQueryCostCheckpoint) -> None:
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

    def list(self) -> list[DefaultQueryCostCheckpoint]:
        out: list[DefaultQueryCostCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_query_cost_checkpoint_store() -> DefaultQueryCostCheckpointStore:
    return MemoryDefaultQueryCostCheckpointStore(items={}, order=[])


@dataclass
class CachedDefaultQueryCostCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQueryCostCheckpointStore
    entries: dict[str, DefaultQueryCostCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQueryCostCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQueryCostCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQueryCostCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQueryCostCheckpoint]:
        return self.inner.list()


def new_cached_default_query_cost_checkpoint_store(
    inner: MemoryDefaultQueryCostCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DefaultQueryCostCheckpointStore:
    return CachedDefaultQueryCostCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQueryCostCheckpointQuery:
    """Selects default query cost checkpoints. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQueryCostCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQueryCostCheckpoint]) -> list[DefaultQueryCostCheckpoint]:
        matched: list[DefaultQueryCostCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_query_cost_checkpoints(
    store: DefaultQueryCostCheckpointStore,
    query: DefaultQueryCostCheckpointQuery,
) -> list[DefaultQueryCostCheckpoint]:
    return query.apply(store.list())


class DefaultQueryCostCheckpointFactor(Protocol):
    """One step of the default query cost checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQueryCostCheckpoint, value: float) -> float: ...


@dataclass
class TitleDefaultQueryCostCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultQueryCostCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultQueryCostCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultQueryCostCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultQueryCostCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultQueryCostCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultQueryCostCheckpointUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: DefaultQueryCostCheckpoint, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapDefaultQueryCostCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultQueryCostCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultQueryCostCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultQueryCostCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultQueryCostCheckpointEngine:
    """Runs the default query cost checkpoint steps in order and keeps a trace of each."""

    steps: list[DefaultQueryCostCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultQueryCostCheckpoint) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[DefaultQueryCostCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_query_cost_checkpoint_engine() -> DefaultQueryCostCheckpointEngine:
    return DefaultQueryCostCheckpointEngine(
        steps=[TitleDefaultQueryCostCheckpointAdjuster(factors={"south": 1.28, "retail": 1.25}), TieredDefaultQueryCostCheckpointAdjuster(bounds=[2197.0, 2811.0, 3615.0, 5094.0], rates=[1.0, 1.14, 1.16, 1.02]), PercentDefaultQueryCostCheckpointAdjuster(percent=-5.3), DefaultQueryCostCheckpointUpdatedAtOffsetAdjuster(weight=0.62), CapDefaultQueryCostCheckpointAdjuster(cap=39634.0), MinimumDefaultQueryCostCheckpointAdjuster(minimum=17.9)],
        trace=[],
        floor=4.3,
        ceiling=41472.4,
    )


@dataclass
class DefaultQueryCostCheckpointCoordinator:
    """Moves default query cost checkpoints through their life cycle and keeps a journal of what it did."""

    store: DefaultQueryCostCheckpointStore
    validator: DefaultQueryCostCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: DefaultQueryCostCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQueryCostCheckpointStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQueryCostCheckpointStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost checkpoint {code} not found")
        result = self.engine.run(item)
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


def new_default_query_cost_checkpoint_coordinator(
    store: DefaultQueryCostCheckpointStore,
    clock: Clock,
) -> DefaultQueryCostCheckpointCoordinator:
    return DefaultQueryCostCheckpointCoordinator(
        store=store,
        validator=default_default_query_cost_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_default_query_cost_checkpoint_engine(),
    )


def normalize_default_query_cost_checkpoint_code(code: str) -> str:
    """Puts a default query cost checkpoint code in its canonical DQCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DQCC-"):
        return clean
    return f"DQCC-{clean.replace(' ', '-')}"


def default_query_cost_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def default_query_cost_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_query_cost_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-query-cost-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_budget_forecasts_for_checkpoint(items: list[BudgetForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_default_query_cost_checkpoints_from_forecast(
    items: list[BudgetForecast],
) -> list[DefaultQueryCostCheckpoint]:
    out: list[DefaultQueryCostCheckpoint] = []
    for item in items:
        derived = new_default_query_cost_checkpoint(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_default_query_cost_checkpoint(item: DefaultQueryCostCheckpoint) -> str:
    return classify_regional_budget_forecast(item.projected_exposure())
