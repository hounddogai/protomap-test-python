"""Idle cluster rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class IdleClusterRuleStatus(StrEnum):
    """Where a idle cluster rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class IdleClusterRule:
    """A idle cluster rule as the idle cluster team keeps it."""

    code: str
    name: str
    weight: float
    dataset_id: str
    drift: float
    limit: int
    score: float
    reviewer: str
    floor_value: float
    starts_at: int
    source: str
    status: IdleClusterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterRuleStatus) -> bool:
        match self.status:
            case IdleClusterRuleStatus.PLANNED:
                return next_ == IdleClusterRuleStatus.SCHEDULED or next_ == IdleClusterRuleStatus.IN_PROGRESS
            case IdleClusterRuleStatus.SCHEDULED:
                return next_ == IdleClusterRuleStatus.IN_PROGRESS
            case IdleClusterRuleStatus.IN_PROGRESS:
                match next_:
                    case IdleClusterRuleStatus.COMPLETED | IdleClusterRuleStatus.CANCELLED:
                        return True
                return False
            case IdleClusterRuleStatus.COMPLETED:
                return next_ == IdleClusterRuleStatus.CANCELLED
        return False

    def move_to(self, next_: IdleClusterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.starts_at) - self.floor_value, 2)

    def copy(self) -> IdleClusterRule:
        return IdleClusterRule(
            code=self.code,
            name=self.name,
            weight=self.weight,
            dataset_id=self.dataset_id,
            drift=self.drift,
            limit=self.limit,
            score=self.score,
            reviewer=self.reviewer,
            floor_value=self.floor_value,
            starts_at=self.starts_at,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_idle_cluster_rule(code: str, name: str) -> IdleClusterRule:
    """Starts a idle cluster rule in status planned."""
    return IdleClusterRule(
        code=code,
        name=name,
        weight=0.0,
        dataset_id="",
        drift=0.0,
        limit=0,
        score=0.0,
        reviewer="",
        floor_value=0.0,
        starts_at=0,
        source="",
        status=IdleClusterRuleStatus.PLANNED,
    )


class IdleClusterRuleRule(Protocol):
    """A rule a idle cluster rule must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterRule) -> list[str]: ...


@dataclass
class IdleClusterRuleWeightRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterRule) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterRuleDatasetIdLengthRule:
    max_length: int

    def check(self, item: IdleClusterRule) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterRuleRequiredReviewerRule:
    message: str

    def check(self, item: IdleClusterRule) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterRuleValidator:
    """Runs every rule of a idle cluster rule."""

    rules: list[IdleClusterRuleRule]

    def validate(self, item: IdleClusterRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_rule_validator() -> IdleClusterRuleValidator:
    return IdleClusterRuleValidator(
        rules=[IdleClusterRuleWeightRangeRule(min=4.5, max=3399.3), IdleClusterRuleDatasetIdLengthRule(max_length=86400), IdleClusterRuleRequiredReviewerRule(message="idle cluster rule needs an entry")],
    )


class IdleClusterRuleStore(Protocol):
    """Keeps idle cluster rules by code."""

    def find(self, code: str) -> IdleClusterRule | None: ...

    def save(self, item: IdleClusterRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterRule]: ...


@dataclass
class MemoryIdleClusterRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterRule]
    order: list[str]

    def find(self, code: str) -> IdleClusterRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterRule) -> None:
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

    def list(self) -> list[IdleClusterRule]:
        out: list[IdleClusterRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_rule_store() -> IdleClusterRuleStore:
    return MemoryIdleClusterRuleStore(items={}, order=[])


@dataclass
class CachedIdleClusterRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterRuleStore
    entries: dict[str, IdleClusterRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterRule]:
        return self.inner.list()


def new_cached_idle_cluster_rule_store(
    inner: MemoryIdleClusterRuleStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterRuleStore:
    return CachedIdleClusterRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterRuleQuery:
    """Selects idle cluster rules. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterRule]) -> list[IdleClusterRule]:
        matched: list[IdleClusterRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_rules(store: IdleClusterRuleStore, query: IdleClusterRuleQuery) -> list[IdleClusterRule]:
    return query.apply(store.list())


class IdleClusterRuleFactor(Protocol):
    """One step of the idle cluster rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterRule, value: float) -> float: ...


@dataclass
class RoundingIdleClusterRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapIdleClusterRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredIdleClusterRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceIdleClusterRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: IdleClusterRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IdleClusterRuleEngine:
    """Runs the idle cluster rule steps in order and keeps a trace of each."""

    steps: list[IdleClusterRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterRule) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_rule_engine() -> IdleClusterRuleEngine:
    return IdleClusterRuleEngine(
        steps=[RoundingIdleClusterRuleAdjuster(step=0.5), CapIdleClusterRuleAdjuster(cap=49816.0), TieredIdleClusterRuleAdjuster(bounds=[753.0, 1655.0, 2319.0, 6881.0], rates=[0.8, 1.08, 1.16, 1.15]), SourceIdleClusterRuleAdjuster(factors={"central": 0.8, "online": 0.97})],
        trace=[],
        floor=0.7,
        ceiling=42173.8,
    )


@dataclass
class IdleClusterRuleManager:
    """Moves idle cluster rules through their life cycle and keeps a journal of what it did."""

    store: IdleClusterRuleStore
    validator: IdleClusterRuleValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterRuleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterRuleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster rule {code} not found")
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


def new_idle_cluster_rule_manager(store: IdleClusterRuleStore, clock: Clock) -> IdleClusterRuleManager:
    return IdleClusterRuleManager(
        store=store,
        validator=default_idle_cluster_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_rule_engine(),
    )


def idle_cluster_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def idle_cluster_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68853.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68853.0:
            break
        spent += amount
        accepted += 1
    return accepted
