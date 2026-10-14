"""Batched cursor exceptions: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.record_item.batched_connector_record import BatchedConnectorRecord
from acme_data.domains.ingestion.connector.record_item.connector_proposal import connector_proposal_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedCursorExceptionStatus(StrEnum):
    """Where a batched cursor exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedCursorException:
    """A batched cursor exception as the cursor team keeps it."""

    code: str
    name: str
    ratio: float
    schema_version: int
    partition: str
    category: str
    source: str
    status: BatchedCursorExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCursorExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedCursorExceptionStatus) -> bool:
        match self.status:
            case BatchedCursorExceptionStatus.CREATED:
                match next_:
                    case BatchedCursorExceptionStatus.PUBLISHED | BatchedCursorExceptionStatus.RETIRED:
                        return True
                return False
            case BatchedCursorExceptionStatus.VALIDATED:
                return next_ == BatchedCursorExceptionStatus.PUBLISHED or next_ == BatchedCursorExceptionStatus.RETIRED
            case BatchedCursorExceptionStatus.PUBLISHED:
                return next_ == BatchedCursorExceptionStatus.RETIRED
        return False

    def move_to(self, next_: BatchedCursorExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cursor exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'batched cursor exception'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.ratio * float(self.schema_version), 2)

    def copy(self) -> BatchedCursorException:
        return BatchedCursorException(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            schema_version=self.schema_version,
            partition=self.partition,
            category=self.category,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_cursor_exception(code: str, name: str) -> BatchedCursorException:
    """Starts a batched cursor exception in status created."""
    return BatchedCursorException(
        code=code,
        name=name,
        ratio=0.0,
        schema_version=0,
        partition="",
        category="",
        source="",
        status=BatchedCursorExceptionStatus.CREATED,
    )


class BatchedCursorExceptionRule(Protocol):
    """A rule a batched cursor exception must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCursorException) -> list[str]: ...


@dataclass
class BatchedCursorExceptionNameLengthRule:
    max_length: int

    def check(self, item: BatchedCursorException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCursorExceptionRequiredCategoryRule:
    message: str

    def check(self, item: BatchedCursorException) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCursorExceptionRequiredNameRule:
    message: str

    def check(self, item: BatchedCursorException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCursorExceptionCodeLengthRule:
    max_length: int

    def check(self, item: BatchedCursorException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCursorExceptionValidator:
    """Runs every rule of a batched cursor exception."""

    rules: list[BatchedCursorExceptionRule]

    def validate(self, item: BatchedCursorException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedCursorException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCursorException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_cursor_exception_validator() -> BatchedCursorExceptionValidator:
    return BatchedCursorExceptionValidator(
        rules=[BatchedCursorExceptionNameLengthRule(max_length=1000), BatchedCursorExceptionRequiredCategoryRule(message="batched cursor exception needs an entry"), BatchedCursorExceptionRequiredNameRule(message="batched cursor exception needs this field"), BatchedCursorExceptionCodeLengthRule(max_length=86400)],
    )


class BatchedCursorExceptionStore(Protocol):
    """Keeps batched cursor exceptions by code."""

    def find(self, code: str) -> BatchedCursorException | None: ...

    def save(self, item: BatchedCursorException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCursorException]: ...


@dataclass
class MemoryBatchedCursorExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCursorException]
    order: list[str]

    def find(self, code: str) -> BatchedCursorException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCursorException) -> None:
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

    def list(self) -> list[BatchedCursorException]:
        out: list[BatchedCursorException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_cursor_exception_store() -> BatchedCursorExceptionStore:
    return MemoryBatchedCursorExceptionStore(items={}, order=[])


@dataclass
class CachedBatchedCursorExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCursorExceptionStore
    entries: dict[str, BatchedCursorException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCursorException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCursorException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCursorException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCursorException]:
        return self.inner.list()


def new_cached_batched_cursor_exception_store(
    inner: MemoryBatchedCursorExceptionStore,
    ttl: int,
    clock: Clock,
) -> BatchedCursorExceptionStore:
    return CachedBatchedCursorExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCursorExceptionQuery:
    """Selects batched cursor exceptions. Empty fields match all."""

    category: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCursorException) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCursorException]) -> list[BatchedCursorException]:
        matched: list[BatchedCursorException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_cursor_exceptions(
    store: BatchedCursorExceptionStore,
    query: BatchedCursorExceptionQuery,
) -> list[BatchedCursorException]:
    return query.apply(store.list())


@dataclass
class BatchedCursorExceptionView:
    """How screens and exports show a batched cursor exception."""

    code: str
    name_text: str
    ratio: str
    schema_version: str
    partition: str
    category: str
    source: str
    status_label: str


def to_batched_cursor_exception_view(item: BatchedCursorException) -> BatchedCursorExceptionView:
    return BatchedCursorExceptionView(
        code=item.code,
        name_text=item.name,
        ratio=format(item.ratio, ".2f"),
        schema_version=str(item.schema_version),
        partition=item.partition,
        category=item.category,
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_batched_cursor_exception_views(items: list[BatchedCursorException]) -> list[BatchedCursorExceptionView]:
    views: list[BatchedCursorExceptionView] = []
    for item in items:
        views.append(to_batched_cursor_exception_view(item))
    return views


def sum_batched_cursor_exception_view(view: BatchedCursorExceptionView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_schema_version = int(view.schema_version)
    return parsed_ratio + float(parsed_schema_version)


@dataclass
class BatchedCursorExceptionReport:
    """Totals of batched cursor exceptions by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_batched_cursor_exception_report(
    title: str,
    items: list[BatchedCursorException],
    clock: Clock,
) -> BatchedCursorExceptionReport:
    groups: dict[str, list[BatchedCursorException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedCursorException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return BatchedCursorExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_cursor_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_batched_cursor_exception(score: float) -> str:
    """Names the band a batched cursor exception score falls in."""
    if score < 24.4:
        return "ok"
    if score < 34.1:
        return "watch"
    return "low"


def merge_batched_cursor_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_connector_records_for_exception(items: list[BatchedConnectorRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_cursor_exceptions_from_record(
    items: list[BatchedConnectorRecord],
) -> list[BatchedCursorException]:
    out: list[BatchedCursorException] = []
    for item in items:
        derived = new_batched_cursor_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_batched_cursor_exception(item: BatchedCursorException) -> float:
    return connector_proposal_weight(1, True)
