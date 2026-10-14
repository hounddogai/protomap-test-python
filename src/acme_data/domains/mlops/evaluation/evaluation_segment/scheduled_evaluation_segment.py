"""Scheduled evaluation segments: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledEvaluationSegmentStatus(StrEnum):
    """Where a scheduled evaluation segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledEvaluationSegment:
    """The record of a scheduled evaluation segment and its current status."""

    code: str
    label: str
    grace_days: int
    rate: float
    name: str
    threshold: float
    priority: int
    weight: float
    status: ScheduledEvaluationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationSegmentStatus) -> bool:
        match self.status:
            case ScheduledEvaluationSegmentStatus.NEW:
                return next_ == ScheduledEvaluationSegmentStatus.QUEUED
            case ScheduledEvaluationSegmentStatus.QUEUED:
                return next_ == ScheduledEvaluationSegmentStatus.RUNNING or next_ == ScheduledEvaluationSegmentStatus.DONE
            case ScheduledEvaluationSegmentStatus.RUNNING:
                match next_:
                    case ScheduledEvaluationSegmentStatus.DONE | ScheduledEvaluationSegmentStatus.FAILED:
                        return True
                return False
            case ScheduledEvaluationSegmentStatus.DONE:
                match next_:
                    case ScheduledEvaluationSegmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledEvaluationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(float(self.grace_days) - self.rate, 2)

    def copy(self) -> ScheduledEvaluationSegment:
        return ScheduledEvaluationSegment(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            rate=self.rate,
            name=self.name,
            threshold=self.threshold,
            priority=self.priority,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_evaluation_segment(code: str, label: str) -> ScheduledEvaluationSegment:
    """Starts a scheduled evaluation segment in status new."""
    return ScheduledEvaluationSegment(
        code=code,
        label=label,
        grace_days=0,
        rate=0.0,
        name="",
        threshold=0.0,
        priority=0,
        weight=0.0,
        status=ScheduledEvaluationSegmentStatus.NEW,
    )


class ScheduledEvaluationSegmentRule(Protocol):
    """A rule a scheduled evaluation segment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledEvaluationSegment) -> list[str]: ...


@dataclass
class ScheduledEvaluationSegmentRequiredCodeRule:
    message: str

    def check(self, item: ScheduledEvaluationSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationSegmentAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledEvaluationSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class ScheduledEvaluationSegmentRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledEvaluationSegment) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ScheduledEvaluationSegmentThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledEvaluationSegment) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ScheduledEvaluationSegmentCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledEvaluationSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledEvaluationSegmentPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledEvaluationSegment) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class ScheduledEvaluationSegmentValidator:
    """Runs every rule of a scheduled evaluation segment."""

    rules: list[ScheduledEvaluationSegmentRule]

    def validate(self, item: ScheduledEvaluationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledEvaluationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledEvaluationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_evaluation_segment_validator() -> ScheduledEvaluationSegmentValidator:
    return ScheduledEvaluationSegmentValidator(
        rules=[ScheduledEvaluationSegmentRequiredCodeRule(message="scheduled evaluation segment needs an entry"), ScheduledEvaluationSegmentAllowedLabelRule(allowed=[]), ScheduledEvaluationSegmentRateRangeRule(min=2.6, max=3766.9), ScheduledEvaluationSegmentThresholdRangeRule(min=1.1, max=2677.6), ScheduledEvaluationSegmentCodePrefixRule(prefix="Q"), ScheduledEvaluationSegmentPriorityRangeRule(min=1000, max=86400)],
    )


class ScheduledEvaluationSegmentStore(Protocol):
    """Keeps scheduled evaluation segments by code."""

    def find(self, code: str) -> ScheduledEvaluationSegment | None: ...

    def save(self, item: ScheduledEvaluationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledEvaluationSegment]: ...


@dataclass
class MemoryScheduledEvaluationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledEvaluationSegment]
    order: list[str]

    def find(self, code: str) -> ScheduledEvaluationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledEvaluationSegment) -> None:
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

    def list(self) -> list[ScheduledEvaluationSegment]:
        out: list[ScheduledEvaluationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_evaluation_segment_store() -> ScheduledEvaluationSegmentStore:
    return MemoryScheduledEvaluationSegmentStore(items={}, order=[])


@dataclass
class CachedScheduledEvaluationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledEvaluationSegmentStore
    entries: dict[str, ScheduledEvaluationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledEvaluationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledEvaluationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledEvaluationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledEvaluationSegment]:
        return self.inner.list()


def new_cached_scheduled_evaluation_segment_store(
    inner: MemoryScheduledEvaluationSegmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledEvaluationSegmentStore:
    return CachedScheduledEvaluationSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledEvaluationSegmentQuery:
    """Selects scheduled evaluation segments. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledEvaluationSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledEvaluationSegment]) -> list[ScheduledEvaluationSegment]:
        matched: list[ScheduledEvaluationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_evaluation_segments(
    store: ScheduledEvaluationSegmentStore,
    query: ScheduledEvaluationSegmentQuery,
) -> list[ScheduledEvaluationSegment]:
    return query.apply(store.list())


@dataclass
class ScheduledEvaluationSegmentView:
    """How screens and exports show a scheduled evaluation segment."""

    code: str
    label_text: str
    grace_days_text: str
    rate: str
    name: str
    threshold_text: str
    priority: str
    weight: str
    status_label: str


def to_scheduled_evaluation_segment_view(item: ScheduledEvaluationSegment) -> ScheduledEvaluationSegmentView:
    return ScheduledEvaluationSegmentView(
        code=item.code,
        label_text=truncate(item.label, 120),
        grace_days_text=str(item.grace_days),
        rate=format(item.rate, ".2f"),
        name=item.name,
        threshold_text=format(item.threshold, ".2f"),
        priority=str(item.priority),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_evaluation_segment_views(
    items: list[ScheduledEvaluationSegment],
) -> list[ScheduledEvaluationSegmentView]:
    views: list[ScheduledEvaluationSegmentView] = []
    for item in items:
        views.append(to_scheduled_evaluation_segment_view(item))
    return views


def sum_scheduled_evaluation_segment_view(view: ScheduledEvaluationSegmentView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_rate = float(view.rate)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_grace_days) + parsed_rate + parsed_threshold


@dataclass
class ScheduledEvaluationSegmentReport:
    """Totals of scheduled evaluation segments by label."""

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


def build_scheduled_evaluation_segment_report(
    title: str,
    items: list[ScheduledEvaluationSegment],
    clock: Clock,
) -> ScheduledEvaluationSegmentReport:
    groups: dict[str, list[ScheduledEvaluationSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledEvaluationSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return ScheduledEvaluationSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledEvaluationSegmentDesk:
    """Moves scheduled evaluation segments through their life cycle and keeps a journal of what it did."""

    store: ScheduledEvaluationSegmentStore
    validator: ScheduledEvaluationSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledEvaluationSegmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledEvaluationSegmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_scheduled_evaluation_segment_desk(
    store: ScheduledEvaluationSegmentStore,
    clock: Clock,
) -> ScheduledEvaluationSegmentDesk:
    return ScheduledEvaluationSegmentDesk(
        store=store,
        validator=default_scheduled_evaluation_segment_validator(),
        clock=clock,
        journal=[],
    )


def merge_scheduled_evaluation_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_evaluation_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98603.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98603.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_evaluation_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
