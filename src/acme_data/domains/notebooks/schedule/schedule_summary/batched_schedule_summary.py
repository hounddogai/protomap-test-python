"""Batched schedule summaries: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedScheduleSummaryStatus(StrEnum):
    """Where a batched schedule summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedScheduleSummary:
    """One batched schedule summary, with what the planners need to act on it."""

    code: str
    label: str
    partition: str
    null_ratio: float
    visible: bool
    external_ref: str
    version: int
    revision: int
    tags: list[str]
    created_at: int
    status: BatchedScheduleSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedScheduleSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedScheduleSummaryStatus) -> bool:
        match self.status:
            case BatchedScheduleSummaryStatus.CREATED:
                match next_:
                    case BatchedScheduleSummaryStatus.PUBLISHED:
                        return True
                return False
            case BatchedScheduleSummaryStatus.VALIDATED:
                return next_ == BatchedScheduleSummaryStatus.RETIRED
            case BatchedScheduleSummaryStatus.PUBLISHED:
                match next_:
                    case BatchedScheduleSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedScheduleSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched schedule summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(self.null_ratio - float(self.revision), 2)

    def copy(self) -> BatchedScheduleSummary:
        return BatchedScheduleSummary(
            code=self.code,
            label=self.label,
            partition=self.partition,
            null_ratio=self.null_ratio,
            visible=self.visible,
            external_ref=self.external_ref,
            version=self.version,
            revision=self.revision,
            tags=self.tags,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_schedule_summary(code: str, label: str) -> BatchedScheduleSummary:
    """Starts a batched schedule summary in status created."""
    return BatchedScheduleSummary(
        code=code,
        label=label,
        partition="",
        null_ratio=0.0,
        visible=False,
        external_ref="",
        version=0,
        revision=0,
        tags=[],
        created_at=0,
        status=BatchedScheduleSummaryStatus.CREATED,
    )


class BatchedScheduleSummaryRule(Protocol):
    """A rule a batched schedule summary must pass. Check returns its problems, or none."""

    def check(self, item: BatchedScheduleSummary) -> list[str]: ...


@dataclass
class BatchedScheduleSummaryRequiredLabelRule:
    message: str

    def check(self, item: BatchedScheduleSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedScheduleSummaryRequiredCodeRule:
    message: str

    def check(self, item: BatchedScheduleSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedScheduleSummaryCodeLengthRule:
    max_length: int

    def check(self, item: BatchedScheduleSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedScheduleSummaryValidator:
    """Runs every rule of a batched schedule summary."""

    rules: list[BatchedScheduleSummaryRule]

    def validate(self, item: BatchedScheduleSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedScheduleSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedScheduleSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_schedule_summary_validator() -> BatchedScheduleSummaryValidator:
    return BatchedScheduleSummaryValidator(
        rules=[BatchedScheduleSummaryRequiredLabelRule(message="batched schedule summary needs this field"), BatchedScheduleSummaryRequiredCodeRule(message="batched schedule summary needs an entry"), BatchedScheduleSummaryCodeLengthRule(max_length=120)],
    )


class BatchedScheduleSummaryStore(Protocol):
    """Keeps batched schedule summaries by code."""

    def find(self, code: str) -> BatchedScheduleSummary | None: ...

    def save(self, item: BatchedScheduleSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedScheduleSummary]: ...


@dataclass
class MemoryBatchedScheduleSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedScheduleSummary]
    order: list[str]

    def find(self, code: str) -> BatchedScheduleSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedScheduleSummary) -> None:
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

    def list(self) -> list[BatchedScheduleSummary]:
        out: list[BatchedScheduleSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_schedule_summary_store() -> BatchedScheduleSummaryStore:
    return MemoryBatchedScheduleSummaryStore(items={}, order=[])


@dataclass
class CachedBatchedScheduleSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedScheduleSummaryStore
    entries: dict[str, BatchedScheduleSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedScheduleSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedScheduleSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedScheduleSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedScheduleSummary]:
        return self.inner.list()


def new_cached_batched_schedule_summary_store(
    inner: MemoryBatchedScheduleSummaryStore,
    ttl: int,
    clock: Clock,
) -> BatchedScheduleSummaryStore:
    return CachedBatchedScheduleSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedScheduleSummaryQuery:
    """Selects batched schedule summaries. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedScheduleSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedScheduleSummary]) -> list[BatchedScheduleSummary]:
        matched: list[BatchedScheduleSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_schedule_summaries(
    store: BatchedScheduleSummaryStore,
    query: BatchedScheduleSummaryQuery,
) -> list[BatchedScheduleSummary]:
    return query.apply(store.list())


@dataclass
class BatchedScheduleSummaryView:
    """How screens and exports show a batched schedule summary."""

    code: str
    label: str
    partition: str
    null_ratio: str
    visible: str
    external_ref: str
    version: str
    revision: str
    created_at: str
    status_label: str


def to_batched_schedule_summary_view(item: BatchedScheduleSummary) -> BatchedScheduleSummaryView:
    return BatchedScheduleSummaryView(
        code=item.code,
        label=item.label,
        partition=item.partition,
        null_ratio=format(item.null_ratio, ".2f"),
        visible=f"{item.visible}",
        external_ref=item.external_ref,
        version=str(item.version),
        revision=str(item.revision),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_schedule_summary_views(items: list[BatchedScheduleSummary]) -> list[BatchedScheduleSummaryView]:
    views: list[BatchedScheduleSummaryView] = []
    for item in items:
        views.append(to_batched_schedule_summary_view(item))
    return views


def sum_batched_schedule_summary_view(view: BatchedScheduleSummaryView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_version = int(view.version)
    parsed_revision = int(view.revision)
    return parsed_null_ratio + float(parsed_version) + float(parsed_revision)


@dataclass
class BatchedScheduleSummaryReport:
    """Totals of batched schedule summaries by label."""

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


def build_batched_schedule_summary_report(
    title: str,
    items: list[BatchedScheduleSummary],
    clock: Clock,
) -> BatchedScheduleSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return BatchedScheduleSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedScheduleSummaryService:
    """Moves batched schedule summaries through their life cycle and keeps a journal of what it did."""

    store: BatchedScheduleSummaryStore
    validator: BatchedScheduleSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schedule summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedScheduleSummaryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schedule summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedScheduleSummaryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_batched_schedule_summary_service(
    store: BatchedScheduleSummaryStore,
    clock: Clock,
) -> BatchedScheduleSummaryService:
    return BatchedScheduleSummaryService(
        store=store,
        validator=default_batched_schedule_summary_validator(),
        clock=clock,
        journal=[],
    )


def merge_batched_schedule_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_batched_schedule_summary(score: float) -> str:
    """Names the band a batched schedule summary score falls in."""
    if score < 1.9:
        return "medium"
    if score < 15.0:
        return "high"
    if score < 15.0:
        return "low"
    if score < 23.7:
        return "critical"
    return "elevated"


def batched_schedule_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
