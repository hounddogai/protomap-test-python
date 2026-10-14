"""Batched steward variances: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.cycle.glossary_term_segment import GlossaryTermSegment
from acme_data.domains.catalogops.glossary_term.cycle.glossary_term_window import glossary_term_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class BatchedStewardVarianceStatus(StrEnum):
    """Where a batched steward variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedStewardVariance:
    """The record of a batched steward variance and its current status."""

    code: str
    label: str
    feature_name: str
    segment: str
    ends_at: int
    status: BatchedStewardVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedStewardVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedStewardVarianceStatus) -> bool:
        match self.status:
            case BatchedStewardVarianceStatus.OPEN:
                match next_:
                    case BatchedStewardVarianceStatus.RESOLVED | BatchedStewardVarianceStatus.REOPENED:
                        return True
                return False
            case BatchedStewardVarianceStatus.IN_REVIEW:
                return next_ == BatchedStewardVarianceStatus.REOPENED or next_ == BatchedStewardVarianceStatus.ARCHIVED
            case BatchedStewardVarianceStatus.RESOLVED:
                match next_:
                    case BatchedStewardVarianceStatus.REOPENED | BatchedStewardVarianceStatus.ARCHIVED:
                        return True
                return False
            case BatchedStewardVarianceStatus.REOPENED:
                match next_:
                    case BatchedStewardVarianceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedStewardVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched steward variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> BatchedStewardVariance:
        return BatchedStewardVariance(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            segment=self.segment,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_steward_variance(code: str, label: str) -> BatchedStewardVariance:
    """Starts a batched steward variance in status open."""
    return BatchedStewardVariance(
        code=code,
        label=label,
        feature_name="",
        segment="",
        ends_at=0,
        status=BatchedStewardVarianceStatus.OPEN,
    )


class BatchedStewardVarianceRule(Protocol):
    """A rule a batched steward variance must pass. Check returns its problems, or none."""

    def check(self, item: BatchedStewardVariance) -> list[str]: ...


@dataclass
class BatchedStewardVarianceRequiredFeatureNameRule:
    message: str

    def check(self, item: BatchedStewardVariance) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStewardVarianceRequiredCodeRule:
    message: str

    def check(self, item: BatchedStewardVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStewardVarianceCodePrefixRule:
    prefix: str

    def check(self, item: BatchedStewardVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedStewardVarianceValidator:
    """Runs every rule of a batched steward variance."""

    rules: list[BatchedStewardVarianceRule]

    def validate(self, item: BatchedStewardVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedStewardVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedStewardVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_steward_variance_validator() -> BatchedStewardVarianceValidator:
    return BatchedStewardVarianceValidator(
        rules=[BatchedStewardVarianceRequiredFeatureNameRule(message="batched steward variance needs an entry"), BatchedStewardVarianceRequiredCodeRule(message="batched steward variance needs this field"), BatchedStewardVarianceCodePrefixRule(prefix="REF")],
    )


class BatchedStewardVarianceStore(Protocol):
    """Keeps batched steward variances by code."""

    def find(self, code: str) -> BatchedStewardVariance | None: ...

    def save(self, item: BatchedStewardVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedStewardVariance]: ...


@dataclass
class MemoryBatchedStewardVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedStewardVariance]
    order: list[str]

    def find(self, code: str) -> BatchedStewardVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedStewardVariance) -> None:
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

    def list(self) -> list[BatchedStewardVariance]:
        out: list[BatchedStewardVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_steward_variance_store() -> BatchedStewardVarianceStore:
    return MemoryBatchedStewardVarianceStore(items={}, order=[])


@dataclass
class CachedBatchedStewardVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedStewardVarianceStore
    entries: dict[str, BatchedStewardVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedStewardVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedStewardVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedStewardVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedStewardVariance]:
        return self.inner.list()


def new_cached_batched_steward_variance_store(
    inner: MemoryBatchedStewardVarianceStore,
    ttl: int,
    clock: Clock,
) -> BatchedStewardVarianceStore:
    return CachedBatchedStewardVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedStewardVarianceQuery:
    """Selects batched steward variances. Empty fields match all."""

    segment: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedStewardVariance) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedStewardVariance]) -> list[BatchedStewardVariance]:
        matched: list[BatchedStewardVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_steward_variances(
    store: BatchedStewardVarianceStore,
    query: BatchedStewardVarianceQuery,
) -> list[BatchedStewardVariance]:
    return query.apply(store.list())


@dataclass
class BatchedStewardVarianceView:
    """How screens and exports show a batched steward variance."""

    code: str
    label: str
    feature_name: str
    segment: str
    ends_at: str
    status_label: str


def to_batched_steward_variance_view(item: BatchedStewardVariance) -> BatchedStewardVarianceView:
    return BatchedStewardVarianceView(
        code=item.code,
        label=item.label,
        feature_name=item.feature_name,
        segment=item.segment,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_steward_variance_views(items: list[BatchedStewardVariance]) -> list[BatchedStewardVarianceView]:
    views: list[BatchedStewardVarianceView] = []
    for item in items:
        views.append(to_batched_steward_variance_view(item))
    return views


def sum_batched_steward_variance_view(view: BatchedStewardVarianceView) -> float:
    parsed_ends_at = int(view.ends_at)
    return float(parsed_ends_at)


def batched_steward_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95984.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95984.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_batched_steward_variance(score: float) -> str:
    """Names the band a batched steward variance score falls in."""
    if score < 67.5:
        return "elevated"
    if score < 88.7:
        return "low"
    return "minimal"


def summarize_glossary_term_segments_for_variance(items: list[GlossaryTermSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_batched_steward_variances_from_segment(items: list[GlossaryTermSegment]) -> list[BatchedStewardVariance]:
    out: list[BatchedStewardVariance] = []
    for item in items:
        derived = new_batched_steward_variance(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_batched_steward_variance(item: BatchedStewardVariance) -> str:
    return glossary_term_window_bucket(item.measured_value())
