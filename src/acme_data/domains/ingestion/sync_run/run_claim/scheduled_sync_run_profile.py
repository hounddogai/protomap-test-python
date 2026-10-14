"""Scheduled sync run profiles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledSyncRunProfileStatus(StrEnum):
    """Where a scheduled sync run profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledSyncRunProfile:
    """A scheduled sync run profile. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    weight: float
    row_count: int
    locale: str
    phone: str
    archived: bool
    tags: list[str]
    contact_email: str
    amount: float
    status: ScheduledSyncRunProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSyncRunProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSyncRunProfileStatus) -> bool:
        match self.status:
            case ScheduledSyncRunProfileStatus.NEW:
                return next_ == ScheduledSyncRunProfileStatus.QUEUED or next_ == ScheduledSyncRunProfileStatus.RUNNING
            case ScheduledSyncRunProfileStatus.QUEUED:
                match next_:
                    case ScheduledSyncRunProfileStatus.RUNNING:
                        return True
                return False
            case ScheduledSyncRunProfileStatus.RUNNING:
                return next_ == ScheduledSyncRunProfileStatus.DONE
            case ScheduledSyncRunProfileStatus.DONE:
                match next_:
                    case ScheduledSyncRunProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledSyncRunProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled sync run profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.attempts) * self.weight, 2)

    def copy(self) -> ScheduledSyncRunProfile:
        return ScheduledSyncRunProfile(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            weight=self.weight,
            row_count=self.row_count,
            locale=self.locale,
            phone=self.phone,
            archived=self.archived,
            tags=self.tags,
            contact_email=self.contact_email,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_sync_run_profile(code: str, title: str) -> ScheduledSyncRunProfile:
    """Starts a scheduled sync run profile in status new."""
    return ScheduledSyncRunProfile(
        code=code,
        title=title,
        attempts=0,
        weight=0.0,
        row_count=0,
        locale="",
        phone="",
        archived=False,
        tags=[],
        contact_email="",
        amount=0.0,
        status=ScheduledSyncRunProfileStatus.NEW,
    )


class ScheduledSyncRunProfileRule(Protocol):
    """A rule a scheduled sync run profile must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSyncRunProfile) -> list[str]: ...


@dataclass
class ScheduledSyncRunProfileTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ScheduledSyncRunProfile) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ScheduledSyncRunProfileAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledSyncRunProfile) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSyncRunProfileRequiredPhoneRule:
    message: str

    def check(self, item: ScheduledSyncRunProfile) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSyncRunProfileAmountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledSyncRunProfile) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledSyncRunProfilePhoneLengthRule:
    max_length: int

    def check(self, item: ScheduledSyncRunProfile) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSyncRunProfileValidator:
    """Runs every rule of a scheduled sync run profile."""

    rules: list[ScheduledSyncRunProfileRule]

    def validate(self, item: ScheduledSyncRunProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSyncRunProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSyncRunProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_sync_run_profile_validator() -> ScheduledSyncRunProfileValidator:
    return ScheduledSyncRunProfileValidator(
        rules=[ScheduledSyncRunProfileTagsLimitRule(max_count=3600, banned=["fallback", "regional"]), ScheduledSyncRunProfileAttemptsRangeRule(min=64, max=120), ScheduledSyncRunProfileRequiredPhoneRule(message="scheduled sync run profile needs a value"), ScheduledSyncRunProfileAmountRangeRule(min=3.2, max=4202.1), ScheduledSyncRunProfilePhoneLengthRule(max_length=120)],
    )


class ScheduledSyncRunProfileStore(Protocol):
    """Keeps scheduled sync run profiles by code."""

    def find(self, code: str) -> ScheduledSyncRunProfile | None: ...

    def save(self, item: ScheduledSyncRunProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSyncRunProfile]: ...


@dataclass
class MemoryScheduledSyncRunProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSyncRunProfile]
    order: list[str]

    def find(self, code: str) -> ScheduledSyncRunProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSyncRunProfile) -> None:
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

    def list(self) -> list[ScheduledSyncRunProfile]:
        out: list[ScheduledSyncRunProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_sync_run_profile_store() -> ScheduledSyncRunProfileStore:
    return MemoryScheduledSyncRunProfileStore(items={}, order=[])


@dataclass
class CachedScheduledSyncRunProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSyncRunProfileStore
    entries: dict[str, ScheduledSyncRunProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSyncRunProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSyncRunProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSyncRunProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSyncRunProfile]:
        return self.inner.list()


def new_cached_scheduled_sync_run_profile_store(
    inner: MemoryScheduledSyncRunProfileStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSyncRunProfileStore:
    return CachedScheduledSyncRunProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSyncRunProfileQuery:
    """Selects scheduled sync run profiles. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSyncRunProfile) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSyncRunProfile]) -> list[ScheduledSyncRunProfile]:
        matched: list[ScheduledSyncRunProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_sync_run_profiles(
    store: ScheduledSyncRunProfileStore,
    query: ScheduledSyncRunProfileQuery,
) -> list[ScheduledSyncRunProfile]:
    return query.apply(store.list())


class ScheduledSyncRunProfileAdjuster(Protocol):
    """One step of the scheduled sync run profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSyncRunProfile, value: float) -> float: ...


@dataclass
class MinimumScheduledSyncRunProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSyncRunProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingScheduledSyncRunProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSyncRunProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledSyncRunProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledSyncRunProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleScheduledSyncRunProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ScheduledSyncRunProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledSyncRunProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledSyncRunProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledSyncRunProfileEngine:
    """Runs the scheduled sync run profile steps in order and keeps a trace of each."""

    steps: list[ScheduledSyncRunProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledSyncRunProfile) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ScheduledSyncRunProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_sync_run_profile_engine() -> ScheduledSyncRunProfileEngine:
    return ScheduledSyncRunProfileEngine(
        steps=[MinimumScheduledSyncRunProfileAdjuster(minimum=1.5), RoundingScheduledSyncRunProfileAdjuster(step=1.0), TieredScheduledSyncRunProfileAdjuster(bounds=[2257.0, 3619.0], rates=[0.92, 0.83]), LocaleScheduledSyncRunProfileAdjuster(factors={"central": 0.99, "online": 1.24}), PercentScheduledSyncRunProfileAdjuster(percent=5.4)],
        trace=[],
        floor=4.8,
        ceiling=39817.0,
    )


@dataclass
class ScheduledSyncRunProfileView:
    """How screens and exports show a scheduled sync run profile."""

    code_text: str
    title_text: str
    attempts_text: str
    weight: str
    row_count_text: str
    locale_text: str
    phone_text: str
    archived: str
    contact_email_text: str
    amount: str
    status_label: str


def to_scheduled_sync_run_profile_view(item: ScheduledSyncRunProfile) -> ScheduledSyncRunProfileView:
    return ScheduledSyncRunProfileView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        attempts_text=str(item.attempts),
        weight=format(item.weight, ".2f"),
        row_count_text=str(item.row_count),
        locale_text=item.locale,
        phone_text=truncate(item.phone, 40),
        archived=f"{item.archived}",
        contact_email_text=item.contact_email,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_sync_run_profile_views(items: list[ScheduledSyncRunProfile]) -> list[ScheduledSyncRunProfileView]:
    views: list[ScheduledSyncRunProfileView] = []
    for item in items:
        views.append(to_scheduled_sync_run_profile_view(item))
    return views


def sum_scheduled_sync_run_profile_view(view: ScheduledSyncRunProfileView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_weight = float(view.weight)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_attempts) + parsed_weight + float(parsed_row_count)


@dataclass
class ScheduledSyncRunProfileCoordinator:
    """Moves scheduled sync run profiles through their life cycle and keeps a journal of what it did."""

    store: ScheduledSyncRunProfileStore
    validator: ScheduledSyncRunProfileValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledSyncRunProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled sync run profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSyncRunProfileStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled sync run profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSyncRunProfileStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled sync run profile {code} not found")
        result = self.engine.run(item)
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


def new_scheduled_sync_run_profile_coordinator(
    store: ScheduledSyncRunProfileStore,
    clock: Clock,
) -> ScheduledSyncRunProfileCoordinator:
    return ScheduledSyncRunProfileCoordinator(
        store=store,
        validator=default_scheduled_sync_run_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_sync_run_profile_engine(),
    )


def scheduled_sync_run_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def scheduled_sync_run_profile_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
