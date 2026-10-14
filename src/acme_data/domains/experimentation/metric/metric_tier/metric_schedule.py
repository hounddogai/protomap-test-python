"""Metric schedules: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.metric.pending_variant_claim import (
    PendingVariantClaim,
    pending_variant_claim_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MetricScheduleStatus(StrEnum):
    """Where a metric schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MetricSchedule:
    """The record of a metric schedule and its current status."""

    code: str
    name: str
    freshness_hours: int
    region: str
    score: float
    created_at: int
    revision: int
    starts_at: int
    duration_minutes: int
    status: MetricScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MetricScheduleStatus) -> bool:
        match self.status:
            case MetricScheduleStatus.NEW:
                return next_ == MetricScheduleStatus.RUNNING or next_ == MetricScheduleStatus.DONE
            case MetricScheduleStatus.QUEUED:
                return next_ == MetricScheduleStatus.FAILED
            case MetricScheduleStatus.RUNNING:
                match next_:
                    case MetricScheduleStatus.DONE | MetricScheduleStatus.FAILED:
                        return True
                return False
            case MetricScheduleStatus.DONE:
                return next_ == MetricScheduleStatus.FAILED
        return False

    def move_to(self, next_: MetricScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(float(self.created_at) + float(self.freshness_hours), 2)

    def copy(self) -> MetricSchedule:
        return MetricSchedule(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            region=self.region,
            score=self.score,
            created_at=self.created_at,
            revision=self.revision,
            starts_at=self.starts_at,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_metric_schedule(code: str, name: str) -> MetricSchedule:
    """Starts a metric schedule in status new."""
    return MetricSchedule(
        code=code,
        name=name,
        freshness_hours=0,
        region="",
        score=0.0,
        created_at=0,
        revision=0,
        starts_at=0,
        duration_minutes=0,
        status=MetricScheduleStatus.NEW,
    )


class MetricScheduleRule(Protocol):
    """A rule a metric schedule must pass. Check returns its problems, or none."""

    def check(self, item: MetricSchedule) -> list[str]: ...


@dataclass
class MetricScheduleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: MetricSchedule) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricScheduleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MetricSchedule) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricScheduleRequiredRegionRule:
    message: str

    def check(self, item: MetricSchedule) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricScheduleAllowedRegionRule:
    allowed: list[str]

    def check(self, item: MetricSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is below minimum"]
        return []


@dataclass
class MetricScheduleValidator:
    """Runs every rule of a metric schedule."""

    rules: list[MetricScheduleRule]

    def validate(self, item: MetricSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_schedule_validator() -> MetricScheduleValidator:
    return MetricScheduleValidator(
        rules=[MetricScheduleFreshnessHoursRangeRule(min=32, max=1000), MetricScheduleCreatedAtRangeRule(min=32, max=3600), MetricScheduleRequiredRegionRule(message="metric schedule needs an entry"), MetricScheduleAllowedRegionRule(allowed=["tiered", "scheduled", "legacy"])],
    )


class MetricScheduleStore(Protocol):
    """Keeps metric schedules by code."""

    def find(self, code: str) -> MetricSchedule | None: ...

    def save(self, item: MetricSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricSchedule]: ...


@dataclass
class MemoryMetricScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricSchedule]
    order: list[str]

    def find(self, code: str) -> MetricSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricSchedule) -> None:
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

    def list(self) -> list[MetricSchedule]:
        out: list[MetricSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_schedule_store() -> MetricScheduleStore:
    return MemoryMetricScheduleStore(items={}, order=[])


@dataclass
class CachedMetricScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricScheduleStore
    entries: dict[str, MetricSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricSchedule]:
        return self.inner.list()


def new_cached_metric_schedule_store(
    inner: MemoryMetricScheduleStore,
    ttl: int,
    clock: Clock,
) -> MetricScheduleStore:
    return CachedMetricScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricScheduleQuery:
    """Selects metric schedules. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricSchedule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricSchedule]) -> list[MetricSchedule]:
        matched: list[MetricSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_schedules(store: MetricScheduleStore, query: MetricScheduleQuery) -> list[MetricSchedule]:
    return query.apply(store.list())


class MetricScheduleStep(Protocol):
    """One step of the metric schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricSchedule, value: float) -> float: ...


@dataclass
class TieredMetricScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionMetricScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: MetricSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumMetricScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MetricScheduleEngine:
    """Runs the metric schedule steps in order and keeps a trace of each."""

    steps: list[MetricScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MetricSchedule) -> float:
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

    def evaluate_all(self, items: list[MetricSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_metric_schedule_engine() -> MetricScheduleEngine:
    return MetricScheduleEngine(
        steps=[TieredMetricScheduleAdjuster(bounds=[1770.0, 6557.0, 9109.0], rates=[0.89, 1.0, 1.11]), RegionMetricScheduleAdjuster(factors={"south": 0.77}), MinimumMetricScheduleAdjuster(minimum=47.8)],
        trace=[],
        floor=3.4,
        ceiling=88133.7,
    )


@dataclass
class MetricScheduleManager:
    """Moves metric schedules through their life cycle and keeps a journal of what it did."""

    store: MetricScheduleStore
    validator: MetricScheduleValidator
    clock: Clock
    journal: list[str]
    engine: MetricScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricScheduleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricScheduleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric schedule {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_metric_schedule_manager(store: MetricScheduleStore, clock: Clock) -> MetricScheduleManager:
    return MetricScheduleManager(
        store=store,
        validator=default_metric_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_schedule_engine(),
    )


def metric_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_metric_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def metric_schedule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_pending_variant_claims_for_schedule(items: list[PendingVariantClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_metric_schedules_from_claim(items: list[PendingVariantClaim]) -> list[MetricSchedule]:
    out: list[MetricSchedule] = []
    for item in items:
        derived = new_metric_schedule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_metric_schedule(item: MetricSchedule) -> str:
    return pending_variant_claim_bucket(item.net_exposure())
