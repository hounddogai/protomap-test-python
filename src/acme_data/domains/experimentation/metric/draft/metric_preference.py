"""Metric preferences: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.snapshot.variant_agreement import VariantAgreement
from acme_data.domains.experimentation.variant.snapshot.variant_snapshot import variant_snapshot_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class MetricPreferenceStatus(StrEnum):
    """Where a metric preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MetricPreference:
    """The record of a metric preference and its current status."""

    code: str
    label: str
    channel: str
    attempts: int
    ceiling: float
    segment: str
    quantity: int
    locale: str
    duration_minutes: int
    status: MetricPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MetricPreferenceStatus) -> bool:
        match self.status:
            case MetricPreferenceStatus.IDLE:
                match next_:
                    case MetricPreferenceStatus.WARMING:
                        return True
                return False
            case MetricPreferenceStatus.WARMING:
                match next_:
                    case MetricPreferenceStatus.STOPPED:
                        return True
                return False
            case MetricPreferenceStatus.READY:
                match next_:
                    case MetricPreferenceStatus.STOPPED:
                        return True
                return False
            case MetricPreferenceStatus.DRAINING:
                return next_ == MetricPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: MetricPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'metric preference'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.duration_minutes) + float(self.quantity), 2)

    def copy(self) -> MetricPreference:
        return MetricPreference(
            code=self.code,
            label=self.label,
            channel=self.channel,
            attempts=self.attempts,
            ceiling=self.ceiling,
            segment=self.segment,
            quantity=self.quantity,
            locale=self.locale,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_metric_preference(code: str, label: str) -> MetricPreference:
    """Starts a metric preference in status idle."""
    return MetricPreference(
        code=code,
        label=label,
        channel="",
        attempts=0,
        ceiling=0.0,
        segment="",
        quantity=0,
        locale="",
        duration_minutes=0,
        status=MetricPreferenceStatus.IDLE,
    )


class MetricPreferenceRule(Protocol):
    """A rule a metric preference must pass. Check returns its problems, or none."""

    def check(self, item: MetricPreference) -> list[str]: ...


@dataclass
class MetricPreferenceAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: MetricPreference) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class MetricPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: MetricPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricPreferenceAllowedLabelRule:
    allowed: list[str]

    def check(self, item: MetricPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class MetricPreferenceValidator:
    """Runs every rule of a metric preference."""

    rules: list[MetricPreferenceRule]

    def validate(self, item: MetricPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_preference_validator() -> MetricPreferenceValidator:
    return MetricPreferenceValidator(
        rules=[MetricPreferenceAttemptsRangeRule(min=1000, max=3600), MetricPreferenceCodePrefixRule(prefix="X"), MetricPreferenceAllowedLabelRule(allowed=[])],
    )


class MetricPreferenceStore(Protocol):
    """Keeps metric preferences by code."""

    def find(self, code: str) -> MetricPreference | None: ...

    def save(self, item: MetricPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricPreference]: ...


@dataclass
class MemoryMetricPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricPreference]
    order: list[str]

    def find(self, code: str) -> MetricPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricPreference) -> None:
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

    def list(self) -> list[MetricPreference]:
        out: list[MetricPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_preference_store() -> MetricPreferenceStore:
    return MemoryMetricPreferenceStore(items={}, order=[])


@dataclass
class CachedMetricPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricPreferenceStore
    entries: dict[str, MetricPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricPreference]:
        return self.inner.list()


def new_cached_metric_preference_store(
    inner: MemoryMetricPreferenceStore,
    ttl: int,
    clock: Clock,
) -> MetricPreferenceStore:
    return CachedMetricPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricPreferenceQuery:
    """Selects metric preferences. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricPreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricPreference]) -> list[MetricPreference]:
        matched: list[MetricPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_preferences(store: MetricPreferenceStore, query: MetricPreferenceQuery) -> list[MetricPreference]:
    return query.apply(store.list())


class MetricPreferenceAdjuster(Protocol):
    """One step of the metric preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricPreference, value: float) -> float: ...


@dataclass
class TieredMetricPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MetricPreferenceDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: MetricPreference, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class ChannelMetricPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: MetricPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumMetricPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MetricPreferenceEngine:
    """Runs the metric preference steps in order and keeps a trace of each."""

    steps: list[MetricPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MetricPreference) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_metric_preference_engine() -> MetricPreferenceEngine:
    return MetricPreferenceEngine(
        steps=[TieredMetricPreferenceAdjuster(bounds=[2050.0, 6730.0], rates=[1.08, 0.93]), MetricPreferenceDurationMinutesOffsetAdjuster(weight=0.09), ChannelMetricPreferenceAdjuster(factors={"south": 1.37, "east": 1.22, "west": 1.25}), MinimumMetricPreferenceAdjuster(minimum=4.1)],
        trace=[],
        floor=1.4,
        ceiling=86783.4,
    )


@dataclass
class MetricPreferenceWorkflow:
    """Moves metric preferences through their life cycle and keeps a journal of what it did."""

    store: MetricPreferenceStore
    validator: MetricPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: MetricPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricPreferenceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricPreferenceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric preference {code} not found")
        result = self.engine.run(item)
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


def new_metric_preference_workflow(store: MetricPreferenceStore, clock: Clock) -> MetricPreferenceWorkflow:
    return MetricPreferenceWorkflow(
        store=store,
        validator=default_metric_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_preference_engine(),
    )


def classify_metric_preference(score: float) -> str:
    """Names the band a metric preference score falls in."""
    if score < 20.6:
        return "watch"
    if score < 29.5:
        return "minimal"
    if score < 69.2:
        return "high"
    return "low"


def metric_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_variant_agreements_for_preference(items: list[VariantAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_metric_preferences_from_agreement(items: list[VariantAgreement]) -> list[MetricPreference]:
    out: list[MetricPreference] = []
    for item in items:
        derived = new_metric_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_metric_preference(item: MetricPreference) -> str:
    return variant_snapshot_bucket(item.adjusted_volume())
