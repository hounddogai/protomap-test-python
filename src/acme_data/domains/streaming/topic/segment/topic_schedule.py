"""Topic schedules: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TopicScheduleStatus(StrEnum):
    """Where a topic schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TopicSchedule:
    """One topic schedule, with what the planners need to act on it."""

    code: str
    title: str
    maximum: float
    owner_id: str
    pinned: bool
    grace_days: int
    expires_at: int
    status: TopicScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TopicScheduleStatus) -> bool:
        match self.status:
            case TopicScheduleStatus.OPEN:
                match next_:
                    case TopicScheduleStatus.IN_REVIEW | TopicScheduleStatus.REOPENED:
                        return True
                return False
            case TopicScheduleStatus.IN_REVIEW:
                return next_ == TopicScheduleStatus.REOPENED
            case TopicScheduleStatus.RESOLVED:
                match next_:
                    case TopicScheduleStatus.REOPENED | TopicScheduleStatus.ARCHIVED:
                        return True
                return False
            case TopicScheduleStatus.REOPENED:
                match next_:
                    case TopicScheduleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) - self.maximum, 2)

    def copy(self) -> TopicSchedule:
        return TopicSchedule(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            owner_id=self.owner_id,
            pinned=self.pinned,
            grace_days=self.grace_days,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_topic_schedule(code: str, title: str) -> TopicSchedule:
    """Starts a topic schedule in status open."""
    return TopicSchedule(
        code=code,
        title=title,
        maximum=0.0,
        owner_id="",
        pinned=False,
        grace_days=0,
        expires_at=0,
        status=TopicScheduleStatus.OPEN,
    )


class TopicScheduleRule(Protocol):
    """A rule a topic schedule must pass. Check returns its problems, or none."""

    def check(self, item: TopicSchedule) -> list[str]: ...


@dataclass
class TopicScheduleOwnerIdLengthRule:
    max_length: int

    def check(self, item: TopicSchedule) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicScheduleExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TopicSchedule) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicScheduleRequiredTitleRule:
    message: str

    def check(self, item: TopicSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicScheduleRequiredCodeRule:
    message: str

    def check(self, item: TopicSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicScheduleCodePrefixRule:
    prefix: str

    def check(self, item: TopicSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TopicScheduleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: TopicSchedule) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class TopicScheduleValidator:
    """Runs every rule of a topic schedule."""

    rules: list[TopicScheduleRule]

    def validate(self, item: TopicSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_schedule_validator() -> TopicScheduleValidator:
    return TopicScheduleValidator(
        rules=[TopicScheduleOwnerIdLengthRule(max_length=16), TopicScheduleExpiresAtRangeRule(min=255, max=1000), TopicScheduleRequiredTitleRule(message="topic schedule needs a value"), TopicScheduleRequiredCodeRule(message="topic schedule needs a value"), TopicScheduleCodePrefixRule(prefix="Q"), TopicScheduleGraceDaysRangeRule(min=80, max=86400)],
    )


class TopicScheduleStore(Protocol):
    """Keeps topic schedules by code."""

    def find(self, code: str) -> TopicSchedule | None: ...

    def save(self, item: TopicSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicSchedule]: ...


@dataclass
class MemoryTopicScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicSchedule]
    order: list[str]

    def find(self, code: str) -> TopicSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicSchedule) -> None:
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

    def list(self) -> list[TopicSchedule]:
        out: list[TopicSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_schedule_store() -> TopicScheduleStore:
    return MemoryTopicScheduleStore(items={}, order=[])


@dataclass
class CachedTopicScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicScheduleStore
    entries: dict[str, TopicSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicSchedule]:
        return self.inner.list()


def new_cached_topic_schedule_store(inner: MemoryTopicScheduleStore, ttl: int, clock: Clock) -> TopicScheduleStore:
    return CachedTopicScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicScheduleQuery:
    """Selects topic schedules. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicSchedule]) -> list[TopicSchedule]:
        matched: list[TopicSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_schedules(store: TopicScheduleStore, query: TopicScheduleQuery) -> list[TopicSchedule]:
    return query.apply(store.list())


@dataclass
class TopicScheduleView:
    """How screens and exports show a topic schedule."""

    code_text: str
    title_text: str
    maximum_text: str
    owner_id: str
    pinned_text: str
    grace_days_text: str
    expires_at: str
    status_label: str


def to_topic_schedule_view(item: TopicSchedule) -> TopicScheduleView:
    return TopicScheduleView(
        code_text=item.code,
        title_text=item.title,
        maximum_text=format(item.maximum, ".2f"),
        owner_id=item.owner_id,
        pinned_text=f"{item.pinned}",
        grace_days_text=str(item.grace_days),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_topic_schedule_views(items: list[TopicSchedule]) -> list[TopicScheduleView]:
    views: list[TopicScheduleView] = []
    for item in items:
        views.append(to_topic_schedule_view(item))
    return views


def sum_topic_schedule_view(view: TopicScheduleView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_grace_days = int(view.grace_days_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_maximum + float(parsed_grace_days) + float(parsed_expires_at)


@dataclass
class TopicScheduleReport:
    """Totals of topic schedules by title."""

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


def build_topic_schedule_report(title: str, items: list[TopicSchedule], clock: Clock) -> TopicScheduleReport:
    groups: dict[str, list[TopicSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TopicSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return TopicScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def topic_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56577.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56577.0:
            break
        spent += amount
        accepted += 1
    return accepted


def topic_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def topic_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_topic_schedule_code(code: str) -> str:
    """Puts a topic schedule code in its canonical TS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TS-"):
        return clean
    return f"TS-{clean.replace(' ', '-')}"
