"""Primary dimension segments: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryDimensionSegmentStatus(StrEnum):
    """Where a primary dimension segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryDimensionSegment:
    """The record of a primary dimension segment and its current status."""

    code: str
    name: str
    limit: int
    approved: bool
    description: str
    score: float
    checksum: str
    duration_minutes: int
    segment: str
    batch_size: int
    tags: list[str]
    status: PrimaryDimensionSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDimensionSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDimensionSegmentStatus) -> bool:
        match self.status:
            case PrimaryDimensionSegmentStatus.REQUESTED:
                return next_ == PrimaryDimensionSegmentStatus.EXPIRED
            case PrimaryDimensionSegmentStatus.GRANTED:
                return next_ == PrimaryDimensionSegmentStatus.EXPIRED
            case PrimaryDimensionSegmentStatus.REVOKED:
                return next_ == PrimaryDimensionSegmentStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryDimensionSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dimension segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary dimension segment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.duration_minutes) - float(self.batch_size), 2)

    def copy(self) -> PrimaryDimensionSegment:
        return PrimaryDimensionSegment(
            code=self.code,
            name=self.name,
            limit=self.limit,
            approved=self.approved,
            description=self.description,
            score=self.score,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            segment=self.segment,
            batch_size=self.batch_size,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_dimension_segment(code: str, name: str) -> PrimaryDimensionSegment:
    """Starts a primary dimension segment in status requested."""
    return PrimaryDimensionSegment(
        code=code,
        name=name,
        limit=0,
        approved=False,
        description="",
        score=0.0,
        checksum="",
        duration_minutes=0,
        segment="",
        batch_size=0,
        tags=[],
        status=PrimaryDimensionSegmentStatus.REQUESTED,
    )


class PrimaryDimensionSegmentRule(Protocol):
    """A rule a primary dimension segment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDimensionSegment) -> list[str]: ...


@dataclass
class PrimaryDimensionSegmentAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: PrimaryDimensionSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is below minimum"]
        return []


@dataclass
class PrimaryDimensionSegmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryDimensionSegment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryDimensionSegmentDescriptionLengthRule:
    max_length: int

    def check(self, item: PrimaryDimensionSegment) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDimensionSegmentNameLengthRule:
    max_length: int

    def check(self, item: PrimaryDimensionSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDimensionSegmentValidator:
    """Runs every rule of a primary dimension segment."""

    rules: list[PrimaryDimensionSegmentRule]

    def validate(self, item: PrimaryDimensionSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryDimensionSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDimensionSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_dimension_segment_validator() -> PrimaryDimensionSegmentValidator:
    return PrimaryDimensionSegmentValidator(
        rules=[PrimaryDimensionSegmentAllowedChecksumRule(allowed=["scheduled", "scheduled"]), PrimaryDimensionSegmentScoreRangeRule(min=9.4, max=2364.5), PrimaryDimensionSegmentDescriptionLengthRule(max_length=32), PrimaryDimensionSegmentNameLengthRule(max_length=86400)],
    )


class PrimaryDimensionSegmentStore(Protocol):
    """Keeps primary dimension segments by code."""

    def find(self, code: str) -> PrimaryDimensionSegment | None: ...

    def save(self, item: PrimaryDimensionSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDimensionSegment]: ...


@dataclass
class MemoryPrimaryDimensionSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDimensionSegment]
    order: list[str]

    def find(self, code: str) -> PrimaryDimensionSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDimensionSegment) -> None:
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

    def list(self) -> list[PrimaryDimensionSegment]:
        out: list[PrimaryDimensionSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_dimension_segment_store() -> PrimaryDimensionSegmentStore:
    return MemoryPrimaryDimensionSegmentStore(items={}, order=[])


@dataclass
class CachedPrimaryDimensionSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDimensionSegmentStore
    entries: dict[str, PrimaryDimensionSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDimensionSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDimensionSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDimensionSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDimensionSegment]:
        return self.inner.list()


def new_cached_primary_dimension_segment_store(
    inner: MemoryPrimaryDimensionSegmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDimensionSegmentStore:
    return CachedPrimaryDimensionSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDimensionSegmentQuery:
    """Selects primary dimension segments. Empty fields match all."""

    segment: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDimensionSegment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDimensionSegment]) -> list[PrimaryDimensionSegment]:
        matched: list[PrimaryDimensionSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_dimension_segments(
    store: PrimaryDimensionSegmentStore,
    query: PrimaryDimensionSegmentQuery,
) -> list[PrimaryDimensionSegment]:
    return query.apply(store.list())


@dataclass
class PrimaryDimensionSegmentReport:
    """Totals of primary dimension segments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_primary_dimension_segment_report(
    title: str,
    items: list[PrimaryDimensionSegment],
    clock: Clock,
) -> PrimaryDimensionSegmentReport:
    groups: dict[str, list[PrimaryDimensionSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryDimensionSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return PrimaryDimensionSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryDimensionSegmentWorkflow:
    """Moves primary dimension segments through their life cycle and keeps a journal of what it did."""

    store: PrimaryDimensionSegmentStore
    validator: PrimaryDimensionSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dimension segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryDimensionSegmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dimension segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryDimensionSegmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_primary_dimension_segment_workflow(
    store: PrimaryDimensionSegmentStore,
    clock: Clock,
) -> PrimaryDimensionSegmentWorkflow:
    return PrimaryDimensionSegmentWorkflow(
        store=store,
        validator=default_primary_dimension_segment_validator(),
        clock=clock,
        journal=[],
    )


def primary_dimension_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_dimension_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def primary_dimension_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17610.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17610.0:
            break
        spent += amount
        accepted += 1
    return accepted
