"""Lenient consent schedules: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientConsentScheduleStatus(StrEnum):
    """Where a lenient consent schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientConsentSchedule:
    """A lenient consent schedule as the consent team keeps it."""

    code: str
    name: str
    threshold: float
    region: str
    minimum: float
    status: LenientConsentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConsentScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientConsentScheduleStatus) -> bool:
        match self.status:
            case LenientConsentScheduleStatus.IDLE:
                return next_ == LenientConsentScheduleStatus.WARMING
            case LenientConsentScheduleStatus.WARMING:
                return next_ == LenientConsentScheduleStatus.READY
            case LenientConsentScheduleStatus.READY:
                return next_ == LenientConsentScheduleStatus.DRAINING or next_ == LenientConsentScheduleStatus.STOPPED
            case LenientConsentScheduleStatus.DRAINING:
                match next_:
                    case LenientConsentScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientConsentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient consent schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient consent schedule'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.minimum - self.threshold, 2)

    def copy(self) -> LenientConsentSchedule:
        return LenientConsentSchedule(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            region=self.region,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_consent_schedule(code: str, name: str) -> LenientConsentSchedule:
    """Starts a lenient consent schedule in status idle."""
    return LenientConsentSchedule(
        code=code,
        name=name,
        threshold=0.0,
        region="",
        minimum=0.0,
        status=LenientConsentScheduleStatus.IDLE,
    )


class LenientConsentScheduleRule(Protocol):
    """A rule a lenient consent schedule must pass. Check returns its problems, or none."""

    def check(self, item: LenientConsentSchedule) -> list[str]: ...


@dataclass
class LenientConsentScheduleRequiredRegionRule:
    message: str

    def check(self, item: LenientConsentSchedule) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentScheduleRegionLengthRule:
    max_length: int

    def check(self, item: LenientConsentSchedule) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConsentScheduleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LenientConsentSchedule) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class LenientConsentScheduleNameLengthRule:
    max_length: int

    def check(self, item: LenientConsentSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConsentScheduleRequiredNameRule:
    message: str

    def check(self, item: LenientConsentSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentScheduleCodeLengthRule:
    max_length: int

    def check(self, item: LenientConsentSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConsentScheduleValidator:
    """Runs every rule of a lenient consent schedule."""

    rules: list[LenientConsentScheduleRule]

    def validate(self, item: LenientConsentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientConsentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConsentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_consent_schedule_validator() -> LenientConsentScheduleValidator:
    return LenientConsentScheduleValidator(
        rules=[LenientConsentScheduleRequiredRegionRule(message="lenient consent schedule needs this field"), LenientConsentScheduleRegionLengthRule(max_length=80), LenientConsentScheduleMinimumRangeRule(min=1.9, max=264.5), LenientConsentScheduleNameLengthRule(max_length=86400), LenientConsentScheduleRequiredNameRule(message="lenient consent schedule needs a value"), LenientConsentScheduleCodeLengthRule(max_length=3600)],
    )


class LenientConsentScheduleStore(Protocol):
    """Keeps lenient consent schedules by code."""

    def find(self, code: str) -> LenientConsentSchedule | None: ...

    def save(self, item: LenientConsentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientConsentSchedule]: ...


@dataclass
class MemoryLenientConsentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientConsentSchedule]
    order: list[str]

    def find(self, code: str) -> LenientConsentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientConsentSchedule) -> None:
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

    def list(self) -> list[LenientConsentSchedule]:
        out: list[LenientConsentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_consent_schedule_store() -> LenientConsentScheduleStore:
    return MemoryLenientConsentScheduleStore(items={}, order=[])


@dataclass
class CachedLenientConsentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientConsentScheduleStore
    entries: dict[str, LenientConsentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientConsentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientConsentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientConsentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientConsentSchedule]:
        return self.inner.list()


def new_cached_lenient_consent_schedule_store(
    inner: MemoryLenientConsentScheduleStore,
    ttl: int,
    clock: Clock,
) -> LenientConsentScheduleStore:
    return CachedLenientConsentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientConsentScheduleQuery:
    """Selects lenient consent schedules. Empty fields match all."""

    region: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientConsentSchedule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientConsentSchedule]) -> list[LenientConsentSchedule]:
        matched: list[LenientConsentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_consent_schedules(
    store: LenientConsentScheduleStore,
    query: LenientConsentScheduleQuery,
) -> list[LenientConsentSchedule]:
    return query.apply(store.list())


class LenientConsentScheduleAdjuster(Protocol):
    """One step of the lenient consent schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientConsentSchedule, value: float) -> float: ...


@dataclass
class MinimumLenientConsentScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientConsentSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientConsentScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientConsentSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLenientConsentScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientConsentSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientConsentScheduleEngine:
    """Runs the lenient consent schedule steps in order and keeps a trace of each."""

    steps: list[LenientConsentScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientConsentSchedule) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientConsentSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_consent_schedule_engine() -> LenientConsentScheduleEngine:
    return LenientConsentScheduleEngine(
        steps=[MinimumLenientConsentScheduleAdjuster(minimum=10.8), CapLenientConsentScheduleAdjuster(cap=44701.0), PercentLenientConsentScheduleAdjuster(percent=-19.0)],
        trace=[],
        floor=0.0,
        ceiling=86550.1,
    )


def lenient_consent_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_lenient_consent_schedule(score: float) -> str:
    """Names the band a lenient consent schedule score falls in."""
    if score < 1.4:
        return "elevated"
    if score < 14.7:
        return "ok"
    if score < 47.4:
        return "medium"
    if score < 95.6:
        return "watch"
    return "high"


def probe_lenient_consent_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-consent-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_consent_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12384.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12384.0:
            break
        spent += amount
        accepted += 1
    return accepted
