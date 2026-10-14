"""Tiered idle cluster estimates: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredIdleClusterEstimateStatus(StrEnum):
    """Where a tiered idle cluster estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredIdleClusterEstimate:
    """A tiered idle cluster estimate as the idle cluster team keeps it."""

    code: str
    name: str
    sequence: int
    budget: float
    priority: int
    timezone: str
    discount: float
    minimum: float
    amount: float
    status: TieredIdleClusterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredIdleClusterEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredIdleClusterEstimateStatus) -> bool:
        match self.status:
            case TieredIdleClusterEstimateStatus.OPEN:
                return next_ == TieredIdleClusterEstimateStatus.RESOLVED
            case TieredIdleClusterEstimateStatus.IN_REVIEW:
                match next_:
                    case TieredIdleClusterEstimateStatus.ARCHIVED:
                        return True
                return False
            case TieredIdleClusterEstimateStatus.RESOLVED:
                return next_ == TieredIdleClusterEstimateStatus.ARCHIVED
            case TieredIdleClusterEstimateStatus.REOPENED:
                return next_ == TieredIdleClusterEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredIdleClusterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered idle cluster estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_value(self) -> float:
        return round(self.discount + float(self.sequence), 2)

    def copy(self) -> TieredIdleClusterEstimate:
        return TieredIdleClusterEstimate(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            budget=self.budget,
            priority=self.priority,
            timezone=self.timezone,
            discount=self.discount,
            minimum=self.minimum,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_idle_cluster_estimate(code: str, name: str) -> TieredIdleClusterEstimate:
    """Starts a tiered idle cluster estimate in status open."""
    return TieredIdleClusterEstimate(
        code=code,
        name=name,
        sequence=0,
        budget=0.0,
        priority=0,
        timezone="",
        discount=0.0,
        minimum=0.0,
        amount=0.0,
        status=TieredIdleClusterEstimateStatus.OPEN,
    )


class TieredIdleClusterEstimateRule(Protocol):
    """A rule a tiered idle cluster estimate must pass. Check returns its problems, or none."""

    def check(self, item: TieredIdleClusterEstimate) -> list[str]: ...


@dataclass
class TieredIdleClusterEstimatePriorityRangeRule:
    min: int
    max: int

    def check(self, item: TieredIdleClusterEstimate) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredIdleClusterEstimateSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TieredIdleClusterEstimate) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class TieredIdleClusterEstimateAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: TieredIdleClusterEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is too long"]
        return []


@dataclass
class TieredIdleClusterEstimateCodeLengthRule:
    max_length: int

    def check(self, item: TieredIdleClusterEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredIdleClusterEstimateValidator:
    """Runs every rule of a tiered idle cluster estimate."""

    rules: list[TieredIdleClusterEstimateRule]

    def validate(self, item: TieredIdleClusterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredIdleClusterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredIdleClusterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_idle_cluster_estimate_validator() -> TieredIdleClusterEstimateValidator:
    return TieredIdleClusterEstimateValidator(
        rules=[TieredIdleClusterEstimatePriorityRangeRule(min=32, max=80), TieredIdleClusterEstimateSequenceRangeRule(min=80, max=255), TieredIdleClusterEstimateAllowedTimezoneRule(allowed=["batched"]), TieredIdleClusterEstimateCodeLengthRule(max_length=64)],
    )


class TieredIdleClusterEstimateStore(Protocol):
    """Keeps tiered idle cluster estimates by code."""

    def find(self, code: str) -> TieredIdleClusterEstimate | None: ...

    def save(self, item: TieredIdleClusterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredIdleClusterEstimate]: ...


@dataclass
class MemoryTieredIdleClusterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredIdleClusterEstimate]
    order: list[str]

    def find(self, code: str) -> TieredIdleClusterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredIdleClusterEstimate) -> None:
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

    def list(self) -> list[TieredIdleClusterEstimate]:
        out: list[TieredIdleClusterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_idle_cluster_estimate_store() -> TieredIdleClusterEstimateStore:
    return MemoryTieredIdleClusterEstimateStore(items={}, order=[])


@dataclass
class CachedTieredIdleClusterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredIdleClusterEstimateStore
    entries: dict[str, TieredIdleClusterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredIdleClusterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredIdleClusterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredIdleClusterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredIdleClusterEstimate]:
        return self.inner.list()


def new_cached_tiered_idle_cluster_estimate_store(
    inner: MemoryTieredIdleClusterEstimateStore,
    ttl: int,
    clock: Clock,
) -> TieredIdleClusterEstimateStore:
    return CachedTieredIdleClusterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredIdleClusterEstimateQuery:
    """Selects tiered idle cluster estimates. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredIdleClusterEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredIdleClusterEstimate]) -> list[TieredIdleClusterEstimate]:
        matched: list[TieredIdleClusterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_idle_cluster_estimates(
    store: TieredIdleClusterEstimateStore,
    query: TieredIdleClusterEstimateQuery,
) -> list[TieredIdleClusterEstimate]:
    return query.apply(store.list())


class TieredIdleClusterEstimateAdjuster(Protocol):
    """One step of the tiered idle cluster estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredIdleClusterEstimate, value: float) -> float: ...


@dataclass
class TieredTieredIdleClusterEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredIdleClusterEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTieredIdleClusterEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredIdleClusterEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameTieredIdleClusterEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TieredIdleClusterEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredIdleClusterEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredIdleClusterEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredIdleClusterEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredIdleClusterEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredIdleClusterEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredIdleClusterEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredIdleClusterEstimateEngine:
    """Runs the tiered idle cluster estimate steps in order and keeps a trace of each."""

    steps: list[TieredIdleClusterEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredIdleClusterEstimate) -> float:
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

    def evaluate_all(self, items: list[TieredIdleClusterEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_idle_cluster_estimate_engine() -> TieredIdleClusterEstimateEngine:
    return TieredIdleClusterEstimateEngine(
        steps=[TieredTieredIdleClusterEstimateAdjuster(bounds=[2569.0, 5593.0], rates=[0.96, 1.03]), PercentTieredIdleClusterEstimateAdjuster(percent=24.0), NameTieredIdleClusterEstimateAdjuster(factors={"south": 0.79, "retail": 0.88, "east": 0.76}), CapTieredIdleClusterEstimateAdjuster(cap=19223.0), RoundingTieredIdleClusterEstimateAdjuster(step=0.25), MinimumTieredIdleClusterEstimateAdjuster(minimum=37.5)],
        trace=[],
        floor=0.9,
        ceiling=87222.2,
    )


@dataclass
class TieredIdleClusterEstimateView:
    """How screens and exports show a tiered idle cluster estimate."""

    code: str
    name_text: str
    sequence: str
    budget: str
    priority_text: str
    timezone: str
    discount: str
    minimum: str
    amount: str
    status_label: str


def to_tiered_idle_cluster_estimate_view(item: TieredIdleClusterEstimate) -> TieredIdleClusterEstimateView:
    return TieredIdleClusterEstimateView(
        code=item.code,
        name_text=item.name,
        sequence=str(item.sequence),
        budget=format(item.budget, ".2f"),
        priority_text=str(item.priority),
        timezone=item.timezone,
        discount=format(item.discount, ".2f"),
        minimum=format(item.minimum, ".2f"),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_idle_cluster_estimate_views(
    items: list[TieredIdleClusterEstimate],
) -> list[TieredIdleClusterEstimateView]:
    views: list[TieredIdleClusterEstimateView] = []
    for item in items:
        views.append(to_tiered_idle_cluster_estimate_view(item))
    return views


def sum_tiered_idle_cluster_estimate_view(view: TieredIdleClusterEstimateView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_budget = float(view.budget)
    parsed_priority = int(view.priority_text)
    return float(parsed_sequence) + parsed_budget + float(parsed_priority)


@dataclass
class TieredIdleClusterEstimateDesk:
    """Moves tiered idle cluster estimates through their life cycle and keeps a journal of what it did."""

    store: TieredIdleClusterEstimateStore
    validator: TieredIdleClusterEstimateValidator
    clock: Clock
    journal: list[str]
    engine: TieredIdleClusterEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered idle cluster estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredIdleClusterEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered idle cluster estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredIdleClusterEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered idle cluster estimate {code} not found")
        result = self.engine.price(item)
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


def new_tiered_idle_cluster_estimate_desk(
    store: TieredIdleClusterEstimateStore,
    clock: Clock,
) -> TieredIdleClusterEstimateDesk:
    return TieredIdleClusterEstimateDesk(
        store=store,
        validator=default_tiered_idle_cluster_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_idle_cluster_estimate_engine(),
    )


def tiered_idle_cluster_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tiered_idle_cluster_estimate(score: float) -> str:
    """Names the band a tiered idle cluster estimate score falls in."""
    if score < 11.7:
        return "low"
    if score < 34.8:
        return "ok"
    if score < 52.9:
        return "watch"
    return "medium"
