"""Seasonal cursor windows: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalCursorWindowStatus(StrEnum):
    """Where a seasonal cursor window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalCursorWindow:
    """One seasonal cursor window, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    duration_minutes: int
    summary: str
    description: str
    status: SeasonalCursorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCursorWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCursorWindowStatus) -> bool:
        match self.status:
            case SeasonalCursorWindowStatus.IDLE:
                return next_ == SeasonalCursorWindowStatus.DRAINING
            case SeasonalCursorWindowStatus.WARMING:
                match next_:
                    case SeasonalCursorWindowStatus.READY | SeasonalCursorWindowStatus.DRAINING:
                        return True
                return False
            case SeasonalCursorWindowStatus.READY:
                return next_ == SeasonalCursorWindowStatus.DRAINING or next_ == SeasonalCursorWindowStatus.STOPPED
            case SeasonalCursorWindowStatus.DRAINING:
                match next_:
                    case SeasonalCursorWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalCursorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cursor window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal cursor window'} {self.code}"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> SeasonalCursorWindow:
        return SeasonalCursorWindow(
            code=self.code,
            title=self.title,
            locale=self.locale,
            duration_minutes=self.duration_minutes,
            summary=self.summary,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_cursor_window(code: str, title: str) -> SeasonalCursorWindow:
    """Starts a seasonal cursor window in status idle."""
    return SeasonalCursorWindow(
        code=code,
        title=title,
        locale="",
        duration_minutes=0,
        summary="",
        description="",
        status=SeasonalCursorWindowStatus.IDLE,
    )


class SeasonalCursorWindowRule(Protocol):
    """A rule a seasonal cursor window must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCursorWindow) -> list[str]: ...


@dataclass
class SeasonalCursorWindowSummaryLengthRule:
    max_length: int

    def check(self, item: SeasonalCursorWindow) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCursorWindowRequiredTitleRule:
    message: str

    def check(self, item: SeasonalCursorWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCursorWindowRequiredLocaleRule:
    message: str

    def check(self, item: SeasonalCursorWindow) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCursorWindowDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalCursorWindow) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalCursorWindowValidator:
    """Runs every rule of a seasonal cursor window."""

    rules: list[SeasonalCursorWindowRule]

    def validate(self, item: SeasonalCursorWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalCursorWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCursorWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cursor_window_validator() -> SeasonalCursorWindowValidator:
    return SeasonalCursorWindowValidator(
        rules=[SeasonalCursorWindowSummaryLengthRule(max_length=1000), SeasonalCursorWindowRequiredTitleRule(message="seasonal cursor window needs an entry"), SeasonalCursorWindowRequiredLocaleRule(message="seasonal cursor window needs this field"), SeasonalCursorWindowDurationMinutesRangeRule(min=32, max=255)],
    )


class SeasonalCursorWindowStore(Protocol):
    """Keeps seasonal cursor windows by code."""

    def find(self, code: str) -> SeasonalCursorWindow | None: ...

    def save(self, item: SeasonalCursorWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCursorWindow]: ...


@dataclass
class MemorySeasonalCursorWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCursorWindow]
    order: list[str]

    def find(self, code: str) -> SeasonalCursorWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCursorWindow) -> None:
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

    def list(self) -> list[SeasonalCursorWindow]:
        out: list[SeasonalCursorWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cursor_window_store() -> SeasonalCursorWindowStore:
    return MemorySeasonalCursorWindowStore(items={}, order=[])


@dataclass
class CachedSeasonalCursorWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCursorWindowStore
    entries: dict[str, SeasonalCursorWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCursorWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCursorWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCursorWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCursorWindow]:
        return self.inner.list()


def new_cached_seasonal_cursor_window_store(
    inner: MemorySeasonalCursorWindowStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCursorWindowStore:
    return CachedSeasonalCursorWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCursorWindowQuery:
    """Selects seasonal cursor windows. Empty fields match all."""

    locale: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCursorWindow) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCursorWindow]) -> list[SeasonalCursorWindow]:
        matched: list[SeasonalCursorWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cursor_windows(
    store: SeasonalCursorWindowStore,
    query: SeasonalCursorWindowQuery,
) -> list[SeasonalCursorWindow]:
    return query.apply(store.list())


@dataclass
class SeasonalCursorWindowDesk:
    """Moves seasonal cursor windows through their life cycle and keeps a journal of what it did."""

    store: SeasonalCursorWindowStore
    validator: SeasonalCursorWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cursor window {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalCursorWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cursor window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalCursorWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_seasonal_cursor_window_desk(store: SeasonalCursorWindowStore, clock: Clock) -> SeasonalCursorWindowDesk:
    return SeasonalCursorWindowDesk(
        store=store,
        validator=default_seasonal_cursor_window_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_cursor_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4233.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4233.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_cursor_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-cursor-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_cursor_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
