"""Global throttle metrics: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.review.adaptive_connector_notice import AdaptiveConnectorNotice
from acme_data.domains.ingestion.connector.review.connector_review import connector_review_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalThrottleMetricStatus(StrEnum):
    """Where a global throttle metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalThrottleMetric:
    """A global throttle metric as the throttle team keeps it."""

    code: str
    label: str
    owner_id: str
    amount: float
    ceiling: float
    threshold: float
    quantity: int
    batch_size: int
    archived: bool
    partition: str
    status: GlobalThrottleMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalThrottleMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalThrottleMetricStatus) -> bool:
        match self.status:
            case GlobalThrottleMetricStatus.IDLE:
                return next_ == GlobalThrottleMetricStatus.STOPPED
            case GlobalThrottleMetricStatus.WARMING:
                match next_:
                    case GlobalThrottleMetricStatus.READY:
                        return True
                return False
            case GlobalThrottleMetricStatus.READY:
                return next_ == GlobalThrottleMetricStatus.STOPPED
            case GlobalThrottleMetricStatus.DRAINING:
                match next_:
                    case GlobalThrottleMetricStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalThrottleMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global throttle metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global throttle metric'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.batch_size) - float(self.quantity), 2)

    def copy(self) -> GlobalThrottleMetric:
        return GlobalThrottleMetric(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            amount=self.amount,
            ceiling=self.ceiling,
            threshold=self.threshold,
            quantity=self.quantity,
            batch_size=self.batch_size,
            archived=self.archived,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_throttle_metric(code: str, label: str) -> GlobalThrottleMetric:
    """Starts a global throttle metric in status idle."""
    return GlobalThrottleMetric(
        code=code,
        label=label,
        owner_id="",
        amount=0.0,
        ceiling=0.0,
        threshold=0.0,
        quantity=0,
        batch_size=0,
        archived=False,
        partition="",
        status=GlobalThrottleMetricStatus.IDLE,
    )


class GlobalThrottleMetricRule(Protocol):
    """A rule a global throttle metric must pass. Check returns its problems, or none."""

    def check(self, item: GlobalThrottleMetric) -> list[str]: ...


@dataclass
class GlobalThrottleMetricQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalThrottleMetric) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalThrottleMetricLabelLengthRule:
    max_length: int

    def check(self, item: GlobalThrottleMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalThrottleMetricPartitionLengthRule:
    max_length: int

    def check(self, item: GlobalThrottleMetric) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalThrottleMetricOwnerIdLengthRule:
    max_length: int

    def check(self, item: GlobalThrottleMetric) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalThrottleMetricValidator:
    """Runs every rule of a global throttle metric."""

    rules: list[GlobalThrottleMetricRule]

    def validate(self, item: GlobalThrottleMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalThrottleMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalThrottleMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_throttle_metric_validator() -> GlobalThrottleMetricValidator:
    return GlobalThrottleMetricValidator(
        rules=[GlobalThrottleMetricQuantityRangeRule(min=64, max=80), GlobalThrottleMetricLabelLengthRule(max_length=16), GlobalThrottleMetricPartitionLengthRule(max_length=255), GlobalThrottleMetricOwnerIdLengthRule(max_length=32)],
    )


class GlobalThrottleMetricStore(Protocol):
    """Keeps global throttle metrics by code."""

    def find(self, code: str) -> GlobalThrottleMetric | None: ...

    def save(self, item: GlobalThrottleMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalThrottleMetric]: ...


@dataclass
class MemoryGlobalThrottleMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalThrottleMetric]
    order: list[str]

    def find(self, code: str) -> GlobalThrottleMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalThrottleMetric) -> None:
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

    def list(self) -> list[GlobalThrottleMetric]:
        out: list[GlobalThrottleMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_throttle_metric_store() -> GlobalThrottleMetricStore:
    return MemoryGlobalThrottleMetricStore(items={}, order=[])


@dataclass
class CachedGlobalThrottleMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalThrottleMetricStore
    entries: dict[str, GlobalThrottleMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalThrottleMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalThrottleMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalThrottleMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalThrottleMetric]:
        return self.inner.list()


def new_cached_global_throttle_metric_store(
    inner: MemoryGlobalThrottleMetricStore,
    ttl: int,
    clock: Clock,
) -> GlobalThrottleMetricStore:
    return CachedGlobalThrottleMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalThrottleMetricQuery:
    """Selects global throttle metrics. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalThrottleMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalThrottleMetric]) -> list[GlobalThrottleMetric]:
        matched: list[GlobalThrottleMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_throttle_metrics(
    store: GlobalThrottleMetricStore,
    query: GlobalThrottleMetricQuery,
) -> list[GlobalThrottleMetric]:
    return query.apply(store.list())


class GlobalThrottleMetricStep(Protocol):
    """One step of the global throttle metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalThrottleMetric, value: float) -> float: ...


@dataclass
class GlobalThrottleMetricBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: GlobalThrottleMetric, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class FlaggedGlobalThrottleMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalThrottleMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalThrottleMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalThrottleMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalThrottleMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalThrottleMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalThrottleMetricEngine:
    """Runs the global throttle metric steps in order and keeps a trace of each."""

    steps: list[GlobalThrottleMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalThrottleMetric) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[GlobalThrottleMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_throttle_metric_engine(flags: Registry) -> GlobalThrottleMetricEngine:
    return GlobalThrottleMetricEngine(
        steps=[GlobalThrottleMetricBatchSizeOffsetAdjuster(weight=0.07), FlaggedGlobalThrottleMetricAdjuster(flags=flags, flag="global-throttle-metric-seasonal", percent=2.9), TieredGlobalThrottleMetricAdjuster(bounds=[3452.0, 8352.0], rates=[1.07, 0.81]), MinimumGlobalThrottleMetricAdjuster(minimum=28.6)],
        trace=[],
        floor=2.5,
        ceiling=59822.6,
    )


@dataclass
class GlobalThrottleMetricService:
    """Moves global throttle metrics through their life cycle and keeps a journal of what it did."""

    store: GlobalThrottleMetricStore
    validator: GlobalThrottleMetricValidator
    clock: Clock
    journal: list[str]
    engine: GlobalThrottleMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global throttle metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalThrottleMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global throttle metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalThrottleMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global throttle metric {code} not found")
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


def new_global_throttle_metric_service(
    store: GlobalThrottleMetricStore,
    clock: Clock,
    flags: Registry,
) -> GlobalThrottleMetricService:
    return GlobalThrottleMetricService(
        store=store,
        validator=default_global_throttle_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_global_throttle_metric_engine(flags),
    )


def probe_global_throttle_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-throttle-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_throttle_metric_code(code: str) -> str:
    """Puts a global throttle metric code in its canonical GTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTM-"):
        return clean
    return f"GTM-{clean.replace(' ', '-')}"


def global_throttle_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_throttle_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23634.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23634.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_adaptive_connector_notices_for_metric(items: list[AdaptiveConnectorNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_global_throttle_metrics_from_notice(items: list[AdaptiveConnectorNotice]) -> list[GlobalThrottleMetric]:
    out: list[GlobalThrottleMetric] = []
    for item in items:
        derived = new_global_throttle_metric(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_global_throttle_metric(item: GlobalThrottleMetric) -> str:
    return connector_review_bucket(item.net_exposure())
