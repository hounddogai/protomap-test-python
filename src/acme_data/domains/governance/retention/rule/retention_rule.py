"""Retention rules: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RetentionRuleStatus(StrEnum):
    """Where a retention rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RetentionRule:
    """A retention rule. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    quantity: int
    archived: bool
    pinned: bool
    budget: float
    approved: bool
    rate: float
    grace_days: int
    status: RetentionRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionRuleStatus) -> bool:
        match self.status:
            case RetentionRuleStatus.REQUESTED:
                return next_ == RetentionRuleStatus.EXPIRED
            case RetentionRuleStatus.GRANTED:
                match next_:
                    case RetentionRuleStatus.REVOKED | RetentionRuleStatus.EXPIRED:
                        return True
                return False
            case RetentionRuleStatus.REVOKED:
                return next_ == RetentionRuleStatus.EXPIRED
        return False

    def move_to(self, next_: RetentionRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'retention rule'} {self.code}"

    def effective_total(self) -> float:
        return round(self.rate - float(self.quantity), 2)

    def copy(self) -> RetentionRule:
        return RetentionRule(
            code=self.code,
            name=self.name,
            description=self.description,
            quantity=self.quantity,
            archived=self.archived,
            pinned=self.pinned,
            budget=self.budget,
            approved=self.approved,
            rate=self.rate,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_rule(code: str, name: str) -> RetentionRule:
    """Starts a retention rule in status requested."""
    return RetentionRule(
        code=code,
        name=name,
        description="",
        quantity=0,
        archived=False,
        pinned=False,
        budget=0.0,
        approved=False,
        rate=0.0,
        grace_days=0,
        status=RetentionRuleStatus.REQUESTED,
    )


class RetentionRuleStore(Protocol):
    """Keeps retention rules by code."""

    def find(self, code: str) -> RetentionRule | None: ...

    def save(self, item: RetentionRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionRule]: ...


@dataclass
class MemoryRetentionRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionRule]
    order: list[str]

    def find(self, code: str) -> RetentionRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionRule) -> None:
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

    def list(self) -> list[RetentionRule]:
        out: list[RetentionRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_rule_store() -> RetentionRuleStore:
    return MemoryRetentionRuleStore(items={}, order=[])


@dataclass
class CachedRetentionRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionRuleStore
    entries: dict[str, RetentionRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionRule]:
        return self.inner.list()


def new_cached_retention_rule_store(inner: MemoryRetentionRuleStore, ttl: int, clock: Clock) -> RetentionRuleStore:
    return CachedRetentionRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionRuleQuery:
    """Selects retention rules. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionRule]) -> list[RetentionRule]:
        matched: list[RetentionRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_rules(store: RetentionRuleStore, query: RetentionRuleQuery) -> list[RetentionRule]:
    return query.apply(store.list())


class RetentionRuleAdjuster(Protocol):
    """One step of the retention rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionRule, value: float) -> float: ...


@dataclass
class RoundingRetentionRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRetentionRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRetentionRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRetentionRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RetentionRuleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: RetentionRule, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class RetentionRuleEngine:
    """Runs the retention rule steps in order and keeps a trace of each."""

    steps: list[RetentionRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RetentionRule) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_retention_rule_engine() -> RetentionRuleEngine:
    return RetentionRuleEngine(
        steps=[RoundingRetentionRuleAdjuster(step=5.0), MinimumRetentionRuleAdjuster(minimum=2.1), TieredRetentionRuleAdjuster(bounds=[3136.0, 5055.0, 8381.0, 9331.0], rates=[0.95, 1.03, 1.11, 0.83]), PercentRetentionRuleAdjuster(percent=9.8), RetentionRuleRateOffsetAdjuster(weight=1.8)],
        trace=[],
        floor=1.9,
        ceiling=84786.2,
    )


def retention_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24163.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24163.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_retention_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_retention_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
