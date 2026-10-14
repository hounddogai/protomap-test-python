"""Pending classification thresholds: the record, its validation rules, stores, calculation, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.review.default_steward_review import DefaultStewardReview
from acme_data.domains.catalogops.steward.review.pending_steward_profile import classify_pending_steward_profile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingClassificationThresholdStatus(StrEnum):
    """Where a pending classification threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingClassificationThreshold:
    """The record of a pending classification threshold and its current status."""

    code: str
    label: str
    ends_at: int
    segment: str
    floor_value: float
    cost: float
    attempts: int
    timezone: str
    sample_rate: float
    duration_minutes: int
    checksum: str
    status: PendingClassificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingClassificationThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingClassificationThresholdStatus) -> bool:
        match self.status:
            case PendingClassificationThresholdStatus.IDLE:
                return next_ == PendingClassificationThresholdStatus.DRAINING
            case PendingClassificationThresholdStatus.WARMING:
                match next_:
                    case PendingClassificationThresholdStatus.READY:
                        return True
                return False
            case PendingClassificationThresholdStatus.READY:
                match next_:
                    case PendingClassificationThresholdStatus.DRAINING | PendingClassificationThresholdStatus.STOPPED:
                        return True
                return False
            case PendingClassificationThresholdStatus.DRAINING:
                match next_:
                    case PendingClassificationThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingClassificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending classification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'pending classification threshold'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.floor_value - float(self.attempts), 2)

    def copy(self) -> PendingClassificationThreshold:
        return PendingClassificationThreshold(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            segment=self.segment,
            floor_value=self.floor_value,
            cost=self.cost,
            attempts=self.attempts,
            timezone=self.timezone,
            sample_rate=self.sample_rate,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_classification_threshold(code: str, label: str) -> PendingClassificationThreshold:
    """Starts a pending classification threshold in status idle."""
    return PendingClassificationThreshold(
        code=code,
        label=label,
        ends_at=0,
        segment="",
        floor_value=0.0,
        cost=0.0,
        attempts=0,
        timezone="",
        sample_rate=0.0,
        duration_minutes=0,
        checksum="",
        status=PendingClassificationThresholdStatus.IDLE,
    )


class PendingClassificationThresholdRule(Protocol):
    """A rule a pending classification threshold must pass. Check returns its problems, or none."""

    def check(self, item: PendingClassificationThreshold) -> list[str]: ...


@dataclass
class PendingClassificationThresholdRequiredCodeRule:
    message: str

    def check(self, item: PendingClassificationThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingClassificationThresholdCodeLengthRule:
    max_length: int

    def check(self, item: PendingClassificationThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingClassificationThresholdSegmentLengthRule:
    max_length: int

    def check(self, item: PendingClassificationThreshold) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingClassificationThresholdValidator:
    """Runs every rule of a pending classification threshold."""

    rules: list[PendingClassificationThresholdRule]

    def validate(self, item: PendingClassificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingClassificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingClassificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_classification_threshold_validator() -> PendingClassificationThresholdValidator:
    return PendingClassificationThresholdValidator(
        rules=[PendingClassificationThresholdRequiredCodeRule(message="pending classification threshold needs a value"), PendingClassificationThresholdCodeLengthRule(max_length=32), PendingClassificationThresholdSegmentLengthRule(max_length=120)],
    )


class PendingClassificationThresholdStore(Protocol):
    """Keeps pending classification thresholds by code."""

    def find(self, code: str) -> PendingClassificationThreshold | None: ...

    def save(self, item: PendingClassificationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingClassificationThreshold]: ...


@dataclass
class MemoryPendingClassificationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingClassificationThreshold]
    order: list[str]

    def find(self, code: str) -> PendingClassificationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingClassificationThreshold) -> None:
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

    def list(self) -> list[PendingClassificationThreshold]:
        out: list[PendingClassificationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_classification_threshold_store() -> PendingClassificationThresholdStore:
    return MemoryPendingClassificationThresholdStore(items={}, order=[])


@dataclass
class CachedPendingClassificationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingClassificationThresholdStore
    entries: dict[str, PendingClassificationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingClassificationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingClassificationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingClassificationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingClassificationThreshold]:
        return self.inner.list()


def new_cached_pending_classification_threshold_store(
    inner: MemoryPendingClassificationThresholdStore,
    ttl: int,
    clock: Clock,
) -> PendingClassificationThresholdStore:
    return CachedPendingClassificationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingClassificationThresholdQuery:
    """Selects pending classification thresholds. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingClassificationThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingClassificationThreshold]) -> list[PendingClassificationThreshold]:
        matched: list[PendingClassificationThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_classification_thresholds(
    store: PendingClassificationThresholdStore,
    query: PendingClassificationThresholdQuery,
) -> list[PendingClassificationThreshold]:
    return query.apply(store.list())


class PendingClassificationThresholdStep(Protocol):
    """One step of the pending classification threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingClassificationThreshold, value: float) -> float: ...


@dataclass
class FlaggedPendingClassificationThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingClassificationThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingClassificationThresholdCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: PendingClassificationThreshold, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class CapPendingClassificationThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingClassificationThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingClassificationThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingClassificationThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPendingClassificationThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingClassificationThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingClassificationThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingClassificationThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingClassificationThresholdEngine:
    """Runs the pending classification threshold steps in order and keeps a trace of each."""

    steps: list[PendingClassificationThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingClassificationThreshold) -> float:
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

    def evaluate_all(self, items: list[PendingClassificationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_classification_threshold_engine(flags: Registry) -> PendingClassificationThresholdEngine:
    return PendingClassificationThresholdEngine(
        steps=[FlaggedPendingClassificationThresholdAdjuster(flags=flags, flag="pending-classification-threshold-batched", percent=-5.5), PendingClassificationThresholdCostOffsetAdjuster(weight=0.36), CapPendingClassificationThresholdAdjuster(cap=31773.0), RoundingPendingClassificationThresholdAdjuster(step=5.0), TieredPendingClassificationThresholdAdjuster(bounds=[3347.0, 9793.0], rates=[1.02, 0.88]), MinimumPendingClassificationThresholdAdjuster(minimum=32.2)],
        trace=[],
        floor=1.8,
        ceiling=99184.0,
    )


@dataclass
class PendingClassificationThresholdCoordinator:
    """Moves pending classification thresholds through their life cycle and keeps a journal of what it did."""

    store: PendingClassificationThresholdStore
    validator: PendingClassificationThresholdValidator
    clock: Clock
    journal: list[str]
    engine: PendingClassificationThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingClassificationThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingClassificationThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification threshold {code} not found")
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


def new_pending_classification_threshold_coordinator(
    store: PendingClassificationThresholdStore,
    clock: Clock,
    flags: Registry,
) -> PendingClassificationThresholdCoordinator:
    return PendingClassificationThresholdCoordinator(
        store=store,
        validator=default_pending_classification_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_classification_threshold_engine(flags),
    )


def pending_classification_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_pending_classification_threshold_code(code: str) -> str:
    """Puts a pending classification threshold code in its canonical PCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCT-"):
        return clean
    return f"PCT-{clean.replace(' ', '-')}"


def summarize_default_steward_reviews_for_threshold(items: list[DefaultStewardReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_pending_classification_thresholds_from_review(
    items: list[DefaultStewardReview],
) -> list[PendingClassificationThreshold]:
    out: list[PendingClassificationThreshold] = []
    for item in items:
        derived = new_pending_classification_threshold(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_pending_classification_threshold(item: PendingClassificationThreshold) -> str:
    return classify_pending_steward_profile(item.net_exposure())
