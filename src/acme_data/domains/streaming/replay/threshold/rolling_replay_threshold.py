"""Rolling replay thresholds: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_window.fallback_consumer_lag_window import (
    FallbackConsumerLagWindow,
    fallback_consumer_lag_window_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollingReplayThresholdStatus(StrEnum):
    """Where a rolling replay threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingReplayThreshold:
    """A rolling replay threshold. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    starts_at: int
    limit: int
    maximum: float
    cost: float
    status: RollingReplayThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingReplayThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingReplayThresholdStatus) -> bool:
        match self.status:
            case RollingReplayThresholdStatus.REQUESTED:
                return next_ == RollingReplayThresholdStatus.GRANTED or next_ == RollingReplayThresholdStatus.REVOKED
            case RollingReplayThresholdStatus.GRANTED:
                match next_:
                    case RollingReplayThresholdStatus.REVOKED | RollingReplayThresholdStatus.EXPIRED:
                        return True
                return False
            case RollingReplayThresholdStatus.REVOKED:
                return next_ == RollingReplayThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: RollingReplayThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling replay threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(self.cost + self.threshold, 2)

    def copy(self) -> RollingReplayThreshold:
        return RollingReplayThreshold(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            starts_at=self.starts_at,
            limit=self.limit,
            maximum=self.maximum,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_replay_threshold(code: str, title: str) -> RollingReplayThreshold:
    """Starts a rolling replay threshold in status requested."""
    return RollingReplayThreshold(
        code=code,
        title=title,
        threshold=0.0,
        starts_at=0,
        limit=0,
        maximum=0.0,
        cost=0.0,
        status=RollingReplayThresholdStatus.REQUESTED,
    )


class RollingReplayThresholdRule(Protocol):
    """A rule a rolling replay threshold must pass. Check returns its problems, or none."""

    def check(self, item: RollingReplayThreshold) -> list[str]: ...


@dataclass
class RollingReplayThresholdStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingReplayThreshold) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingReplayThresholdMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollingReplayThreshold) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RollingReplayThresholdCodePrefixRule:
    prefix: str

    def check(self, item: RollingReplayThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingReplayThresholdTitleLengthRule:
    max_length: int

    def check(self, item: RollingReplayThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingReplayThresholdValidator:
    """Runs every rule of a rolling replay threshold."""

    rules: list[RollingReplayThresholdRule]

    def validate(self, item: RollingReplayThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingReplayThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingReplayThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_replay_threshold_validator() -> RollingReplayThresholdValidator:
    return RollingReplayThresholdValidator(
        rules=[RollingReplayThresholdStartsAtRangeRule(min=64, max=120), RollingReplayThresholdMaximumRangeRule(min=1.2, max=4988.8), RollingReplayThresholdCodePrefixRule(prefix="ACM"), RollingReplayThresholdTitleLengthRule(max_length=32)],
    )


class RollingReplayThresholdStore(Protocol):
    """Keeps rolling replay thresholds by code."""

    def find(self, code: str) -> RollingReplayThreshold | None: ...

    def save(self, item: RollingReplayThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingReplayThreshold]: ...


@dataclass
class MemoryRollingReplayThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingReplayThreshold]
    order: list[str]

    def find(self, code: str) -> RollingReplayThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingReplayThreshold) -> None:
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

    def list(self) -> list[RollingReplayThreshold]:
        out: list[RollingReplayThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_replay_threshold_store() -> RollingReplayThresholdStore:
    return MemoryRollingReplayThresholdStore(items={}, order=[])


@dataclass
class CachedRollingReplayThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingReplayThresholdStore
    entries: dict[str, RollingReplayThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingReplayThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingReplayThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingReplayThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingReplayThreshold]:
        return self.inner.list()


def new_cached_rolling_replay_threshold_store(
    inner: MemoryRollingReplayThresholdStore,
    ttl: int,
    clock: Clock,
) -> RollingReplayThresholdStore:
    return CachedRollingReplayThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingReplayThresholdQuery:
    """Selects rolling replay thresholds. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingReplayThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingReplayThreshold]) -> list[RollingReplayThreshold]:
        matched: list[RollingReplayThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_replay_thresholds(
    store: RollingReplayThresholdStore,
    query: RollingReplayThresholdQuery,
) -> list[RollingReplayThreshold]:
    return query.apply(store.list())


class RollingReplayThresholdAdjuster(Protocol):
    """One step of the rolling replay threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingReplayThreshold, value: float) -> float: ...


@dataclass
class RollingReplayThresholdMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: RollingReplayThreshold, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TitleRollingReplayThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingReplayThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingReplayThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingReplayThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingReplayThresholdEngine:
    """Runs the rolling replay threshold steps in order and keeps a trace of each."""

    steps: list[RollingReplayThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingReplayThreshold) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[RollingReplayThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_replay_threshold_engine() -> RollingReplayThresholdEngine:
    return RollingReplayThresholdEngine(
        steps=[RollingReplayThresholdMaximumOffsetAdjuster(weight=0.69), TitleRollingReplayThresholdAdjuster(factors={"west": 0.85, "retail": 1.15, "north": 1.27}), TieredRollingReplayThresholdAdjuster(bounds=[188.0, 1937.0, 8282.0, 8698.0], rates=[0.87, 0.9, 1.11, 0.96])],
        trace=[],
        floor=2.6,
        ceiling=9115.7,
    )


@dataclass
class RollingReplayThresholdView:
    """How screens and exports show a rolling replay threshold."""

    code: str
    title: str
    threshold: str
    starts_at: str
    limit: str
    maximum: str
    cost: str
    status_label: str


def to_rolling_replay_threshold_view(item: RollingReplayThreshold) -> RollingReplayThresholdView:
    return RollingReplayThresholdView(
        code=truncate(item.code, 120),
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        starts_at=str(item.starts_at),
        limit=str(item.limit),
        maximum=format(item.maximum, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_replay_threshold_views(items: list[RollingReplayThreshold]) -> list[RollingReplayThresholdView]:
    views: list[RollingReplayThresholdView] = []
    for item in items:
        views.append(to_rolling_replay_threshold_view(item))
    return views


def sum_rolling_replay_threshold_view(view: RollingReplayThresholdView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_starts_at = int(view.starts_at)
    parsed_limit = int(view.limit)
    return parsed_threshold + float(parsed_starts_at) + float(parsed_limit)


@dataclass
class RollingReplayThresholdCoordinator:
    """Moves rolling replay thresholds through their life cycle and keeps a journal of what it did."""

    store: RollingReplayThresholdStore
    validator: RollingReplayThresholdValidator
    clock: Clock
    journal: list[str]
    engine: RollingReplayThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling replay threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingReplayThresholdStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling replay threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingReplayThresholdStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling replay threshold {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_rolling_replay_threshold_coordinator(
    store: RollingReplayThresholdStore,
    clock: Clock,
) -> RollingReplayThresholdCoordinator:
    return RollingReplayThresholdCoordinator(
        store=store,
        validator=default_rolling_replay_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_replay_threshold_engine(),
    )


def rolling_replay_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31031.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31031.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_replay_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_fallback_consumer_lag_windows_for_threshold(
    items: list[FallbackConsumerLagWindow],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_rolling_replay_thresholds_from_window(
    items: list[FallbackConsumerLagWindow],
) -> list[RollingReplayThreshold]:
    out: list[RollingReplayThreshold] = []
    for item in items:
        derived = new_rolling_replay_threshold(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_rolling_replay_threshold(item: RollingReplayThreshold) -> float:
    return fallback_consumer_lag_window_weight(9, True)
