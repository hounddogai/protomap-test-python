"""Default consumer lag estimates: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class DefaultConsumerLagEstimateStatus(StrEnum):
    """Where a default consumer lag estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultConsumerLagEstimate:
    """A default consumer lag estimate as the consumer lag team keeps it."""

    code: str
    label: str
    accuracy: float
    threshold: float
    phone: str
    duration_minutes: int
    attempts: int
    status: DefaultConsumerLagEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsumerLagEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsumerLagEstimateStatus) -> bool:
        match self.status:
            case DefaultConsumerLagEstimateStatus.PLANNED:
                return next_ == DefaultConsumerLagEstimateStatus.SCHEDULED or next_ == DefaultConsumerLagEstimateStatus.COMPLETED
            case DefaultConsumerLagEstimateStatus.SCHEDULED:
                return next_ == DefaultConsumerLagEstimateStatus.IN_PROGRESS or next_ == DefaultConsumerLagEstimateStatus.COMPLETED
            case DefaultConsumerLagEstimateStatus.IN_PROGRESS:
                match next_:
                    case DefaultConsumerLagEstimateStatus.COMPLETED:
                        return True
                return False
            case DefaultConsumerLagEstimateStatus.COMPLETED:
                match next_:
                    case DefaultConsumerLagEstimateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultConsumerLagEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consumer lag estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(self.threshold - float(self.duration_minutes), 2)

    def copy(self) -> DefaultConsumerLagEstimate:
        return DefaultConsumerLagEstimate(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            threshold=self.threshold,
            phone=self.phone,
            duration_minutes=self.duration_minutes,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_consumer_lag_estimate(code: str, label: str) -> DefaultConsumerLagEstimate:
    """Starts a default consumer lag estimate in status planned."""
    return DefaultConsumerLagEstimate(
        code=code,
        label=label,
        accuracy=0.0,
        threshold=0.0,
        phone="",
        duration_minutes=0,
        attempts=0,
        status=DefaultConsumerLagEstimateStatus.PLANNED,
    )


class DefaultConsumerLagEstimateRule(Protocol):
    """A rule a default consumer lag estimate must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsumerLagEstimate) -> list[str]: ...


@dataclass
class DefaultConsumerLagEstimateRequiredLabelRule:
    message: str

    def check(self, item: DefaultConsumerLagEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsumerLagEstimateLabelLengthRule:
    max_length: int

    def check(self, item: DefaultConsumerLagEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsumerLagEstimateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: DefaultConsumerLagEstimate) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConsumerLagEstimateThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DefaultConsumerLagEstimate) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConsumerLagEstimateDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultConsumerLagEstimate) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConsumerLagEstimateValidator:
    """Runs every rule of a default consumer lag estimate."""

    rules: list[DefaultConsumerLagEstimateRule]

    def validate(self, item: DefaultConsumerLagEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultConsumerLagEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsumerLagEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consumer_lag_estimate_validator() -> DefaultConsumerLagEstimateValidator:
    return DefaultConsumerLagEstimateValidator(
        rules=[DefaultConsumerLagEstimateRequiredLabelRule(message="default consumer lag estimate needs an entry"), DefaultConsumerLagEstimateLabelLengthRule(max_length=64), DefaultConsumerLagEstimateAccuracyRangeRule(min=0.9, max=243.6), DefaultConsumerLagEstimateThresholdRangeRule(min=9.4, max=2623.9), DefaultConsumerLagEstimateDurationMinutesRangeRule(min=3600, max=3600)],
    )


class DefaultConsumerLagEstimateStore(Protocol):
    """Keeps default consumer lag estimates by code."""

    def find(self, code: str) -> DefaultConsumerLagEstimate | None: ...

    def save(self, item: DefaultConsumerLagEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultConsumerLagEstimate]: ...


@dataclass
class MemoryDefaultConsumerLagEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultConsumerLagEstimate]
    order: list[str]

    def find(self, code: str) -> DefaultConsumerLagEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultConsumerLagEstimate) -> None:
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

    def list(self) -> list[DefaultConsumerLagEstimate]:
        out: list[DefaultConsumerLagEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_consumer_lag_estimate_store() -> DefaultConsumerLagEstimateStore:
    return MemoryDefaultConsumerLagEstimateStore(items={}, order=[])


@dataclass
class CachedDefaultConsumerLagEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultConsumerLagEstimateStore
    entries: dict[str, DefaultConsumerLagEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultConsumerLagEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultConsumerLagEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultConsumerLagEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultConsumerLagEstimate]:
        return self.inner.list()


def new_cached_default_consumer_lag_estimate_store(
    inner: MemoryDefaultConsumerLagEstimateStore,
    ttl: int,
    clock: Clock,
) -> DefaultConsumerLagEstimateStore:
    return CachedDefaultConsumerLagEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultConsumerLagEstimateQuery:
    """Selects default consumer lag estimates. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultConsumerLagEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultConsumerLagEstimate]) -> list[DefaultConsumerLagEstimate]:
        matched: list[DefaultConsumerLagEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_consumer_lag_estimates(
    store: DefaultConsumerLagEstimateStore,
    query: DefaultConsumerLagEstimateQuery,
) -> list[DefaultConsumerLagEstimate]:
    return query.apply(store.list())


class DefaultConsumerLagEstimateAdjuster(Protocol):
    """One step of the default consumer lag estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConsumerLagEstimate, value: float) -> float: ...


@dataclass
class LabelDefaultConsumerLagEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultConsumerLagEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultConsumerLagEstimateThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: DefaultConsumerLagEstimate, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class TieredDefaultConsumerLagEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultConsumerLagEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultConsumerLagEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultConsumerLagEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultConsumerLagEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultConsumerLagEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultConsumerLagEstimateEngine:
    """Runs the default consumer lag estimate steps in order and keeps a trace of each."""

    steps: list[DefaultConsumerLagEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultConsumerLagEstimate) -> float:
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

    def evaluate_all(self, items: list[DefaultConsumerLagEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_consumer_lag_estimate_engine(flags: Registry) -> DefaultConsumerLagEstimateEngine:
    return DefaultConsumerLagEstimateEngine(
        steps=[LabelDefaultConsumerLagEstimateAdjuster(factors={"east": 1.33}), DefaultConsumerLagEstimateThresholdOffsetAdjuster(weight=0.07), TieredDefaultConsumerLagEstimateAdjuster(bounds=[1103.0, 7281.0], rates=[0.82, 0.82]), PercentDefaultConsumerLagEstimateAdjuster(percent=11.1), FlaggedDefaultConsumerLagEstimateAdjuster(flags=flags, flag="default-consumer-lag-estimate-tiered", percent=-7.6)],
        trace=[],
        floor=1.2,
        ceiling=87650.8,
    )


@dataclass
class DefaultConsumerLagEstimateView:
    """How screens and exports show a default consumer lag estimate."""

    code: str
    label: str
    accuracy: str
    threshold: str
    phone_text: str
    duration_minutes: str
    attempts: str
    status_label: str


def to_default_consumer_lag_estimate_view(item: DefaultConsumerLagEstimate) -> DefaultConsumerLagEstimateView:
    return DefaultConsumerLagEstimateView(
        code=item.code,
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        threshold=format(item.threshold, ".2f"),
        phone_text=truncate(item.phone, 120),
        duration_minutes=str(item.duration_minutes),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_default_consumer_lag_estimate_views(
    items: list[DefaultConsumerLagEstimate],
) -> list[DefaultConsumerLagEstimateView]:
    views: list[DefaultConsumerLagEstimateView] = []
    for item in items:
        views.append(to_default_consumer_lag_estimate_view(item))
    return views


def sum_default_consumer_lag_estimate_view(view: DefaultConsumerLagEstimateView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_threshold = float(view.threshold)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_accuracy + parsed_threshold + float(parsed_duration_minutes)


@dataclass
class DefaultConsumerLagEstimateManager:
    """Moves default consumer lag estimates through their life cycle and keeps a journal of what it did."""

    store: DefaultConsumerLagEstimateStore
    validator: DefaultConsumerLagEstimateValidator
    clock: Clock
    journal: list[str]
    engine: DefaultConsumerLagEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultConsumerLagEstimateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultConsumerLagEstimateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag estimate {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_default_consumer_lag_estimate_manager(
    store: DefaultConsumerLagEstimateStore,
    clock: Clock,
    flags: Registry,
) -> DefaultConsumerLagEstimateManager:
    return DefaultConsumerLagEstimateManager(
        store=store,
        validator=default_default_consumer_lag_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_default_consumer_lag_estimate_engine(flags),
    )


def merge_default_consumer_lag_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_consumer_lag_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_default_consumer_lag_estimate(score: float) -> str:
    """Names the band a default consumer lag estimate score falls in."""
    if score < 4.8:
        return "watch"
    if score < 99.0:
        return "critical"
    return "minimal"
