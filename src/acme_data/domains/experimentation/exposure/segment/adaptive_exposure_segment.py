"""Adaptive exposure segments: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveExposureSegmentStatus(StrEnum):
    """Where a adaptive exposure segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveExposureSegment:
    """A adaptive exposure segment as the exposure team keeps it."""

    code: str
    label: str
    unit: str
    ends_at: int
    category: str
    status: AdaptiveExposureSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExposureSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExposureSegmentStatus) -> bool:
        match self.status:
            case AdaptiveExposureSegmentStatus.OPEN:
                return next_ == AdaptiveExposureSegmentStatus.REOPENED or next_ == AdaptiveExposureSegmentStatus.ARCHIVED
            case AdaptiveExposureSegmentStatus.IN_REVIEW:
                return next_ == AdaptiveExposureSegmentStatus.RESOLVED or next_ == AdaptiveExposureSegmentStatus.REOPENED
            case AdaptiveExposureSegmentStatus.RESOLVED:
                return next_ == AdaptiveExposureSegmentStatus.REOPENED or next_ == AdaptiveExposureSegmentStatus.ARCHIVED
            case AdaptiveExposureSegmentStatus.REOPENED:
                match next_:
                    case AdaptiveExposureSegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExposureSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive exposure segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive exposure segment'} {self.code}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> AdaptiveExposureSegment:
        return AdaptiveExposureSegment(
            code=self.code,
            label=self.label,
            unit=self.unit,
            ends_at=self.ends_at,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_exposure_segment(code: str, label: str) -> AdaptiveExposureSegment:
    """Starts a adaptive exposure segment in status open."""
    return AdaptiveExposureSegment(
        code=code,
        label=label,
        unit="",
        ends_at=0,
        category="",
        status=AdaptiveExposureSegmentStatus.OPEN,
    )


class AdaptiveExposureSegmentRule(Protocol):
    """A rule a adaptive exposure segment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExposureSegment) -> list[str]: ...


@dataclass
class AdaptiveExposureSegmentAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveExposureSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class AdaptiveExposureSegmentEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveExposureSegment) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveExposureSegmentRequiredUnitRule:
    message: str

    def check(self, item: AdaptiveExposureSegment) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExposureSegmentUnitLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureSegment) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureSegmentValidator:
    """Runs every rule of a adaptive exposure segment."""

    rules: list[AdaptiveExposureSegmentRule]

    def validate(self, item: AdaptiveExposureSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExposureSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExposureSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_exposure_segment_validator() -> AdaptiveExposureSegmentValidator:
    return AdaptiveExposureSegmentValidator(
        rules=[AdaptiveExposureSegmentAllowedLabelRule(allowed=[]), AdaptiveExposureSegmentEndsAtRangeRule(min=64, max=80), AdaptiveExposureSegmentRequiredUnitRule(message="adaptive exposure segment needs a value"), AdaptiveExposureSegmentUnitLengthRule(max_length=32)],
    )


class AdaptiveExposureSegmentStore(Protocol):
    """Keeps adaptive exposure segments by code."""

    def find(self, code: str) -> AdaptiveExposureSegment | None: ...

    def save(self, item: AdaptiveExposureSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExposureSegment]: ...


@dataclass
class MemoryAdaptiveExposureSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExposureSegment]
    order: list[str]

    def find(self, code: str) -> AdaptiveExposureSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExposureSegment) -> None:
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

    def list(self) -> list[AdaptiveExposureSegment]:
        out: list[AdaptiveExposureSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_exposure_segment_store() -> AdaptiveExposureSegmentStore:
    return MemoryAdaptiveExposureSegmentStore(items={}, order=[])


@dataclass
class CachedAdaptiveExposureSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExposureSegmentStore
    entries: dict[str, AdaptiveExposureSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExposureSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExposureSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExposureSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExposureSegment]:
        return self.inner.list()


def new_cached_adaptive_exposure_segment_store(
    inner: MemoryAdaptiveExposureSegmentStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExposureSegmentStore:
    return CachedAdaptiveExposureSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExposureSegmentQuery:
    """Selects adaptive exposure segments. Empty fields match all."""

    unit: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExposureSegment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExposureSegment]) -> list[AdaptiveExposureSegment]:
        matched: list[AdaptiveExposureSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_exposure_segments(
    store: AdaptiveExposureSegmentStore,
    query: AdaptiveExposureSegmentQuery,
) -> list[AdaptiveExposureSegment]:
    return query.apply(store.list())


@dataclass
class AdaptiveExposureSegmentDesk:
    """Moves adaptive exposure segments through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExposureSegmentStore
    validator: AdaptiveExposureSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExposureSegmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExposureSegmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_exposure_segment_desk(
    store: AdaptiveExposureSegmentStore,
    clock: Clock,
) -> AdaptiveExposureSegmentDesk:
    return AdaptiveExposureSegmentDesk(
        store=store,
        validator=default_adaptive_exposure_segment_validator(),
        clock=clock,
        journal=[],
    )


def probe_adaptive_exposure_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-exposure-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_exposure_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
