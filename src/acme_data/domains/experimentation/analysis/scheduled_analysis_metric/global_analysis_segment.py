"""Global analysis segments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalAnalysisSegmentStatus(StrEnum):
    """Where a global analysis segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalAnalysisSegment:
    """A global analysis segment. Its code is unique within a tenant."""

    code: str
    label: str
    checksum: str
    reviewer: str
    starts_at: int
    name: str
    sample_rate: float
    archived: bool
    status: GlobalAnalysisSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAnalysisSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalAnalysisSegmentStatus) -> bool:
        match self.status:
            case GlobalAnalysisSegmentStatus.DRAFT:
                return next_ == GlobalAnalysisSegmentStatus.PENDING or next_ == GlobalAnalysisSegmentStatus.SUSPENDED
            case GlobalAnalysisSegmentStatus.PENDING:
                return next_ == GlobalAnalysisSegmentStatus.SUSPENDED
            case GlobalAnalysisSegmentStatus.ACTIVE:
                return next_ == GlobalAnalysisSegmentStatus.SUSPENDED or next_ == GlobalAnalysisSegmentStatus.CLOSED
            case GlobalAnalysisSegmentStatus.SUSPENDED:
                return next_ == GlobalAnalysisSegmentStatus.CLOSED
        return False

    def move_to(self, next_: GlobalAnalysisSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global analysis segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_volume(self) -> float:
        return round(self.sample_rate - float(self.starts_at), 2)

    def copy(self) -> GlobalAnalysisSegment:
        return GlobalAnalysisSegment(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            reviewer=self.reviewer,
            starts_at=self.starts_at,
            name=self.name,
            sample_rate=self.sample_rate,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_analysis_segment(code: str, label: str) -> GlobalAnalysisSegment:
    """Starts a global analysis segment in status draft."""
    return GlobalAnalysisSegment(
        code=code,
        label=label,
        checksum="",
        reviewer="",
        starts_at=0,
        name="",
        sample_rate=0.0,
        archived=False,
        status=GlobalAnalysisSegmentStatus.DRAFT,
    )


class GlobalAnalysisSegmentRule(Protocol):
    """A rule a global analysis segment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalAnalysisSegment) -> list[str]: ...


@dataclass
class GlobalAnalysisSegmentAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalAnalysisSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class GlobalAnalysisSegmentRequiredReviewerRule:
    message: str

    def check(self, item: GlobalAnalysisSegment) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAnalysisSegmentCodePrefixRule:
    prefix: str

    def check(self, item: GlobalAnalysisSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalAnalysisSegmentValidator:
    """Runs every rule of a global analysis segment."""

    rules: list[GlobalAnalysisSegmentRule]

    def validate(self, item: GlobalAnalysisSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalAnalysisSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalAnalysisSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_analysis_segment_validator() -> GlobalAnalysisSegmentValidator:
    return GlobalAnalysisSegmentValidator(
        rules=[GlobalAnalysisSegmentAllowedLabelRule(allowed=["capped"]), GlobalAnalysisSegmentRequiredReviewerRule(message="global analysis segment needs an entry"), GlobalAnalysisSegmentCodePrefixRule(prefix="REF")],
    )


class GlobalAnalysisSegmentStore(Protocol):
    """Keeps global analysis segments by code."""

    def find(self, code: str) -> GlobalAnalysisSegment | None: ...

    def save(self, item: GlobalAnalysisSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalAnalysisSegment]: ...


@dataclass
class MemoryGlobalAnalysisSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalAnalysisSegment]
    order: list[str]

    def find(self, code: str) -> GlobalAnalysisSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalAnalysisSegment) -> None:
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

    def list(self) -> list[GlobalAnalysisSegment]:
        out: list[GlobalAnalysisSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_analysis_segment_store() -> GlobalAnalysisSegmentStore:
    return MemoryGlobalAnalysisSegmentStore(items={}, order=[])


@dataclass
class CachedGlobalAnalysisSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalAnalysisSegmentStore
    entries: dict[str, GlobalAnalysisSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalAnalysisSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalAnalysisSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalAnalysisSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalAnalysisSegment]:
        return self.inner.list()


def new_cached_global_analysis_segment_store(
    inner: MemoryGlobalAnalysisSegmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalAnalysisSegmentStore:
    return CachedGlobalAnalysisSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalAnalysisSegmentQuery:
    """Selects global analysis segments. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalAnalysisSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalAnalysisSegment]) -> list[GlobalAnalysisSegment]:
        matched: list[GlobalAnalysisSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_analysis_segments(
    store: GlobalAnalysisSegmentStore,
    query: GlobalAnalysisSegmentQuery,
) -> list[GlobalAnalysisSegment]:
    return query.apply(store.list())


@dataclass
class GlobalAnalysisSegmentView:
    """How screens and exports show a global analysis segment."""

    code: str
    label: str
    checksum: str
    reviewer_text: str
    starts_at: str
    name: str
    sample_rate_text: str
    archived_text: str
    status_label: str


def to_global_analysis_segment_view(item: GlobalAnalysisSegment) -> GlobalAnalysisSegmentView:
    return GlobalAnalysisSegmentView(
        code=item.code,
        label=truncate(item.label, 120),
        checksum=item.checksum,
        reviewer_text=truncate(item.reviewer, 64),
        starts_at=str(item.starts_at),
        name=item.name,
        sample_rate_text=format(item.sample_rate, ".2f"),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_global_analysis_segment_views(items: list[GlobalAnalysisSegment]) -> list[GlobalAnalysisSegmentView]:
    views: list[GlobalAnalysisSegmentView] = []
    for item in items:
        views.append(to_global_analysis_segment_view(item))
    return views


def sum_global_analysis_segment_view(view: GlobalAnalysisSegmentView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_starts_at) + parsed_sample_rate


@dataclass
class GlobalAnalysisSegmentManager:
    """Moves global analysis segments through their life cycle and keeps a journal of what it did."""

    store: GlobalAnalysisSegmentStore
    validator: GlobalAnalysisSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global analysis segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalAnalysisSegmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global analysis segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalAnalysisSegmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_global_analysis_segment_manager(
    store: GlobalAnalysisSegmentStore,
    clock: Clock,
) -> GlobalAnalysisSegmentManager:
    return GlobalAnalysisSegmentManager(
        store=store,
        validator=default_global_analysis_segment_validator(),
        clock=clock,
        journal=[],
    )


def global_analysis_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_global_analysis_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_global_analysis_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-analysis-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def global_analysis_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
