"""Fallback dead letter records: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackDeadLetterRecordStatus(StrEnum):
    """Where a fallback dead letter record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackDeadLetterRecord:
    """One fallback dead letter record, with what the planners need to act on it."""

    code: str
    title: str
    discount: float
    ratio: float
    amount: float
    batch_size: int
    minimum: float
    attempts: int
    partition: str
    timezone: str
    limit: int
    status: FallbackDeadLetterRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDeadLetterRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackDeadLetterRecordStatus) -> bool:
        match self.status:
            case FallbackDeadLetterRecordStatus.DRAFT:
                match next_:
                    case FallbackDeadLetterRecordStatus.PENDING | FallbackDeadLetterRecordStatus.CLOSED:
                        return True
                return False
            case FallbackDeadLetterRecordStatus.PENDING:
                return next_ == FallbackDeadLetterRecordStatus.SUSPENDED or next_ == FallbackDeadLetterRecordStatus.CLOSED
            case FallbackDeadLetterRecordStatus.ACTIVE:
                match next_:
                    case FallbackDeadLetterRecordStatus.SUSPENDED:
                        return True
                return False
            case FallbackDeadLetterRecordStatus.SUSPENDED:
                return next_ == FallbackDeadLetterRecordStatus.CLOSED
        return False

    def move_to(self, next_: FallbackDeadLetterRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback dead letter record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.limit) - self.ratio, 2)

    def copy(self) -> FallbackDeadLetterRecord:
        return FallbackDeadLetterRecord(
            code=self.code,
            title=self.title,
            discount=self.discount,
            ratio=self.ratio,
            amount=self.amount,
            batch_size=self.batch_size,
            minimum=self.minimum,
            attempts=self.attempts,
            partition=self.partition,
            timezone=self.timezone,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_dead_letter_record(code: str, title: str) -> FallbackDeadLetterRecord:
    """Starts a fallback dead letter record in status draft."""
    return FallbackDeadLetterRecord(
        code=code,
        title=title,
        discount=0.0,
        ratio=0.0,
        amount=0.0,
        batch_size=0,
        minimum=0.0,
        attempts=0,
        partition="",
        timezone="",
        limit=0,
        status=FallbackDeadLetterRecordStatus.DRAFT,
    )


class FallbackDeadLetterRecordRule(Protocol):
    """A rule a fallback dead letter record must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDeadLetterRecord) -> list[str]: ...


@dataclass
class FallbackDeadLetterRecordCodeLengthRule:
    max_length: int

    def check(self, item: FallbackDeadLetterRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeadLetterRecordTimezoneLengthRule:
    max_length: int

    def check(self, item: FallbackDeadLetterRecord) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeadLetterRecordBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackDeadLetterRecord) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackDeadLetterRecordRequiredCodeRule:
    message: str

    def check(self, item: FallbackDeadLetterRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterRecordAmountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackDeadLetterRecord) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackDeadLetterRecordValidator:
    """Runs every rule of a fallback dead letter record."""

    rules: list[FallbackDeadLetterRecordRule]

    def validate(self, item: FallbackDeadLetterRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackDeadLetterRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDeadLetterRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_dead_letter_record_validator() -> FallbackDeadLetterRecordValidator:
    return FallbackDeadLetterRecordValidator(
        rules=[FallbackDeadLetterRecordCodeLengthRule(max_length=64), FallbackDeadLetterRecordTimezoneLengthRule(max_length=1000), FallbackDeadLetterRecordBatchSizeRangeRule(min=64, max=80), FallbackDeadLetterRecordRequiredCodeRule(message="fallback dead letter record needs this field"), FallbackDeadLetterRecordAmountRangeRule(min=7.8, max=3750.5)],
    )


class FallbackDeadLetterRecordStore(Protocol):
    """Keeps fallback dead letter records by code."""

    def find(self, code: str) -> FallbackDeadLetterRecord | None: ...

    def save(self, item: FallbackDeadLetterRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDeadLetterRecord]: ...


@dataclass
class MemoryFallbackDeadLetterRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDeadLetterRecord]
    order: list[str]

    def find(self, code: str) -> FallbackDeadLetterRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDeadLetterRecord) -> None:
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

    def list(self) -> list[FallbackDeadLetterRecord]:
        out: list[FallbackDeadLetterRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_dead_letter_record_store() -> FallbackDeadLetterRecordStore:
    return MemoryFallbackDeadLetterRecordStore(items={}, order=[])


@dataclass
class CachedFallbackDeadLetterRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDeadLetterRecordStore
    entries: dict[str, FallbackDeadLetterRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDeadLetterRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDeadLetterRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDeadLetterRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDeadLetterRecord]:
        return self.inner.list()


def new_cached_fallback_dead_letter_record_store(
    inner: MemoryFallbackDeadLetterRecordStore,
    ttl: int,
    clock: Clock,
) -> FallbackDeadLetterRecordStore:
    return CachedFallbackDeadLetterRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDeadLetterRecordQuery:
    """Selects fallback dead letter records. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDeadLetterRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDeadLetterRecord]) -> list[FallbackDeadLetterRecord]:
        matched: list[FallbackDeadLetterRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_dead_letter_records(
    store: FallbackDeadLetterRecordStore,
    query: FallbackDeadLetterRecordQuery,
) -> list[FallbackDeadLetterRecord]:
    return query.apply(store.list())


class FallbackDeadLetterRecordModifier(Protocol):
    """One step of the fallback dead letter record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDeadLetterRecord, value: float) -> float: ...


@dataclass
class CapFallbackDeadLetterRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackDeadLetterRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackDeadLetterRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackDeadLetterRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleFallbackDeadLetterRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackDeadLetterRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFallbackDeadLetterRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackDeadLetterRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackDeadLetterRecordEngine:
    """Runs the fallback dead letter record steps in order and keeps a trace of each."""

    steps: list[FallbackDeadLetterRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackDeadLetterRecord) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[FallbackDeadLetterRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_dead_letter_record_engine(flags: Registry) -> FallbackDeadLetterRecordEngine:
    return FallbackDeadLetterRecordEngine(
        steps=[CapFallbackDeadLetterRecordAdjuster(cap=33116.0), FlaggedFallbackDeadLetterRecordAdjuster(flags=flags, flag="fallback-dead-letter-record-weighted", percent=5.1), TitleFallbackDeadLetterRecordAdjuster(factors={"central": 1.12}), RoundingFallbackDeadLetterRecordAdjuster(step=0.5)],
        trace=[],
        floor=3.6,
        ceiling=74185.7,
    )


@dataclass
class FallbackDeadLetterRecordView:
    """How screens and exports show a fallback dead letter record."""

    code: str
    title: str
    discount_text: str
    ratio: str
    amount_text: str
    batch_size: str
    minimum: str
    attempts_text: str
    partition: str
    timezone: str
    limit: str
    status_label: str


def to_fallback_dead_letter_record_view(item: FallbackDeadLetterRecord) -> FallbackDeadLetterRecordView:
    return FallbackDeadLetterRecordView(
        code=item.code,
        title=item.title,
        discount_text=format(item.discount, ".2f"),
        ratio=format(item.ratio, ".2f"),
        amount_text=format(item.amount, ".2f"),
        batch_size=str(item.batch_size),
        minimum=format(item.minimum, ".2f"),
        attempts_text=str(item.attempts),
        partition=truncate(item.partition, 80),
        timezone=item.timezone,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_dead_letter_record_views(
    items: list[FallbackDeadLetterRecord],
) -> list[FallbackDeadLetterRecordView]:
    views: list[FallbackDeadLetterRecordView] = []
    for item in items:
        views.append(to_fallback_dead_letter_record_view(item))
    return views


def sum_fallback_dead_letter_record_view(view: FallbackDeadLetterRecordView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_ratio = float(view.ratio)
    parsed_amount = float(view.amount_text)
    return parsed_discount + parsed_ratio + parsed_amount


@dataclass
class FallbackDeadLetterRecordDesk:
    """Moves fallback dead letter records through their life cycle and keeps a journal of what it did."""

    store: FallbackDeadLetterRecordStore
    validator: FallbackDeadLetterRecordValidator
    clock: Clock
    journal: list[str]
    engine: FallbackDeadLetterRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter record {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDeadLetterRecordStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDeadLetterRecordStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter record {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_fallback_dead_letter_record_desk(
    store: FallbackDeadLetterRecordStore,
    clock: Clock,
    flags: Registry,
) -> FallbackDeadLetterRecordDesk:
    return FallbackDeadLetterRecordDesk(
        store=store,
        validator=default_fallback_dead_letter_record_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_dead_letter_record_engine(flags),
    )


def normalize_fallback_dead_letter_record_code(code: str) -> str:
    """Puts a fallback dead letter record code in its canonical FDLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FDLR-"):
        return clean
    return f"FDLR-{clean.replace(' ', '-')}"


def merge_fallback_dead_letter_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_fallback_dead_letter_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-dead-letter-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
