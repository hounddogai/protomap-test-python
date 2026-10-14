"""Schedule preferences: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SchedulePreferenceStatus(StrEnum):
    """Where a schedule preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SchedulePreference:
    """A schedule preference. Its code is unique within a tenant."""

    code: str
    title: str
    sample_rate: float
    ends_at: int
    category: str
    updated_at: int
    contact_email: str
    archived: bool
    status: SchedulePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchedulePreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SchedulePreferenceStatus) -> bool:
        match self.status:
            case SchedulePreferenceStatus.CREATED:
                return next_ == SchedulePreferenceStatus.VALIDATED or next_ == SchedulePreferenceStatus.PUBLISHED
            case SchedulePreferenceStatus.VALIDATED:
                match next_:
                    case SchedulePreferenceStatus.PUBLISHED | SchedulePreferenceStatus.RETIRED:
                        return True
                return False
            case SchedulePreferenceStatus.PUBLISHED:
                match next_:
                    case SchedulePreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SchedulePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) * float(self.updated_at), 2)

    def copy(self) -> SchedulePreference:
        return SchedulePreference(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            ends_at=self.ends_at,
            category=self.category,
            updated_at=self.updated_at,
            contact_email=self.contact_email,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_schedule_preference(code: str, title: str) -> SchedulePreference:
    """Starts a schedule preference in status created."""
    return SchedulePreference(
        code=code,
        title=title,
        sample_rate=0.0,
        ends_at=0,
        category="",
        updated_at=0,
        contact_email="",
        archived=False,
        status=SchedulePreferenceStatus.CREATED,
    )


class SchedulePreferenceRule(Protocol):
    """A rule a schedule preference must pass. Check returns its problems, or none."""

    def check(self, item: SchedulePreference) -> list[str]: ...


@dataclass
class SchedulePreferenceCategoryLengthRule:
    max_length: int

    def check(self, item: SchedulePreference) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchedulePreferenceUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SchedulePreference) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchedulePreferenceEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SchedulePreference) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchedulePreferenceRequiredCategoryRule:
    message: str

    def check(self, item: SchedulePreference) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class SchedulePreferenceTitleLengthRule:
    max_length: int

    def check(self, item: SchedulePreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchedulePreferenceArchivedGuardRule:
    limit: float

    def check(self, item: SchedulePreference) -> list[str]:
        if item.archived and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while archived"]
        return []


@dataclass
class SchedulePreferenceValidator:
    """Runs every rule of a schedule preference."""

    rules: list[SchedulePreferenceRule]

    def validate(self, item: SchedulePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchedulePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchedulePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_preference_validator() -> SchedulePreferenceValidator:
    return SchedulePreferenceValidator(
        rules=[SchedulePreferenceCategoryLengthRule(max_length=64), SchedulePreferenceUpdatedAtRangeRule(min=64, max=86400), SchedulePreferenceEndsAtRangeRule(min=16, max=64), SchedulePreferenceRequiredCategoryRule(message="schedule preference needs a value"), SchedulePreferenceTitleLengthRule(max_length=86400), SchedulePreferenceArchivedGuardRule(limit=7.1)],
    )


class SchedulePreferenceStore(Protocol):
    """Keeps schedule preferences by code."""

    def find(self, code: str) -> SchedulePreference | None: ...

    def save(self, item: SchedulePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchedulePreference]: ...


@dataclass
class MemorySchedulePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchedulePreference]
    order: list[str]

    def find(self, code: str) -> SchedulePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchedulePreference) -> None:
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

    def list(self) -> list[SchedulePreference]:
        out: list[SchedulePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_preference_store() -> SchedulePreferenceStore:
    return MemorySchedulePreferenceStore(items={}, order=[])


@dataclass
class CachedSchedulePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchedulePreferenceStore
    entries: dict[str, SchedulePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchedulePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchedulePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchedulePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchedulePreference]:
        return self.inner.list()


def new_cached_schedule_preference_store(
    inner: MemorySchedulePreferenceStore,
    ttl: int,
    clock: Clock,
) -> SchedulePreferenceStore:
    return CachedSchedulePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SchedulePreferenceQuery:
    """Selects schedule preferences. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchedulePreference) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchedulePreference]) -> list[SchedulePreference]:
        matched: list[SchedulePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_preferences(
    store: SchedulePreferenceStore,
    query: SchedulePreferenceQuery,
) -> list[SchedulePreference]:
    return query.apply(store.list())


class SchedulePreferenceAdjuster(Protocol):
    """One step of the schedule preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchedulePreference, value: float) -> float: ...


@dataclass
class FlaggedSchedulePreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchedulePreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSchedulePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchedulePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchedulePreferenceUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: SchedulePreference, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class SchedulePreferenceEngine:
    """Runs the schedule preference steps in order and keeps a trace of each."""

    steps: list[SchedulePreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchedulePreference) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchedulePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schedule_preference_engine(flags: Registry) -> SchedulePreferenceEngine:
    return SchedulePreferenceEngine(
        steps=[FlaggedSchedulePreferenceAdjuster(flags=flags, flag="schedule-preference-strict", percent=4.8), PercentSchedulePreferenceAdjuster(percent=14.0), SchedulePreferenceUpdatedAtOffsetAdjuster(weight=1.36)],
        trace=[],
        floor=4.4,
        ceiling=50457.7,
    )


def classify_schedule_preference(score: float) -> str:
    """Names the band a schedule preference score falls in."""
    if score < 26.6:
        return "watch"
    if score < 84.5:
        return "low"
    return "critical"


def probe_schedule_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def schedule_preference_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_schedule_preference_code(code: str) -> str:
    """Puts a schedule preference code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"
