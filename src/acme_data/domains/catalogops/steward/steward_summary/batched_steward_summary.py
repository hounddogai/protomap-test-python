"""Batched steward summaries: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.allocation.classification_target import (
    classify_classification_target,
)
from acme_data.domains.catalogops.classification.allocation.default_classification_adjustment import (
    DefaultClassificationAdjustment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedStewardSummaryStatus(StrEnum):
    """Where a batched steward summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedStewardSummary:
    """A batched steward summary as the steward team keeps it."""

    code: str
    title: str
    contact_email: str
    pinned: bool
    currency: str
    active: bool
    created_at: int
    status: BatchedStewardSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedStewardSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedStewardSummaryStatus) -> bool:
        match self.status:
            case BatchedStewardSummaryStatus.NEW:
                match next_:
                    case BatchedStewardSummaryStatus.QUEUED | BatchedStewardSummaryStatus.RUNNING:
                        return True
                return False
            case BatchedStewardSummaryStatus.QUEUED:
                match next_:
                    case BatchedStewardSummaryStatus.RUNNING | BatchedStewardSummaryStatus.DONE:
                        return True
                return False
            case BatchedStewardSummaryStatus.RUNNING:
                match next_:
                    case BatchedStewardSummaryStatus.DONE:
                        return True
                return False
            case BatchedStewardSummaryStatus.DONE:
                return next_ == BatchedStewardSummaryStatus.FAILED
        return False

    def move_to(self, next_: BatchedStewardSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched steward summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> BatchedStewardSummary:
        return BatchedStewardSummary(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            pinned=self.pinned,
            currency=self.currency,
            active=self.active,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_steward_summary(code: str, title: str) -> BatchedStewardSummary:
    """Starts a batched steward summary in status new."""
    return BatchedStewardSummary(
        code=code,
        title=title,
        contact_email="",
        pinned=False,
        currency="",
        active=False,
        created_at=0,
        status=BatchedStewardSummaryStatus.NEW,
    )


class BatchedStewardSummaryRule(Protocol):
    """A rule a batched steward summary must pass. Check returns its problems, or none."""

    def check(self, item: BatchedStewardSummary) -> list[str]: ...


@dataclass
class BatchedStewardSummaryCodeLengthRule:
    max_length: int

    def check(self, item: BatchedStewardSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStewardSummaryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: BatchedStewardSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class BatchedStewardSummaryCodePrefixRule:
    prefix: str

    def check(self, item: BatchedStewardSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedStewardSummaryRequiredTitleRule:
    message: str

    def check(self, item: BatchedStewardSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStewardSummaryValidator:
    """Runs every rule of a batched steward summary."""

    rules: list[BatchedStewardSummaryRule]

    def validate(self, item: BatchedStewardSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedStewardSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedStewardSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_steward_summary_validator() -> BatchedStewardSummaryValidator:
    return BatchedStewardSummaryValidator(
        rules=[BatchedStewardSummaryCodeLengthRule(max_length=255), BatchedStewardSummaryAllowedTitleRule(allowed=["tiered"]), BatchedStewardSummaryCodePrefixRule(prefix="Q"), BatchedStewardSummaryRequiredTitleRule(message="batched steward summary needs this field")],
    )


class BatchedStewardSummaryStore(Protocol):
    """Keeps batched steward summaries by code."""

    def find(self, code: str) -> BatchedStewardSummary | None: ...

    def save(self, item: BatchedStewardSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedStewardSummary]: ...


@dataclass
class MemoryBatchedStewardSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedStewardSummary]
    order: list[str]

    def find(self, code: str) -> BatchedStewardSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedStewardSummary) -> None:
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

    def list(self) -> list[BatchedStewardSummary]:
        out: list[BatchedStewardSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_steward_summary_store() -> BatchedStewardSummaryStore:
    return MemoryBatchedStewardSummaryStore(items={}, order=[])


@dataclass
class CachedBatchedStewardSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedStewardSummaryStore
    entries: dict[str, BatchedStewardSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedStewardSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedStewardSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedStewardSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedStewardSummary]:
        return self.inner.list()


def new_cached_batched_steward_summary_store(
    inner: MemoryBatchedStewardSummaryStore,
    ttl: int,
    clock: Clock,
) -> BatchedStewardSummaryStore:
    return CachedBatchedStewardSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedStewardSummaryQuery:
    """Selects batched steward summaries. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedStewardSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedStewardSummary]) -> list[BatchedStewardSummary]:
        matched: list[BatchedStewardSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_steward_summaries(
    store: BatchedStewardSummaryStore,
    query: BatchedStewardSummaryQuery,
) -> list[BatchedStewardSummary]:
    return query.apply(store.list())


@dataclass
class BatchedStewardSummaryView:
    """How screens and exports show a batched steward summary."""

    code_text: str
    title: str
    contact_email_text: str
    pinned_text: str
    currency: str
    active_text: str
    created_at_text: str
    status_label: str


def to_batched_steward_summary_view(item: BatchedStewardSummary) -> BatchedStewardSummaryView:
    return BatchedStewardSummaryView(
        code_text=item.code,
        title=item.title,
        contact_email_text=item.contact_email,
        pinned_text=f"{item.pinned}",
        currency=truncate(item.currency, 120),
        active_text=f"{item.active}",
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_steward_summary_views(items: list[BatchedStewardSummary]) -> list[BatchedStewardSummaryView]:
    views: list[BatchedStewardSummaryView] = []
    for item in items:
        views.append(to_batched_steward_summary_view(item))
    return views


def sum_batched_steward_summary_view(view: BatchedStewardSummaryView) -> float:
    parsed_created_at = int(view.created_at_text)
    return float(parsed_created_at)


@dataclass
class BatchedStewardSummaryReport:
    """Totals of batched steward summaries by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_batched_steward_summary_report(
    title: str,
    items: list[BatchedStewardSummary],
    clock: Clock,
) -> BatchedStewardSummaryReport:
    groups: dict[str, list[BatchedStewardSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedStewardSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedStewardSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedStewardSummaryWorkflow:
    """Moves batched steward summaries through their life cycle and keeps a journal of what it did."""

    store: BatchedStewardSummaryStore
    validator: BatchedStewardSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched steward summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedStewardSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched steward summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedStewardSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_batched_steward_summary_workflow(
    store: BatchedStewardSummaryStore,
    clock: Clock,
) -> BatchedStewardSummaryWorkflow:
    return BatchedStewardSummaryWorkflow(
        store=store,
        validator=default_batched_steward_summary_validator(),
        clock=clock,
        journal=[],
    )


def batched_steward_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_steward_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def batched_steward_summary_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_default_classification_adjustments_for_summary(
    items: list[DefaultClassificationAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_batched_steward_summaries_from_adjustment(
    items: list[DefaultClassificationAdjustment],
) -> list[BatchedStewardSummary]:
    out: list[BatchedStewardSummary] = []
    for item in items:
        derived = new_batched_steward_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_batched_steward_summary(item: BatchedStewardSummary) -> str:
    return classify_classification_target(item.measured_value())
