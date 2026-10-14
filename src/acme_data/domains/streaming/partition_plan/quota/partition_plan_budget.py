"""Partition plan budgets: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.review.consumer_lag_profile import normalize_consumer_lag_profile_code
from acme_data.domains.streaming.consumer_lag.review.consumer_lag_review import ConsumerLagReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PartitionPlanBudgetStatus(StrEnum):
    """Where a partition plan budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PartitionPlanBudget:
    """One partition plan budget, with what the planners need to act on it."""

    code: str
    label: str
    starts_at: int
    model_id: str
    created_at: int
    attributes: dict[str, str]
    limit: int
    cost: float
    floor_value: float
    status: PartitionPlanBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanBudgetStatus) -> bool:
        match self.status:
            case PartitionPlanBudgetStatus.OPEN:
                return next_ == PartitionPlanBudgetStatus.IN_REVIEW
            case PartitionPlanBudgetStatus.IN_REVIEW:
                return next_ == PartitionPlanBudgetStatus.REOPENED
            case PartitionPlanBudgetStatus.RESOLVED:
                return next_ == PartitionPlanBudgetStatus.REOPENED
            case PartitionPlanBudgetStatus.REOPENED:
                return next_ == PartitionPlanBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: PartitionPlanBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.floor_value * float(self.limit), 2)

    def copy(self) -> PartitionPlanBudget:
        return PartitionPlanBudget(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            model_id=self.model_id,
            created_at=self.created_at,
            attributes=self.attributes,
            limit=self.limit,
            cost=self.cost,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_partition_plan_budget(code: str, label: str) -> PartitionPlanBudget:
    """Starts a partition plan budget in status open."""
    return PartitionPlanBudget(
        code=code,
        label=label,
        starts_at=0,
        model_id="",
        created_at=0,
        attributes={},
        limit=0,
        cost=0.0,
        floor_value=0.0,
        status=PartitionPlanBudgetStatus.OPEN,
    )


class PartitionPlanBudgetRule(Protocol):
    """A rule a partition plan budget must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanBudget) -> list[str]: ...


@dataclass
class PartitionPlanBudgetRequiredModelIdRule:
    message: str

    def check(self, item: PartitionPlanBudget) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanBudgetRequiredLabelRule:
    message: str

    def check(self, item: PartitionPlanBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanBudgetLabelLengthRule:
    max_length: int

    def check(self, item: PartitionPlanBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PartitionPlanBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class PartitionPlanBudgetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanBudget) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanBudgetStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanBudget) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanBudgetValidator:
    """Runs every rule of a partition plan budget."""

    rules: list[PartitionPlanBudgetRule]

    def validate(self, item: PartitionPlanBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_budget_validator() -> PartitionPlanBudgetValidator:
    return PartitionPlanBudgetValidator(
        rules=[PartitionPlanBudgetRequiredModelIdRule(message="partition plan budget needs this field"), PartitionPlanBudgetRequiredLabelRule(message="partition plan budget needs this field"), PartitionPlanBudgetLabelLengthRule(max_length=255), PartitionPlanBudgetAllowedCodeRule(allowed=["lenient"]), PartitionPlanBudgetCreatedAtRangeRule(min=32, max=80), PartitionPlanBudgetStartsAtRangeRule(min=32, max=120)],
    )


class PartitionPlanBudgetStore(Protocol):
    """Keeps partition plan budgets by code."""

    def find(self, code: str) -> PartitionPlanBudget | None: ...

    def save(self, item: PartitionPlanBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanBudget]: ...


@dataclass
class MemoryPartitionPlanBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanBudget]
    order: list[str]

    def find(self, code: str) -> PartitionPlanBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanBudget) -> None:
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

    def list(self) -> list[PartitionPlanBudget]:
        out: list[PartitionPlanBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_budget_store() -> PartitionPlanBudgetStore:
    return MemoryPartitionPlanBudgetStore(items={}, order=[])


@dataclass
class CachedPartitionPlanBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanBudgetStore
    entries: dict[str, PartitionPlanBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanBudget]:
        return self.inner.list()


def new_cached_partition_plan_budget_store(
    inner: MemoryPartitionPlanBudgetStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanBudgetStore:
    return CachedPartitionPlanBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanBudgetQuery:
    """Selects partition plan budgets. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanBudget]) -> list[PartitionPlanBudget]:
        matched: list[PartitionPlanBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_budgets(
    store: PartitionPlanBudgetStore,
    query: PartitionPlanBudgetQuery,
) -> list[PartitionPlanBudget]:
    return query.apply(store.list())


class PartitionPlanBudgetFactor(Protocol):
    """One step of the partition plan budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanBudget, value: float) -> float: ...


@dataclass
class TieredPartitionPlanBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPartitionPlanBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPartitionPlanBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPartitionPlanBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanBudgetEngine:
    """Runs the partition plan budget steps in order and keeps a trace of each."""

    steps: list[PartitionPlanBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanBudget) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_budget_engine() -> PartitionPlanBudgetEngine:
    return PartitionPlanBudgetEngine(
        steps=[TieredPartitionPlanBudgetAdjuster(bounds=[1199.0, 8256.0], rates=[0.82, 0.89]), RoundingPartitionPlanBudgetAdjuster(step=0.5), CapPartitionPlanBudgetAdjuster(cap=13580.0), PercentPartitionPlanBudgetAdjuster(percent=12.6)],
        trace=[],
        floor=0.3,
        ceiling=70699.7,
    )


@dataclass
class PartitionPlanBudgetView:
    """How screens and exports show a partition plan budget."""

    code: str
    label: str
    starts_at: str
    model_id: str
    created_at: str
    limit_text: str
    cost: str
    floor_value: str
    status_label: str


def to_partition_plan_budget_view(item: PartitionPlanBudget) -> PartitionPlanBudgetView:
    return PartitionPlanBudgetView(
        code=item.code,
        label=item.label,
        starts_at=str(item.starts_at),
        model_id=item.model_id,
        created_at=str(item.created_at),
        limit_text=str(item.limit),
        cost=format(item.cost, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_budget_views(items: list[PartitionPlanBudget]) -> list[PartitionPlanBudgetView]:
    views: list[PartitionPlanBudgetView] = []
    for item in items:
        views.append(to_partition_plan_budget_view(item))
    return views


def sum_partition_plan_budget_view(view: PartitionPlanBudgetView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_created_at = int(view.created_at)
    parsed_limit = int(view.limit_text)
    return float(parsed_starts_at) + float(parsed_created_at) + float(parsed_limit)


@dataclass
class PartitionPlanBudgetDesk:
    """Moves partition plan budgets through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanBudgetStore
    validator: PartitionPlanBudgetValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanBudgetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanBudgetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_partition_plan_budget_desk(store: PartitionPlanBudgetStore, clock: Clock) -> PartitionPlanBudgetDesk:
    return PartitionPlanBudgetDesk(
        store=store,
        validator=default_partition_plan_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_budget_engine(),
    )


def probe_partition_plan_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_partition_plan_budget(score: float) -> str:
    """Names the band a partition plan budget score falls in."""
    if score < 23.9:
        return "ok"
    if score < 65.4:
        return "low"
    return "high"


def partition_plan_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_consumer_lag_reviews_for_budget(items: list[ConsumerLagReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_partition_plan_budgets_from_review(items: list[ConsumerLagReview]) -> list[PartitionPlanBudget]:
    out: list[PartitionPlanBudget] = []
    for item in items:
        derived = new_partition_plan_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_partition_plan_budget(item: PartitionPlanBudget) -> str:
    return normalize_consumer_lag_profile_code(item.code)
