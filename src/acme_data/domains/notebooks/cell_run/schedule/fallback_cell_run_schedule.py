"""Fallback cell run schedules: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackCellRunScheduleStatus(StrEnum):
    """Where a fallback cell run schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackCellRunSchedule:
    """The record of a fallback cell run schedule and its current status."""

    code: str
    title: str
    watermark: int
    timezone: str
    drift: float
    unit: str
    tags: list[str]
    accuracy: float
    active: bool
    job_id: str
    capacity: int
    status: FallbackCellRunScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCellRunScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackCellRunScheduleStatus) -> bool:
        match self.status:
            case FallbackCellRunScheduleStatus.IDLE:
                return next_ == FallbackCellRunScheduleStatus.DRAINING
            case FallbackCellRunScheduleStatus.WARMING:
                return next_ == FallbackCellRunScheduleStatus.DRAINING or next_ == FallbackCellRunScheduleStatus.STOPPED
            case FallbackCellRunScheduleStatus.READY:
                match next_:
                    case FallbackCellRunScheduleStatus.STOPPED:
                        return True
                return False
            case FallbackCellRunScheduleStatus.DRAINING:
                match next_:
                    case FallbackCellRunScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCellRunScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback cell run schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback cell run schedule'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.capacity) * self.drift, 2)

    def copy(self) -> FallbackCellRunSchedule:
        return FallbackCellRunSchedule(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            timezone=self.timezone,
            drift=self.drift,
            unit=self.unit,
            tags=self.tags,
            accuracy=self.accuracy,
            active=self.active,
            job_id=self.job_id,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_cell_run_schedule(code: str, title: str) -> FallbackCellRunSchedule:
    """Starts a fallback cell run schedule in status idle."""
    return FallbackCellRunSchedule(
        code=code,
        title=title,
        watermark=0,
        timezone="",
        drift=0.0,
        unit="",
        tags=[],
        accuracy=0.0,
        active=False,
        job_id="",
        capacity=0,
        status=FallbackCellRunScheduleStatus.IDLE,
    )


class FallbackCellRunScheduleRule(Protocol):
    """A rule a fallback cell run schedule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCellRunSchedule) -> list[str]: ...


@dataclass
class FallbackCellRunScheduleCodePrefixRule:
    prefix: str

    def check(self, item: FallbackCellRunSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackCellRunScheduleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCellRunSchedule) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCellRunScheduleDriftRangeRule:
    min: float
    max: float

    def check(self, item: FallbackCellRunSchedule) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class FallbackCellRunScheduleUnitLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunSchedule) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunScheduleActiveGuardRule:
    limit: int

    def check(self, item: FallbackCellRunSchedule) -> list[str]:
        if item.active and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while active"]
        return []


@dataclass
class FallbackCellRunScheduleValidator:
    """Runs every rule of a fallback cell run schedule."""

    rules: list[FallbackCellRunScheduleRule]

    def validate(self, item: FallbackCellRunSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackCellRunSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCellRunSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_cell_run_schedule_validator() -> FallbackCellRunScheduleValidator:
    return FallbackCellRunScheduleValidator(
        rules=[FallbackCellRunScheduleCodePrefixRule(prefix="X"), FallbackCellRunScheduleWatermarkRangeRule(min=80, max=1000), FallbackCellRunScheduleDriftRangeRule(min=6.5, max=473.6), FallbackCellRunScheduleUnitLengthRule(max_length=86400), FallbackCellRunScheduleActiveGuardRule(limit=120)],
    )


class FallbackCellRunScheduleStore(Protocol):
    """Keeps fallback cell run schedules by code."""

    def find(self, code: str) -> FallbackCellRunSchedule | None: ...

    def save(self, item: FallbackCellRunSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCellRunSchedule]: ...


@dataclass
class MemoryFallbackCellRunScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCellRunSchedule]
    order: list[str]

    def find(self, code: str) -> FallbackCellRunSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCellRunSchedule) -> None:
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

    def list(self) -> list[FallbackCellRunSchedule]:
        out: list[FallbackCellRunSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_cell_run_schedule_store() -> FallbackCellRunScheduleStore:
    return MemoryFallbackCellRunScheduleStore(items={}, order=[])


@dataclass
class CachedFallbackCellRunScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCellRunScheduleStore
    entries: dict[str, FallbackCellRunSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCellRunSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCellRunSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCellRunSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCellRunSchedule]:
        return self.inner.list()


def new_cached_fallback_cell_run_schedule_store(
    inner: MemoryFallbackCellRunScheduleStore,
    ttl: int,
    clock: Clock,
) -> FallbackCellRunScheduleStore:
    return CachedFallbackCellRunScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCellRunScheduleQuery:
    """Selects fallback cell run schedules. Empty fields match all."""

    unit: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCellRunSchedule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCellRunSchedule]) -> list[FallbackCellRunSchedule]:
        matched: list[FallbackCellRunSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_cell_run_schedules(
    store: FallbackCellRunScheduleStore,
    query: FallbackCellRunScheduleQuery,
) -> list[FallbackCellRunSchedule]:
    return query.apply(store.list())


class FallbackCellRunScheduleAdjuster(Protocol):
    """One step of the fallback cell run schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCellRunSchedule, value: float) -> float: ...


@dataclass
class CapFallbackCellRunScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackCellRunSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackCellRunScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackCellRunSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFallbackCellRunScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackCellRunSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitFallbackCellRunScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: FallbackCellRunSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackCellRunScheduleEngine:
    """Runs the fallback cell run schedule steps in order and keeps a trace of each."""

    steps: list[FallbackCellRunScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackCellRunSchedule) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[FallbackCellRunSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_cell_run_schedule_engine(flags: Registry) -> FallbackCellRunScheduleEngine:
    return FallbackCellRunScheduleEngine(
        steps=[CapFallbackCellRunScheduleAdjuster(cap=10151.0), RoundingFallbackCellRunScheduleAdjuster(step=0.1), FlaggedFallbackCellRunScheduleAdjuster(flags=flags, flag="fallback-cell-run-schedule-primary", percent=-0.7), UnitFallbackCellRunScheduleAdjuster(factors={"online": 0.96, "retail": 0.82})],
        trace=[],
        floor=2.0,
        ceiling=68015.9,
    )


def probe_fallback_cell_run_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-cell-run-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_cell_run_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_fallback_cell_run_schedule_code(code: str) -> str:
    """Puts a fallback cell run schedule code in its canonical FCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCRS-"):
        return clean
    return f"FCRS-{clean.replace(' ', '-')}"
