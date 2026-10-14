"""Consumer lag preferences: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagPreferenceStatus(StrEnum):
    """Where a consumer lag preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConsumerLagPreference:
    """The record of a consumer lag preference and its current status."""

    code: str
    title: str
    capacity: int
    accuracy: float
    priority: int
    status: ConsumerLagPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagPreferenceStatus) -> bool:
        match self.status:
            case ConsumerLagPreferenceStatus.NEW:
                return next_ == ConsumerLagPreferenceStatus.FAILED
            case ConsumerLagPreferenceStatus.QUEUED:
                return next_ == ConsumerLagPreferenceStatus.DONE
            case ConsumerLagPreferenceStatus.RUNNING:
                match next_:
                    case ConsumerLagPreferenceStatus.DONE | ConsumerLagPreferenceStatus.FAILED:
                        return True
                return False
            case ConsumerLagPreferenceStatus.DONE:
                return next_ == ConsumerLagPreferenceStatus.FAILED
        return False

    def move_to(self, next_: ConsumerLagPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(self.accuracy - float(self.capacity), 2)

    def copy(self) -> ConsumerLagPreference:
        return ConsumerLagPreference(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            accuracy=self.accuracy,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_preference(code: str, title: str) -> ConsumerLagPreference:
    """Starts a consumer lag preference in status new."""
    return ConsumerLagPreference(
        code=code,
        title=title,
        capacity=0,
        accuracy=0.0,
        priority=0,
        status=ConsumerLagPreferenceStatus.NEW,
    )


class ConsumerLagPreferenceRule(Protocol):
    """A rule a consumer lag preference must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagPreference) -> list[str]: ...


@dataclass
class ConsumerLagPreferenceRequiredTitleRule:
    message: str

    def check(self, item: ConsumerLagPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagPreferenceAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ConsumerLagPreference) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsumerLagPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ConsumerLagPreferenceValidator:
    """Runs every rule of a consumer lag preference."""

    rules: list[ConsumerLagPreferenceRule]

    def validate(self, item: ConsumerLagPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_preference_validator() -> ConsumerLagPreferenceValidator:
    return ConsumerLagPreferenceValidator(
        rules=[ConsumerLagPreferenceRequiredTitleRule(message="consumer lag preference needs an entry"), ConsumerLagPreferenceTitleLengthRule(max_length=3600), ConsumerLagPreferenceCodeLengthRule(max_length=120), ConsumerLagPreferenceAccuracyRangeRule(min=5.4, max=573.2), ConsumerLagPreferenceAllowedCodeRule(allowed=[])],
    )


class ConsumerLagPreferenceStore(Protocol):
    """Keeps consumer lag preferences by code."""

    def find(self, code: str) -> ConsumerLagPreference | None: ...

    def save(self, item: ConsumerLagPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagPreference]: ...


@dataclass
class MemoryConsumerLagPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagPreference]
    order: list[str]

    def find(self, code: str) -> ConsumerLagPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagPreference) -> None:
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

    def list(self) -> list[ConsumerLagPreference]:
        out: list[ConsumerLagPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_preference_store() -> ConsumerLagPreferenceStore:
    return MemoryConsumerLagPreferenceStore(items={}, order=[])


@dataclass
class CachedConsumerLagPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagPreferenceStore
    entries: dict[str, ConsumerLagPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagPreference]:
        return self.inner.list()


def new_cached_consumer_lag_preference_store(
    inner: MemoryConsumerLagPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagPreferenceStore:
    return CachedConsumerLagPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagPreferenceQuery:
    """Selects consumer lag preferences. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagPreference]) -> list[ConsumerLagPreference]:
        matched: list[ConsumerLagPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_preferences(
    store: ConsumerLagPreferenceStore,
    query: ConsumerLagPreferenceQuery,
) -> list[ConsumerLagPreference]:
    return query.apply(store.list())


@dataclass
class ConsumerLagPreferenceView:
    """How screens and exports show a consumer lag preference."""

    code: str
    title: str
    capacity: str
    accuracy: str
    priority: str
    status_label: str


def to_consumer_lag_preference_view(item: ConsumerLagPreference) -> ConsumerLagPreferenceView:
    return ConsumerLagPreferenceView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 64),
        capacity=str(item.capacity),
        accuracy=format(item.accuracy, ".2f"),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_preference_views(items: list[ConsumerLagPreference]) -> list[ConsumerLagPreferenceView]:
    views: list[ConsumerLagPreferenceView] = []
    for item in items:
        views.append(to_consumer_lag_preference_view(item))
    return views


def sum_consumer_lag_preference_view(view: ConsumerLagPreferenceView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_accuracy = float(view.accuracy)
    parsed_priority = int(view.priority)
    return float(parsed_capacity) + parsed_accuracy + float(parsed_priority)


@dataclass
class ConsumerLagPreferenceReport:
    """Totals of consumer lag preferences by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_consumer_lag_preference_report(
    title: str,
    items: list[ConsumerLagPreference],
    clock: Clock,
) -> ConsumerLagPreferenceReport:
    groups: dict[str, list[ConsumerLagPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ConsumerLagPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consumer_lag_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def consumer_lag_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
