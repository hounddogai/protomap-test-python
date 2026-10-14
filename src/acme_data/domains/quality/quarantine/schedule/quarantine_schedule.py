"""Quarantine schedules: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.review.capped_expectation_review import CappedExpectationReview
from acme_data.domains.quality.expectation.review.tiered_expectation_window import tiered_expectation_window_weight
from acme_data.domains.quality.rule_set.digest.lenient_rule_set_exception import lenient_rule_set_exception_bucket
from acme_data.domains.quality.rule_set.digest.rule_set_digest import RuleSetDigest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QuarantineScheduleStatus(StrEnum):
    """Where a quarantine schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QuarantineSchedule:
    """The record of a quarantine schedule and its current status."""

    code: str
    label: str
    sample_rate: float
    starts_at: int
    freshness_hours: int
    checksum: str
    ceiling: float
    status: QuarantineScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QuarantineScheduleStatus) -> bool:
        match self.status:
            case QuarantineScheduleStatus.OPEN:
                match next_:
                    case QuarantineScheduleStatus.IN_REVIEW | QuarantineScheduleStatus.RESOLVED:
                        return True
                return False
            case QuarantineScheduleStatus.IN_REVIEW:
                match next_:
                    case QuarantineScheduleStatus.RESOLVED:
                        return True
                return False
            case QuarantineScheduleStatus.RESOLVED:
                match next_:
                    case QuarantineScheduleStatus.REOPENED | QuarantineScheduleStatus.ARCHIVED:
                        return True
                return False
            case QuarantineScheduleStatus.REOPENED:
                match next_:
                    case QuarantineScheduleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.freshness_hours) * self.ceiling, 2)

    def copy(self) -> QuarantineSchedule:
        return QuarantineSchedule(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            checksum=self.checksum,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_quarantine_schedule(code: str, label: str) -> QuarantineSchedule:
    """Starts a quarantine schedule in status open."""
    return QuarantineSchedule(
        code=code,
        label=label,
        sample_rate=0.0,
        starts_at=0,
        freshness_hours=0,
        checksum="",
        ceiling=0.0,
        status=QuarantineScheduleStatus.OPEN,
    )


class QuarantineScheduleRule(Protocol):
    """A rule a quarantine schedule must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineSchedule) -> list[str]: ...


@dataclass
class QuarantineScheduleLabelLengthRule:
    max_length: int

    def check(self, item: QuarantineSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineScheduleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineSchedule) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class QuarantineScheduleChecksumLengthRule:
    max_length: int

    def check(self, item: QuarantineSchedule) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineScheduleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineSchedule) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineScheduleValidator:
    """Runs every rule of a quarantine schedule."""

    rules: list[QuarantineScheduleRule]

    def validate(self, item: QuarantineSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_schedule_validator() -> QuarantineScheduleValidator:
    return QuarantineScheduleValidator(
        rules=[QuarantineScheduleLabelLengthRule(max_length=32), QuarantineScheduleSampleRateRangeRule(min=5.1, max=4611.6), QuarantineScheduleChecksumLengthRule(max_length=16), QuarantineScheduleFreshnessHoursRangeRule(min=16, max=120)],
    )


class QuarantineScheduleStore(Protocol):
    """Keeps quarantine schedules by code."""

    def find(self, code: str) -> QuarantineSchedule | None: ...

    def save(self, item: QuarantineSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineSchedule]: ...


@dataclass
class MemoryQuarantineScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineSchedule]
    order: list[str]

    def find(self, code: str) -> QuarantineSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineSchedule) -> None:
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

    def list(self) -> list[QuarantineSchedule]:
        out: list[QuarantineSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_schedule_store() -> QuarantineScheduleStore:
    return MemoryQuarantineScheduleStore(items={}, order=[])


@dataclass
class CachedQuarantineScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineScheduleStore
    entries: dict[str, QuarantineSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineSchedule]:
        return self.inner.list()


def new_cached_quarantine_schedule_store(
    inner: MemoryQuarantineScheduleStore,
    ttl: int,
    clock: Clock,
) -> QuarantineScheduleStore:
    return CachedQuarantineScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantineScheduleQuery:
    """Selects quarantine schedules. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineSchedule]) -> list[QuarantineSchedule]:
        matched: list[QuarantineSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_schedules(
    store: QuarantineScheduleStore,
    query: QuarantineScheduleQuery,
) -> list[QuarantineSchedule]:
    return query.apply(store.list())


class QuarantineScheduleStep(Protocol):
    """One step of the quarantine schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineSchedule, value: float) -> float: ...


@dataclass
class QuarantineScheduleFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: QuarantineSchedule, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class CapQuarantineScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumQuarantineScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QuarantineScheduleEngine:
    """Runs the quarantine schedule steps in order and keeps a trace of each."""

    steps: list[QuarantineScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineSchedule) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_schedule_engine() -> QuarantineScheduleEngine:
    return QuarantineScheduleEngine(
        steps=[QuarantineScheduleFreshnessHoursOffsetAdjuster(weight=0.52), CapQuarantineScheduleAdjuster(cap=12920.0), MinimumQuarantineScheduleAdjuster(minimum=33.4)],
        trace=[],
        floor=2.5,
        ceiling=37651.2,
    )


def classify_quarantine_schedule(score: float) -> str:
    """Names the band a quarantine schedule score falls in."""
    if score < 6.7:
        return "watch"
    if score < 18.1:
        return "low"
    if score < 19.0:
        return "minimal"
    if score < 66.7:
        return "elevated"
    return "ok"


def quarantine_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_quarantine_schedule_code(code: str) -> str:
    """Puts a quarantine schedule code in its canonical QS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QS-"):
        return clean
    return f"QS-{clean.replace(' ', '-')}"


def probe_quarantine_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rule_set_digests_for_schedule(items: list[RuleSetDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_quarantine_schedules_from_digest(items: list[RuleSetDigest]) -> list[QuarantineSchedule]:
    out: list[QuarantineSchedule] = []
    for item in items:
        derived = new_quarantine_schedule(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_quarantine_schedule(item: QuarantineSchedule) -> str:
    return lenient_rule_set_exception_bucket(item.adjusted_volume())


def summarize_capped_expectation_reviews_for_schedule(items: list[CappedExpectationReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_quarantine_schedules_from_review(items: list[CappedExpectationReview]) -> list[QuarantineSchedule]:
    out: list[QuarantineSchedule] = []
    for item in items:
        derived = new_quarantine_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_quarantine_schedule(item: QuarantineSchedule) -> float:
    return tiered_expectation_window_weight(3, True)
