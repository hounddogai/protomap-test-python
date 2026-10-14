"""Replay scores: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ReplayScoreStatus(StrEnum):
    """Where a replay score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ReplayScore:
    """A replay score. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    created_at: int
    row_count: int
    maximum: float
    priority: int
    status: ReplayScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ReplayScoreStatus) -> bool:
        match self.status:
            case ReplayScoreStatus.DRAFT:
                match next_:
                    case ReplayScoreStatus.SUSPENDED | ReplayScoreStatus.CLOSED:
                        return True
                return False
            case ReplayScoreStatus.PENDING:
                return next_ == ReplayScoreStatus.ACTIVE or next_ == ReplayScoreStatus.CLOSED
            case ReplayScoreStatus.ACTIVE:
                return next_ == ReplayScoreStatus.SUSPENDED or next_ == ReplayScoreStatus.CLOSED
            case ReplayScoreStatus.SUSPENDED:
                match next_:
                    case ReplayScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'replay score'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.row_count) * float(self.version), 2)

    def copy(self) -> ReplayScore:
        return ReplayScore(
            code=self.code,
            label=self.label,
            version=self.version,
            created_at=self.created_at,
            row_count=self.row_count,
            maximum=self.maximum,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_replay_score(code: str, label: str) -> ReplayScore:
    """Starts a replay score in status draft."""
    return ReplayScore(
        code=code,
        label=label,
        version=0,
        created_at=0,
        row_count=0,
        maximum=0.0,
        priority=0,
        status=ReplayScoreStatus.DRAFT,
    )


class ReplayScoreRule(Protocol):
    """A rule a replay score must pass. Check returns its problems, or none."""

    def check(self, item: ReplayScore) -> list[str]: ...


@dataclass
class ReplayScoreMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ReplayScore) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ReplayScoreRequiredCodeRule:
    message: str

    def check(self, item: ReplayScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayScoreRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ReplayScore) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ReplayScoreVersionRangeRule:
    min: int
    max: int

    def check(self, item: ReplayScore) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayScoreCodeLengthRule:
    max_length: int

    def check(self, item: ReplayScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayScoreValidator:
    """Runs every rule of a replay score."""

    rules: list[ReplayScoreRule]

    def validate(self, item: ReplayScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_score_validator() -> ReplayScoreValidator:
    return ReplayScoreValidator(
        rules=[ReplayScoreMaximumRangeRule(min=5.7, max=4464.4), ReplayScoreRequiredCodeRule(message="replay score needs a value"), ReplayScoreRowCountRangeRule(min=16, max=1000), ReplayScoreVersionRangeRule(min=16, max=1000), ReplayScoreCodeLengthRule(max_length=3600)],
    )


class ReplayScoreStore(Protocol):
    """Keeps replay scores by code."""

    def find(self, code: str) -> ReplayScore | None: ...

    def save(self, item: ReplayScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayScore]: ...


@dataclass
class MemoryReplayScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayScore]
    order: list[str]

    def find(self, code: str) -> ReplayScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayScore) -> None:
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

    def list(self) -> list[ReplayScore]:
        out: list[ReplayScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_score_store() -> ReplayScoreStore:
    return MemoryReplayScoreStore(items={}, order=[])


@dataclass
class CachedReplayScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayScoreStore
    entries: dict[str, ReplayScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayScore]:
        return self.inner.list()


def new_cached_replay_score_store(inner: MemoryReplayScoreStore, ttl: int, clock: Clock) -> ReplayScoreStore:
    return CachedReplayScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayScoreQuery:
    """Selects replay scores. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayScore]) -> list[ReplayScore]:
        matched: list[ReplayScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_scores(store: ReplayScoreStore, query: ReplayScoreQuery) -> list[ReplayScore]:
    return query.apply(store.list())


class ReplayScoreFactor(Protocol):
    """One step of the replay score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayScore, value: float) -> float: ...


@dataclass
class ReplayScoreRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: ReplayScore, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentReplayScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedReplayScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayScoreEngine:
    """Runs the replay score steps in order and keeps a trace of each."""

    steps: list[ReplayScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayScore) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_score_engine(flags: Registry) -> ReplayScoreEngine:
    return ReplayScoreEngine(
        steps=[ReplayScoreRowCountOffsetAdjuster(weight=1.76), PercentReplayScoreAdjuster(percent=-5.2), FlaggedReplayScoreAdjuster(flags=flags, flag="replay-score-global", percent=4.5)],
        trace=[],
        floor=3.7,
        ceiling=30702.0,
    )


@dataclass
class ReplayScoreView:
    """How screens and exports show a replay score."""

    code: str
    label: str
    version_text: str
    created_at_text: str
    row_count: str
    maximum_text: str
    priority_text: str
    status_label: str


def to_replay_score_view(item: ReplayScore) -> ReplayScoreView:
    return ReplayScoreView(
        code=item.code,
        label=truncate(item.label, 64),
        version_text=str(item.version),
        created_at_text=str(item.created_at),
        row_count=str(item.row_count),
        maximum_text=format(item.maximum, ".2f"),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_replay_score_views(items: list[ReplayScore]) -> list[ReplayScoreView]:
    views: list[ReplayScoreView] = []
    for item in items:
        views.append(to_replay_score_view(item))
    return views


def sum_replay_score_view(view: ReplayScoreView) -> float:
    parsed_version = int(view.version_text)
    parsed_created_at = int(view.created_at_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_version) + float(parsed_created_at) + float(parsed_row_count)


def replay_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_replay_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_replay_score(score: float) -> str:
    """Names the band a replay score score falls in."""
    if score < 11.2:
        return "watch"
    if score < 39.7:
        return "ok"
    if score < 62.9:
        return "low"
    return "critical"


def replay_score_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
