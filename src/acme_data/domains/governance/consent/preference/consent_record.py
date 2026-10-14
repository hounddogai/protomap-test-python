"""Consent records: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ConsentRecordStatus(StrEnum):
    """Where a consent record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsentRecord:
    """The record of a consent record and its current status."""

    code: str
    name: str
    reviewer: str
    quantity: int
    grace_days: int
    channel: str
    partition: str
    active: bool
    title: str
    status: ConsentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsentRecordStatus) -> bool:
        match self.status:
            case ConsentRecordStatus.PLANNED:
                return next_ == ConsentRecordStatus.SCHEDULED
            case ConsentRecordStatus.SCHEDULED:
                match next_:
                    case ConsentRecordStatus.IN_PROGRESS:
                        return True
                return False
            case ConsentRecordStatus.IN_PROGRESS:
                match next_:
                    case ConsentRecordStatus.COMPLETED | ConsentRecordStatus.CANCELLED:
                        return True
                return False
            case ConsentRecordStatus.COMPLETED:
                match next_:
                    case ConsentRecordStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(float(self.grace_days) - float(self.quantity), 2)

    def copy(self) -> ConsentRecord:
        return ConsentRecord(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            quantity=self.quantity,
            grace_days=self.grace_days,
            channel=self.channel,
            partition=self.partition,
            active=self.active,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_consent_record(code: str, name: str) -> ConsentRecord:
    """Starts a consent record in status planned."""
    return ConsentRecord(
        code=code,
        name=name,
        reviewer="",
        quantity=0,
        grace_days=0,
        channel="",
        partition="",
        active=False,
        title="",
        status=ConsentRecordStatus.PLANNED,
    )


class ConsentRecordRule(Protocol):
    """A rule a consent record must pass. Check returns its problems, or none."""

    def check(self, item: ConsentRecord) -> list[str]: ...


@dataclass
class ConsentRecordRequiredNameRule:
    message: str

    def check(self, item: ConsentRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentRecordQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ConsentRecord) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentRecordNameLengthRule:
    max_length: int

    def check(self, item: ConsentRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentRecordReviewerLengthRule:
    max_length: int

    def check(self, item: ConsentRecord) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentRecordRequiredChannelRule:
    message: str

    def check(self, item: ConsentRecord) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentRecordChannelLengthRule:
    max_length: int

    def check(self, item: ConsentRecord) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentRecordValidator:
    """Runs every rule of a consent record."""

    rules: list[ConsentRecordRule]

    def validate(self, item: ConsentRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_record_validator() -> ConsentRecordValidator:
    return ConsentRecordValidator(
        rules=[ConsentRecordRequiredNameRule(message="consent record needs this field"), ConsentRecordQuantityRangeRule(min=16, max=64), ConsentRecordNameLengthRule(max_length=1000), ConsentRecordReviewerLengthRule(max_length=32), ConsentRecordRequiredChannelRule(message="consent record needs an entry"), ConsentRecordChannelLengthRule(max_length=32)],
    )


class ConsentRecordStore(Protocol):
    """Keeps consent records by code."""

    def find(self, code: str) -> ConsentRecord | None: ...

    def save(self, item: ConsentRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentRecord]: ...


@dataclass
class MemoryConsentRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentRecord]
    order: list[str]

    def find(self, code: str) -> ConsentRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentRecord) -> None:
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

    def list(self) -> list[ConsentRecord]:
        out: list[ConsentRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_record_store() -> ConsentRecordStore:
    return MemoryConsentRecordStore(items={}, order=[])


@dataclass
class CachedConsentRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentRecordStore
    entries: dict[str, ConsentRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentRecord]:
        return self.inner.list()


def new_cached_consent_record_store(inner: MemoryConsentRecordStore, ttl: int, clock: Clock) -> ConsentRecordStore:
    return CachedConsentRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentRecordQuery:
    """Selects consent records. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentRecord]) -> list[ConsentRecord]:
        matched: list[ConsentRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_records(store: ConsentRecordStore, query: ConsentRecordQuery) -> list[ConsentRecord]:
    return query.apply(store.list())


class ConsentRecordModifier(Protocol):
    """One step of the consent record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentRecord, value: float) -> float: ...


@dataclass
class MinimumConsentRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelConsentRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ConsentRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentConsentRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapConsentRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsentRecordEngine:
    """Runs the consent record steps in order and keeps a trace of each."""

    steps: list[ConsentRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentRecord) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ConsentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_record_engine() -> ConsentRecordEngine:
    return ConsentRecordEngine(
        steps=[MinimumConsentRecordAdjuster(minimum=44.4), ChannelConsentRecordAdjuster(factors={"south": 1.05}), PercentConsentRecordAdjuster(percent=-3.4), CapConsentRecordAdjuster(cap=26764.0)],
        trace=[],
        floor=3.4,
        ceiling=79631.3,
    )


@dataclass
class ConsentRecordView:
    """How screens and exports show a consent record."""

    code: str
    name_text: str
    reviewer_text: str
    quantity_text: str
    grace_days: str
    channel_text: str
    partition: str
    active: str
    title: str
    status_label: str


def to_consent_record_view(item: ConsentRecord) -> ConsentRecordView:
    return ConsentRecordView(
        code=truncate(item.code, 80),
        name_text=item.name,
        reviewer_text=item.reviewer,
        quantity_text=str(item.quantity),
        grace_days=str(item.grace_days),
        channel_text=truncate(item.channel, 80),
        partition=truncate(item.partition, 64),
        active=f"{item.active}",
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_consent_record_views(items: list[ConsentRecord]) -> list[ConsentRecordView]:
    views: list[ConsentRecordView] = []
    for item in items:
        views.append(to_consent_record_view(item))
    return views


def sum_consent_record_view(view: ConsentRecordView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_quantity) + float(parsed_grace_days)


def consent_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def consent_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
