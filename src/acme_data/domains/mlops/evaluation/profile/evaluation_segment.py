"""Evaluation segments: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationSegmentStatus(StrEnum):
    """Where a evaluation segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class EvaluationSegment:
    """A evaluation segment as the evaluation team keeps it."""

    code: str
    name: str
    maximum: float
    sequence: int
    title: str
    bytes_scanned: int
    locale: str
    expires_at: int
    duration_minutes: int
    sample_rate: float
    revision: int
    status: EvaluationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: EvaluationSegmentStatus) -> bool:
        match self.status:
            case EvaluationSegmentStatus.PLANNED:
                match next_:
                    case EvaluationSegmentStatus.COMPLETED | EvaluationSegmentStatus.CANCELLED:
                        return True
                return False
            case EvaluationSegmentStatus.SCHEDULED:
                return next_ == EvaluationSegmentStatus.IN_PROGRESS
            case EvaluationSegmentStatus.IN_PROGRESS:
                match next_:
                    case EvaluationSegmentStatus.CANCELLED:
                        return True
                return False
            case EvaluationSegmentStatus.COMPLETED:
                match next_:
                    case EvaluationSegmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.revision), 2)

    def copy(self) -> EvaluationSegment:
        return EvaluationSegment(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            sequence=self.sequence,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            locale=self.locale,
            expires_at=self.expires_at,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_evaluation_segment(code: str, name: str) -> EvaluationSegment:
    """Starts a evaluation segment in status planned."""
    return EvaluationSegment(
        code=code,
        name=name,
        maximum=0.0,
        sequence=0,
        title="",
        bytes_scanned=0,
        locale="",
        expires_at=0,
        duration_minutes=0,
        sample_rate=0.0,
        revision=0,
        status=EvaluationSegmentStatus.PLANNED,
    )


class EvaluationSegmentRule(Protocol):
    """A rule a evaluation segment must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationSegment) -> list[str]: ...


@dataclass
class EvaluationSegmentNameLengthRule:
    max_length: int

    def check(self, item: EvaluationSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationSegmentCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationSegmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationSegment) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationSegmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationSegment) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class EvaluationSegmentValidator:
    """Runs every rule of a evaluation segment."""

    rules: list[EvaluationSegmentRule]

    def validate(self, item: EvaluationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_segment_validator() -> EvaluationSegmentValidator:
    return EvaluationSegmentValidator(
        rules=[EvaluationSegmentNameLengthRule(max_length=255), EvaluationSegmentCodeLengthRule(max_length=86400), EvaluationSegmentSequenceRangeRule(min=64, max=120), EvaluationSegmentBytesScannedRangeRule(min=255, max=3600)],
    )


class EvaluationSegmentStore(Protocol):
    """Keeps evaluation segments by code."""

    def find(self, code: str) -> EvaluationSegment | None: ...

    def save(self, item: EvaluationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationSegment]: ...


@dataclass
class MemoryEvaluationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationSegment]
    order: list[str]

    def find(self, code: str) -> EvaluationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationSegment) -> None:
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

    def list(self) -> list[EvaluationSegment]:
        out: list[EvaluationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_segment_store() -> EvaluationSegmentStore:
    return MemoryEvaluationSegmentStore(items={}, order=[])


@dataclass
class CachedEvaluationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationSegmentStore
    entries: dict[str, EvaluationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationSegment]:
        return self.inner.list()


def new_cached_evaluation_segment_store(
    inner: MemoryEvaluationSegmentStore,
    ttl: int,
    clock: Clock,
) -> EvaluationSegmentStore:
    return CachedEvaluationSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationSegmentQuery:
    """Selects evaluation segments. Empty fields match all."""

    locale: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationSegment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationSegment]) -> list[EvaluationSegment]:
        matched: list[EvaluationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_segments(
    store: EvaluationSegmentStore,
    query: EvaluationSegmentQuery,
) -> list[EvaluationSegment]:
    return query.apply(store.list())


@dataclass
class EvaluationSegmentReport:
    """Totals of evaluation segments by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_evaluation_segment_report(
    title: str,
    items: list[EvaluationSegment],
    clock: Clock,
) -> EvaluationSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class EvaluationSegmentDesk:
    """Moves evaluation segments through their life cycle and keeps a journal of what it did."""

    store: EvaluationSegmentStore
    validator: EvaluationSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationSegmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationSegmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_evaluation_segment_desk(store: EvaluationSegmentStore, clock: Clock) -> EvaluationSegmentDesk:
    return EvaluationSegmentDesk(
        store=store,
        validator=default_evaluation_segment_validator(),
        clock=clock,
        journal=[],
    )


def evaluation_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def evaluation_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def evaluation_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_evaluation_segment_code(code: str) -> str:
    """Puts a evaluation segment code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"
