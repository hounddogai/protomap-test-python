"""Quarantine segments: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.mapping.quarantine_mapping import quarantine_mapping_bucket
from acme_data.domains.quality.quarantine.mapping.quarantine_preference import QuarantinePreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QuarantineSegmentStatus(StrEnum):
    """Where a quarantine segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QuarantineSegment:
    """The record of a quarantine segment and its current status."""

    code: str
    name: str
    retries: int
    channel: str
    created_at: int
    limit: int
    revision: int
    null_ratio: float
    job_id: str
    window_days: int
    status: QuarantineSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QuarantineSegmentStatus) -> bool:
        match self.status:
            case QuarantineSegmentStatus.NEW:
                return next_ == QuarantineSegmentStatus.QUEUED
            case QuarantineSegmentStatus.QUEUED:
                match next_:
                    case QuarantineSegmentStatus.DONE:
                        return True
                return False
            case QuarantineSegmentStatus.RUNNING:
                return next_ == QuarantineSegmentStatus.DONE or next_ == QuarantineSegmentStatus.FAILED
            case QuarantineSegmentStatus.DONE:
                match next_:
                    case QuarantineSegmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'quarantine segment'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.created_at) + float(self.revision), 2)

    def copy(self) -> QuarantineSegment:
        return QuarantineSegment(
            code=self.code,
            name=self.name,
            retries=self.retries,
            channel=self.channel,
            created_at=self.created_at,
            limit=self.limit,
            revision=self.revision,
            null_ratio=self.null_ratio,
            job_id=self.job_id,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_quarantine_segment(code: str, name: str) -> QuarantineSegment:
    """Starts a quarantine segment in status new."""
    return QuarantineSegment(
        code=code,
        name=name,
        retries=0,
        channel="",
        created_at=0,
        limit=0,
        revision=0,
        null_ratio=0.0,
        job_id="",
        window_days=0,
        status=QuarantineSegmentStatus.NEW,
    )


class QuarantineSegmentRule(Protocol):
    """A rule a quarantine segment must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineSegment) -> list[str]: ...


@dataclass
class QuarantineSegmentChannelLengthRule:
    max_length: int

    def check(self, item: QuarantineSegment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineSegmentCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineSegment) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineSegmentCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineSegmentValidator:
    """Runs every rule of a quarantine segment."""

    rules: list[QuarantineSegmentRule]

    def validate(self, item: QuarantineSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_segment_validator() -> QuarantineSegmentValidator:
    return QuarantineSegmentValidator(
        rules=[QuarantineSegmentChannelLengthRule(max_length=255), QuarantineSegmentCreatedAtRangeRule(min=32, max=255), QuarantineSegmentCodeLengthRule(max_length=86400)],
    )


class QuarantineSegmentStore(Protocol):
    """Keeps quarantine segments by code."""

    def find(self, code: str) -> QuarantineSegment | None: ...

    def save(self, item: QuarantineSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineSegment]: ...


@dataclass
class MemoryQuarantineSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineSegment]
    order: list[str]

    def find(self, code: str) -> QuarantineSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineSegment) -> None:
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

    def list(self) -> list[QuarantineSegment]:
        out: list[QuarantineSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_segment_store() -> QuarantineSegmentStore:
    return MemoryQuarantineSegmentStore(items={}, order=[])


@dataclass
class CachedQuarantineSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineSegmentStore
    entries: dict[str, QuarantineSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineSegment]:
        return self.inner.list()


def new_cached_quarantine_segment_store(
    inner: MemoryQuarantineSegmentStore,
    ttl: int,
    clock: Clock,
) -> QuarantineSegmentStore:
    return CachedQuarantineSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineSegmentQuery:
    """Selects quarantine segments. Empty fields match all."""

    channel: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineSegment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineSegment]) -> list[QuarantineSegment]:
        matched: list[QuarantineSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_segments(
    store: QuarantineSegmentStore,
    query: QuarantineSegmentQuery,
) -> list[QuarantineSegment]:
    return query.apply(store.list())


@dataclass
class QuarantineSegmentView:
    """How screens and exports show a quarantine segment."""

    code_text: str
    name_text: str
    retries_text: str
    channel_text: str
    created_at: str
    limit_text: str
    revision: str
    null_ratio: str
    job_id: str
    window_days: str
    status_label: str


def to_quarantine_segment_view(item: QuarantineSegment) -> QuarantineSegmentView:
    return QuarantineSegmentView(
        code_text=item.code,
        name_text=item.name,
        retries_text=str(item.retries),
        channel_text=item.channel,
        created_at=str(item.created_at),
        limit_text=str(item.limit),
        revision=str(item.revision),
        null_ratio=format(item.null_ratio, ".2f"),
        job_id=truncate(item.job_id, 40),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_segment_views(items: list[QuarantineSegment]) -> list[QuarantineSegmentView]:
    views: list[QuarantineSegmentView] = []
    for item in items:
        views.append(to_quarantine_segment_view(item))
    return views


def sum_quarantine_segment_view(view: QuarantineSegmentView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_created_at = int(view.created_at)
    parsed_limit = int(view.limit_text)
    return float(parsed_retries) + float(parsed_created_at) + float(parsed_limit)


@dataclass
class QuarantineSegmentCoordinator:
    """Moves quarantine segments through their life cycle and keeps a journal of what it did."""

    store: QuarantineSegmentStore
    validator: QuarantineSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineSegmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineSegmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_quarantine_segment_coordinator(store: QuarantineSegmentStore, clock: Clock) -> QuarantineSegmentCoordinator:
    return QuarantineSegmentCoordinator(
        store=store,
        validator=default_quarantine_segment_validator(),
        clock=clock,
        journal=[],
    )


def probe_quarantine_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_quarantine_segment_code(code: str) -> str:
    """Puts a quarantine segment code in its canonical QS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QS-"):
        return clean
    return f"QS-{clean.replace(' ', '-')}"


def quarantine_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_quarantine_preferences_for_segment(items: list[QuarantinePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_quarantine_segments_from_preference(items: list[QuarantinePreference]) -> list[QuarantineSegment]:
    out: list[QuarantineSegment] = []
    for item in items:
        derived = new_quarantine_segment(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_quarantine_segment(item: QuarantineSegment) -> str:
    return quarantine_mapping_bucket(item.projected_volume())
