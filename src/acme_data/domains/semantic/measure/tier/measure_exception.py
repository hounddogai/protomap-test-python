"""Measure exceptions: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class MeasureExceptionStatus(StrEnum):
    """Where a measure exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MeasureException:
    """One measure exception, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    duration_minutes: int
    owner_team: str
    contact_email: str
    unit: str
    score: float
    grace_days: int
    retries: int
    external_ref: str
    status: MeasureExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MeasureExceptionStatus) -> bool:
        match self.status:
            case MeasureExceptionStatus.PLANNED:
                match next_:
                    case MeasureExceptionStatus.COMPLETED:
                        return True
                return False
            case MeasureExceptionStatus.SCHEDULED:
                return next_ == MeasureExceptionStatus.IN_PROGRESS
            case MeasureExceptionStatus.IN_PROGRESS:
                match next_:
                    case MeasureExceptionStatus.COMPLETED | MeasureExceptionStatus.CANCELLED:
                        return True
                return False
            case MeasureExceptionStatus.COMPLETED:
                return next_ == MeasureExceptionStatus.CANCELLED
        return False

    def move_to(self, next_: MeasureExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'measure exception'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.grace_days) - self.score, 2)

    def copy(self) -> MeasureException:
        return MeasureException(
            code=self.code,
            label=self.label,
            channel=self.channel,
            duration_minutes=self.duration_minutes,
            owner_team=self.owner_team,
            contact_email=self.contact_email,
            unit=self.unit,
            score=self.score,
            grace_days=self.grace_days,
            retries=self.retries,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_measure_exception(code: str, label: str) -> MeasureException:
    """Starts a measure exception in status planned."""
    return MeasureException(
        code=code,
        label=label,
        channel="",
        duration_minutes=0,
        owner_team="",
        contact_email="",
        unit="",
        score=0.0,
        grace_days=0,
        retries=0,
        external_ref="",
        status=MeasureExceptionStatus.PLANNED,
    )


class MeasureExceptionRule(Protocol):
    """A rule a measure exception must pass. Check returns its problems, or none."""

    def check(self, item: MeasureException) -> list[str]: ...


@dataclass
class MeasureExceptionGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: MeasureException) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureExceptionRetriesRangeRule:
    min: int
    max: int

    def check(self, item: MeasureException) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureExceptionAllowedChannelRule:
    allowed: list[str]

    def check(self, item: MeasureException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is not allowed"]
        return []


@dataclass
class MeasureExceptionCodePrefixRule:
    prefix: str

    def check(self, item: MeasureException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureExceptionDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: MeasureException) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class MeasureExceptionScoreRangeRule:
    min: float
    max: float

    def check(self, item: MeasureException) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class MeasureExceptionValidator:
    """Runs every rule of a measure exception."""

    rules: list[MeasureExceptionRule]

    def validate(self, item: MeasureException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_exception_validator() -> MeasureExceptionValidator:
    return MeasureExceptionValidator(
        rules=[MeasureExceptionGraceDaysRangeRule(min=64, max=3600), MeasureExceptionRetriesRangeRule(min=120, max=1000), MeasureExceptionAllowedChannelRule(allowed=["seasonal", "batched", "scheduled"]), MeasureExceptionCodePrefixRule(prefix="OPS"), MeasureExceptionDurationMinutesRangeRule(min=64, max=64), MeasureExceptionScoreRangeRule(min=9.7, max=1481.1)],
    )


class MeasureExceptionStore(Protocol):
    """Keeps measure exceptions by code."""

    def find(self, code: str) -> MeasureException | None: ...

    def save(self, item: MeasureException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureException]: ...


@dataclass
class MemoryMeasureExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureException]
    order: list[str]

    def find(self, code: str) -> MeasureException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureException) -> None:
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

    def list(self) -> list[MeasureException]:
        out: list[MeasureException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_exception_store() -> MeasureExceptionStore:
    return MemoryMeasureExceptionStore(items={}, order=[])


@dataclass
class CachedMeasureExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureExceptionStore
    entries: dict[str, MeasureException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureException]:
        return self.inner.list()


def new_cached_measure_exception_store(
    inner: MemoryMeasureExceptionStore,
    ttl: int,
    clock: Clock,
) -> MeasureExceptionStore:
    return CachedMeasureExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureExceptionQuery:
    """Selects measure exceptions. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureException]) -> list[MeasureException]:
        matched: list[MeasureException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_exceptions(store: MeasureExceptionStore, query: MeasureExceptionQuery) -> list[MeasureException]:
    return query.apply(store.list())


@dataclass
class MeasureExceptionView:
    """How screens and exports show a measure exception."""

    code_text: str
    label_text: str
    channel_text: str
    duration_minutes: str
    owner_team: str
    contact_email: str
    unit: str
    score: str
    grace_days: str
    retries_text: str
    external_ref: str
    status_label: str


def to_measure_exception_view(item: MeasureException) -> MeasureExceptionView:
    return MeasureExceptionView(
        code_text=truncate(item.code, 80),
        label_text=item.label,
        channel_text=truncate(item.channel, 120),
        duration_minutes=str(item.duration_minutes),
        owner_team=truncate(item.owner_team, 120),
        contact_email=item.contact_email,
        unit=item.unit,
        score=format(item.score, ".2f"),
        grace_days=str(item.grace_days),
        retries_text=str(item.retries),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_measure_exception_views(items: list[MeasureException]) -> list[MeasureExceptionView]:
    views: list[MeasureExceptionView] = []
    for item in items:
        views.append(to_measure_exception_view(item))
    return views


def sum_measure_exception_view(view: MeasureExceptionView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_score = float(view.score)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_duration_minutes) + parsed_score + float(parsed_grace_days)


@dataclass
class MeasureExceptionDesk:
    """Moves measure exceptions through their life cycle and keeps a journal of what it did."""

    store: MeasureExceptionStore
    validator: MeasureExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_measure_exception_desk(store: MeasureExceptionStore, clock: Clock) -> MeasureExceptionDesk:
    return MeasureExceptionDesk(
        store=store,
        validator=default_measure_exception_validator(),
        clock=clock,
        journal=[],
    )


def measure_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62630.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62630.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_measure_exception(score: float) -> str:
    """Names the band a measure exception score falls in."""
    if score < 44.1:
        return "low"
    if score < 53.2:
        return "minimal"
    if score < 85.9:
        return "ok"
    if score < 86.7:
        return "high"
    return "elevated"


def measure_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_measure_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
