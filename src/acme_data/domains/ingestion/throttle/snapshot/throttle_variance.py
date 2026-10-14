"""Throttle variances: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.variance.cursor_estimate import CursorEstimate, cursor_estimate_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ThrottleVarianceStatus(StrEnum):
    """Where a throttle variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ThrottleVariance:
    """The record of a throttle variance and its current status."""

    code: str
    title: str
    expires_at: int
    notes: str
    segment: str
    category: str
    summary: str
    priority: int
    checksum: str
    score: float
    status: ThrottleVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ThrottleVarianceStatus) -> bool:
        match self.status:
            case ThrottleVarianceStatus.CREATED:
                return next_ == ThrottleVarianceStatus.PUBLISHED
            case ThrottleVarianceStatus.VALIDATED:
                match next_:
                    case ThrottleVarianceStatus.PUBLISHED:
                        return True
                return False
            case ThrottleVarianceStatus.PUBLISHED:
                match next_:
                    case ThrottleVarianceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_volume(self) -> float:
        return round(float(self.priority) + self.score, 2)

    def copy(self) -> ThrottleVariance:
        return ThrottleVariance(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            notes=self.notes,
            segment=self.segment,
            category=self.category,
            summary=self.summary,
            priority=self.priority,
            checksum=self.checksum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_throttle_variance(code: str, title: str) -> ThrottleVariance:
    """Starts a throttle variance in status created."""
    return ThrottleVariance(
        code=code,
        title=title,
        expires_at=0,
        notes="",
        segment="",
        category="",
        summary="",
        priority=0,
        checksum="",
        score=0.0,
        status=ThrottleVarianceStatus.CREATED,
    )


class ThrottleVarianceRule(Protocol):
    """A rule a throttle variance must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleVariance) -> list[str]: ...


@dataclass
class ThrottleVarianceRequiredSegmentRule:
    message: str

    def check(self, item: ThrottleVariance) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleVarianceRequiredNotesRule:
    message: str

    def check(self, item: ThrottleVariance) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleVarianceCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleVarianceRequiredCodeRule:
    message: str

    def check(self, item: ThrottleVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleVarianceValidator:
    """Runs every rule of a throttle variance."""

    rules: list[ThrottleVarianceRule]

    def validate(self, item: ThrottleVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_variance_validator() -> ThrottleVarianceValidator:
    return ThrottleVarianceValidator(
        rules=[ThrottleVarianceRequiredSegmentRule(message="throttle variance needs an entry"), ThrottleVarianceRequiredNotesRule(message="throttle variance needs this field"), ThrottleVarianceCodeLengthRule(max_length=3600), ThrottleVarianceRequiredCodeRule(message="throttle variance needs an entry")],
    )


class ThrottleVarianceStore(Protocol):
    """Keeps throttle variances by code."""

    def find(self, code: str) -> ThrottleVariance | None: ...

    def save(self, item: ThrottleVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleVariance]: ...


@dataclass
class MemoryThrottleVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleVariance]
    order: list[str]

    def find(self, code: str) -> ThrottleVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleVariance) -> None:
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

    def list(self) -> list[ThrottleVariance]:
        out: list[ThrottleVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_variance_store() -> ThrottleVarianceStore:
    return MemoryThrottleVarianceStore(items={}, order=[])


@dataclass
class CachedThrottleVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleVarianceStore
    entries: dict[str, ThrottleVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleVariance]:
        return self.inner.list()


def new_cached_throttle_variance_store(
    inner: MemoryThrottleVarianceStore,
    ttl: int,
    clock: Clock,
) -> ThrottleVarianceStore:
    return CachedThrottleVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleVarianceQuery:
    """Selects throttle variances. Empty fields match all."""

    segment: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleVariance) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleVariance]) -> list[ThrottleVariance]:
        matched: list[ThrottleVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_variances(store: ThrottleVarianceStore, query: ThrottleVarianceQuery) -> list[ThrottleVariance]:
    return query.apply(store.list())


@dataclass
class ThrottleVarianceView:
    """How screens and exports show a throttle variance."""

    code: str
    title: str
    expires_at_text: str
    notes_text: str
    segment: str
    category_text: str
    summary: str
    priority: str
    checksum_text: str
    score_text: str
    status_label: str


def to_throttle_variance_view(item: ThrottleVariance) -> ThrottleVarianceView:
    return ThrottleVarianceView(
        code=item.code,
        title=item.title,
        expires_at_text=str(item.expires_at),
        notes_text=item.notes,
        segment=item.segment,
        category_text=truncate(item.category, 64),
        summary=truncate(item.summary, 120),
        priority=str(item.priority),
        checksum_text=item.checksum,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_variance_views(items: list[ThrottleVariance]) -> list[ThrottleVarianceView]:
    views: list[ThrottleVarianceView] = []
    for item in items:
        views.append(to_throttle_variance_view(item))
    return views


def sum_throttle_variance_view(view: ThrottleVarianceView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_priority = int(view.priority)
    parsed_score = float(view.score_text)
    return float(parsed_expires_at) + float(parsed_priority) + parsed_score


def throttle_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5147.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5147.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_throttle_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cursor_estimates_for_variance(items: list[CursorEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_throttle_variances_from_estimate(items: list[CursorEstimate]) -> list[ThrottleVariance]:
    out: list[ThrottleVariance] = []
    for item in items:
        derived = new_throttle_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_throttle_variance(item: ThrottleVariance) -> float:
    return cursor_estimate_weight(6, True)
