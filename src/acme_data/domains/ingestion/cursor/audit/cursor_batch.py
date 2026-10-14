"""Cursor batches: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CursorBatchStatus(StrEnum):
    """Where a cursor batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorBatch:
    """One cursor batch, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    created_at: int
    limit: int
    row_count: int
    ceiling: float
    model_id: str
    status: CursorBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorBatchStatus) -> bool:
        match self.status:
            case CursorBatchStatus.CREATED:
                return next_ == CursorBatchStatus.RETIRED
            case CursorBatchStatus.VALIDATED:
                match next_:
                    case CursorBatchStatus.PUBLISHED | CursorBatchStatus.RETIRED:
                        return True
                return False
            case CursorBatchStatus.PUBLISHED:
                match next_:
                    case CursorBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.row_count) - float(self.limit), 2)

    def copy(self) -> CursorBatch:
        return CursorBatch(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            created_at=self.created_at,
            limit=self.limit,
            row_count=self.row_count,
            ceiling=self.ceiling,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cursor_batch(code: str, title: str) -> CursorBatch:
    """Starts a cursor batch in status created."""
    return CursorBatch(
        code=code,
        title=title,
        expires_at=0,
        created_at=0,
        limit=0,
        row_count=0,
        ceiling=0.0,
        model_id="",
        status=CursorBatchStatus.CREATED,
    )


class CursorBatchRule(Protocol):
    """A rule a cursor batch must pass. Check returns its problems, or none."""

    def check(self, item: CursorBatch) -> list[str]: ...


@dataclass
class CursorBatchRequiredTitleRule:
    message: str

    def check(self, item: CursorBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorBatchCodeLengthRule:
    max_length: int

    def check(self, item: CursorBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorBatchLimitRangeRule:
    min: int
    max: int

    def check(self, item: CursorBatch) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorBatchCodePrefixRule:
    prefix: str

    def check(self, item: CursorBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorBatchModelIdLengthRule:
    max_length: int

    def check(self, item: CursorBatch) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorBatchValidator:
    """Runs every rule of a cursor batch."""

    rules: list[CursorBatchRule]

    def validate(self, item: CursorBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_batch_validator() -> CursorBatchValidator:
    return CursorBatchValidator(
        rules=[CursorBatchRequiredTitleRule(message="cursor batch needs this field"), CursorBatchCodeLengthRule(max_length=120), CursorBatchLimitRangeRule(min=255, max=255), CursorBatchCodePrefixRule(prefix="REF"), CursorBatchModelIdLengthRule(max_length=64)],
    )


class CursorBatchStore(Protocol):
    """Keeps cursor batches by code."""

    def find(self, code: str) -> CursorBatch | None: ...

    def save(self, item: CursorBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorBatch]: ...


@dataclass
class MemoryCursorBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorBatch]
    order: list[str]

    def find(self, code: str) -> CursorBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorBatch) -> None:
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

    def list(self) -> list[CursorBatch]:
        out: list[CursorBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_batch_store() -> CursorBatchStore:
    return MemoryCursorBatchStore(items={}, order=[])


@dataclass
class CachedCursorBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorBatchStore
    entries: dict[str, CursorBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorBatch]:
        return self.inner.list()


def new_cached_cursor_batch_store(inner: MemoryCursorBatchStore, ttl: int, clock: Clock) -> CursorBatchStore:
    return CachedCursorBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorBatchQuery:
    """Selects cursor batches. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorBatch]) -> list[CursorBatch]:
        matched: list[CursorBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_batches(store: CursorBatchStore, query: CursorBatchQuery) -> list[CursorBatch]:
    return query.apply(store.list())


class CursorBatchStep(Protocol):
    """One step of the cursor batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorBatch, value: float) -> float: ...


@dataclass
class MinimumCursorBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCursorBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleCursorBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CursorBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCursorBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCursorBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCursorBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CursorBatchEngine:
    """Runs the cursor batch steps in order and keeps a trace of each."""

    steps: list[CursorBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorBatch) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_batch_engine(flags: Registry) -> CursorBatchEngine:
    return CursorBatchEngine(
        steps=[MinimumCursorBatchAdjuster(minimum=28.1), FlaggedCursorBatchAdjuster(flags=flags, flag="cursor-batch-capped", percent=4.8), TitleCursorBatchAdjuster(factors={"east": 0.93}), TieredCursorBatchAdjuster(bounds=[2455.0, 8103.0, 8361.0], rates=[1.0, 0.81, 1.04]), RoundingCursorBatchAdjuster(step=0.05), CapCursorBatchAdjuster(cap=13360.0)],
        trace=[],
        floor=1.5,
        ceiling=32123.0,
    )


def cursor_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_cursor_batch_code(code: str) -> str:
    """Puts a cursor batch code in its canonical CB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CB-"):
        return clean
    return f"CB-{clean.replace(' ', '-')}"


def cursor_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59328.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59328.0:
            break
        spent += amount
        accepted += 1
    return accepted
