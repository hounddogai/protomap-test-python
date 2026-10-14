"""Classification ledgers: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.milestone.weighted_glossary_term_quota import (
    WeightedGlossaryTermQuota,
    weighted_glossary_term_quota_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ClassificationLedgerStatus(StrEnum):
    """Where a classification ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ClassificationLedger:
    """A classification ledger as the classification team keeps it."""

    code: str
    name: str
    ratio: float
    ends_at: int
    batch_size: int
    description: str
    channel: str
    row_count: int
    segment: str
    column: str
    status: ClassificationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ClassificationLedgerStatus) -> bool:
        match self.status:
            case ClassificationLedgerStatus.OPEN:
                return next_ == ClassificationLedgerStatus.REOPENED
            case ClassificationLedgerStatus.IN_REVIEW:
                match next_:
                    case ClassificationLedgerStatus.RESOLVED | ClassificationLedgerStatus.ARCHIVED:
                        return True
                return False
            case ClassificationLedgerStatus.RESOLVED:
                match next_:
                    case ClassificationLedgerStatus.ARCHIVED:
                        return True
                return False
            case ClassificationLedgerStatus.REOPENED:
                return next_ == ClassificationLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: ClassificationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.row_count) * float(self.ends_at), 2)

    def copy(self) -> ClassificationLedger:
        return ClassificationLedger(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            description=self.description,
            channel=self.channel,
            row_count=self.row_count,
            segment=self.segment,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_classification_ledger(code: str, name: str) -> ClassificationLedger:
    """Starts a classification ledger in status open."""
    return ClassificationLedger(
        code=code,
        name=name,
        ratio=0.0,
        ends_at=0,
        batch_size=0,
        description="",
        channel="",
        row_count=0,
        segment="",
        column="",
        status=ClassificationLedgerStatus.OPEN,
    )


class ClassificationLedgerRule(Protocol):
    """A rule a classification ledger must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationLedger) -> list[str]: ...


@dataclass
class ClassificationLedgerCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationLedgerBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationLedger) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationLedgerRequiredDescriptionRule:
    message: str

    def check(self, item: ClassificationLedger) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationLedgerCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationLedgerValidator:
    """Runs every rule of a classification ledger."""

    rules: list[ClassificationLedgerRule]

    def validate(self, item: ClassificationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_ledger_validator() -> ClassificationLedgerValidator:
    return ClassificationLedgerValidator(
        rules=[ClassificationLedgerCodeLengthRule(max_length=3600), ClassificationLedgerBatchSizeRangeRule(min=255, max=86400), ClassificationLedgerRequiredDescriptionRule(message="classification ledger needs a value"), ClassificationLedgerCodePrefixRule(prefix="Q")],
    )


class ClassificationLedgerStore(Protocol):
    """Keeps classification ledgers by code."""

    def find(self, code: str) -> ClassificationLedger | None: ...

    def save(self, item: ClassificationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationLedger]: ...


@dataclass
class MemoryClassificationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationLedger]
    order: list[str]

    def find(self, code: str) -> ClassificationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationLedger) -> None:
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

    def list(self) -> list[ClassificationLedger]:
        out: list[ClassificationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_ledger_store() -> ClassificationLedgerStore:
    return MemoryClassificationLedgerStore(items={}, order=[])


@dataclass
class CachedClassificationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationLedgerStore
    entries: dict[str, ClassificationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationLedger]:
        return self.inner.list()


def new_cached_classification_ledger_store(
    inner: MemoryClassificationLedgerStore,
    ttl: int,
    clock: Clock,
) -> ClassificationLedgerStore:
    return CachedClassificationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationLedgerQuery:
    """Selects classification ledgers. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationLedger) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationLedger]) -> list[ClassificationLedger]:
        matched: list[ClassificationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_ledgers(
    store: ClassificationLedgerStore,
    query: ClassificationLedgerQuery,
) -> list[ClassificationLedger]:
    return query.apply(store.list())


@dataclass
class ClassificationLedgerView:
    """How screens and exports show a classification ledger."""

    code_text: str
    name: str
    ratio: str
    ends_at: str
    batch_size: str
    description_text: str
    channel: str
    row_count: str
    segment: str
    column: str
    status_label: str


def to_classification_ledger_view(item: ClassificationLedger) -> ClassificationLedgerView:
    return ClassificationLedgerView(
        code_text=item.code,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        ends_at=str(item.ends_at),
        batch_size=str(item.batch_size),
        description_text=truncate(item.description, 80),
        channel=truncate(item.channel, 64),
        row_count=str(item.row_count),
        segment=item.segment,
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_classification_ledger_views(items: list[ClassificationLedger]) -> list[ClassificationLedgerView]:
    views: list[ClassificationLedgerView] = []
    for item in items:
        views.append(to_classification_ledger_view(item))
    return views


def sum_classification_ledger_view(view: ClassificationLedgerView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_ends_at = int(view.ends_at)
    parsed_batch_size = int(view.batch_size)
    return parsed_ratio + float(parsed_ends_at) + float(parsed_batch_size)


@dataclass
class ClassificationLedgerReport:
    """Totals of classification ledgers by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_classification_ledger_report(
    title: str,
    items: list[ClassificationLedger],
    clock: Clock,
) -> ClassificationLedgerReport:
    groups: dict[str, list[ClassificationLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ClassificationLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_classification_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classification_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_classification_ledger(score: float) -> str:
    """Names the band a classification ledger score falls in."""
    if score < 17.5:
        return "elevated"
    if score < 37.2:
        return "low"
    if score < 60.6:
        return "critical"
    if score < 74.2:
        return "minimal"
    return "high"


def summarize_weighted_glossary_term_quotas_for_ledger(items: list[WeightedGlossaryTermQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_classification_ledgers_from_quota(items: list[WeightedGlossaryTermQuota]) -> list[ClassificationLedger]:
    out: list[ClassificationLedger] = []
    for item in items:
        derived = new_classification_ledger(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_classification_ledger(item: ClassificationLedger) -> str:
    return weighted_glossary_term_quota_bucket(item.projected_exposure())
