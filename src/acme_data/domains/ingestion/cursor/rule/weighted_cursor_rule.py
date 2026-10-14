"""Weighted cursor rules: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class WeightedCursorRuleStatus(StrEnum):
    """Where a weighted cursor rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedCursorRule:
    """A weighted cursor rule as the cursor team keeps it."""

    code: str
    label: str
    job_id: str
    drift: float
    null_ratio: float
    status: WeightedCursorRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCursorRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedCursorRuleStatus) -> bool:
        match self.status:
            case WeightedCursorRuleStatus.PROPOSED:
                return next_ == WeightedCursorRuleStatus.APPROVED or next_ == WeightedCursorRuleStatus.WITHDRAWN
            case WeightedCursorRuleStatus.APPROVED:
                match next_:
                    case WeightedCursorRuleStatus.WITHDRAWN:
                        return True
                return False
            case WeightedCursorRuleStatus.REJECTED:
                return next_ == WeightedCursorRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: WeightedCursorRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cursor rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.drift * self.null_ratio, 2)

    def copy(self) -> WeightedCursorRule:
        return WeightedCursorRule(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            drift=self.drift,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_cursor_rule(code: str, label: str) -> WeightedCursorRule:
    """Starts a weighted cursor rule in status proposed."""
    return WeightedCursorRule(
        code=code,
        label=label,
        job_id="",
        drift=0.0,
        null_ratio=0.0,
        status=WeightedCursorRuleStatus.PROPOSED,
    )


class WeightedCursorRuleStore(Protocol):
    """Keeps weighted cursor rules by code."""

    def find(self, code: str) -> WeightedCursorRule | None: ...

    def save(self, item: WeightedCursorRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCursorRule]: ...


@dataclass
class MemoryWeightedCursorRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCursorRule]
    order: list[str]

    def find(self, code: str) -> WeightedCursorRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCursorRule) -> None:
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

    def list(self) -> list[WeightedCursorRule]:
        out: list[WeightedCursorRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cursor_rule_store() -> WeightedCursorRuleStore:
    return MemoryWeightedCursorRuleStore(items={}, order=[])


@dataclass
class CachedWeightedCursorRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCursorRuleStore
    entries: dict[str, WeightedCursorRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCursorRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCursorRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCursorRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCursorRule]:
        return self.inner.list()


def new_cached_weighted_cursor_rule_store(
    inner: MemoryWeightedCursorRuleStore,
    ttl: int,
    clock: Clock,
) -> WeightedCursorRuleStore:
    return CachedWeightedCursorRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCursorRuleQuery:
    """Selects weighted cursor rules. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCursorRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCursorRule]) -> list[WeightedCursorRule]:
        matched: list[WeightedCursorRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cursor_rules(
    store: WeightedCursorRuleStore,
    query: WeightedCursorRuleQuery,
) -> list[WeightedCursorRule]:
    return query.apply(store.list())


class WeightedCursorRuleModifier(Protocol):
    """One step of the weighted cursor rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCursorRule, value: float) -> float: ...


@dataclass
class TieredWeightedCursorRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedCursorRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedCursorRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCursorRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedCursorRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedCursorRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedCursorRuleEngine:
    """Runs the weighted cursor rule steps in order and keeps a trace of each."""

    steps: list[WeightedCursorRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedCursorRule) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedCursorRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_cursor_rule_engine() -> WeightedCursorRuleEngine:
    return WeightedCursorRuleEngine(
        steps=[TieredWeightedCursorRuleAdjuster(bounds=[4764.0, 5340.0, 7562.0], rates=[1.07, 0.83, 0.88]), RoundingWeightedCursorRuleAdjuster(step=0.1), CapWeightedCursorRuleAdjuster(cap=43995.0)],
        trace=[],
        floor=4.0,
        ceiling=45361.7,
    )


def classify_weighted_cursor_rule(score: float) -> str:
    """Names the band a weighted cursor rule score falls in."""
    if score < 11.0:
        return "high"
    if score < 40.6:
        return "critical"
    if score < 52.4:
        return "ok"
    return "medium"


def merge_weighted_cursor_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_cursor_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def weighted_cursor_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
