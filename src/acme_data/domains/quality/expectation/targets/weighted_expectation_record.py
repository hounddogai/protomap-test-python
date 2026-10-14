"""Weighted expectation records: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedExpectationRecordStatus(StrEnum):
    """Where a weighted expectation record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedExpectationRecord:
    """A weighted expectation record as the expectation team keeps it."""

    code: str
    label: str
    description: str
    region: str
    sample_rate: float
    duration_minutes: int
    status: WeightedExpectationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExpectationRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedExpectationRecordStatus) -> bool:
        match self.status:
            case WeightedExpectationRecordStatus.OPEN:
                match next_:
                    case WeightedExpectationRecordStatus.IN_REVIEW | WeightedExpectationRecordStatus.ARCHIVED:
                        return True
                return False
            case WeightedExpectationRecordStatus.IN_REVIEW:
                return next_ == WeightedExpectationRecordStatus.RESOLVED
            case WeightedExpectationRecordStatus.RESOLVED:
                return next_ == WeightedExpectationRecordStatus.REOPENED
            case WeightedExpectationRecordStatus.REOPENED:
                match next_:
                    case WeightedExpectationRecordStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExpectationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted expectation record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(float(self.duration_minutes) + self.sample_rate, 2)

    def copy(self) -> WeightedExpectationRecord:
        return WeightedExpectationRecord(
            code=self.code,
            label=self.label,
            description=self.description,
            region=self.region,
            sample_rate=self.sample_rate,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_expectation_record(code: str, label: str) -> WeightedExpectationRecord:
    """Starts a weighted expectation record in status open."""
    return WeightedExpectationRecord(
        code=code,
        label=label,
        description="",
        region="",
        sample_rate=0.0,
        duration_minutes=0,
        status=WeightedExpectationRecordStatus.OPEN,
    )


class WeightedExpectationRecordRule(Protocol):
    """A rule a weighted expectation record must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExpectationRecord) -> list[str]: ...


@dataclass
class WeightedExpectationRecordLabelLengthRule:
    max_length: int

    def check(self, item: WeightedExpectationRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExpectationRecordDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExpectationRecord) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class WeightedExpectationRecordRequiredDescriptionRule:
    message: str

    def check(self, item: WeightedExpectationRecord) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExpectationRecordRequiredCodeRule:
    message: str

    def check(self, item: WeightedExpectationRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExpectationRecordCodePrefixRule:
    prefix: str

    def check(self, item: WeightedExpectationRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedExpectationRecordRegionLengthRule:
    max_length: int

    def check(self, item: WeightedExpectationRecord) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExpectationRecordValidator:
    """Runs every rule of a weighted expectation record."""

    rules: list[WeightedExpectationRecordRule]

    def validate(self, item: WeightedExpectationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExpectationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExpectationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_expectation_record_validator() -> WeightedExpectationRecordValidator:
    return WeightedExpectationRecordValidator(
        rules=[WeightedExpectationRecordLabelLengthRule(max_length=32), WeightedExpectationRecordDurationMinutesRangeRule(min=80, max=3600), WeightedExpectationRecordRequiredDescriptionRule(message="weighted expectation record needs an entry"), WeightedExpectationRecordRequiredCodeRule(message="weighted expectation record needs a value"), WeightedExpectationRecordCodePrefixRule(prefix="Q"), WeightedExpectationRecordRegionLengthRule(max_length=86400)],
    )


class WeightedExpectationRecordStore(Protocol):
    """Keeps weighted expectation records by code."""

    def find(self, code: str) -> WeightedExpectationRecord | None: ...

    def save(self, item: WeightedExpectationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExpectationRecord]: ...


@dataclass
class MemoryWeightedExpectationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExpectationRecord]
    order: list[str]

    def find(self, code: str) -> WeightedExpectationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExpectationRecord) -> None:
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

    def list(self) -> list[WeightedExpectationRecord]:
        out: list[WeightedExpectationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_expectation_record_store() -> WeightedExpectationRecordStore:
    return MemoryWeightedExpectationRecordStore(items={}, order=[])


@dataclass
class CachedWeightedExpectationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExpectationRecordStore
    entries: dict[str, WeightedExpectationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExpectationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExpectationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExpectationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExpectationRecord]:
        return self.inner.list()


def new_cached_weighted_expectation_record_store(
    inner: MemoryWeightedExpectationRecordStore,
    ttl: int,
    clock: Clock,
) -> WeightedExpectationRecordStore:
    return CachedWeightedExpectationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExpectationRecordQuery:
    """Selects weighted expectation records. Empty fields match all."""

    region: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExpectationRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExpectationRecord]) -> list[WeightedExpectationRecord]:
        matched: list[WeightedExpectationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_expectation_records(
    store: WeightedExpectationRecordStore,
    query: WeightedExpectationRecordQuery,
) -> list[WeightedExpectationRecord]:
    return query.apply(store.list())


class WeightedExpectationRecordFactor(Protocol):
    """One step of the weighted expectation record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExpectationRecord, value: float) -> float: ...


@dataclass
class RegionWeightedExpectationRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: WeightedExpectationRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedExpectationRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedExpectationRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedWeightedExpectationRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExpectationRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedExpectationRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExpectationRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedExpectationRecordSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: WeightedExpectationRecord, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumWeightedExpectationRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExpectationRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedExpectationRecordEngine:
    """Runs the weighted expectation record steps in order and keeps a trace of each."""

    steps: list[WeightedExpectationRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedExpectationRecord) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[WeightedExpectationRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_expectation_record_engine(flags: Registry) -> WeightedExpectationRecordEngine:
    return WeightedExpectationRecordEngine(
        steps=[RegionWeightedExpectationRecordAdjuster(factors={"retail": 1.28, "online": 1.17, "central": 0.71}), RoundingWeightedExpectationRecordAdjuster(step=0.1), FlaggedWeightedExpectationRecordAdjuster(flags=flags, flag="weighted-expectation-record-capped", percent=0.0), PercentWeightedExpectationRecordAdjuster(percent=-14.9), WeightedExpectationRecordSampleRateOffsetAdjuster(weight=1.02), MinimumWeightedExpectationRecordAdjuster(minimum=43.6)],
        trace=[],
        floor=2.7,
        ceiling=80419.6,
    )


def weighted_expectation_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def weighted_expectation_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_expectation_record(score: float) -> str:
    """Names the band a weighted expectation record score falls in."""
    if score < 30.5:
        return "minimal"
    if score < 33.8:
        return "medium"
    if score < 59.2:
        return "low"
    return "critical"
