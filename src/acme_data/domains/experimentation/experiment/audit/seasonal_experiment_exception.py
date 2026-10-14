"""Seasonal experiment exceptions: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SeasonalExperimentExceptionStatus(StrEnum):
    """Where a seasonal experiment exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalExperimentException:
    """One seasonal experiment exception, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    partition: str
    approved: bool
    retries: int
    floor_value: float
    maximum: float
    summary: str
    status: SeasonalExperimentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExperimentExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExperimentExceptionStatus) -> bool:
        match self.status:
            case SeasonalExperimentExceptionStatus.IDLE:
                match next_:
                    case SeasonalExperimentExceptionStatus.STOPPED:
                        return True
                return False
            case SeasonalExperimentExceptionStatus.WARMING:
                return next_ == SeasonalExperimentExceptionStatus.READY or next_ == SeasonalExperimentExceptionStatus.DRAINING
            case SeasonalExperimentExceptionStatus.READY:
                return next_ == SeasonalExperimentExceptionStatus.DRAINING or next_ == SeasonalExperimentExceptionStatus.STOPPED
            case SeasonalExperimentExceptionStatus.DRAINING:
                match next_:
                    case SeasonalExperimentExceptionStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExperimentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal experiment exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(self.floor_value * self.maximum, 2)

    def copy(self) -> SeasonalExperimentException:
        return SeasonalExperimentException(
            code=self.code,
            label=self.label,
            segment=self.segment,
            partition=self.partition,
            approved=self.approved,
            retries=self.retries,
            floor_value=self.floor_value,
            maximum=self.maximum,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_experiment_exception(code: str, label: str) -> SeasonalExperimentException:
    """Starts a seasonal experiment exception in status idle."""
    return SeasonalExperimentException(
        code=code,
        label=label,
        segment="",
        partition="",
        approved=False,
        retries=0,
        floor_value=0.0,
        maximum=0.0,
        summary="",
        status=SeasonalExperimentExceptionStatus.IDLE,
    )


class SeasonalExperimentExceptionRule(Protocol):
    """A rule a seasonal experiment exception must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExperimentException) -> list[str]: ...


@dataclass
class SeasonalExperimentExceptionRequiredCodeRule:
    message: str

    def check(self, item: SeasonalExperimentException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentExceptionRequiredSegmentRule:
    message: str

    def check(self, item: SeasonalExperimentException) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentExceptionSegmentLengthRule:
    max_length: int

    def check(self, item: SeasonalExperimentException) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExperimentExceptionCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExperimentException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExperimentExceptionRequiredLabelRule:
    message: str

    def check(self, item: SeasonalExperimentException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentExceptionValidator:
    """Runs every rule of a seasonal experiment exception."""

    rules: list[SeasonalExperimentExceptionRule]

    def validate(self, item: SeasonalExperimentException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExperimentException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExperimentException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_experiment_exception_validator() -> SeasonalExperimentExceptionValidator:
    return SeasonalExperimentExceptionValidator(
        rules=[SeasonalExperimentExceptionRequiredCodeRule(message="seasonal experiment exception needs this field"), SeasonalExperimentExceptionRequiredSegmentRule(message="seasonal experiment exception needs this field"), SeasonalExperimentExceptionSegmentLengthRule(max_length=255), SeasonalExperimentExceptionCodeLengthRule(max_length=120), SeasonalExperimentExceptionRequiredLabelRule(message="seasonal experiment exception needs an entry")],
    )


class SeasonalExperimentExceptionStore(Protocol):
    """Keeps seasonal experiment exceptions by code."""

    def find(self, code: str) -> SeasonalExperimentException | None: ...

    def save(self, item: SeasonalExperimentException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExperimentException]: ...


@dataclass
class MemorySeasonalExperimentExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExperimentException]
    order: list[str]

    def find(self, code: str) -> SeasonalExperimentException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExperimentException) -> None:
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

    def list(self) -> list[SeasonalExperimentException]:
        out: list[SeasonalExperimentException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_experiment_exception_store() -> SeasonalExperimentExceptionStore:
    return MemorySeasonalExperimentExceptionStore(items={}, order=[])


@dataclass
class CachedSeasonalExperimentExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExperimentExceptionStore
    entries: dict[str, SeasonalExperimentException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExperimentException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExperimentException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExperimentException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExperimentException]:
        return self.inner.list()


def new_cached_seasonal_experiment_exception_store(
    inner: MemorySeasonalExperimentExceptionStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExperimentExceptionStore:
    return CachedSeasonalExperimentExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExperimentExceptionQuery:
    """Selects seasonal experiment exceptions. Empty fields match all."""

    segment: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExperimentException) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExperimentException]) -> list[SeasonalExperimentException]:
        matched: list[SeasonalExperimentException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_experiment_exceptions(
    store: SeasonalExperimentExceptionStore,
    query: SeasonalExperimentExceptionQuery,
) -> list[SeasonalExperimentException]:
    return query.apply(store.list())


class SeasonalExperimentExceptionModifier(Protocol):
    """One step of the seasonal experiment exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExperimentException, value: float) -> float: ...


@dataclass
class PercentSeasonalExperimentExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExperimentException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSeasonalExperimentExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExperimentException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExperimentExceptionFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: SeasonalExperimentException, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class RoundingSeasonalExperimentExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExperimentException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSeasonalExperimentExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExperimentException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalExperimentExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExperimentException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalExperimentExceptionEngine:
    """Runs the seasonal experiment exception steps in order and keeps a trace of each."""

    steps: list[SeasonalExperimentExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalExperimentException) -> float:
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

    def evaluate_all(self, items: list[SeasonalExperimentException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_experiment_exception_engine(flags: Registry) -> SeasonalExperimentExceptionEngine:
    return SeasonalExperimentExceptionEngine(
        steps=[PercentSeasonalExperimentExceptionAdjuster(percent=-9.2), FlaggedSeasonalExperimentExceptionAdjuster(flags=flags, flag="seasonal-experiment-exception-tiered", percent=5.4), SeasonalExperimentExceptionFloorValueOffsetAdjuster(weight=0.77), RoundingSeasonalExperimentExceptionAdjuster(step=1.0), TieredSeasonalExperimentExceptionAdjuster(bounds=[3120.0, 7494.0, 8899.0], rates=[0.83, 0.99, 0.97]), CapSeasonalExperimentExceptionAdjuster(cap=36954.0)],
        trace=[],
        floor=2.1,
        ceiling=24170.5,
    )


def seasonal_experiment_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20233.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20233.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_experiment_exception(score: float) -> str:
    """Names the band a seasonal experiment exception score falls in."""
    if score < 7.6:
        return "watch"
    if score < 10.9:
        return "critical"
    if score < 86.7:
        return "elevated"
    return "ok"


def merge_seasonal_experiment_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_experiment_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
