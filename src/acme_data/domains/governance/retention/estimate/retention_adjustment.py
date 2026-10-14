"""Retention adjustments: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RetentionAdjustmentStatus(StrEnum):
    """Where a retention adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RetentionAdjustment:
    """A retention adjustment as the retention team keeps it."""

    code: str
    name: str
    updated_at: int
    model_id: str
    approved: bool
    capacity: int
    revision: int
    amount: float
    segment: str
    status: RetentionAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionAdjustmentStatus) -> bool:
        match self.status:
            case RetentionAdjustmentStatus.CREATED:
                match next_:
                    case RetentionAdjustmentStatus.VALIDATED | RetentionAdjustmentStatus.PUBLISHED:
                        return True
                return False
            case RetentionAdjustmentStatus.VALIDATED:
                match next_:
                    case RetentionAdjustmentStatus.RETIRED:
                        return True
                return False
            case RetentionAdjustmentStatus.PUBLISHED:
                return next_ == RetentionAdjustmentStatus.RETIRED
        return False

    def move_to(self, next_: RetentionAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'retention adjustment'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.capacity) * float(self.updated_at), 2)

    def copy(self) -> RetentionAdjustment:
        return RetentionAdjustment(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            model_id=self.model_id,
            approved=self.approved,
            capacity=self.capacity,
            revision=self.revision,
            amount=self.amount,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_retention_adjustment(code: str, name: str) -> RetentionAdjustment:
    """Starts a retention adjustment in status created."""
    return RetentionAdjustment(
        code=code,
        name=name,
        updated_at=0,
        model_id="",
        approved=False,
        capacity=0,
        revision=0,
        amount=0.0,
        segment="",
        status=RetentionAdjustmentStatus.CREATED,
    )


class RetentionAdjustmentRule(Protocol):
    """A rule a retention adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RetentionAdjustment) -> list[str]: ...


@dataclass
class RetentionAdjustmentApprovedGuardRule:
    limit: int

    def check(self, item: RetentionAdjustment) -> list[str]:
        if item.approved and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class RetentionAdjustmentModelIdLengthRule:
    max_length: int

    def check(self, item: RetentionAdjustment) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: RetentionAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionAdjustmentValidator:
    """Runs every rule of a retention adjustment."""

    rules: list[RetentionAdjustmentRule]

    def validate(self, item: RetentionAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_adjustment_validator() -> RetentionAdjustmentValidator:
    return RetentionAdjustmentValidator(
        rules=[RetentionAdjustmentApprovedGuardRule(limit=3600), RetentionAdjustmentModelIdLengthRule(max_length=3600), RetentionAdjustmentRequiredCodeRule(message="retention adjustment needs an entry")],
    )


class RetentionAdjustmentStore(Protocol):
    """Keeps retention adjustments by code."""

    def find(self, code: str) -> RetentionAdjustment | None: ...

    def save(self, item: RetentionAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionAdjustment]: ...


@dataclass
class MemoryRetentionAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionAdjustment]
    order: list[str]

    def find(self, code: str) -> RetentionAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionAdjustment) -> None:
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

    def list(self) -> list[RetentionAdjustment]:
        out: list[RetentionAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_adjustment_store() -> RetentionAdjustmentStore:
    return MemoryRetentionAdjustmentStore(items={}, order=[])


@dataclass
class CachedRetentionAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionAdjustmentStore
    entries: dict[str, RetentionAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionAdjustment]:
        return self.inner.list()


def new_cached_retention_adjustment_store(
    inner: MemoryRetentionAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RetentionAdjustmentStore:
    return CachedRetentionAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RetentionAdjustmentQuery:
    """Selects retention adjustments. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionAdjustment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionAdjustment]) -> list[RetentionAdjustment]:
        matched: list[RetentionAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_adjustments(
    store: RetentionAdjustmentStore,
    query: RetentionAdjustmentQuery,
) -> list[RetentionAdjustment]:
    return query.apply(store.list())


@dataclass
class RetentionAdjustmentView:
    """How screens and exports show a retention adjustment."""

    code_text: str
    name: str
    updated_at: str
    model_id: str
    approved_text: str
    capacity: str
    revision: str
    amount: str
    segment_text: str
    status_label: str


def to_retention_adjustment_view(item: RetentionAdjustment) -> RetentionAdjustmentView:
    return RetentionAdjustmentView(
        code_text=truncate(item.code, 120),
        name=item.name,
        updated_at=str(item.updated_at),
        model_id=item.model_id,
        approved_text=f"{item.approved}",
        capacity=str(item.capacity),
        revision=str(item.revision),
        amount=format(item.amount, ".2f"),
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_retention_adjustment_views(items: list[RetentionAdjustment]) -> list[RetentionAdjustmentView]:
    views: list[RetentionAdjustmentView] = []
    for item in items:
        views.append(to_retention_adjustment_view(item))
    return views


def sum_retention_adjustment_view(view: RetentionAdjustmentView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_capacity = int(view.capacity)
    parsed_revision = int(view.revision)
    return float(parsed_updated_at) + float(parsed_capacity) + float(parsed_revision)


@dataclass
class RetentionAdjustmentReport:
    """Totals of retention adjustments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_retention_adjustment_report(
    title: str,
    items: list[RetentionAdjustment],
    clock: Clock,
) -> RetentionAdjustmentReport:
    groups: dict[str, list[RetentionAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return RetentionAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_retention_adjustment_code(code: str) -> str:
    """Puts a retention adjustment code in its canonical RA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RA-"):
        return clean
    return f"RA-{clean.replace(' ', '-')}"


def retention_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14102.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14102.0:
            break
        spent += amount
        accepted += 1
    return accepted


def retention_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
