"""Lenient expectation schedules: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.threshold.legacy_rule_set_threshold import LegacyRuleSetThreshold
from acme_data.domains.quality.rule_set.threshold.manual_rule_set_group import classify_manual_rule_set_group
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LenientExpectationScheduleStatus(StrEnum):
    """Where a lenient expectation schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientExpectationSchedule:
    """One lenient expectation schedule, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    accuracy: float
    locale: str
    status: LenientExpectationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExpectationScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientExpectationScheduleStatus) -> bool:
        match self.status:
            case LenientExpectationScheduleStatus.CREATED:
                match next_:
                    case LenientExpectationScheduleStatus.VALIDATED:
                        return True
                return False
            case LenientExpectationScheduleStatus.VALIDATED:
                match next_:
                    case LenientExpectationScheduleStatus.PUBLISHED:
                        return True
                return False
            case LenientExpectationScheduleStatus.PUBLISHED:
                match next_:
                    case LenientExpectationScheduleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExpectationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient expectation schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(self.accuracy * float(self.expires_at), 2)

    def copy(self) -> LenientExpectationSchedule:
        return LenientExpectationSchedule(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            accuracy=self.accuracy,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_expectation_schedule(code: str, title: str) -> LenientExpectationSchedule:
    """Starts a lenient expectation schedule in status created."""
    return LenientExpectationSchedule(
        code=code,
        title=title,
        expires_at=0,
        accuracy=0.0,
        locale="",
        status=LenientExpectationScheduleStatus.CREATED,
    )


class LenientExpectationScheduleRule(Protocol):
    """A rule a lenient expectation schedule must pass. Check returns its problems, or none."""

    def check(self, item: LenientExpectationSchedule) -> list[str]: ...


@dataclass
class LenientExpectationScheduleRequiredLocaleRule:
    message: str

    def check(self, item: LenientExpectationSchedule) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientExpectationScheduleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LenientExpectationSchedule) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientExpectationScheduleExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientExpectationSchedule) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientExpectationScheduleValidator:
    """Runs every rule of a lenient expectation schedule."""

    rules: list[LenientExpectationScheduleRule]

    def validate(self, item: LenientExpectationSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientExpectationSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExpectationSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_expectation_schedule_validator() -> LenientExpectationScheduleValidator:
    return LenientExpectationScheduleValidator(
        rules=[LenientExpectationScheduleRequiredLocaleRule(message="lenient expectation schedule needs this field"), LenientExpectationScheduleAccuracyRangeRule(min=9.6, max=4975.0), LenientExpectationScheduleExpiresAtRangeRule(min=32, max=255)],
    )


class LenientExpectationScheduleStore(Protocol):
    """Keeps lenient expectation schedules by code."""

    def find(self, code: str) -> LenientExpectationSchedule | None: ...

    def save(self, item: LenientExpectationSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExpectationSchedule]: ...


@dataclass
class MemoryLenientExpectationScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExpectationSchedule]
    order: list[str]

    def find(self, code: str) -> LenientExpectationSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExpectationSchedule) -> None:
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

    def list(self) -> list[LenientExpectationSchedule]:
        out: list[LenientExpectationSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_expectation_schedule_store() -> LenientExpectationScheduleStore:
    return MemoryLenientExpectationScheduleStore(items={}, order=[])


@dataclass
class CachedLenientExpectationScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExpectationScheduleStore
    entries: dict[str, LenientExpectationSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExpectationSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExpectationSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExpectationSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExpectationSchedule]:
        return self.inner.list()


def new_cached_lenient_expectation_schedule_store(
    inner: MemoryLenientExpectationScheduleStore,
    ttl: int,
    clock: Clock,
) -> LenientExpectationScheduleStore:
    return CachedLenientExpectationScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExpectationScheduleQuery:
    """Selects lenient expectation schedules. Empty fields match all."""

    locale: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExpectationSchedule) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExpectationSchedule]) -> list[LenientExpectationSchedule]:
        matched: list[LenientExpectationSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_expectation_schedules(
    store: LenientExpectationScheduleStore,
    query: LenientExpectationScheduleQuery,
) -> list[LenientExpectationSchedule]:
    return query.apply(store.list())


class LenientExpectationScheduleModifier(Protocol):
    """One step of the lenient expectation schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExpectationSchedule, value: float) -> float: ...


@dataclass
class MinimumLenientExpectationScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientExpectationSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientExpectationScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientExpectationSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientExpectationScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientExpectationSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLenientExpectationScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientExpectationSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientExpectationScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientExpectationSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleLenientExpectationScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: LenientExpectationSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientExpectationScheduleEngine:
    """Runs the lenient expectation schedule steps in order and keeps a trace of each."""

    steps: list[LenientExpectationScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientExpectationSchedule) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientExpectationSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_expectation_schedule_engine(flags: Registry) -> LenientExpectationScheduleEngine:
    return LenientExpectationScheduleEngine(
        steps=[MinimumLenientExpectationScheduleAdjuster(minimum=16.1), FlaggedLenientExpectationScheduleAdjuster(flags=flags, flag="lenient-expectation-schedule-batched", percent=-2.8), RoundingLenientExpectationScheduleAdjuster(step=0.25), PercentLenientExpectationScheduleAdjuster(percent=-11.2), TieredLenientExpectationScheduleAdjuster(bounds=[907.0, 2396.0, 2703.0, 9503.0], rates=[0.92, 1.15, 0.87, 1.07]), LocaleLenientExpectationScheduleAdjuster(factors={"north": 0.96})],
        trace=[],
        floor=0.9,
        ceiling=38270.3,
    )


def lenient_expectation_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_expectation_schedule(score: float) -> str:
    """Names the band a lenient expectation schedule score falls in."""
    if score < 69.7:
        return "low"
    if score < 80.1:
        return "minimal"
    if score < 82.2:
        return "elevated"
    if score < 97.5:
        return "high"
    return "medium"


def merge_lenient_expectation_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_expectation_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_legacy_rule_set_thresholds_for_schedule(items: list[LegacyRuleSetThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_lenient_expectation_schedules_from_threshold(
    items: list[LegacyRuleSetThreshold],
) -> list[LenientExpectationSchedule]:
    out: list[LenientExpectationSchedule] = []
    for item in items:
        derived = new_lenient_expectation_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_lenient_expectation_schedule(item: LenientExpectationSchedule) -> str:
    return classify_manual_rule_set_group(item.effective_load())
