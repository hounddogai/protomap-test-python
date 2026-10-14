"""Fallback consent schedules: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackConsentScheduleStatus(StrEnum):
    """Where a fallback consent schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackConsentSchedule:
    """One fallback consent schedule, with what the planners need to act on it."""

    code: str
    title: str
    rate: float
    drift: float
    capacity: int
    country: str
    weight: float
    maximum: float
    ratio: float
    label: str
    timezone: str
    status: FallbackConsentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackConsentScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackConsentScheduleStatus) -> bool:
        match self.status:
            case FallbackConsentScheduleStatus.CREATED:
                return next_ == FallbackConsentScheduleStatus.RETIRED
            case FallbackConsentScheduleStatus.VALIDATED:
                return next_ == FallbackConsentScheduleStatus.PUBLISHED
            case FallbackConsentScheduleStatus.PUBLISHED:
                return next_ == FallbackConsentScheduleStatus.RETIRED
        return False

    def move_to(self, next_: FallbackConsentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback consent schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(self.weight + self.ratio, 2)

    def copy(self) -> FallbackConsentSchedule:
        return FallbackConsentSchedule(
            code=self.code,
            title=self.title,
            rate=self.rate,
            drift=self.drift,
            capacity=self.capacity,
            country=self.country,
            weight=self.weight,
            maximum=self.maximum,
            ratio=self.ratio,
            label=self.label,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_fallback_consent_schedule(code: str, title: str) -> FallbackConsentSchedule:
    """Starts a fallback consent schedule in status created."""
    return FallbackConsentSchedule(
        code=code,
        title=title,
        rate=0.0,
        drift=0.0,
        capacity=0,
        country="",
        weight=0.0,
        maximum=0.0,
        ratio=0.0,
        label="",
        timezone="",
        status=FallbackConsentScheduleStatus.CREATED,
    )


class FallbackConsentScheduleRule(Protocol):
    """A rule a fallback consent schedule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackConsentSchedule) -> list[str]: ...


@dataclass
class FallbackConsentScheduleRequiredTitleRule:
    message: str

    def check(self, item: FallbackConsentSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsentScheduleCodeLengthRule:
    max_length: int

    def check(self, item: FallbackConsentSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConsentScheduleLabelLengthRule:
    max_length: int

    def check(self, item: FallbackConsentSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConsentScheduleRequiredCountryRule:
    message: str

    def check(self, item: FallbackConsentSchedule) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsentScheduleCodePrefixRule:
    prefix: str

    def check(self, item: FallbackConsentSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackConsentScheduleValidator:
    """Runs every rule of a fallback consent schedule."""

    rules: list[FallbackConsentScheduleRule]

    def validate(self, item: FallbackConsentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackConsentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackConsentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_consent_schedule_validator() -> FallbackConsentScheduleValidator:
    return FallbackConsentScheduleValidator(
        rules=[FallbackConsentScheduleRequiredTitleRule(message="fallback consent schedule needs a value"), FallbackConsentScheduleCodeLengthRule(max_length=32), FallbackConsentScheduleLabelLengthRule(max_length=1000), FallbackConsentScheduleRequiredCountryRule(message="fallback consent schedule needs a value"), FallbackConsentScheduleCodePrefixRule(prefix="ACM")],
    )


class FallbackConsentScheduleStore(Protocol):
    """Keeps fallback consent schedules by code."""

    def find(self, code: str) -> FallbackConsentSchedule | None: ...

    def save(self, item: FallbackConsentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackConsentSchedule]: ...


@dataclass
class MemoryFallbackConsentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackConsentSchedule]
    order: list[str]

    def find(self, code: str) -> FallbackConsentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackConsentSchedule) -> None:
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

    def list(self) -> list[FallbackConsentSchedule]:
        out: list[FallbackConsentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_consent_schedule_store() -> FallbackConsentScheduleStore:
    return MemoryFallbackConsentScheduleStore(items={}, order=[])


@dataclass
class CachedFallbackConsentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackConsentScheduleStore
    entries: dict[str, FallbackConsentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackConsentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackConsentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackConsentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackConsentSchedule]:
        return self.inner.list()


def new_cached_fallback_consent_schedule_store(
    inner: MemoryFallbackConsentScheduleStore,
    ttl: int,
    clock: Clock,
) -> FallbackConsentScheduleStore:
    return CachedFallbackConsentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackConsentScheduleQuery:
    """Selects fallback consent schedules. Empty fields match all."""

    country: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackConsentSchedule) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackConsentSchedule]) -> list[FallbackConsentSchedule]:
        matched: list[FallbackConsentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_consent_schedules(
    store: FallbackConsentScheduleStore,
    query: FallbackConsentScheduleQuery,
) -> list[FallbackConsentSchedule]:
    return query.apply(store.list())


def normalize_fallback_consent_schedule_code(code: str) -> str:
    """Puts a fallback consent schedule code in its canonical FCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCS-"):
        return clean
    return f"FCS-{clean.replace(' ', '-')}"


def fallback_consent_schedule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def fallback_consent_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38318.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38318.0:
            break
        spent += amount
        accepted += 1
    return accepted
