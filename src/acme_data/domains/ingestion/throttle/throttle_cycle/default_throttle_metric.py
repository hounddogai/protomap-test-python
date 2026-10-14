"""Default throttle metrics: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DefaultThrottleMetricStatus(StrEnum):
    """Where a default throttle metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultThrottleMetric:
    """One default throttle metric, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    maximum: float
    accuracy: float
    checksum: str
    limit: int
    rate: float
    country: str
    grace_days: int
    status: DefaultThrottleMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultThrottleMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultThrottleMetricStatus) -> bool:
        match self.status:
            case DefaultThrottleMetricStatus.PROPOSED:
                return next_ == DefaultThrottleMetricStatus.APPROVED or next_ == DefaultThrottleMetricStatus.WITHDRAWN
            case DefaultThrottleMetricStatus.APPROVED:
                return next_ == DefaultThrottleMetricStatus.REJECTED
            case DefaultThrottleMetricStatus.REJECTED:
                return next_ == DefaultThrottleMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultThrottleMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default throttle metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default throttle metric'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.limit) + float(self.grace_days), 2)

    def copy(self) -> DefaultThrottleMetric:
        return DefaultThrottleMetric(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            maximum=self.maximum,
            accuracy=self.accuracy,
            checksum=self.checksum,
            limit=self.limit,
            rate=self.rate,
            country=self.country,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_throttle_metric(code: str, title: str) -> DefaultThrottleMetric:
    """Starts a default throttle metric in status proposed."""
    return DefaultThrottleMetric(
        code=code,
        title=title,
        threshold=0.0,
        maximum=0.0,
        accuracy=0.0,
        checksum="",
        limit=0,
        rate=0.0,
        country="",
        grace_days=0,
        status=DefaultThrottleMetricStatus.PROPOSED,
    )


class DefaultThrottleMetricRule(Protocol):
    """A rule a default throttle metric must pass. Check returns its problems, or none."""

    def check(self, item: DefaultThrottleMetric) -> list[str]: ...


@dataclass
class DefaultThrottleMetricAllowedCountryRule:
    allowed: list[str]

    def check(self, item: DefaultThrottleMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is missing"]
        return []


@dataclass
class DefaultThrottleMetricCountryLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleMetric) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleMetricTitleLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleMetricCodePrefixRule:
    prefix: str

    def check(self, item: DefaultThrottleMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultThrottleMetricCodeLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleMetricValidator:
    """Runs every rule of a default throttle metric."""

    rules: list[DefaultThrottleMetricRule]

    def validate(self, item: DefaultThrottleMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultThrottleMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultThrottleMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_throttle_metric_validator() -> DefaultThrottleMetricValidator:
    return DefaultThrottleMetricValidator(
        rules=[DefaultThrottleMetricAllowedCountryRule(allowed=["seasonal", "default", "tiered"]), DefaultThrottleMetricCountryLengthRule(max_length=120), DefaultThrottleMetricTitleLengthRule(max_length=86400), DefaultThrottleMetricCodePrefixRule(prefix="REF"), DefaultThrottleMetricCodeLengthRule(max_length=86400)],
    )


class DefaultThrottleMetricStore(Protocol):
    """Keeps default throttle metrics by code."""

    def find(self, code: str) -> DefaultThrottleMetric | None: ...

    def save(self, item: DefaultThrottleMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultThrottleMetric]: ...


@dataclass
class MemoryDefaultThrottleMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultThrottleMetric]
    order: list[str]

    def find(self, code: str) -> DefaultThrottleMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultThrottleMetric) -> None:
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

    def list(self) -> list[DefaultThrottleMetric]:
        out: list[DefaultThrottleMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_throttle_metric_store() -> DefaultThrottleMetricStore:
    return MemoryDefaultThrottleMetricStore(items={}, order=[])


@dataclass
class CachedDefaultThrottleMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultThrottleMetricStore
    entries: dict[str, DefaultThrottleMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultThrottleMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultThrottleMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultThrottleMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultThrottleMetric]:
        return self.inner.list()


def new_cached_default_throttle_metric_store(
    inner: MemoryDefaultThrottleMetricStore,
    ttl: int,
    clock: Clock,
) -> DefaultThrottleMetricStore:
    return CachedDefaultThrottleMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultThrottleMetricQuery:
    """Selects default throttle metrics. Empty fields match all."""

    country: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultThrottleMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultThrottleMetric]) -> list[DefaultThrottleMetric]:
        matched: list[DefaultThrottleMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_throttle_metrics(
    store: DefaultThrottleMetricStore,
    query: DefaultThrottleMetricQuery,
) -> list[DefaultThrottleMetric]:
    return query.apply(store.list())


class DefaultThrottleMetricFactor(Protocol):
    """One step of the default throttle metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultThrottleMetric, value: float) -> float: ...


@dataclass
class DefaultThrottleMetricMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: DefaultThrottleMetric, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class CapDefaultThrottleMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultThrottleMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultThrottleMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultThrottleMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultThrottleMetricEngine:
    """Runs the default throttle metric steps in order and keeps a trace of each."""

    steps: list[DefaultThrottleMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultThrottleMetric) -> float:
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

    def evaluate_all(self, items: list[DefaultThrottleMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_throttle_metric_engine() -> DefaultThrottleMetricEngine:
    return DefaultThrottleMetricEngine(
        steps=[DefaultThrottleMetricMaximumOffsetAdjuster(weight=0.47), CapDefaultThrottleMetricAdjuster(cap=8398.0), PercentDefaultThrottleMetricAdjuster(percent=9.0)],
        trace=[],
        floor=1.7,
        ceiling=63601.3,
    )


@dataclass
class DefaultThrottleMetricCoordinator:
    """Moves default throttle metrics through their life cycle and keeps a journal of what it did."""

    store: DefaultThrottleMetricStore
    validator: DefaultThrottleMetricValidator
    clock: Clock
    journal: list[str]
    engine: DefaultThrottleMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultThrottleMetricStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultThrottleMetricStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle metric {code} not found")
        result = self.engine.price(item)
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


def new_default_throttle_metric_coordinator(
    store: DefaultThrottleMetricStore,
    clock: Clock,
) -> DefaultThrottleMetricCoordinator:
    return DefaultThrottleMetricCoordinator(
        store=store,
        validator=default_default_throttle_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_default_throttle_metric_engine(),
    )


def default_throttle_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_throttle_metric_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def default_throttle_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44285.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44285.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_throttle_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
