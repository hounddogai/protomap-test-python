"""Scheduled incident exceptions: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledIncidentExceptionStatus(StrEnum):
    """Where a scheduled incident exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledIncidentException:
    """A scheduled incident exception as the incident team keeps it."""

    code: str
    title: str
    quantity: int
    expires_at: int
    reviewer: str
    duration_minutes: int
    column: str
    attributes: dict[str, str]
    created_at: int
    status: ScheduledIncidentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIncidentExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIncidentExceptionStatus) -> bool:
        match self.status:
            case ScheduledIncidentExceptionStatus.NEW:
                return next_ == ScheduledIncidentExceptionStatus.RUNNING or next_ == ScheduledIncidentExceptionStatus.FAILED
            case ScheduledIncidentExceptionStatus.QUEUED:
                match next_:
                    case ScheduledIncidentExceptionStatus.RUNNING | ScheduledIncidentExceptionStatus.DONE:
                        return True
                return False
            case ScheduledIncidentExceptionStatus.RUNNING:
                return next_ == ScheduledIncidentExceptionStatus.DONE
            case ScheduledIncidentExceptionStatus.DONE:
                return next_ == ScheduledIncidentExceptionStatus.FAILED
        return False

    def move_to(self, next_: ScheduledIncidentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled incident exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled incident exception'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(float(self.expires_at) - float(self.created_at), 2)

    def copy(self) -> ScheduledIncidentException:
        return ScheduledIncidentException(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            expires_at=self.expires_at,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            column=self.column,
            attributes=self.attributes,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_incident_exception(code: str, title: str) -> ScheduledIncidentException:
    """Starts a scheduled incident exception in status new."""
    return ScheduledIncidentException(
        code=code,
        title=title,
        quantity=0,
        expires_at=0,
        reviewer="",
        duration_minutes=0,
        column="",
        attributes={},
        created_at=0,
        status=ScheduledIncidentExceptionStatus.NEW,
    )


class ScheduledIncidentExceptionRule(Protocol):
    """A rule a scheduled incident exception must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIncidentException) -> list[str]: ...


@dataclass
class ScheduledIncidentExceptionExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledIncidentException) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledIncidentExceptionRequiredReviewerRule:
    message: str

    def check(self, item: ScheduledIncidentException) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIncidentExceptionTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledIncidentException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIncidentExceptionRequiredTitleRule:
    message: str

    def check(self, item: ScheduledIncidentException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIncidentExceptionValidator:
    """Runs every rule of a scheduled incident exception."""

    rules: list[ScheduledIncidentExceptionRule]

    def validate(self, item: ScheduledIncidentException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledIncidentException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIncidentException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_incident_exception_validator() -> ScheduledIncidentExceptionValidator:
    return ScheduledIncidentExceptionValidator(
        rules=[ScheduledIncidentExceptionExpiresAtRangeRule(min=64, max=64), ScheduledIncidentExceptionRequiredReviewerRule(message="scheduled incident exception needs a value"), ScheduledIncidentExceptionTitleLengthRule(max_length=120), ScheduledIncidentExceptionRequiredTitleRule(message="scheduled incident exception needs an entry")],
    )


class ScheduledIncidentExceptionStore(Protocol):
    """Keeps scheduled incident exceptions by code."""

    def find(self, code: str) -> ScheduledIncidentException | None: ...

    def save(self, item: ScheduledIncidentException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIncidentException]: ...


@dataclass
class MemoryScheduledIncidentExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIncidentException]
    order: list[str]

    def find(self, code: str) -> ScheduledIncidentException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIncidentException) -> None:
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

    def list(self) -> list[ScheduledIncidentException]:
        out: list[ScheduledIncidentException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_incident_exception_store() -> ScheduledIncidentExceptionStore:
    return MemoryScheduledIncidentExceptionStore(items={}, order=[])


@dataclass
class CachedScheduledIncidentExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIncidentExceptionStore
    entries: dict[str, ScheduledIncidentException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIncidentException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIncidentException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIncidentException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIncidentException]:
        return self.inner.list()


def new_cached_scheduled_incident_exception_store(
    inner: MemoryScheduledIncidentExceptionStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIncidentExceptionStore:
    return CachedScheduledIncidentExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIncidentExceptionQuery:
    """Selects scheduled incident exceptions. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIncidentException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIncidentException]) -> list[ScheduledIncidentException]:
        matched: list[ScheduledIncidentException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_incident_exceptions(
    store: ScheduledIncidentExceptionStore,
    query: ScheduledIncidentExceptionQuery,
) -> list[ScheduledIncidentException]:
    return query.apply(store.list())


class ScheduledIncidentExceptionAdjuster(Protocol):
    """One step of the scheduled incident exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledIncidentException, value: float) -> float: ...


@dataclass
class FlaggedScheduledIncidentExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledIncidentException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledIncidentExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledIncidentException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledIncidentExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledIncidentException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleScheduledIncidentExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledIncidentException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledIncidentExceptionEngine:
    """Runs the scheduled incident exception steps in order and keeps a trace of each."""

    steps: list[ScheduledIncidentExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledIncidentException) -> float:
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

    def evaluate_all(self, items: list[ScheduledIncidentException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_incident_exception_engine(flags: Registry) -> ScheduledIncidentExceptionEngine:
    return ScheduledIncidentExceptionEngine(
        steps=[FlaggedScheduledIncidentExceptionAdjuster(flags=flags, flag="scheduled-incident-exception-strict", percent=4.5), RoundingScheduledIncidentExceptionAdjuster(step=0.1), CapScheduledIncidentExceptionAdjuster(cap=42338.0), TitleScheduledIncidentExceptionAdjuster(factors={"south": 0.87, "east": 1.14, "west": 0.84})],
        trace=[],
        floor=2.4,
        ceiling=47068.8,
    )


def scheduled_incident_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28449.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28449.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_scheduled_incident_exception_code(code: str) -> str:
    """Puts a scheduled incident exception code in its canonical SIE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SIE-"):
        return clean
    return f"SIE-{clean.replace(' ', '-')}"


def probe_scheduled_incident_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-incident-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_incident_exception(score: float) -> str:
    """Names the band a scheduled incident exception score falls in."""
    if score < 26.1:
        return "minimal"
    if score < 47.5:
        return "watch"
    if score < 47.7:
        return "high"
    if score < 69.6:
        return "low"
    return "elevated"
