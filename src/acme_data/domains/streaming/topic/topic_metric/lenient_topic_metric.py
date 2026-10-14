"""Lenient topic metrics: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.letter_reservation.dead_letter_group import dead_letter_group_bucket
from acme_data.domains.streaming.dead_letter.letter_reservation.primary_dead_letter_reservation import (
    PrimaryDeadLetterReservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LenientTopicMetricStatus(StrEnum):
    """Where a lenient topic metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientTopicMetric:
    """A lenient topic metric. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    duration_minutes: int
    tags: list[str]
    score: float
    null_ratio: float
    owner_id: str
    ends_at: int
    status: LenientTopicMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTopicMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientTopicMetricStatus) -> bool:
        match self.status:
            case LenientTopicMetricStatus.PLANNED:
                match next_:
                    case LenientTopicMetricStatus.IN_PROGRESS | LenientTopicMetricStatus.COMPLETED:
                        return True
                return False
            case LenientTopicMetricStatus.SCHEDULED:
                return next_ == LenientTopicMetricStatus.IN_PROGRESS or next_ == LenientTopicMetricStatus.COMPLETED
            case LenientTopicMetricStatus.IN_PROGRESS:
                match next_:
                    case LenientTopicMetricStatus.COMPLETED:
                        return True
                return False
            case LenientTopicMetricStatus.COMPLETED:
                return next_ == LenientTopicMetricStatus.CANCELLED
        return False

    def move_to(self, next_: LenientTopicMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient topic metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(self.score - self.null_ratio, 2)

    def copy(self) -> LenientTopicMetric:
        return LenientTopicMetric(
            code=self.code,
            name=self.name,
            region=self.region,
            duration_minutes=self.duration_minutes,
            tags=self.tags,
            score=self.score,
            null_ratio=self.null_ratio,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_topic_metric(code: str, name: str) -> LenientTopicMetric:
    """Starts a lenient topic metric in status planned."""
    return LenientTopicMetric(
        code=code,
        name=name,
        region="",
        duration_minutes=0,
        tags=[],
        score=0.0,
        null_ratio=0.0,
        owner_id="",
        ends_at=0,
        status=LenientTopicMetricStatus.PLANNED,
    )


class LenientTopicMetricRule(Protocol):
    """A rule a lenient topic metric must pass. Check returns its problems, or none."""

    def check(self, item: LenientTopicMetric) -> list[str]: ...


@dataclass
class LenientTopicMetricRequiredRegionRule:
    message: str

    def check(self, item: LenientTopicMetric) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicMetricCodePrefixRule:
    prefix: str

    def check(self, item: LenientTopicMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTopicMetricRequiredOwnerIdRule:
    message: str

    def check(self, item: LenientTopicMetric) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicMetricNameLengthRule:
    max_length: int

    def check(self, item: LenientTopicMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTopicMetricRequiredCodeRule:
    message: str

    def check(self, item: LenientTopicMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicMetricDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LenientTopicMetric) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientTopicMetricValidator:
    """Runs every rule of a lenient topic metric."""

    rules: list[LenientTopicMetricRule]

    def validate(self, item: LenientTopicMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientTopicMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTopicMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_topic_metric_validator() -> LenientTopicMetricValidator:
    return LenientTopicMetricValidator(
        rules=[LenientTopicMetricRequiredRegionRule(message="lenient topic metric needs a value"), LenientTopicMetricCodePrefixRule(prefix="REF"), LenientTopicMetricRequiredOwnerIdRule(message="lenient topic metric needs a value"), LenientTopicMetricNameLengthRule(max_length=3600), LenientTopicMetricRequiredCodeRule(message="lenient topic metric needs an entry"), LenientTopicMetricDurationMinutesRangeRule(min=32, max=255)],
    )


class LenientTopicMetricStore(Protocol):
    """Keeps lenient topic metrics by code."""

    def find(self, code: str) -> LenientTopicMetric | None: ...

    def save(self, item: LenientTopicMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTopicMetric]: ...


@dataclass
class MemoryLenientTopicMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTopicMetric]
    order: list[str]

    def find(self, code: str) -> LenientTopicMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTopicMetric) -> None:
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

    def list(self) -> list[LenientTopicMetric]:
        out: list[LenientTopicMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_topic_metric_store() -> LenientTopicMetricStore:
    return MemoryLenientTopicMetricStore(items={}, order=[])


@dataclass
class CachedLenientTopicMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTopicMetricStore
    entries: dict[str, LenientTopicMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTopicMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTopicMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTopicMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTopicMetric]:
        return self.inner.list()


def new_cached_lenient_topic_metric_store(
    inner: MemoryLenientTopicMetricStore,
    ttl: int,
    clock: Clock,
) -> LenientTopicMetricStore:
    return CachedLenientTopicMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientTopicMetricQuery:
    """Selects lenient topic metrics. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTopicMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTopicMetric]) -> list[LenientTopicMetric]:
        matched: list[LenientTopicMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_topic_metrics(
    store: LenientTopicMetricStore,
    query: LenientTopicMetricQuery,
) -> list[LenientTopicMetric]:
    return query.apply(store.list())


class LenientTopicMetricAdjuster(Protocol):
    """One step of the lenient topic metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientTopicMetric, value: float) -> float: ...


@dataclass
class LenientTopicMetricScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: LenientTopicMetric, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentLenientTopicMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientTopicMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientTopicMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientTopicMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientTopicMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientTopicMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientTopicMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientTopicMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientTopicMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientTopicMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientTopicMetricEngine:
    """Runs the lenient topic metric steps in order and keeps a trace of each."""

    steps: list[LenientTopicMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientTopicMetric) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[LenientTopicMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_topic_metric_engine() -> LenientTopicMetricEngine:
    return LenientTopicMetricEngine(
        steps=[LenientTopicMetricScoreOffsetAdjuster(weight=0.89), PercentLenientTopicMetricAdjuster(percent=-4.7), MinimumLenientTopicMetricAdjuster(minimum=26.4), CapLenientTopicMetricAdjuster(cap=28104.0), TieredLenientTopicMetricAdjuster(bounds=[8657.0, 9663.0], rates=[1.11, 0.85]), RoundingLenientTopicMetricAdjuster(step=0.5)],
        trace=[],
        floor=2.7,
        ceiling=54668.3,
    )


@dataclass
class LenientTopicMetricService:
    """Moves lenient topic metrics through their life cycle and keeps a journal of what it did."""

    store: LenientTopicMetricStore
    validator: LenientTopicMetricValidator
    clock: Clock
    journal: list[str]
    engine: LenientTopicMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient topic metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientTopicMetricStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient topic metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientTopicMetricStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient topic metric {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_topic_metric_service(store: LenientTopicMetricStore, clock: Clock) -> LenientTopicMetricService:
    return LenientTopicMetricService(
        store=store,
        validator=default_lenient_topic_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_topic_metric_engine(),
    )


def classify_lenient_topic_metric(score: float) -> str:
    """Names the band a lenient topic metric score falls in."""
    if score < 11.1:
        return "critical"
    if score < 31.2:
        return "high"
    if score < 57.9:
        return "minimal"
    return "low"


def lenient_topic_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_dead_letter_reservations_for_metric(
    items: list[PrimaryDeadLetterReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_topic_metrics_from_reservation(
    items: list[PrimaryDeadLetterReservation],
) -> list[LenientTopicMetric]:
    out: list[LenientTopicMetric] = []
    for item in items:
        derived = new_lenient_topic_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_lenient_topic_metric(item: LenientTopicMetric) -> str:
    return dead_letter_group_bucket(item.weighted_total())
