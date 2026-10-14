"""Manual masking rule variances: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.record_item.rolling_retention_slot import RollingRetentionSlot
from acme_data.domains.governance.retention.record_item.weighted_retention_record import (
    classify_weighted_retention_record,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualMaskingRuleVarianceStatus(StrEnum):
    """Where a manual masking rule variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualMaskingRuleVariance:
    """The record of a manual masking rule variance and its current status."""

    code: str
    name: str
    ends_at: int
    freshness_hours: int
    bytes_scanned: int
    drift: float
    created_at: int
    grace_days: int
    visible: bool
    partition: str
    status: ManualMaskingRuleVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMaskingRuleVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualMaskingRuleVarianceStatus) -> bool:
        match self.status:
            case ManualMaskingRuleVarianceStatus.IDLE:
                return next_ == ManualMaskingRuleVarianceStatus.WARMING or next_ == ManualMaskingRuleVarianceStatus.READY
            case ManualMaskingRuleVarianceStatus.WARMING:
                match next_:
                    case ManualMaskingRuleVarianceStatus.DRAINING:
                        return True
                return False
            case ManualMaskingRuleVarianceStatus.READY:
                return next_ == ManualMaskingRuleVarianceStatus.DRAINING
            case ManualMaskingRuleVarianceStatus.DRAINING:
                match next_:
                    case ManualMaskingRuleVarianceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualMaskingRuleVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual masking rule variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(self.drift - float(self.freshness_hours), 2)

    def copy(self) -> ManualMaskingRuleVariance:
        return ManualMaskingRuleVariance(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            freshness_hours=self.freshness_hours,
            bytes_scanned=self.bytes_scanned,
            drift=self.drift,
            created_at=self.created_at,
            grace_days=self.grace_days,
            visible=self.visible,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_masking_rule_variance(code: str, name: str) -> ManualMaskingRuleVariance:
    """Starts a manual masking rule variance in status idle."""
    return ManualMaskingRuleVariance(
        code=code,
        name=name,
        ends_at=0,
        freshness_hours=0,
        bytes_scanned=0,
        drift=0.0,
        created_at=0,
        grace_days=0,
        visible=False,
        partition="",
        status=ManualMaskingRuleVarianceStatus.IDLE,
    )


class ManualMaskingRuleVarianceRule(Protocol):
    """A rule a manual masking rule variance must pass. Check returns its problems, or none."""

    def check(self, item: ManualMaskingRuleVariance) -> list[str]: ...


@dataclass
class ManualMaskingRuleVarianceAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ManualMaskingRuleVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is stale"]
        return []


@dataclass
class ManualMaskingRuleVarianceNameLengthRule:
    max_length: int

    def check(self, item: ManualMaskingRuleVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMaskingRuleVarianceVisibleGuardRule:
    limit: int

    def check(self, item: ManualMaskingRuleVariance) -> list[str]:
        if item.visible and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class ManualMaskingRuleVarianceEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualMaskingRuleVariance) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualMaskingRuleVarianceValidator:
    """Runs every rule of a manual masking rule variance."""

    rules: list[ManualMaskingRuleVarianceRule]

    def validate(self, item: ManualMaskingRuleVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualMaskingRuleVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMaskingRuleVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_masking_rule_variance_validator() -> ManualMaskingRuleVarianceValidator:
    return ManualMaskingRuleVarianceValidator(
        rules=[ManualMaskingRuleVarianceAllowedPartitionRule(allowed=["batched", "primary"]), ManualMaskingRuleVarianceNameLengthRule(max_length=255), ManualMaskingRuleVarianceVisibleGuardRule(limit=64), ManualMaskingRuleVarianceEndsAtRangeRule(min=1000, max=3600)],
    )


class ManualMaskingRuleVarianceStore(Protocol):
    """Keeps manual masking rule variances by code."""

    def find(self, code: str) -> ManualMaskingRuleVariance | None: ...

    def save(self, item: ManualMaskingRuleVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMaskingRuleVariance]: ...


@dataclass
class MemoryManualMaskingRuleVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMaskingRuleVariance]
    order: list[str]

    def find(self, code: str) -> ManualMaskingRuleVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMaskingRuleVariance) -> None:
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

    def list(self) -> list[ManualMaskingRuleVariance]:
        out: list[ManualMaskingRuleVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_masking_rule_variance_store() -> ManualMaskingRuleVarianceStore:
    return MemoryManualMaskingRuleVarianceStore(items={}, order=[])


@dataclass
class CachedManualMaskingRuleVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMaskingRuleVarianceStore
    entries: dict[str, ManualMaskingRuleVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMaskingRuleVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMaskingRuleVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMaskingRuleVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMaskingRuleVariance]:
        return self.inner.list()


def new_cached_manual_masking_rule_variance_store(
    inner: MemoryManualMaskingRuleVarianceStore,
    ttl: int,
    clock: Clock,
) -> ManualMaskingRuleVarianceStore:
    return CachedManualMaskingRuleVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMaskingRuleVarianceQuery:
    """Selects manual masking rule variances. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMaskingRuleVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMaskingRuleVariance]) -> list[ManualMaskingRuleVariance]:
        matched: list[ManualMaskingRuleVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_masking_rule_variances(
    store: ManualMaskingRuleVarianceStore,
    query: ManualMaskingRuleVarianceQuery,
) -> list[ManualMaskingRuleVariance]:
    return query.apply(store.list())


class ManualMaskingRuleVarianceStep(Protocol):
    """One step of the manual masking rule variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualMaskingRuleVariance, value: float) -> float: ...


@dataclass
class RoundingManualMaskingRuleVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualMaskingRuleVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualMaskingRuleVarianceDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ManualMaskingRuleVariance, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredManualMaskingRuleVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualMaskingRuleVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualMaskingRuleVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualMaskingRuleVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualMaskingRuleVarianceEngine:
    """Runs the manual masking rule variance steps in order and keeps a trace of each."""

    steps: list[ManualMaskingRuleVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualMaskingRuleVariance) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[ManualMaskingRuleVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_masking_rule_variance_engine() -> ManualMaskingRuleVarianceEngine:
    return ManualMaskingRuleVarianceEngine(
        steps=[RoundingManualMaskingRuleVarianceAdjuster(step=1.0), ManualMaskingRuleVarianceDriftOffsetAdjuster(weight=0.49), TieredManualMaskingRuleVarianceAdjuster(bounds=[448.0, 3929.0], rates=[0.91, 0.92]), CapManualMaskingRuleVarianceAdjuster(cap=5112.0)],
        trace=[],
        floor=3.0,
        ceiling=98940.3,
    )


def classify_manual_masking_rule_variance(score: float) -> str:
    """Names the band a manual masking rule variance score falls in."""
    if score < 21.8:
        return "watch"
    if score < 65.3:
        return "high"
    if score < 71.5:
        return "elevated"
    if score < 89.4:
        return "ok"
    return "minimal"


def manual_masking_rule_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def manual_masking_rule_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77365.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77365.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_retention_slots_for_variance(items: list[RollingRetentionSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_manual_masking_rule_variances_from_slot(
    items: list[RollingRetentionSlot],
) -> list[ManualMaskingRuleVariance]:
    out: list[ManualMaskingRuleVariance] = []
    for item in items:
        derived = new_manual_masking_rule_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_manual_masking_rule_variance(item: ManualMaskingRuleVariance) -> str:
    return classify_weighted_retention_record(item.weighted_volume())
