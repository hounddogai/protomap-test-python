"""Rolling throttle bundles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingThrottleBundleStatus(StrEnum):
    """Where a rolling throttle bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingThrottleBundle:
    """The record of a rolling throttle bundle and its current status."""

    code: str
    name: str
    currency: str
    title: str
    starts_at: int
    priority: int
    category: str
    amount: float
    watermark: int
    pinned: bool
    status: RollingThrottleBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingThrottleBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingThrottleBundleStatus) -> bool:
        match self.status:
            case RollingThrottleBundleStatus.DRAFT:
                return next_ == RollingThrottleBundleStatus.ACTIVE or next_ == RollingThrottleBundleStatus.CLOSED
            case RollingThrottleBundleStatus.PENDING:
                return next_ == RollingThrottleBundleStatus.CLOSED
            case RollingThrottleBundleStatus.ACTIVE:
                return next_ == RollingThrottleBundleStatus.SUSPENDED or next_ == RollingThrottleBundleStatus.CLOSED
            case RollingThrottleBundleStatus.SUSPENDED:
                match next_:
                    case RollingThrottleBundleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingThrottleBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling throttle bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.priority) - self.amount, 2)

    def copy(self) -> RollingThrottleBundle:
        return RollingThrottleBundle(
            code=self.code,
            name=self.name,
            currency=self.currency,
            title=self.title,
            starts_at=self.starts_at,
            priority=self.priority,
            category=self.category,
            amount=self.amount,
            watermark=self.watermark,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_throttle_bundle(code: str, name: str) -> RollingThrottleBundle:
    """Starts a rolling throttle bundle in status draft."""
    return RollingThrottleBundle(
        code=code,
        name=name,
        currency="",
        title="",
        starts_at=0,
        priority=0,
        category="",
        amount=0.0,
        watermark=0,
        pinned=False,
        status=RollingThrottleBundleStatus.DRAFT,
    )


class RollingThrottleBundleRule(Protocol):
    """A rule a rolling throttle bundle must pass. Check returns its problems, or none."""

    def check(self, item: RollingThrottleBundle) -> list[str]: ...


@dataclass
class RollingThrottleBundleTitleLengthRule:
    max_length: int

    def check(self, item: RollingThrottleBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingThrottleBundleCodePrefixRule:
    prefix: str

    def check(self, item: RollingThrottleBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingThrottleBundleCurrencyLengthRule:
    max_length: int

    def check(self, item: RollingThrottleBundle) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingThrottleBundleValidator:
    """Runs every rule of a rolling throttle bundle."""

    rules: list[RollingThrottleBundleRule]

    def validate(self, item: RollingThrottleBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingThrottleBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingThrottleBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_throttle_bundle_validator() -> RollingThrottleBundleValidator:
    return RollingThrottleBundleValidator(
        rules=[RollingThrottleBundleTitleLengthRule(max_length=64), RollingThrottleBundleCodePrefixRule(prefix="Q"), RollingThrottleBundleCurrencyLengthRule(max_length=1000)],
    )


class RollingThrottleBundleStore(Protocol):
    """Keeps rolling throttle bundles by code."""

    def find(self, code: str) -> RollingThrottleBundle | None: ...

    def save(self, item: RollingThrottleBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingThrottleBundle]: ...


@dataclass
class MemoryRollingThrottleBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingThrottleBundle]
    order: list[str]

    def find(self, code: str) -> RollingThrottleBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingThrottleBundle) -> None:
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

    def list(self) -> list[RollingThrottleBundle]:
        out: list[RollingThrottleBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_throttle_bundle_store() -> RollingThrottleBundleStore:
    return MemoryRollingThrottleBundleStore(items={}, order=[])


@dataclass
class CachedRollingThrottleBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingThrottleBundleStore
    entries: dict[str, RollingThrottleBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingThrottleBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingThrottleBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingThrottleBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingThrottleBundle]:
        return self.inner.list()


def new_cached_rolling_throttle_bundle_store(
    inner: MemoryRollingThrottleBundleStore,
    ttl: int,
    clock: Clock,
) -> RollingThrottleBundleStore:
    return CachedRollingThrottleBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingThrottleBundleQuery:
    """Selects rolling throttle bundles. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingThrottleBundle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingThrottleBundle]) -> list[RollingThrottleBundle]:
        matched: list[RollingThrottleBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_throttle_bundles(
    store: RollingThrottleBundleStore,
    query: RollingThrottleBundleQuery,
) -> list[RollingThrottleBundle]:
    return query.apply(store.list())


class RollingThrottleBundleStep(Protocol):
    """One step of the rolling throttle bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingThrottleBundle, value: float) -> float: ...


@dataclass
class CategoryRollingThrottleBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: RollingThrottleBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollingThrottleBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingThrottleBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingThrottleBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingThrottleBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingThrottleBundleEngine:
    """Runs the rolling throttle bundle steps in order and keeps a trace of each."""

    steps: list[RollingThrottleBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingThrottleBundle) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[RollingThrottleBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_throttle_bundle_engine() -> RollingThrottleBundleEngine:
    return RollingThrottleBundleEngine(
        steps=[CategoryRollingThrottleBundleAdjuster(factors={"central": 0.99, "north": 1.33, "west": 0.88}), PercentRollingThrottleBundleAdjuster(percent=10.3), RoundingRollingThrottleBundleAdjuster(step=5.0)],
        trace=[],
        floor=3.9,
        ceiling=19041.2,
    )


@dataclass
class RollingThrottleBundleView:
    """How screens and exports show a rolling throttle bundle."""

    code: str
    name_text: str
    currency: str
    title: str
    starts_at: str
    priority_text: str
    category: str
    amount: str
    watermark: str
    pinned_text: str
    status_label: str


def to_rolling_throttle_bundle_view(item: RollingThrottleBundle) -> RollingThrottleBundleView:
    return RollingThrottleBundleView(
        code=item.code,
        name_text=item.name,
        currency=item.currency,
        title=item.title,
        starts_at=str(item.starts_at),
        priority_text=str(item.priority),
        category=truncate(item.category, 40),
        amount=format(item.amount, ".2f"),
        watermark=str(item.watermark),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_throttle_bundle_views(items: list[RollingThrottleBundle]) -> list[RollingThrottleBundleView]:
    views: list[RollingThrottleBundleView] = []
    for item in items:
        views.append(to_rolling_throttle_bundle_view(item))
    return views


def sum_rolling_throttle_bundle_view(view: RollingThrottleBundleView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_priority = int(view.priority_text)
    parsed_amount = float(view.amount)
    return float(parsed_starts_at) + float(parsed_priority) + parsed_amount


@dataclass
class RollingThrottleBundleManager:
    """Moves rolling throttle bundles through their life cycle and keeps a journal of what it did."""

    store: RollingThrottleBundleStore
    validator: RollingThrottleBundleValidator
    clock: Clock
    journal: list[str]
    engine: RollingThrottleBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling throttle bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingThrottleBundleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling throttle bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingThrottleBundleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling throttle bundle {code} not found")
        result = self.engine.compute(item)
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


def new_rolling_throttle_bundle_manager(
    store: RollingThrottleBundleStore,
    clock: Clock,
) -> RollingThrottleBundleManager:
    return RollingThrottleBundleManager(
        store=store,
        validator=default_rolling_throttle_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_throttle_bundle_engine(),
    )


def merge_rolling_throttle_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_throttle_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_throttle_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-throttle-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
