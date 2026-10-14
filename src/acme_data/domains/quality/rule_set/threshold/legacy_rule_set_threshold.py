"""Legacy rule set thresholds: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.segment.primary_rule_set_manifest import PrimaryRuleSetManifest
from acme_data.domains.quality.rule_set.segment.weighted_rule_set_profile import (
    normalize_weighted_rule_set_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyRuleSetThresholdStatus(StrEnum):
    """Where a legacy rule set threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyRuleSetThreshold:
    """The record of a legacy rule set threshold and its current status."""

    code: str
    name: str
    limit: int
    rate: float
    amount: float
    summary: str
    approved: bool
    status: LegacyRuleSetThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRuleSetThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyRuleSetThresholdStatus) -> bool:
        match self.status:
            case LegacyRuleSetThresholdStatus.OPEN:
                return next_ == LegacyRuleSetThresholdStatus.REOPENED
            case LegacyRuleSetThresholdStatus.IN_REVIEW:
                return next_ == LegacyRuleSetThresholdStatus.REOPENED or next_ == LegacyRuleSetThresholdStatus.ARCHIVED
            case LegacyRuleSetThresholdStatus.RESOLVED:
                return next_ == LegacyRuleSetThresholdStatus.REOPENED or next_ == LegacyRuleSetThresholdStatus.ARCHIVED
            case LegacyRuleSetThresholdStatus.REOPENED:
                return next_ == LegacyRuleSetThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyRuleSetThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy rule set threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(float(self.limit) * self.amount, 2)

    def copy(self) -> LegacyRuleSetThreshold:
        return LegacyRuleSetThreshold(
            code=self.code,
            name=self.name,
            limit=self.limit,
            rate=self.rate,
            amount=self.amount,
            summary=self.summary,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_rule_set_threshold(code: str, name: str) -> LegacyRuleSetThreshold:
    """Starts a legacy rule set threshold in status open."""
    return LegacyRuleSetThreshold(
        code=code,
        name=name,
        limit=0,
        rate=0.0,
        amount=0.0,
        summary="",
        approved=False,
        status=LegacyRuleSetThresholdStatus.OPEN,
    )


class LegacyRuleSetThresholdRule(Protocol):
    """A rule a legacy rule set threshold must pass. Check returns its problems, or none."""

    def check(self, item: LegacyRuleSetThreshold) -> list[str]: ...


@dataclass
class LegacyRuleSetThresholdNameLengthRule:
    max_length: int

    def check(self, item: LegacyRuleSetThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRuleSetThresholdApprovedGuardRule:
    limit: int

    def check(self, item: LegacyRuleSetThreshold) -> list[str]:
        if item.approved and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while approved"]
        return []


@dataclass
class LegacyRuleSetThresholdAmountRangeRule:
    min: float
    max: float

    def check(self, item: LegacyRuleSetThreshold) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyRuleSetThresholdLimitRangeRule:
    min: int
    max: int

    def check(self, item: LegacyRuleSetThreshold) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class LegacyRuleSetThresholdValidator:
    """Runs every rule of a legacy rule set threshold."""

    rules: list[LegacyRuleSetThresholdRule]

    def validate(self, item: LegacyRuleSetThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyRuleSetThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyRuleSetThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_rule_set_threshold_validator() -> LegacyRuleSetThresholdValidator:
    return LegacyRuleSetThresholdValidator(
        rules=[LegacyRuleSetThresholdNameLengthRule(max_length=120), LegacyRuleSetThresholdApprovedGuardRule(limit=1000), LegacyRuleSetThresholdAmountRangeRule(min=5.0, max=4881.9), LegacyRuleSetThresholdLimitRangeRule(min=64, max=255)],
    )


class LegacyRuleSetThresholdStore(Protocol):
    """Keeps legacy rule set thresholds by code."""

    def find(self, code: str) -> LegacyRuleSetThreshold | None: ...

    def save(self, item: LegacyRuleSetThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyRuleSetThreshold]: ...


@dataclass
class MemoryLegacyRuleSetThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyRuleSetThreshold]
    order: list[str]

    def find(self, code: str) -> LegacyRuleSetThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyRuleSetThreshold) -> None:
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

    def list(self) -> list[LegacyRuleSetThreshold]:
        out: list[LegacyRuleSetThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_rule_set_threshold_store() -> LegacyRuleSetThresholdStore:
    return MemoryLegacyRuleSetThresholdStore(items={}, order=[])


@dataclass
class CachedLegacyRuleSetThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyRuleSetThresholdStore
    entries: dict[str, LegacyRuleSetThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyRuleSetThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyRuleSetThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyRuleSetThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyRuleSetThreshold]:
        return self.inner.list()


def new_cached_legacy_rule_set_threshold_store(
    inner: MemoryLegacyRuleSetThresholdStore,
    ttl: int,
    clock: Clock,
) -> LegacyRuleSetThresholdStore:
    return CachedLegacyRuleSetThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyRuleSetThresholdQuery:
    """Selects legacy rule set thresholds. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyRuleSetThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyRuleSetThreshold]) -> list[LegacyRuleSetThreshold]:
        matched: list[LegacyRuleSetThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_rule_set_thresholds(
    store: LegacyRuleSetThresholdStore,
    query: LegacyRuleSetThresholdQuery,
) -> list[LegacyRuleSetThreshold]:
    return query.apply(store.list())


class LegacyRuleSetThresholdStep(Protocol):
    """One step of the legacy rule set threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyRuleSetThreshold, value: float) -> float: ...


@dataclass
class LegacyRuleSetThresholdRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: LegacyRuleSetThreshold, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MinimumLegacyRuleSetThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyRuleSetThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyRuleSetThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyRuleSetThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyRuleSetThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyRuleSetThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyRuleSetThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyRuleSetThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyRuleSetThresholdEngine:
    """Runs the legacy rule set threshold steps in order and keeps a trace of each."""

    steps: list[LegacyRuleSetThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyRuleSetThreshold) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyRuleSetThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_rule_set_threshold_engine(flags: Registry) -> LegacyRuleSetThresholdEngine:
    return LegacyRuleSetThresholdEngine(
        steps=[LegacyRuleSetThresholdRateOffsetAdjuster(weight=0.7), MinimumLegacyRuleSetThresholdAdjuster(minimum=25.8), CapLegacyRuleSetThresholdAdjuster(cap=39560.0), RoundingLegacyRuleSetThresholdAdjuster(step=0.5), FlaggedLegacyRuleSetThresholdAdjuster(flags=flags, flag="legacy-rule-set-threshold-legacy", percent=9.0)],
        trace=[],
        floor=4.0,
        ceiling=79886.4,
    )


def probe_legacy_rule_set_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-rule-set-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_rule_set_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_rule_set_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_primary_rule_set_manifests_for_threshold(items: list[PrimaryRuleSetManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_rule_set_thresholds_from_manifest(
    items: list[PrimaryRuleSetManifest],
) -> list[LegacyRuleSetThreshold]:
    out: list[LegacyRuleSetThreshold] = []
    for item in items:
        derived = new_legacy_rule_set_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_legacy_rule_set_threshold(item: LegacyRuleSetThreshold) -> str:
    return normalize_weighted_rule_set_profile_code(item.code)
