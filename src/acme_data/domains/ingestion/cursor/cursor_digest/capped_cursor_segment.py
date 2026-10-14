"""Capped cursor segments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CappedCursorSegmentStatus(StrEnum):
    """Where a capped cursor segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedCursorSegment:
    """The record of a capped cursor segment and its current status."""

    code: str
    name: str
    revision: int
    accuracy: float
    title: str
    approved: bool
    country: str
    updated_at: int
    sample_rate: float
    grace_days: int
    duration_minutes: int
    status: CappedCursorSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCursorSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedCursorSegmentStatus) -> bool:
        match self.status:
            case CappedCursorSegmentStatus.REQUESTED:
                return next_ == CappedCursorSegmentStatus.REVOKED or next_ == CappedCursorSegmentStatus.EXPIRED
            case CappedCursorSegmentStatus.GRANTED:
                match next_:
                    case CappedCursorSegmentStatus.REVOKED:
                        return True
                return False
            case CappedCursorSegmentStatus.REVOKED:
                return next_ == CappedCursorSegmentStatus.EXPIRED
        return False

    def move_to(self, next_: CappedCursorSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cursor segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_load(self) -> float:
        return round(self.sample_rate + float(self.grace_days), 2)

    def copy(self) -> CappedCursorSegment:
        return CappedCursorSegment(
            code=self.code,
            name=self.name,
            revision=self.revision,
            accuracy=self.accuracy,
            title=self.title,
            approved=self.approved,
            country=self.country,
            updated_at=self.updated_at,
            sample_rate=self.sample_rate,
            grace_days=self.grace_days,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_cursor_segment(code: str, name: str) -> CappedCursorSegment:
    """Starts a capped cursor segment in status requested."""
    return CappedCursorSegment(
        code=code,
        name=name,
        revision=0,
        accuracy=0.0,
        title="",
        approved=False,
        country="",
        updated_at=0,
        sample_rate=0.0,
        grace_days=0,
        duration_minutes=0,
        status=CappedCursorSegmentStatus.REQUESTED,
    )


class CappedCursorSegmentRule(Protocol):
    """A rule a capped cursor segment must pass. Check returns its problems, or none."""

    def check(self, item: CappedCursorSegment) -> list[str]: ...


@dataclass
class CappedCursorSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedCursorSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class CappedCursorSegmentCodePrefixRule:
    prefix: str

    def check(self, item: CappedCursorSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCursorSegmentUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedCursorSegment) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class CappedCursorSegmentValidator:
    """Runs every rule of a capped cursor segment."""

    rules: list[CappedCursorSegmentRule]

    def validate(self, item: CappedCursorSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCursorSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCursorSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cursor_segment_validator() -> CappedCursorSegmentValidator:
    return CappedCursorSegmentValidator(
        rules=[CappedCursorSegmentAllowedCodeRule(allowed=[]), CappedCursorSegmentCodePrefixRule(prefix="REF"), CappedCursorSegmentUpdatedAtRangeRule(min=64, max=64)],
    )


class CappedCursorSegmentStore(Protocol):
    """Keeps capped cursor segments by code."""

    def find(self, code: str) -> CappedCursorSegment | None: ...

    def save(self, item: CappedCursorSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCursorSegment]: ...


@dataclass
class MemoryCappedCursorSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCursorSegment]
    order: list[str]

    def find(self, code: str) -> CappedCursorSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCursorSegment) -> None:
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

    def list(self) -> list[CappedCursorSegment]:
        out: list[CappedCursorSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cursor_segment_store() -> CappedCursorSegmentStore:
    return MemoryCappedCursorSegmentStore(items={}, order=[])


@dataclass
class CachedCappedCursorSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCursorSegmentStore
    entries: dict[str, CappedCursorSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCursorSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCursorSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCursorSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCursorSegment]:
        return self.inner.list()


def new_cached_capped_cursor_segment_store(
    inner: MemoryCappedCursorSegmentStore,
    ttl: int,
    clock: Clock,
) -> CappedCursorSegmentStore:
    return CachedCappedCursorSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCursorSegmentQuery:
    """Selects capped cursor segments. Empty fields match all."""

    country: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCursorSegment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCursorSegment]) -> list[CappedCursorSegment]:
        matched: list[CappedCursorSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cursor_segments(
    store: CappedCursorSegmentStore,
    query: CappedCursorSegmentQuery,
) -> list[CappedCursorSegment]:
    return query.apply(store.list())


class CappedCursorSegmentModifier(Protocol):
    """One step of the capped cursor segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCursorSegment, value: float) -> float: ...


@dataclass
class RoundingCappedCursorSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCursorSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedCursorSegmentSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: CappedCursorSegment, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedCappedCursorSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCursorSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedCursorSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCursorSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedCursorSegmentEngine:
    """Runs the capped cursor segment steps in order and keeps a trace of each."""

    steps: list[CappedCursorSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedCursorSegment) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedCursorSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_cursor_segment_engine(flags: Registry) -> CappedCursorSegmentEngine:
    return CappedCursorSegmentEngine(
        steps=[RoundingCappedCursorSegmentAdjuster(step=5.0), CappedCursorSegmentSampleRateOffsetAdjuster(weight=1.47), FlaggedCappedCursorSegmentAdjuster(flags=flags, flag="capped-cursor-segment-regional", percent=0.9), CapCappedCursorSegmentAdjuster(cap=43563.0)],
        trace=[],
        floor=2.8,
        ceiling=42036.8,
    )


@dataclass
class CappedCursorSegmentWorkflow:
    """Moves capped cursor segments through their life cycle and keeps a journal of what it did."""

    store: CappedCursorSegmentStore
    validator: CappedCursorSegmentValidator
    clock: Clock
    journal: list[str]
    engine: CappedCursorSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCursorSegmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCursorSegmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor segment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_cursor_segment_workflow(
    store: CappedCursorSegmentStore,
    clock: Clock,
    flags: Registry,
) -> CappedCursorSegmentWorkflow:
    return CappedCursorSegmentWorkflow(
        store=store,
        validator=default_capped_cursor_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_cursor_segment_engine(flags),
    )


def capped_cursor_segment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_capped_cursor_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_cursor_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
