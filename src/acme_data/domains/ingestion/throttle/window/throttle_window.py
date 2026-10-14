"""Throttle windows: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleWindowStatus(StrEnum):
    """Where a throttle window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ThrottleWindow:
    """One throttle window, with what the planners need to act on it."""

    code: str
    title: str
    column: str
    sequence: int
    created_at: int
    revision: int
    timezone: str
    owner_team: str
    amount: float
    threshold: float
    score: float
    status: ThrottleWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ThrottleWindowStatus) -> bool:
        match self.status:
            case ThrottleWindowStatus.REQUESTED:
                match next_:
                    case ThrottleWindowStatus.GRANTED | ThrottleWindowStatus.REVOKED:
                        return True
                return False
            case ThrottleWindowStatus.GRANTED:
                return next_ == ThrottleWindowStatus.EXPIRED
            case ThrottleWindowStatus.REVOKED:
                return next_ == ThrottleWindowStatus.EXPIRED
        return False

    def move_to(self, next_: ThrottleWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(self.amount * self.score, 2)

    def copy(self) -> ThrottleWindow:
        return ThrottleWindow(
            code=self.code,
            title=self.title,
            column=self.column,
            sequence=self.sequence,
            created_at=self.created_at,
            revision=self.revision,
            timezone=self.timezone,
            owner_team=self.owner_team,
            amount=self.amount,
            threshold=self.threshold,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_throttle_window(code: str, title: str) -> ThrottleWindow:
    """Starts a throttle window in status requested."""
    return ThrottleWindow(
        code=code,
        title=title,
        column="",
        sequence=0,
        created_at=0,
        revision=0,
        timezone="",
        owner_team="",
        amount=0.0,
        threshold=0.0,
        score=0.0,
        status=ThrottleWindowStatus.REQUESTED,
    )


class ThrottleWindowRule(Protocol):
    """A rule a throttle window must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleWindow) -> list[str]: ...


@dataclass
class ThrottleWindowCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleWindow) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ThrottleWindowAmountRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleWindow) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleWindowRequiredTitleRule:
    message: str

    def check(self, item: ThrottleWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleWindowRequiredColumnRule:
    message: str

    def check(self, item: ThrottleWindow) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleWindowColumnLengthRule:
    max_length: int

    def check(self, item: ThrottleWindow) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleWindowCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleWindowValidator:
    """Runs every rule of a throttle window."""

    rules: list[ThrottleWindowRule]

    def validate(self, item: ThrottleWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_window_validator() -> ThrottleWindowValidator:
    return ThrottleWindowValidator(
        rules=[ThrottleWindowCreatedAtRangeRule(min=16, max=32), ThrottleWindowAmountRangeRule(min=0.4, max=4459.4), ThrottleWindowRequiredTitleRule(message="throttle window needs a value"), ThrottleWindowRequiredColumnRule(message="throttle window needs this field"), ThrottleWindowColumnLengthRule(max_length=86400), ThrottleWindowCodeLengthRule(max_length=255)],
    )


class ThrottleWindowStore(Protocol):
    """Keeps throttle windows by code."""

    def find(self, code: str) -> ThrottleWindow | None: ...

    def save(self, item: ThrottleWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleWindow]: ...


@dataclass
class MemoryThrottleWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleWindow]
    order: list[str]

    def find(self, code: str) -> ThrottleWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleWindow) -> None:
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

    def list(self) -> list[ThrottleWindow]:
        out: list[ThrottleWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_window_store() -> ThrottleWindowStore:
    return MemoryThrottleWindowStore(items={}, order=[])


@dataclass
class CachedThrottleWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleWindowStore
    entries: dict[str, ThrottleWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleWindow]:
        return self.inner.list()


def new_cached_throttle_window_store(
    inner: MemoryThrottleWindowStore,
    ttl: int,
    clock: Clock,
) -> ThrottleWindowStore:
    return CachedThrottleWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleWindowQuery:
    """Selects throttle windows. Empty fields match all."""

    owner_team: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleWindow) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleWindow]) -> list[ThrottleWindow]:
        matched: list[ThrottleWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_windows(store: ThrottleWindowStore, query: ThrottleWindowQuery) -> list[ThrottleWindow]:
    return query.apply(store.list())


@dataclass
class ThrottleWindowView:
    """How screens and exports show a throttle window."""

    code_text: str
    title: str
    column: str
    sequence_text: str
    created_at: str
    revision: str
    timezone: str
    owner_team_text: str
    amount: str
    threshold_text: str
    score_text: str
    status_label: str


def to_throttle_window_view(item: ThrottleWindow) -> ThrottleWindowView:
    return ThrottleWindowView(
        code_text=item.code,
        title=item.title,
        column=item.column,
        sequence_text=str(item.sequence),
        created_at=str(item.created_at),
        revision=str(item.revision),
        timezone=item.timezone,
        owner_team_text=item.owner_team,
        amount=format(item.amount, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_window_views(items: list[ThrottleWindow]) -> list[ThrottleWindowView]:
    views: list[ThrottleWindowView] = []
    for item in items:
        views.append(to_throttle_window_view(item))
    return views


def sum_throttle_window_view(view: ThrottleWindowView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_created_at = int(view.created_at)
    parsed_revision = int(view.revision)
    return float(parsed_sequence) + float(parsed_created_at) + float(parsed_revision)


def throttle_window_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def throttle_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_throttle_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
