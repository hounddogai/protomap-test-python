"""Join path scores: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class JoinPathScoreStatus(StrEnum):
    """Where a join path score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class JoinPathScore:
    """A join path score. Its code is unique within a tenant."""

    code: str
    title: str
    priority: int
    weight: float
    visible: bool
    approved: bool
    attempts: int
    ends_at: int
    status: JoinPathScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: JoinPathScoreStatus) -> bool:
        match self.status:
            case JoinPathScoreStatus.NEW:
                match next_:
                    case JoinPathScoreStatus.FAILED:
                        return True
                return False
            case JoinPathScoreStatus.QUEUED:
                return next_ == JoinPathScoreStatus.FAILED
            case JoinPathScoreStatus.RUNNING:
                match next_:
                    case JoinPathScoreStatus.FAILED:
                        return True
                return False
            case JoinPathScoreStatus.DONE:
                match next_:
                    case JoinPathScoreStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(self.weight - float(self.ends_at), 2)

    def copy(self) -> JoinPathScore:
        return JoinPathScore(
            code=self.code,
            title=self.title,
            priority=self.priority,
            weight=self.weight,
            visible=self.visible,
            approved=self.approved,
            attempts=self.attempts,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_join_path_score(code: str, title: str) -> JoinPathScore:
    """Starts a join path score in status new."""
    return JoinPathScore(
        code=code,
        title=title,
        priority=0,
        weight=0.0,
        visible=False,
        approved=False,
        attempts=0,
        ends_at=0,
        status=JoinPathScoreStatus.NEW,
    )


class JoinPathScoreRule(Protocol):
    """A rule a join path score must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathScore) -> list[str]: ...


@dataclass
class JoinPathScoreWeightRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathScore) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathScoreRequiredCodeRule:
    message: str

    def check(self, item: JoinPathScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathScorePriorityRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathScore) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class JoinPathScoreValidator:
    """Runs every rule of a join path score."""

    rules: list[JoinPathScoreRule]

    def validate(self, item: JoinPathScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_score_validator() -> JoinPathScoreValidator:
    return JoinPathScoreValidator(
        rules=[JoinPathScoreWeightRangeRule(min=9.0, max=1013.6), JoinPathScoreRequiredCodeRule(message="join path score needs an entry"), JoinPathScorePriorityRangeRule(min=32, max=64)],
    )


class JoinPathScoreStore(Protocol):
    """Keeps join path scores by code."""

    def find(self, code: str) -> JoinPathScore | None: ...

    def save(self, item: JoinPathScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathScore]: ...


@dataclass
class MemoryJoinPathScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathScore]
    order: list[str]

    def find(self, code: str) -> JoinPathScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathScore) -> None:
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

    def list(self) -> list[JoinPathScore]:
        out: list[JoinPathScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_score_store() -> JoinPathScoreStore:
    return MemoryJoinPathScoreStore(items={}, order=[])


@dataclass
class CachedJoinPathScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathScoreStore
    entries: dict[str, JoinPathScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathScore]:
        return self.inner.list()


def new_cached_join_path_score_store(inner: MemoryJoinPathScoreStore, ttl: int, clock: Clock) -> JoinPathScoreStore:
    return CachedJoinPathScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathScoreQuery:
    """Selects join path scores. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathScore]) -> list[JoinPathScore]:
        matched: list[JoinPathScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_scores(store: JoinPathScoreStore, query: JoinPathScoreQuery) -> list[JoinPathScore]:
    return query.apply(store.list())


class JoinPathScoreFactor(Protocol):
    """One step of the join path score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathScore, value: float) -> float: ...


@dataclass
class CapJoinPathScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedJoinPathScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumJoinPathScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class JoinPathScoreAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: JoinPathScore, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class PercentJoinPathScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathScoreEngine:
    """Runs the join path score steps in order and keeps a trace of each."""

    steps: list[JoinPathScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: JoinPathScore) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[JoinPathScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_join_path_score_engine(flags: Registry) -> JoinPathScoreEngine:
    return JoinPathScoreEngine(
        steps=[CapJoinPathScoreAdjuster(cap=20996.0), FlaggedJoinPathScoreAdjuster(flags=flags, flag="join-path-score-pending", percent=-4.5), MinimumJoinPathScoreAdjuster(minimum=48.8), JoinPathScoreAttemptsOffsetAdjuster(weight=1.29), PercentJoinPathScoreAdjuster(percent=-15.6)],
        trace=[],
        floor=3.9,
        ceiling=62679.4,
    )


@dataclass
class JoinPathScoreView:
    """How screens and exports show a join path score."""

    code: str
    title: str
    priority: str
    weight_text: str
    visible: str
    approved: str
    attempts: str
    ends_at: str
    status_label: str


def to_join_path_score_view(item: JoinPathScore) -> JoinPathScoreView:
    return JoinPathScoreView(
        code=item.code,
        title=truncate(item.title, 64),
        priority=str(item.priority),
        weight_text=format(item.weight, ".2f"),
        visible=f"{item.visible}",
        approved=f"{item.approved}",
        attempts=str(item.attempts),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_score_views(items: list[JoinPathScore]) -> list[JoinPathScoreView]:
    views: list[JoinPathScoreView] = []
    for item in items:
        views.append(to_join_path_score_view(item))
    return views


def sum_join_path_score_view(view: JoinPathScoreView) -> float:
    parsed_priority = int(view.priority)
    parsed_weight = float(view.weight_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_priority) + parsed_weight + float(parsed_attempts)


def join_path_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def join_path_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_join_path_score(score: float) -> str:
    """Names the band a join path score score falls in."""
    if score < 6.2:
        return "low"
    if score < 26.1:
        return "critical"
    if score < 28.4:
        return "ok"
    if score < 41.6:
        return "elevated"
    return "high"
