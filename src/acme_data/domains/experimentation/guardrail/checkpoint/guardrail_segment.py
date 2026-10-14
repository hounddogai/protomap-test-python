"""Guardrail segments: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailSegmentStatus(StrEnum):
    """Where a guardrail segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GuardrailSegment:
    """One guardrail segment, with what the planners need to act on it."""

    code: str
    label: str
    drift: float
    starts_at: int
    checksum: str
    accuracy: float
    discount: float
    status: GuardrailSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GuardrailSegmentStatus) -> bool:
        match self.status:
            case GuardrailSegmentStatus.IDLE:
                return next_ == GuardrailSegmentStatus.DRAINING
            case GuardrailSegmentStatus.WARMING:
                return next_ == GuardrailSegmentStatus.DRAINING
            case GuardrailSegmentStatus.READY:
                return next_ == GuardrailSegmentStatus.STOPPED
            case GuardrailSegmentStatus.DRAINING:
                return next_ == GuardrailSegmentStatus.STOPPED
        return False

    def move_to(self, next_: GuardrailSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(float(self.starts_at) - self.discount, 2)

    def copy(self) -> GuardrailSegment:
        return GuardrailSegment(
            code=self.code,
            label=self.label,
            drift=self.drift,
            starts_at=self.starts_at,
            checksum=self.checksum,
            accuracy=self.accuracy,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_guardrail_segment(code: str, label: str) -> GuardrailSegment:
    """Starts a guardrail segment in status idle."""
    return GuardrailSegment(
        code=code,
        label=label,
        drift=0.0,
        starts_at=0,
        checksum="",
        accuracy=0.0,
        discount=0.0,
        status=GuardrailSegmentStatus.IDLE,
    )


class GuardrailSegmentRule(Protocol):
    """A rule a guardrail segment must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailSegment) -> list[str]: ...


@dataclass
class GuardrailSegmentAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailSegment) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class GuardrailSegmentAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: GuardrailSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is stale"]
        return []


@dataclass
class GuardrailSegmentLabelLengthRule:
    max_length: int

    def check(self, item: GuardrailSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailSegmentDiscountRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailSegment) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailSegmentChecksumLengthRule:
    max_length: int

    def check(self, item: GuardrailSegment) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailSegmentDriftRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailSegment) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class GuardrailSegmentValidator:
    """Runs every rule of a guardrail segment."""

    rules: list[GuardrailSegmentRule]

    def validate(self, item: GuardrailSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_segment_validator() -> GuardrailSegmentValidator:
    return GuardrailSegmentValidator(
        rules=[GuardrailSegmentAccuracyRangeRule(min=6.3, max=2102.3), GuardrailSegmentAllowedChecksumRule(allowed=["batched", "lenient"]), GuardrailSegmentLabelLengthRule(max_length=86400), GuardrailSegmentDiscountRangeRule(min=5.6, max=4246.1), GuardrailSegmentChecksumLengthRule(max_length=64), GuardrailSegmentDriftRangeRule(min=2.9, max=3356.2)],
    )


class GuardrailSegmentStore(Protocol):
    """Keeps guardrail segments by code."""

    def find(self, code: str) -> GuardrailSegment | None: ...

    def save(self, item: GuardrailSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailSegment]: ...


@dataclass
class MemoryGuardrailSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailSegment]
    order: list[str]

    def find(self, code: str) -> GuardrailSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailSegment) -> None:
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

    def list(self) -> list[GuardrailSegment]:
        out: list[GuardrailSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_segment_store() -> GuardrailSegmentStore:
    return MemoryGuardrailSegmentStore(items={}, order=[])


@dataclass
class CachedGuardrailSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailSegmentStore
    entries: dict[str, GuardrailSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailSegment]:
        return self.inner.list()


def new_cached_guardrail_segment_store(
    inner: MemoryGuardrailSegmentStore,
    ttl: int,
    clock: Clock,
) -> GuardrailSegmentStore:
    return CachedGuardrailSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailSegmentQuery:
    """Selects guardrail segments. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailSegment]) -> list[GuardrailSegment]:
        matched: list[GuardrailSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_segments(store: GuardrailSegmentStore, query: GuardrailSegmentQuery) -> list[GuardrailSegment]:
    return query.apply(store.list())


@dataclass
class GuardrailSegmentView:
    """How screens and exports show a guardrail segment."""

    code: str
    label: str
    drift: str
    starts_at_text: str
    checksum_text: str
    accuracy: str
    discount: str
    status_label: str


def to_guardrail_segment_view(item: GuardrailSegment) -> GuardrailSegmentView:
    return GuardrailSegmentView(
        code=item.code,
        label=truncate(item.label, 80),
        drift=format(item.drift, ".2f"),
        starts_at_text=str(item.starts_at),
        checksum_text=item.checksum,
        accuracy=format(item.accuracy, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_segment_views(items: list[GuardrailSegment]) -> list[GuardrailSegmentView]:
    views: list[GuardrailSegmentView] = []
    for item in items:
        views.append(to_guardrail_segment_view(item))
    return views


def sum_guardrail_segment_view(view: GuardrailSegmentView) -> float:
    parsed_drift = float(view.drift)
    parsed_starts_at = int(view.starts_at_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_drift + float(parsed_starts_at) + parsed_accuracy


@dataclass
class GuardrailSegmentReport:
    """Totals of guardrail segments by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_guardrail_segment_report(
    title: str,
    items: list[GuardrailSegment],
    clock: Clock,
) -> GuardrailSegmentReport:
    groups: dict[str, list[GuardrailSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return GuardrailSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailSegmentCoordinator:
    """Moves guardrail segments through their life cycle and keeps a journal of what it did."""

    store: GuardrailSegmentStore
    validator: GuardrailSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_guardrail_segment_coordinator(store: GuardrailSegmentStore, clock: Clock) -> GuardrailSegmentCoordinator:
    return GuardrailSegmentCoordinator(
        store=store,
        validator=default_guardrail_segment_validator(),
        clock=clock,
        journal=[],
    )


def guardrail_segment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_guardrail_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_guardrail_segment(score: float) -> str:
    """Names the band a guardrail segment score falls in."""
    if score < 44.3:
        return "watch"
    if score < 49.1:
        return "medium"
    if score < 80.0:
        return "low"
    if score < 95.8:
        return "minimal"
    return "elevated"


def merge_guardrail_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
