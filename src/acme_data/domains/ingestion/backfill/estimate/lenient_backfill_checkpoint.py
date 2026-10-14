"""Lenient backfill checkpoints: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class LenientBackfillCheckpointStatus(StrEnum):
    """Where a lenient backfill checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientBackfillCheckpoint:
    """A lenient backfill checkpoint as the backfill team keeps it."""

    code: str
    title: str
    freshness_hours: int
    amount: float
    attempts: int
    limit: int
    reviewer: str
    attributes: dict[str, str]
    status: LenientBackfillCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientBackfillCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientBackfillCheckpointStatus) -> bool:
        match self.status:
            case LenientBackfillCheckpointStatus.CREATED:
                return next_ == LenientBackfillCheckpointStatus.VALIDATED or next_ == LenientBackfillCheckpointStatus.PUBLISHED
            case LenientBackfillCheckpointStatus.VALIDATED:
                return next_ == LenientBackfillCheckpointStatus.RETIRED
            case LenientBackfillCheckpointStatus.PUBLISHED:
                match next_:
                    case LenientBackfillCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientBackfillCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient backfill checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient backfill checkpoint'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.amount - float(self.limit), 2)

    def copy(self) -> LenientBackfillCheckpoint:
        return LenientBackfillCheckpoint(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            attempts=self.attempts,
            limit=self.limit,
            reviewer=self.reviewer,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_backfill_checkpoint(code: str, title: str) -> LenientBackfillCheckpoint:
    """Starts a lenient backfill checkpoint in status created."""
    return LenientBackfillCheckpoint(
        code=code,
        title=title,
        freshness_hours=0,
        amount=0.0,
        attempts=0,
        limit=0,
        reviewer="",
        attributes={},
        status=LenientBackfillCheckpointStatus.CREATED,
    )


class LenientBackfillCheckpointRule(Protocol):
    """A rule a lenient backfill checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LenientBackfillCheckpoint) -> list[str]: ...


@dataclass
class LenientBackfillCheckpointRequiredCodeRule:
    message: str

    def check(self, item: LenientBackfillCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBackfillCheckpointAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LenientBackfillCheckpoint) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientBackfillCheckpointRequiredTitleRule:
    message: str

    def check(self, item: LenientBackfillCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBackfillCheckpointValidator:
    """Runs every rule of a lenient backfill checkpoint."""

    rules: list[LenientBackfillCheckpointRule]

    def validate(self, item: LenientBackfillCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientBackfillCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientBackfillCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_backfill_checkpoint_validator() -> LenientBackfillCheckpointValidator:
    return LenientBackfillCheckpointValidator(
        rules=[LenientBackfillCheckpointRequiredCodeRule(message="lenient backfill checkpoint needs this field"), LenientBackfillCheckpointAttemptsRangeRule(min=32, max=86400), LenientBackfillCheckpointRequiredTitleRule(message="lenient backfill checkpoint needs a value")],
    )


class LenientBackfillCheckpointStore(Protocol):
    """Keeps lenient backfill checkpoints by code."""

    def find(self, code: str) -> LenientBackfillCheckpoint | None: ...

    def save(self, item: LenientBackfillCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientBackfillCheckpoint]: ...


@dataclass
class MemoryLenientBackfillCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientBackfillCheckpoint]
    order: list[str]

    def find(self, code: str) -> LenientBackfillCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientBackfillCheckpoint) -> None:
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

    def list(self) -> list[LenientBackfillCheckpoint]:
        out: list[LenientBackfillCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_backfill_checkpoint_store() -> LenientBackfillCheckpointStore:
    return MemoryLenientBackfillCheckpointStore(items={}, order=[])


@dataclass
class CachedLenientBackfillCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientBackfillCheckpointStore
    entries: dict[str, LenientBackfillCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientBackfillCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientBackfillCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientBackfillCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientBackfillCheckpoint]:
        return self.inner.list()


def new_cached_lenient_backfill_checkpoint_store(
    inner: MemoryLenientBackfillCheckpointStore,
    ttl: int,
    clock: Clock,
) -> LenientBackfillCheckpointStore:
    return CachedLenientBackfillCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientBackfillCheckpointQuery:
    """Selects lenient backfill checkpoints. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientBackfillCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientBackfillCheckpoint]) -> list[LenientBackfillCheckpoint]:
        matched: list[LenientBackfillCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_backfill_checkpoints(
    store: LenientBackfillCheckpointStore,
    query: LenientBackfillCheckpointQuery,
) -> list[LenientBackfillCheckpoint]:
    return query.apply(store.list())


class LenientBackfillCheckpointAdjuster(Protocol):
    """One step of the lenient backfill checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientBackfillCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedLenientBackfillCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientBackfillCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientBackfillCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientBackfillCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleLenientBackfillCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientBackfillCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLenientBackfillCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientBackfillCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLenientBackfillCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientBackfillCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientBackfillCheckpointEngine:
    """Runs the lenient backfill checkpoint steps in order and keeps a trace of each."""

    steps: list[LenientBackfillCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientBackfillCheckpoint) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientBackfillCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_backfill_checkpoint_engine(flags: Registry) -> LenientBackfillCheckpointEngine:
    return LenientBackfillCheckpointEngine(
        steps=[FlaggedLenientBackfillCheckpointAdjuster(flags=flags, flag="lenient-backfill-checkpoint-default", percent=-1.0), CapLenientBackfillCheckpointAdjuster(cap=29999.0), TitleLenientBackfillCheckpointAdjuster(factors={"retail": 0.88, "east": 1.29, "north": 1.14}), MinimumLenientBackfillCheckpointAdjuster(minimum=6.9), RoundingLenientBackfillCheckpointAdjuster(step=1.0)],
        trace=[],
        floor=3.7,
        ceiling=60419.8,
    )


def lenient_backfill_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_lenient_backfill_checkpoint(score: float) -> str:
    """Names the band a lenient backfill checkpoint score falls in."""
    if score < 46.7:
        return "low"
    if score < 56.9:
        return "high"
    if score < 69.7:
        return "medium"
    if score < 85.9:
        return "critical"
    return "elevated"
