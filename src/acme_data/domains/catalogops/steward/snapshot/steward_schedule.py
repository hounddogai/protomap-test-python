"""Steward schedules: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StewardScheduleStatus(StrEnum):
    """Where a steward schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardSchedule:
    """A steward schedule. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    rate: float
    version: int
    capacity: int
    duration_minutes: int
    null_ratio: float
    minimum: float
    status: StewardScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardScheduleStatus) -> bool:
        match self.status:
            case StewardScheduleStatus.CREATED:
                return next_ == StewardScheduleStatus.VALIDATED or next_ == StewardScheduleStatus.PUBLISHED
            case StewardScheduleStatus.VALIDATED:
                return next_ == StewardScheduleStatus.PUBLISHED or next_ == StewardScheduleStatus.RETIRED
            case StewardScheduleStatus.PUBLISHED:
                match next_:
                    case StewardScheduleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(self.rate + self.null_ratio, 2)

    def copy(self) -> StewardSchedule:
        return StewardSchedule(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            rate=self.rate,
            version=self.version,
            capacity=self.capacity,
            duration_minutes=self.duration_minutes,
            null_ratio=self.null_ratio,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_steward_schedule(code: str, title: str) -> StewardSchedule:
    """Starts a steward schedule in status created."""
    return StewardSchedule(
        code=code,
        title=title,
        attempts=0,
        rate=0.0,
        version=0,
        capacity=0,
        duration_minutes=0,
        null_ratio=0.0,
        minimum=0.0,
        status=StewardScheduleStatus.CREATED,
    )


class StewardScheduleRule(Protocol):
    """A rule a steward schedule must pass. Check returns its problems, or none."""

    def check(self, item: StewardSchedule) -> list[str]: ...


@dataclass
class StewardScheduleRequiredCodeRule:
    message: str

    def check(self, item: StewardSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardScheduleRateRangeRule:
    min: float
    max: float

    def check(self, item: StewardSchedule) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class StewardScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StewardSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class StewardScheduleValidator:
    """Runs every rule of a steward schedule."""

    rules: list[StewardScheduleRule]

    def validate(self, item: StewardSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_schedule_validator() -> StewardScheduleValidator:
    return StewardScheduleValidator(
        rules=[StewardScheduleRequiredCodeRule(message="steward schedule needs a value"), StewardScheduleRateRangeRule(min=5.6, max=4261.6), StewardScheduleAllowedCodeRule(allowed=["primary", "pending"])],
    )


class StewardScheduleStore(Protocol):
    """Keeps steward schedules by code."""

    def find(self, code: str) -> StewardSchedule | None: ...

    def save(self, item: StewardSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardSchedule]: ...


@dataclass
class MemoryStewardScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardSchedule]
    order: list[str]

    def find(self, code: str) -> StewardSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardSchedule) -> None:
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

    def list(self) -> list[StewardSchedule]:
        out: list[StewardSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_schedule_store() -> StewardScheduleStore:
    return MemoryStewardScheduleStore(items={}, order=[])


@dataclass
class CachedStewardScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardScheduleStore
    entries: dict[str, StewardSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardSchedule]:
        return self.inner.list()


def new_cached_steward_schedule_store(
    inner: MemoryStewardScheduleStore,
    ttl: int,
    clock: Clock,
) -> StewardScheduleStore:
    return CachedStewardScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardScheduleQuery:
    """Selects steward schedules. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardSchedule]) -> list[StewardSchedule]:
        matched: list[StewardSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_schedules(store: StewardScheduleStore, query: StewardScheduleQuery) -> list[StewardSchedule]:
    return query.apply(store.list())


class StewardScheduleFactor(Protocol):
    """One step of the steward schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardSchedule, value: float) -> float: ...


@dataclass
class MinimumStewardScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStewardScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStewardScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStewardScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStewardScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardScheduleEngine:
    """Runs the steward schedule steps in order and keeps a trace of each."""

    steps: list[StewardScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StewardSchedule) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[StewardSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_steward_schedule_engine(flags: Registry) -> StewardScheduleEngine:
    return StewardScheduleEngine(
        steps=[MinimumStewardScheduleAdjuster(minimum=33.5), TieredStewardScheduleAdjuster(bounds=[5292.0, 7082.0, 7624.0, 9998.0], rates=[0.91, 0.97, 0.97, 0.95]), CapStewardScheduleAdjuster(cap=41691.0), FlaggedStewardScheduleAdjuster(flags=flags, flag="steward-schedule-lenient", percent=0.4), PercentStewardScheduleAdjuster(percent=19.8)],
        trace=[],
        floor=3.4,
        ceiling=54775.1,
    )


def steward_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def steward_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_steward_schedule_code(code: str) -> str:
    """Puts a steward schedule code in its canonical SS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SS-"):
        return clean
    return f"SS-{clean.replace(' ', '-')}"
