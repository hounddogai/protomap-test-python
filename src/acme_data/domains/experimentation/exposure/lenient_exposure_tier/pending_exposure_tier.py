"""Pending exposure tiers: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.checkpoint.metric_checkpoint import (
    MetricCheckpoint,
    normalize_metric_checkpoint_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingExposureTierStatus(StrEnum):
    """Where a pending exposure tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingExposureTier:
    """The record of a pending exposure tier and its current status."""

    code: str
    label: str
    rate: float
    active: bool
    duration_minutes: int
    watermark: int
    drift: float
    dataset_id: str
    segment: str
    status: PendingExposureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExposureTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingExposureTierStatus) -> bool:
        match self.status:
            case PendingExposureTierStatus.CREATED:
                match next_:
                    case PendingExposureTierStatus.PUBLISHED | PendingExposureTierStatus.RETIRED:
                        return True
                return False
            case PendingExposureTierStatus.VALIDATED:
                return next_ == PendingExposureTierStatus.RETIRED
            case PendingExposureTierStatus.PUBLISHED:
                return next_ == PendingExposureTierStatus.RETIRED
        return False

    def move_to(self, next_: PendingExposureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending exposure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(self.rate + self.drift, 2)

    def copy(self) -> PendingExposureTier:
        return PendingExposureTier(
            code=self.code,
            label=self.label,
            rate=self.rate,
            active=self.active,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            drift=self.drift,
            dataset_id=self.dataset_id,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_exposure_tier(code: str, label: str) -> PendingExposureTier:
    """Starts a pending exposure tier in status created."""
    return PendingExposureTier(
        code=code,
        label=label,
        rate=0.0,
        active=False,
        duration_minutes=0,
        watermark=0,
        drift=0.0,
        dataset_id="",
        segment="",
        status=PendingExposureTierStatus.CREATED,
    )


class PendingExposureTierRule(Protocol):
    """A rule a pending exposure tier must pass. Check returns its problems, or none."""

    def check(self, item: PendingExposureTier) -> list[str]: ...


@dataclass
class PendingExposureTierDriftRangeRule:
    min: float
    max: float

    def check(self, item: PendingExposureTier) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingExposureTierWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PendingExposureTier) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingExposureTierSegmentLengthRule:
    max_length: int

    def check(self, item: PendingExposureTier) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingExposureTierValidator:
    """Runs every rule of a pending exposure tier."""

    rules: list[PendingExposureTierRule]

    def validate(self, item: PendingExposureTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingExposureTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingExposureTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_exposure_tier_validator() -> PendingExposureTierValidator:
    return PendingExposureTierValidator(
        rules=[PendingExposureTierDriftRangeRule(min=1.9, max=3591.4), PendingExposureTierWatermarkRangeRule(min=255, max=86400), PendingExposureTierSegmentLengthRule(max_length=86400)],
    )


class PendingExposureTierStore(Protocol):
    """Keeps pending exposure tiers by code."""

    def find(self, code: str) -> PendingExposureTier | None: ...

    def save(self, item: PendingExposureTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExposureTier]: ...


@dataclass
class MemoryPendingExposureTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExposureTier]
    order: list[str]

    def find(self, code: str) -> PendingExposureTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExposureTier) -> None:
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

    def list(self) -> list[PendingExposureTier]:
        out: list[PendingExposureTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_exposure_tier_store() -> PendingExposureTierStore:
    return MemoryPendingExposureTierStore(items={}, order=[])


@dataclass
class CachedPendingExposureTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExposureTierStore
    entries: dict[str, PendingExposureTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExposureTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExposureTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExposureTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExposureTier]:
        return self.inner.list()


def new_cached_pending_exposure_tier_store(
    inner: MemoryPendingExposureTierStore,
    ttl: int,
    clock: Clock,
) -> PendingExposureTierStore:
    return CachedPendingExposureTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExposureTierQuery:
    """Selects pending exposure tiers. Empty fields match all."""

    segment: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExposureTier) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExposureTier]) -> list[PendingExposureTier]:
        matched: list[PendingExposureTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_exposure_tiers(
    store: PendingExposureTierStore,
    query: PendingExposureTierQuery,
) -> list[PendingExposureTier]:
    return query.apply(store.list())


class PendingExposureTierModifier(Protocol):
    """One step of the pending exposure tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingExposureTier, value: float) -> float: ...


@dataclass
class PercentPendingExposureTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingExposureTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingExposureTierRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: PendingExposureTier, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class CapPendingExposureTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingExposureTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingExposureTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingExposureTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingExposureTierEngine:
    """Runs the pending exposure tier steps in order and keeps a trace of each."""

    steps: list[PendingExposureTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingExposureTier) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingExposureTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_exposure_tier_engine() -> PendingExposureTierEngine:
    return PendingExposureTierEngine(
        steps=[PercentPendingExposureTierAdjuster(percent=4.5), PendingExposureTierRateOffsetAdjuster(weight=1.83), CapPendingExposureTierAdjuster(cap=44419.0), RoundingPendingExposureTierAdjuster(step=0.1)],
        trace=[],
        floor=0.3,
        ceiling=15442.1,
    )


@dataclass
class PendingExposureTierService:
    """Moves pending exposure tiers through their life cycle and keeps a journal of what it did."""

    store: PendingExposureTierStore
    validator: PendingExposureTierValidator
    clock: Clock
    journal: list[str]
    engine: PendingExposureTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending exposure tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingExposureTierStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending exposure tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingExposureTierStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending exposure tier {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_pending_exposure_tier_service(store: PendingExposureTierStore, clock: Clock) -> PendingExposureTierService:
    return PendingExposureTierService(
        store=store,
        validator=default_pending_exposure_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_exposure_tier_engine(),
    )


def classify_pending_exposure_tier(score: float) -> str:
    """Names the band a pending exposure tier score falls in."""
    if score < 34.8:
        return "low"
    if score < 47.4:
        return "minimal"
    if score < 82.8:
        return "elevated"
    return "medium"


def merge_pending_exposure_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_pending_exposure_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-exposure-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_metric_checkpoints_for_tier(items: list[MetricCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_pending_exposure_tiers_from_checkpoint(items: list[MetricCheckpoint]) -> list[PendingExposureTier]:
    out: list[PendingExposureTier] = []
    for item in items:
        derived = new_pending_exposure_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_pending_exposure_tier(item: PendingExposureTier) -> str:
    return normalize_metric_checkpoint_code(item.code)
