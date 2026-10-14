"""Weighted incident estimates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedIncidentEstimateStatus(StrEnum):
    """Where a weighted incident estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedIncidentEstimate:
    """A weighted incident estimate. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    amount: float
    ceiling: float
    archived: bool
    starts_at: int
    channel: str
    null_ratio: float
    notes: str
    schema_version: int
    status: WeightedIncidentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIncidentEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedIncidentEstimateStatus) -> bool:
        match self.status:
            case WeightedIncidentEstimateStatus.CREATED:
                return next_ == WeightedIncidentEstimateStatus.VALIDATED
            case WeightedIncidentEstimateStatus.VALIDATED:
                match next_:
                    case WeightedIncidentEstimateStatus.PUBLISHED | WeightedIncidentEstimateStatus.RETIRED:
                        return True
                return False
            case WeightedIncidentEstimateStatus.PUBLISHED:
                match next_:
                    case WeightedIncidentEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedIncidentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted incident estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'weighted incident estimate'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.schema_version) * self.null_ratio, 2)

    def copy(self) -> WeightedIncidentEstimate:
        return WeightedIncidentEstimate(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            amount=self.amount,
            ceiling=self.ceiling,
            archived=self.archived,
            starts_at=self.starts_at,
            channel=self.channel,
            null_ratio=self.null_ratio,
            notes=self.notes,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_incident_estimate(code: str, label: str) -> WeightedIncidentEstimate:
    """Starts a weighted incident estimate in status created."""
    return WeightedIncidentEstimate(
        code=code,
        label=label,
        duration_minutes=0,
        amount=0.0,
        ceiling=0.0,
        archived=False,
        starts_at=0,
        channel="",
        null_ratio=0.0,
        notes="",
        schema_version=0,
        status=WeightedIncidentEstimateStatus.CREATED,
    )


class WeightedIncidentEstimateRule(Protocol):
    """A rule a weighted incident estimate must pass. Check returns its problems, or none."""

    def check(self, item: WeightedIncidentEstimate) -> list[str]: ...


@dataclass
class WeightedIncidentEstimateAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedIncidentEstimate) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WeightedIncidentEstimateRequiredCodeRule:
    message: str

    def check(self, item: WeightedIncidentEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedIncidentEstimateRequiredLabelRule:
    message: str

    def check(self, item: WeightedIncidentEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedIncidentEstimateLabelLengthRule:
    max_length: int

    def check(self, item: WeightedIncidentEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIncidentEstimateChannelLengthRule:
    max_length: int

    def check(self, item: WeightedIncidentEstimate) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIncidentEstimateStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedIncidentEstimate) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class WeightedIncidentEstimateValidator:
    """Runs every rule of a weighted incident estimate."""

    rules: list[WeightedIncidentEstimateRule]

    def validate(self, item: WeightedIncidentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedIncidentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedIncidentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_incident_estimate_validator() -> WeightedIncidentEstimateValidator:
    return WeightedIncidentEstimateValidator(
        rules=[WeightedIncidentEstimateAmountRangeRule(min=2.0, max=4583.6), WeightedIncidentEstimateRequiredCodeRule(message="weighted incident estimate needs this field"), WeightedIncidentEstimateRequiredLabelRule(message="weighted incident estimate needs a value"), WeightedIncidentEstimateLabelLengthRule(max_length=80), WeightedIncidentEstimateChannelLengthRule(max_length=80), WeightedIncidentEstimateStartsAtRangeRule(min=255, max=1000)],
    )


class WeightedIncidentEstimateStore(Protocol):
    """Keeps weighted incident estimates by code."""

    def find(self, code: str) -> WeightedIncidentEstimate | None: ...

    def save(self, item: WeightedIncidentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedIncidentEstimate]: ...


@dataclass
class MemoryWeightedIncidentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedIncidentEstimate]
    order: list[str]

    def find(self, code: str) -> WeightedIncidentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedIncidentEstimate) -> None:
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

    def list(self) -> list[WeightedIncidentEstimate]:
        out: list[WeightedIncidentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_incident_estimate_store() -> WeightedIncidentEstimateStore:
    return MemoryWeightedIncidentEstimateStore(items={}, order=[])


@dataclass
class CachedWeightedIncidentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedIncidentEstimateStore
    entries: dict[str, WeightedIncidentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedIncidentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedIncidentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedIncidentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedIncidentEstimate]:
        return self.inner.list()


def new_cached_weighted_incident_estimate_store(
    inner: MemoryWeightedIncidentEstimateStore,
    ttl: int,
    clock: Clock,
) -> WeightedIncidentEstimateStore:
    return CachedWeightedIncidentEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedIncidentEstimateQuery:
    """Selects weighted incident estimates. Empty fields match all."""

    channel: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedIncidentEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedIncidentEstimate]) -> list[WeightedIncidentEstimate]:
        matched: list[WeightedIncidentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_incident_estimates(
    store: WeightedIncidentEstimateStore,
    query: WeightedIncidentEstimateQuery,
) -> list[WeightedIncidentEstimate]:
    return query.apply(store.list())


class WeightedIncidentEstimateAdjuster(Protocol):
    """One step of the weighted incident estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedIncidentEstimate, value: float) -> float: ...


@dataclass
class ChannelWeightedIncidentEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: WeightedIncidentEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedIncidentEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedIncidentEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedIncidentEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedIncidentEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedIncidentEstimateEngine:
    """Runs the weighted incident estimate steps in order and keeps a trace of each."""

    steps: list[WeightedIncidentEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedIncidentEstimate) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[WeightedIncidentEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_incident_estimate_engine() -> WeightedIncidentEstimateEngine:
    return WeightedIncidentEstimateEngine(
        steps=[ChannelWeightedIncidentEstimateAdjuster(factors={"west": 1.01, "central": 0.99, "south": 0.86}), TieredWeightedIncidentEstimateAdjuster(bounds=[5264.0, 7005.0, 7616.0], rates=[0.84, 1.13, 0.82]), RoundingWeightedIncidentEstimateAdjuster(step=0.5)],
        trace=[],
        floor=1.7,
        ceiling=40447.9,
    )


@dataclass
class WeightedIncidentEstimateService:
    """Moves weighted incident estimates through their life cycle and keeps a journal of what it did."""

    store: WeightedIncidentEstimateStore
    validator: WeightedIncidentEstimateValidator
    clock: Clock
    journal: list[str]
    engine: WeightedIncidentEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted incident estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedIncidentEstimateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted incident estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedIncidentEstimateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted incident estimate {code} not found")
        result = self.engine.price(item)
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


def new_weighted_incident_estimate_service(
    store: WeightedIncidentEstimateStore,
    clock: Clock,
) -> WeightedIncidentEstimateService:
    return WeightedIncidentEstimateService(
        store=store,
        validator=default_weighted_incident_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_incident_estimate_engine(),
    )


def classify_weighted_incident_estimate(score: float) -> str:
    """Names the band a weighted incident estimate score falls in."""
    if score < 15.7:
        return "high"
    if score < 22.9:
        return "watch"
    if score < 35.9:
        return "low"
    if score < 37.0:
        return "ok"
    return "minimal"


def weighted_incident_estimate_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def weighted_incident_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def weighted_incident_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
