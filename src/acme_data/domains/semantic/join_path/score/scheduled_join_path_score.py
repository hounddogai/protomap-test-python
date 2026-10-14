"""Scheduled join path scores: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledJoinPathScoreStatus(StrEnum):
    """Where a scheduled join path score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledJoinPathScore:
    """One scheduled join path score, with what the planners need to act on it."""

    code: str
    label: str
    starts_at: int
    minimum: float
    batch_size: int
    amount: float
    created_at: int
    contact_email: str
    priority: int
    weight: float
    status: ScheduledJoinPathScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledJoinPathScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledJoinPathScoreStatus) -> bool:
        match self.status:
            case ScheduledJoinPathScoreStatus.NEW:
                match next_:
                    case ScheduledJoinPathScoreStatus.QUEUED:
                        return True
                return False
            case ScheduledJoinPathScoreStatus.QUEUED:
                match next_:
                    case ScheduledJoinPathScoreStatus.DONE | ScheduledJoinPathScoreStatus.FAILED:
                        return True
                return False
            case ScheduledJoinPathScoreStatus.RUNNING:
                return next_ == ScheduledJoinPathScoreStatus.DONE
            case ScheduledJoinPathScoreStatus.DONE:
                return next_ == ScheduledJoinPathScoreStatus.FAILED
        return False

    def move_to(self, next_: ScheduledJoinPathScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled join path score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'scheduled join path score'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.priority) + float(self.created_at), 2)

    def copy(self) -> ScheduledJoinPathScore:
        return ScheduledJoinPathScore(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            minimum=self.minimum,
            batch_size=self.batch_size,
            amount=self.amount,
            created_at=self.created_at,
            contact_email=self.contact_email,
            priority=self.priority,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_join_path_score(code: str, label: str) -> ScheduledJoinPathScore:
    """Starts a scheduled join path score in status new."""
    return ScheduledJoinPathScore(
        code=code,
        label=label,
        starts_at=0,
        minimum=0.0,
        batch_size=0,
        amount=0.0,
        created_at=0,
        contact_email="",
        priority=0,
        weight=0.0,
        status=ScheduledJoinPathScoreStatus.NEW,
    )


class ScheduledJoinPathScoreRule(Protocol):
    """A rule a scheduled join path score must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledJoinPathScore) -> list[str]: ...


@dataclass
class ScheduledJoinPathScoreStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledJoinPathScore) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledJoinPathScoreRequiredLabelRule:
    message: str

    def check(self, item: ScheduledJoinPathScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledJoinPathScoreAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledJoinPathScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class ScheduledJoinPathScoreLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledJoinPathScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledJoinPathScoreMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledJoinPathScore) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledJoinPathScoreCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledJoinPathScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledJoinPathScoreValidator:
    """Runs every rule of a scheduled join path score."""

    rules: list[ScheduledJoinPathScoreRule]

    def validate(self, item: ScheduledJoinPathScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledJoinPathScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledJoinPathScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_join_path_score_validator() -> ScheduledJoinPathScoreValidator:
    return ScheduledJoinPathScoreValidator(
        rules=[ScheduledJoinPathScoreStartsAtRangeRule(min=16, max=255), ScheduledJoinPathScoreRequiredLabelRule(message="scheduled join path score needs this field"), ScheduledJoinPathScoreAllowedLabelRule(allowed=[]), ScheduledJoinPathScoreLabelLengthRule(max_length=255), ScheduledJoinPathScoreMinimumRangeRule(min=6.6, max=3463.4), ScheduledJoinPathScoreCodePrefixRule(prefix="Q")],
    )


class ScheduledJoinPathScoreStore(Protocol):
    """Keeps scheduled join path scores by code."""

    def find(self, code: str) -> ScheduledJoinPathScore | None: ...

    def save(self, item: ScheduledJoinPathScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledJoinPathScore]: ...


@dataclass
class MemoryScheduledJoinPathScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledJoinPathScore]
    order: list[str]

    def find(self, code: str) -> ScheduledJoinPathScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledJoinPathScore) -> None:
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

    def list(self) -> list[ScheduledJoinPathScore]:
        out: list[ScheduledJoinPathScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_join_path_score_store() -> ScheduledJoinPathScoreStore:
    return MemoryScheduledJoinPathScoreStore(items={}, order=[])


@dataclass
class CachedScheduledJoinPathScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledJoinPathScoreStore
    entries: dict[str, ScheduledJoinPathScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledJoinPathScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledJoinPathScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledJoinPathScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledJoinPathScore]:
        return self.inner.list()


def new_cached_scheduled_join_path_score_store(
    inner: MemoryScheduledJoinPathScoreStore,
    ttl: int,
    clock: Clock,
) -> ScheduledJoinPathScoreStore:
    return CachedScheduledJoinPathScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledJoinPathScoreQuery:
    """Selects scheduled join path scores. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledJoinPathScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledJoinPathScore]) -> list[ScheduledJoinPathScore]:
        matched: list[ScheduledJoinPathScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_join_path_scores(
    store: ScheduledJoinPathScoreStore,
    query: ScheduledJoinPathScoreQuery,
) -> list[ScheduledJoinPathScore]:
    return query.apply(store.list())


class ScheduledJoinPathScoreStep(Protocol):
    """One step of the scheduled join path score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledJoinPathScore, value: float) -> float: ...


@dataclass
class CapScheduledJoinPathScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledJoinPathScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentScheduledJoinPathScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledJoinPathScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelScheduledJoinPathScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledJoinPathScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledJoinPathScoreEngine:
    """Runs the scheduled join path score steps in order and keeps a trace of each."""

    steps: list[ScheduledJoinPathScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledJoinPathScore) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ScheduledJoinPathScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_join_path_score_engine() -> ScheduledJoinPathScoreEngine:
    return ScheduledJoinPathScoreEngine(
        steps=[CapScheduledJoinPathScoreAdjuster(cap=36213.0), PercentScheduledJoinPathScoreAdjuster(percent=20.5), LabelScheduledJoinPathScoreAdjuster(factors={"central": 1.15})],
        trace=[],
        floor=2.7,
        ceiling=50306.9,
    )


@dataclass
class ScheduledJoinPathScoreView:
    """How screens and exports show a scheduled join path score."""

    code: str
    label: str
    starts_at: str
    minimum: str
    batch_size_text: str
    amount: str
    created_at: str
    contact_email: str
    priority_text: str
    weight: str
    status_label: str


def to_scheduled_join_path_score_view(item: ScheduledJoinPathScore) -> ScheduledJoinPathScoreView:
    return ScheduledJoinPathScoreView(
        code=truncate(item.code, 40),
        label=item.label,
        starts_at=str(item.starts_at),
        minimum=format(item.minimum, ".2f"),
        batch_size_text=str(item.batch_size),
        amount=format(item.amount, ".2f"),
        created_at=str(item.created_at),
        contact_email=item.contact_email,
        priority_text=str(item.priority),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_join_path_score_views(items: list[ScheduledJoinPathScore]) -> list[ScheduledJoinPathScoreView]:
    views: list[ScheduledJoinPathScoreView] = []
    for item in items:
        views.append(to_scheduled_join_path_score_view(item))
    return views


def sum_scheduled_join_path_score_view(view: ScheduledJoinPathScoreView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_minimum = float(view.minimum)
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_starts_at) + parsed_minimum + float(parsed_batch_size)


def scheduled_join_path_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_scheduled_join_path_score(score: float) -> str:
    """Names the band a scheduled join path score score falls in."""
    if score < 19.9:
        return "minimal"
    if score < 55.2:
        return "elevated"
    if score < 70.6:
        return "medium"
    return "critical"
