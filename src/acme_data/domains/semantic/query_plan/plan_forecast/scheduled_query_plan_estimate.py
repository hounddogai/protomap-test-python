"""Scheduled query plan estimates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledQueryPlanEstimateStatus(StrEnum):
    """Where a scheduled query plan estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledQueryPlanEstimate:
    """A scheduled query plan estimate. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    segment: str
    sample_rate: float
    checksum: str
    description: str
    status: ScheduledQueryPlanEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryPlanEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryPlanEstimateStatus) -> bool:
        match self.status:
            case ScheduledQueryPlanEstimateStatus.IDLE:
                return next_ == ScheduledQueryPlanEstimateStatus.WARMING or next_ == ScheduledQueryPlanEstimateStatus.DRAINING
            case ScheduledQueryPlanEstimateStatus.WARMING:
                return next_ == ScheduledQueryPlanEstimateStatus.READY or next_ == ScheduledQueryPlanEstimateStatus.DRAINING
            case ScheduledQueryPlanEstimateStatus.READY:
                match next_:
                    case ScheduledQueryPlanEstimateStatus.DRAINING | ScheduledQueryPlanEstimateStatus.STOPPED:
                        return True
                return False
            case ScheduledQueryPlanEstimateStatus.DRAINING:
                return next_ == ScheduledQueryPlanEstimateStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledQueryPlanEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query plan estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(self.sample_rate + self.weight, 2)

    def copy(self) -> ScheduledQueryPlanEstimate:
        return ScheduledQueryPlanEstimate(
            code=self.code,
            title=self.title,
            weight=self.weight,
            segment=self.segment,
            sample_rate=self.sample_rate,
            checksum=self.checksum,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_query_plan_estimate(code: str, title: str) -> ScheduledQueryPlanEstimate:
    """Starts a scheduled query plan estimate in status idle."""
    return ScheduledQueryPlanEstimate(
        code=code,
        title=title,
        weight=0.0,
        segment="",
        sample_rate=0.0,
        checksum="",
        description="",
        status=ScheduledQueryPlanEstimateStatus.IDLE,
    )


class ScheduledQueryPlanEstimateRule(Protocol):
    """A rule a scheduled query plan estimate must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQueryPlanEstimate) -> list[str]: ...


@dataclass
class ScheduledQueryPlanEstimateChecksumLengthRule:
    max_length: int

    def check(self, item: ScheduledQueryPlanEstimate) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQueryPlanEstimateRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledQueryPlanEstimate) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQueryPlanEstimateSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQueryPlanEstimate) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledQueryPlanEstimateWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQueryPlanEstimate) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledQueryPlanEstimateRequiredSegmentRule:
    message: str

    def check(self, item: ScheduledQueryPlanEstimate) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQueryPlanEstimateAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: ScheduledQueryPlanEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is stale"]
        return []


@dataclass
class ScheduledQueryPlanEstimateValidator:
    """Runs every rule of a scheduled query plan estimate."""

    rules: list[ScheduledQueryPlanEstimateRule]

    def validate(self, item: ScheduledQueryPlanEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledQueryPlanEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQueryPlanEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_query_plan_estimate_validator() -> ScheduledQueryPlanEstimateValidator:
    return ScheduledQueryPlanEstimateValidator(
        rules=[ScheduledQueryPlanEstimateChecksumLengthRule(max_length=255), ScheduledQueryPlanEstimateRequiredChecksumRule(message="scheduled query plan estimate needs this field"), ScheduledQueryPlanEstimateSampleRateRangeRule(min=4.4, max=3186.9), ScheduledQueryPlanEstimateWeightRangeRule(min=4.5, max=1604.3), ScheduledQueryPlanEstimateRequiredSegmentRule(message="scheduled query plan estimate needs this field"), ScheduledQueryPlanEstimateAllowedSegmentRule(allowed=["legacy", "adaptive"])],
    )


class ScheduledQueryPlanEstimateStore(Protocol):
    """Keeps scheduled query plan estimates by code."""

    def find(self, code: str) -> ScheduledQueryPlanEstimate | None: ...

    def save(self, item: ScheduledQueryPlanEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQueryPlanEstimate]: ...


@dataclass
class MemoryScheduledQueryPlanEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQueryPlanEstimate]
    order: list[str]

    def find(self, code: str) -> ScheduledQueryPlanEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQueryPlanEstimate) -> None:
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

    def list(self) -> list[ScheduledQueryPlanEstimate]:
        out: list[ScheduledQueryPlanEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_query_plan_estimate_store() -> ScheduledQueryPlanEstimateStore:
    return MemoryScheduledQueryPlanEstimateStore(items={}, order=[])


@dataclass
class CachedScheduledQueryPlanEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQueryPlanEstimateStore
    entries: dict[str, ScheduledQueryPlanEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQueryPlanEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQueryPlanEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQueryPlanEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQueryPlanEstimate]:
        return self.inner.list()


def new_cached_scheduled_query_plan_estimate_store(
    inner: MemoryScheduledQueryPlanEstimateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQueryPlanEstimateStore:
    return CachedScheduledQueryPlanEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQueryPlanEstimateQuery:
    """Selects scheduled query plan estimates. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQueryPlanEstimate) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQueryPlanEstimate]) -> list[ScheduledQueryPlanEstimate]:
        matched: list[ScheduledQueryPlanEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_query_plan_estimates(
    store: ScheduledQueryPlanEstimateStore,
    query: ScheduledQueryPlanEstimateQuery,
) -> list[ScheduledQueryPlanEstimate]:
    return query.apply(store.list())


class ScheduledQueryPlanEstimateModifier(Protocol):
    """One step of the scheduled query plan estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQueryPlanEstimate, value: float) -> float: ...


@dataclass
class TieredScheduledQueryPlanEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledQueryPlanEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledQueryPlanEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledQueryPlanEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledQueryPlanEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledQueryPlanEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledQueryPlanEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledQueryPlanEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledQueryPlanEstimateWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ScheduledQueryPlanEstimate, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class SegmentScheduledQueryPlanEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ScheduledQueryPlanEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledQueryPlanEstimateEngine:
    """Runs the scheduled query plan estimate steps in order and keeps a trace of each."""

    steps: list[ScheduledQueryPlanEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledQueryPlanEstimate) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledQueryPlanEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_query_plan_estimate_engine() -> ScheduledQueryPlanEstimateEngine:
    return ScheduledQueryPlanEstimateEngine(
        steps=[TieredScheduledQueryPlanEstimateAdjuster(bounds=[1301.0, 3799.0, 6135.0, 7352.0], rates=[1.01, 0.83, 0.94, 0.98]), PercentScheduledQueryPlanEstimateAdjuster(percent=-18.2), RoundingScheduledQueryPlanEstimateAdjuster(step=0.1), CapScheduledQueryPlanEstimateAdjuster(cap=30836.0), ScheduledQueryPlanEstimateWeightOffsetAdjuster(weight=1.66), SegmentScheduledQueryPlanEstimateAdjuster(factors={"north": 0.91})],
        trace=[],
        floor=2.6,
        ceiling=49055.3,
    )


@dataclass
class ScheduledQueryPlanEstimateService:
    """Moves scheduled query plan estimates through their life cycle and keeps a journal of what it did."""

    store: ScheduledQueryPlanEstimateStore
    validator: ScheduledQueryPlanEstimateValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledQueryPlanEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query plan estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledQueryPlanEstimateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query plan estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledQueryPlanEstimateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query plan estimate {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_scheduled_query_plan_estimate_service(
    store: ScheduledQueryPlanEstimateStore,
    clock: Clock,
) -> ScheduledQueryPlanEstimateService:
    return ScheduledQueryPlanEstimateService(
        store=store,
        validator=default_scheduled_query_plan_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_query_plan_estimate_engine(),
    )


def scheduled_query_plan_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_scheduled_query_plan_estimate_code(code: str) -> str:
    """Puts a scheduled query plan estimate code in its canonical SQPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQPE-"):
        return clean
    return f"SQPE-{clean.replace(' ', '-')}"


def scheduled_query_plan_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
