"""Strict dead letter segments: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.plan_segment.capped_partition_plan_snapshot import (
    CappedPartitionPlanSnapshot,
)
from acme_data.domains.streaming.partition_plan.plan_segment.pending_partition_plan_segment import (
    pending_partition_plan_segment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictDeadLetterSegmentStatus(StrEnum):
    """Where a strict dead letter segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictDeadLetterSegment:
    """The record of a strict dead letter segment and its current status."""

    code: str
    label: str
    cost: float
    schema_version: int
    job_id: str
    phone: str
    null_ratio: float
    channel: str
    status: StrictDeadLetterSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeadLetterSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictDeadLetterSegmentStatus) -> bool:
        match self.status:
            case StrictDeadLetterSegmentStatus.PROPOSED:
                match next_:
                    case StrictDeadLetterSegmentStatus.WITHDRAWN:
                        return True
                return False
            case StrictDeadLetterSegmentStatus.APPROVED:
                match next_:
                    case StrictDeadLetterSegmentStatus.REJECTED | StrictDeadLetterSegmentStatus.WITHDRAWN:
                        return True
                return False
            case StrictDeadLetterSegmentStatus.REJECTED:
                return next_ == StrictDeadLetterSegmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: StrictDeadLetterSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict dead letter segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(self.cost + self.null_ratio, 2)

    def copy(self) -> StrictDeadLetterSegment:
        return StrictDeadLetterSegment(
            code=self.code,
            label=self.label,
            cost=self.cost,
            schema_version=self.schema_version,
            job_id=self.job_id,
            phone=self.phone,
            null_ratio=self.null_ratio,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_dead_letter_segment(code: str, label: str) -> StrictDeadLetterSegment:
    """Starts a strict dead letter segment in status proposed."""
    return StrictDeadLetterSegment(
        code=code,
        label=label,
        cost=0.0,
        schema_version=0,
        job_id="",
        phone="",
        null_ratio=0.0,
        channel="",
        status=StrictDeadLetterSegmentStatus.PROPOSED,
    )


class StrictDeadLetterSegmentRule(Protocol):
    """A rule a strict dead letter segment must pass. Check returns its problems, or none."""

    def check(self, item: StrictDeadLetterSegment) -> list[str]: ...


@dataclass
class StrictDeadLetterSegmentPhoneLengthRule:
    max_length: int

    def check(self, item: StrictDeadLetterSegment) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeadLetterSegmentLabelLengthRule:
    max_length: int

    def check(self, item: StrictDeadLetterSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeadLetterSegmentRequiredJobIdRule:
    message: str

    def check(self, item: StrictDeadLetterSegment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDeadLetterSegmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictDeadLetterSegment) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictDeadLetterSegmentValidator:
    """Runs every rule of a strict dead letter segment."""

    rules: list[StrictDeadLetterSegmentRule]

    def validate(self, item: StrictDeadLetterSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictDeadLetterSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDeadLetterSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_dead_letter_segment_validator() -> StrictDeadLetterSegmentValidator:
    return StrictDeadLetterSegmentValidator(
        rules=[StrictDeadLetterSegmentPhoneLengthRule(max_length=80), StrictDeadLetterSegmentLabelLengthRule(max_length=120), StrictDeadLetterSegmentRequiredJobIdRule(message="strict dead letter segment needs an entry"), StrictDeadLetterSegmentNullRatioRangeRule(min=4.3, max=4582.3)],
    )


class StrictDeadLetterSegmentStore(Protocol):
    """Keeps strict dead letter segments by code."""

    def find(self, code: str) -> StrictDeadLetterSegment | None: ...

    def save(self, item: StrictDeadLetterSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDeadLetterSegment]: ...


@dataclass
class MemoryStrictDeadLetterSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDeadLetterSegment]
    order: list[str]

    def find(self, code: str) -> StrictDeadLetterSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDeadLetterSegment) -> None:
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

    def list(self) -> list[StrictDeadLetterSegment]:
        out: list[StrictDeadLetterSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_dead_letter_segment_store() -> StrictDeadLetterSegmentStore:
    return MemoryStrictDeadLetterSegmentStore(items={}, order=[])


@dataclass
class CachedStrictDeadLetterSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDeadLetterSegmentStore
    entries: dict[str, StrictDeadLetterSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDeadLetterSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDeadLetterSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDeadLetterSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDeadLetterSegment]:
        return self.inner.list()


def new_cached_strict_dead_letter_segment_store(
    inner: MemoryStrictDeadLetterSegmentStore,
    ttl: int,
    clock: Clock,
) -> StrictDeadLetterSegmentStore:
    return CachedStrictDeadLetterSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDeadLetterSegmentQuery:
    """Selects strict dead letter segments. Empty fields match all."""

    channel: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDeadLetterSegment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDeadLetterSegment]) -> list[StrictDeadLetterSegment]:
        matched: list[StrictDeadLetterSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_dead_letter_segments(
    store: StrictDeadLetterSegmentStore,
    query: StrictDeadLetterSegmentQuery,
) -> list[StrictDeadLetterSegment]:
    return query.apply(store.list())


@dataclass
class StrictDeadLetterSegmentReport:
    """Totals of strict dead letter segments by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_strict_dead_letter_segment_report(
    title: str,
    items: list[StrictDeadLetterSegment],
    clock: Clock,
) -> StrictDeadLetterSegmentReport:
    groups: dict[str, list[StrictDeadLetterSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictDeadLetterSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return StrictDeadLetterSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_dead_letter_segment_code(code: str) -> str:
    """Puts a strict dead letter segment code in its canonical SDLS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDLS-"):
        return clean
    return f"SDLS-{clean.replace(' ', '-')}"


def strict_dead_letter_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_dead_letter_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_capped_partition_plan_snapshots_for_segment(
    items: list[CappedPartitionPlanSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_strict_dead_letter_segments_from_snapshot(
    items: list[CappedPartitionPlanSnapshot],
) -> list[StrictDeadLetterSegment]:
    out: list[StrictDeadLetterSegment] = []
    for item in items:
        derived = new_strict_dead_letter_segment(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_strict_dead_letter_segment(item: StrictDeadLetterSegment) -> float:
    return pending_partition_plan_segment_weight(4, True)
