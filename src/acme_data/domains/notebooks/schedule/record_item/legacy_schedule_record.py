"""Legacy schedule records: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyScheduleRecordStatus(StrEnum):
    """Where a legacy schedule record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyScheduleRecord:
    """The record of a legacy schedule record and its current status."""

    code: str
    title: str
    floor_value: float
    checksum: str
    attempts: int
    status: LegacyScheduleRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyScheduleRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyScheduleRecordStatus) -> bool:
        match self.status:
            case LegacyScheduleRecordStatus.DRAFT:
                return next_ == LegacyScheduleRecordStatus.SUSPENDED or next_ == LegacyScheduleRecordStatus.CLOSED
            case LegacyScheduleRecordStatus.PENDING:
                return next_ == LegacyScheduleRecordStatus.CLOSED
            case LegacyScheduleRecordStatus.ACTIVE:
                match next_:
                    case LegacyScheduleRecordStatus.SUSPENDED | LegacyScheduleRecordStatus.CLOSED:
                        return True
                return False
            case LegacyScheduleRecordStatus.SUSPENDED:
                return next_ == LegacyScheduleRecordStatus.CLOSED
        return False

    def move_to(self, next_: LegacyScheduleRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy schedule record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.attempts) - self.floor_value, 2)

    def copy(self) -> LegacyScheduleRecord:
        return LegacyScheduleRecord(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            checksum=self.checksum,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_schedule_record(code: str, title: str) -> LegacyScheduleRecord:
    """Starts a legacy schedule record in status draft."""
    return LegacyScheduleRecord(
        code=code,
        title=title,
        floor_value=0.0,
        checksum="",
        attempts=0,
        status=LegacyScheduleRecordStatus.DRAFT,
    )


class LegacyScheduleRecordRule(Protocol):
    """A rule a legacy schedule record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyScheduleRecord) -> list[str]: ...


@dataclass
class LegacyScheduleRecordFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LegacyScheduleRecord) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class LegacyScheduleRecordRequiredChecksumRule:
    message: str

    def check(self, item: LegacyScheduleRecord) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleRecordChecksumLengthRule:
    max_length: int

    def check(self, item: LegacyScheduleRecord) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyScheduleRecordAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyScheduleRecord) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LegacyScheduleRecordAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: LegacyScheduleRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is too long"]
        return []


@dataclass
class LegacyScheduleRecordTitleLengthRule:
    max_length: int

    def check(self, item: LegacyScheduleRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyScheduleRecordValidator:
    """Runs every rule of a legacy schedule record."""

    rules: list[LegacyScheduleRecordRule]

    def validate(self, item: LegacyScheduleRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyScheduleRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyScheduleRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_schedule_record_validator() -> LegacyScheduleRecordValidator:
    return LegacyScheduleRecordValidator(
        rules=[LegacyScheduleRecordFloorValueRangeRule(min=3.7, max=2292.7), LegacyScheduleRecordRequiredChecksumRule(message="legacy schedule record needs an entry"), LegacyScheduleRecordChecksumLengthRule(max_length=32), LegacyScheduleRecordAttemptsRangeRule(min=1000, max=86400), LegacyScheduleRecordAllowedChecksumRule(allowed=["strict", "tiered", "regional"]), LegacyScheduleRecordTitleLengthRule(max_length=1000)],
    )


class LegacyScheduleRecordStore(Protocol):
    """Keeps legacy schedule records by code."""

    def find(self, code: str) -> LegacyScheduleRecord | None: ...

    def save(self, item: LegacyScheduleRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyScheduleRecord]: ...


@dataclass
class MemoryLegacyScheduleRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyScheduleRecord]
    order: list[str]

    def find(self, code: str) -> LegacyScheduleRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyScheduleRecord) -> None:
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

    def list(self) -> list[LegacyScheduleRecord]:
        out: list[LegacyScheduleRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_schedule_record_store() -> LegacyScheduleRecordStore:
    return MemoryLegacyScheduleRecordStore(items={}, order=[])


@dataclass
class CachedLegacyScheduleRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyScheduleRecordStore
    entries: dict[str, LegacyScheduleRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyScheduleRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyScheduleRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyScheduleRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyScheduleRecord]:
        return self.inner.list()


def new_cached_legacy_schedule_record_store(
    inner: MemoryLegacyScheduleRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyScheduleRecordStore:
    return CachedLegacyScheduleRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyScheduleRecordQuery:
    """Selects legacy schedule records. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyScheduleRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyScheduleRecord]) -> list[LegacyScheduleRecord]:
        matched: list[LegacyScheduleRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_schedule_records(
    store: LegacyScheduleRecordStore,
    query: LegacyScheduleRecordQuery,
) -> list[LegacyScheduleRecord]:
    return query.apply(store.list())


class LegacyScheduleRecordModifier(Protocol):
    """One step of the legacy schedule record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyScheduleRecord, value: float) -> float: ...


@dataclass
class TitleLegacyScheduleRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyScheduleRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyScheduleRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyScheduleRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyScheduleRecordFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: LegacyScheduleRecord, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class LegacyScheduleRecordEngine:
    """Runs the legacy schedule record steps in order and keeps a trace of each."""

    steps: list[LegacyScheduleRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyScheduleRecord) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[LegacyScheduleRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_schedule_record_engine() -> LegacyScheduleRecordEngine:
    return LegacyScheduleRecordEngine(
        steps=[TitleLegacyScheduleRecordAdjuster(factors={"retail": 1.16, "south": 0.98, "east": 1.32}), RoundingLegacyScheduleRecordAdjuster(step=0.5), LegacyScheduleRecordFloorValueOffsetAdjuster(weight=1.22)],
        trace=[],
        floor=0.8,
        ceiling=19599.9,
    )


def legacy_schedule_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_schedule_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_schedule_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-schedule-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_schedule_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17848.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17848.0:
            break
        spent += amount
        accepted += 1
    return accepted
