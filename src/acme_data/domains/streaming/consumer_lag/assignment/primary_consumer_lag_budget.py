"""Primary consumer lag budgets: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.summary.scheduled_topic_summary import (
    ScheduledTopicSummary,
    classify_scheduled_topic_summary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryConsumerLagBudgetStatus(StrEnum):
    """Where a primary consumer lag budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryConsumerLagBudget:
    """One primary consumer lag budget, with what the planners need to act on it."""

    code: str
    title: str
    capacity: int
    threshold: float
    model_id: str
    batch_size: int
    column: str
    timezone: str
    status: PrimaryConsumerLagBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsumerLagBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsumerLagBudgetStatus) -> bool:
        match self.status:
            case PrimaryConsumerLagBudgetStatus.REQUESTED:
                return next_ == PrimaryConsumerLagBudgetStatus.REVOKED or next_ == PrimaryConsumerLagBudgetStatus.EXPIRED
            case PrimaryConsumerLagBudgetStatus.GRANTED:
                return next_ == PrimaryConsumerLagBudgetStatus.REVOKED or next_ == PrimaryConsumerLagBudgetStatus.EXPIRED
            case PrimaryConsumerLagBudgetStatus.REVOKED:
                match next_:
                    case PrimaryConsumerLagBudgetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryConsumerLagBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consumer lag budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(float(self.batch_size) + self.threshold, 2)

    def copy(self) -> PrimaryConsumerLagBudget:
        return PrimaryConsumerLagBudget(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            threshold=self.threshold,
            model_id=self.model_id,
            batch_size=self.batch_size,
            column=self.column,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_consumer_lag_budget(code: str, title: str) -> PrimaryConsumerLagBudget:
    """Starts a primary consumer lag budget in status requested."""
    return PrimaryConsumerLagBudget(
        code=code,
        title=title,
        capacity=0,
        threshold=0.0,
        model_id="",
        batch_size=0,
        column="",
        timezone="",
        status=PrimaryConsumerLagBudgetStatus.REQUESTED,
    )


class PrimaryConsumerLagBudgetRule(Protocol):
    """A rule a primary consumer lag budget must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConsumerLagBudget) -> list[str]: ...


@dataclass
class PrimaryConsumerLagBudgetModelIdLengthRule:
    max_length: int

    def check(self, item: PrimaryConsumerLagBudget) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsumerLagBudgetRequiredTitleRule:
    message: str

    def check(self, item: PrimaryConsumerLagBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsumerLagBudgetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryConsumerLagBudget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryConsumerLagBudgetRequiredColumnRule:
    message: str

    def check(self, item: PrimaryConsumerLagBudget) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsumerLagBudgetRequiredCodeRule:
    message: str

    def check(self, item: PrimaryConsumerLagBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsumerLagBudgetColumnLengthRule:
    max_length: int

    def check(self, item: PrimaryConsumerLagBudget) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsumerLagBudgetValidator:
    """Runs every rule of a primary consumer lag budget."""

    rules: list[PrimaryConsumerLagBudgetRule]

    def validate(self, item: PrimaryConsumerLagBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryConsumerLagBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConsumerLagBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_consumer_lag_budget_validator() -> PrimaryConsumerLagBudgetValidator:
    return PrimaryConsumerLagBudgetValidator(
        rules=[PrimaryConsumerLagBudgetModelIdLengthRule(max_length=32), PrimaryConsumerLagBudgetRequiredTitleRule(message="primary consumer lag budget needs an entry"), PrimaryConsumerLagBudgetCapacityRangeRule(min=1000, max=1000), PrimaryConsumerLagBudgetRequiredColumnRule(message="primary consumer lag budget needs a value"), PrimaryConsumerLagBudgetRequiredCodeRule(message="primary consumer lag budget needs a value"), PrimaryConsumerLagBudgetColumnLengthRule(max_length=64)],
    )


class PrimaryConsumerLagBudgetStore(Protocol):
    """Keeps primary consumer lag budgets by code."""

    def find(self, code: str) -> PrimaryConsumerLagBudget | None: ...

    def save(self, item: PrimaryConsumerLagBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConsumerLagBudget]: ...


@dataclass
class MemoryPrimaryConsumerLagBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConsumerLagBudget]
    order: list[str]

    def find(self, code: str) -> PrimaryConsumerLagBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConsumerLagBudget) -> None:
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

    def list(self) -> list[PrimaryConsumerLagBudget]:
        out: list[PrimaryConsumerLagBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_consumer_lag_budget_store() -> PrimaryConsumerLagBudgetStore:
    return MemoryPrimaryConsumerLagBudgetStore(items={}, order=[])


@dataclass
class CachedPrimaryConsumerLagBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConsumerLagBudgetStore
    entries: dict[str, PrimaryConsumerLagBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConsumerLagBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConsumerLagBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConsumerLagBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConsumerLagBudget]:
        return self.inner.list()


def new_cached_primary_consumer_lag_budget_store(
    inner: MemoryPrimaryConsumerLagBudgetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConsumerLagBudgetStore:
    return CachedPrimaryConsumerLagBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConsumerLagBudgetQuery:
    """Selects primary consumer lag budgets. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConsumerLagBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConsumerLagBudget]) -> list[PrimaryConsumerLagBudget]:
        matched: list[PrimaryConsumerLagBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_consumer_lag_budgets(
    store: PrimaryConsumerLagBudgetStore,
    query: PrimaryConsumerLagBudgetQuery,
) -> list[PrimaryConsumerLagBudget]:
    return query.apply(store.list())


class PrimaryConsumerLagBudgetAdjuster(Protocol):
    """One step of the primary consumer lag budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryConsumerLagBudget, value: float) -> float: ...


@dataclass
class PrimaryConsumerLagBudgetThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: PrimaryConsumerLagBudget, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentPrimaryConsumerLagBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryConsumerLagBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryConsumerLagBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryConsumerLagBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimaryConsumerLagBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryConsumerLagBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryConsumerLagBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryConsumerLagBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryConsumerLagBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryConsumerLagBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryConsumerLagBudgetEngine:
    """Runs the primary consumer lag budget steps in order and keeps a trace of each."""

    steps: list[PrimaryConsumerLagBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryConsumerLagBudget) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[PrimaryConsumerLagBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_consumer_lag_budget_engine() -> PrimaryConsumerLagBudgetEngine:
    return PrimaryConsumerLagBudgetEngine(
        steps=[PrimaryConsumerLagBudgetThresholdOffsetAdjuster(weight=0.79), PercentPrimaryConsumerLagBudgetAdjuster(percent=-5.4), RoundingPrimaryConsumerLagBudgetAdjuster(step=5.0), MinimumPrimaryConsumerLagBudgetAdjuster(minimum=9.2), TieredPrimaryConsumerLagBudgetAdjuster(bounds=[2553.0, 8734.0], rates=[0.89, 0.82]), CapPrimaryConsumerLagBudgetAdjuster(cap=16960.0)],
        trace=[],
        floor=0.9,
        ceiling=3593.6,
    )


@dataclass
class PrimaryConsumerLagBudgetView:
    """How screens and exports show a primary consumer lag budget."""

    code: str
    title_text: str
    capacity: str
    threshold: str
    model_id: str
    batch_size_text: str
    column: str
    timezone: str
    status_label: str


def to_primary_consumer_lag_budget_view(item: PrimaryConsumerLagBudget) -> PrimaryConsumerLagBudgetView:
    return PrimaryConsumerLagBudgetView(
        code=item.code,
        title_text=item.title,
        capacity=str(item.capacity),
        threshold=format(item.threshold, ".2f"),
        model_id=truncate(item.model_id, 120),
        batch_size_text=str(item.batch_size),
        column=item.column,
        timezone=truncate(item.timezone, 80),
        status_label=f"{item.status}".upper(),
    )


def to_primary_consumer_lag_budget_views(
    items: list[PrimaryConsumerLagBudget],
) -> list[PrimaryConsumerLagBudgetView]:
    views: list[PrimaryConsumerLagBudgetView] = []
    for item in items:
        views.append(to_primary_consumer_lag_budget_view(item))
    return views


def sum_primary_consumer_lag_budget_view(view: PrimaryConsumerLagBudgetView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_threshold = float(view.threshold)
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_capacity) + parsed_threshold + float(parsed_batch_size)


@dataclass
class PrimaryConsumerLagBudgetService:
    """Moves primary consumer lag budgets through their life cycle and keeps a journal of what it did."""

    store: PrimaryConsumerLagBudgetStore
    validator: PrimaryConsumerLagBudgetValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryConsumerLagBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consumer lag budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryConsumerLagBudgetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consumer lag budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryConsumerLagBudgetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consumer lag budget {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_consumer_lag_budget_service(
    store: PrimaryConsumerLagBudgetStore,
    clock: Clock,
) -> PrimaryConsumerLagBudgetService:
    return PrimaryConsumerLagBudgetService(
        store=store,
        validator=default_primary_consumer_lag_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_consumer_lag_budget_engine(),
    )


def primary_consumer_lag_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_primary_consumer_lag_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-consumer-lag-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_scheduled_topic_summaries_for_budget(items: list[ScheduledTopicSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_consumer_lag_budgets_from_summary(
    items: list[ScheduledTopicSummary],
) -> list[PrimaryConsumerLagBudget]:
    out: list[PrimaryConsumerLagBudget] = []
    for item in items:
        derived = new_primary_consumer_lag_budget(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_primary_consumer_lag_budget(item: PrimaryConsumerLagBudget) -> str:
    return classify_scheduled_topic_summary(item.weighted_total())
