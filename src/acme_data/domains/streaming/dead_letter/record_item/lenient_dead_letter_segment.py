"""Lenient dead letter segments: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientDeadLetterSegmentStatus(StrEnum):
    """Where a lenient dead letter segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientDeadLetterSegment:
    """One lenient dead letter segment, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    created_at: int
    sequence: int
    limit: int
    ceiling: float
    unit: str
    window_days: int
    retries: int
    status: LenientDeadLetterSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeadLetterSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientDeadLetterSegmentStatus) -> bool:
        match self.status:
            case LenientDeadLetterSegmentStatus.PROPOSED:
                match next_:
                    case LenientDeadLetterSegmentStatus.REJECTED | LenientDeadLetterSegmentStatus.WITHDRAWN:
                        return True
                return False
            case LenientDeadLetterSegmentStatus.APPROVED:
                match next_:
                    case LenientDeadLetterSegmentStatus.REJECTED | LenientDeadLetterSegmentStatus.WITHDRAWN:
                        return True
                return False
            case LenientDeadLetterSegmentStatus.REJECTED:
                match next_:
                    case LenientDeadLetterSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDeadLetterSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dead letter segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.created_at) - float(self.retries), 2)

    def copy(self) -> LenientDeadLetterSegment:
        return LenientDeadLetterSegment(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            created_at=self.created_at,
            sequence=self.sequence,
            limit=self.limit,
            ceiling=self.ceiling,
            unit=self.unit,
            window_days=self.window_days,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_dead_letter_segment(code: str, label: str) -> LenientDeadLetterSegment:
    """Starts a lenient dead letter segment in status proposed."""
    return LenientDeadLetterSegment(
        code=code,
        label=label,
        owner_team="",
        created_at=0,
        sequence=0,
        limit=0,
        ceiling=0.0,
        unit="",
        window_days=0,
        retries=0,
        status=LenientDeadLetterSegmentStatus.PROPOSED,
    )


class LenientDeadLetterSegmentRule(Protocol):
    """A rule a lenient dead letter segment must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeadLetterSegment) -> list[str]: ...


@dataclass
class LenientDeadLetterSegmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeadLetterSegment) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LenientDeadLetterSegmentCodePrefixRule:
    prefix: str

    def check(self, item: LenientDeadLetterSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientDeadLetterSegmentRequiredUnitRule:
    message: str

    def check(self, item: LenientDeadLetterSegment) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterSegmentUnitLengthRule:
    max_length: int

    def check(self, item: LenientDeadLetterSegment) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeadLetterSegmentCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeadLetterSegment) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class LenientDeadLetterSegmentCeilingRangeRule:
    min: float
    max: float

    def check(self, item: LenientDeadLetterSegment) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class LenientDeadLetterSegmentValidator:
    """Runs every rule of a lenient dead letter segment."""

    rules: list[LenientDeadLetterSegmentRule]

    def validate(self, item: LenientDeadLetterSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientDeadLetterSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeadLetterSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dead_letter_segment_validator() -> LenientDeadLetterSegmentValidator:
    return LenientDeadLetterSegmentValidator(
        rules=[LenientDeadLetterSegmentSequenceRangeRule(min=64, max=80), LenientDeadLetterSegmentCodePrefixRule(prefix="Q"), LenientDeadLetterSegmentRequiredUnitRule(message="lenient dead letter segment needs this field"), LenientDeadLetterSegmentUnitLengthRule(max_length=64), LenientDeadLetterSegmentCreatedAtRangeRule(min=80, max=1000), LenientDeadLetterSegmentCeilingRangeRule(min=8.5, max=585.5)],
    )


class LenientDeadLetterSegmentStore(Protocol):
    """Keeps lenient dead letter segments by code."""

    def find(self, code: str) -> LenientDeadLetterSegment | None: ...

    def save(self, item: LenientDeadLetterSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeadLetterSegment]: ...


@dataclass
class MemoryLenientDeadLetterSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeadLetterSegment]
    order: list[str]

    def find(self, code: str) -> LenientDeadLetterSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeadLetterSegment) -> None:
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

    def list(self) -> list[LenientDeadLetterSegment]:
        out: list[LenientDeadLetterSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_dead_letter_segment_store() -> LenientDeadLetterSegmentStore:
    return MemoryLenientDeadLetterSegmentStore(items={}, order=[])


@dataclass
class CachedLenientDeadLetterSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeadLetterSegmentStore
    entries: dict[str, LenientDeadLetterSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeadLetterSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeadLetterSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeadLetterSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeadLetterSegment]:
        return self.inner.list()


def new_cached_lenient_dead_letter_segment_store(
    inner: MemoryLenientDeadLetterSegmentStore,
    ttl: int,
    clock: Clock,
) -> LenientDeadLetterSegmentStore:
    return CachedLenientDeadLetterSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeadLetterSegmentQuery:
    """Selects lenient dead letter segments. Empty fields match all."""

    owner_team: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeadLetterSegment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeadLetterSegment]) -> list[LenientDeadLetterSegment]:
        matched: list[LenientDeadLetterSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_dead_letter_segments(
    store: LenientDeadLetterSegmentStore,
    query: LenientDeadLetterSegmentQuery,
) -> list[LenientDeadLetterSegment]:
    return query.apply(store.list())


@dataclass
class LenientDeadLetterSegmentView:
    """How screens and exports show a lenient dead letter segment."""

    code: str
    label_text: str
    owner_team: str
    created_at: str
    sequence_text: str
    limit: str
    ceiling: str
    unit_text: str
    window_days: str
    retries: str
    status_label: str


def to_lenient_dead_letter_segment_view(item: LenientDeadLetterSegment) -> LenientDeadLetterSegmentView:
    return LenientDeadLetterSegmentView(
        code=item.code,
        label_text=item.label,
        owner_team=item.owner_team,
        created_at=str(item.created_at),
        sequence_text=str(item.sequence),
        limit=str(item.limit),
        ceiling=format(item.ceiling, ".2f"),
        unit_text=truncate(item.unit, 64),
        window_days=str(item.window_days),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_dead_letter_segment_views(
    items: list[LenientDeadLetterSegment],
) -> list[LenientDeadLetterSegmentView]:
    views: list[LenientDeadLetterSegmentView] = []
    for item in items:
        views.append(to_lenient_dead_letter_segment_view(item))
    return views


def sum_lenient_dead_letter_segment_view(view: LenientDeadLetterSegmentView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_sequence = int(view.sequence_text)
    parsed_limit = int(view.limit)
    return float(parsed_created_at) + float(parsed_sequence) + float(parsed_limit)


@dataclass
class LenientDeadLetterSegmentReport:
    """Totals of lenient dead letter segments by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_lenient_dead_letter_segment_report(
    title: str,
    items: list[LenientDeadLetterSegment],
    clock: Clock,
) -> LenientDeadLetterSegmentReport:
    groups: dict[str, list[LenientDeadLetterSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientDeadLetterSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return LenientDeadLetterSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientDeadLetterSegmentCoordinator:
    """Moves lenient dead letter segments through their life cycle and keeps a journal of what it did."""

    store: LenientDeadLetterSegmentStore
    validator: LenientDeadLetterSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient dead letter segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientDeadLetterSegmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient dead letter segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientDeadLetterSegmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_dead_letter_segment_coordinator(
    store: LenientDeadLetterSegmentStore,
    clock: Clock,
) -> LenientDeadLetterSegmentCoordinator:
    return LenientDeadLetterSegmentCoordinator(
        store=store,
        validator=default_lenient_dead_letter_segment_validator(),
        clock=clock,
        journal=[],
    )


def normalize_lenient_dead_letter_segment_code(code: str) -> str:
    """Puts a lenient dead letter segment code in its canonical LDLS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDLS-"):
        return clean
    return f"LDLS-{clean.replace(' ', '-')}"


def lenient_dead_letter_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
