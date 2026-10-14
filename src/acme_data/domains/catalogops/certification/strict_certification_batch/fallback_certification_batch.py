"""Fallback certification batches: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackCertificationBatchStatus(StrEnum):
    """Where a fallback certification batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackCertificationBatch:
    """One fallback certification batch, with what the planners need to act on it."""

    code: str
    title: str
    window_days: int
    retries: int
    rate: float
    cost: float
    segment: str
    partition: str
    quantity: int
    status: FallbackCertificationBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCertificationBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackCertificationBatchStatus) -> bool:
        match self.status:
            case FallbackCertificationBatchStatus.PROPOSED:
                match next_:
                    case FallbackCertificationBatchStatus.APPROVED | FallbackCertificationBatchStatus.WITHDRAWN:
                        return True
                return False
            case FallbackCertificationBatchStatus.APPROVED:
                match next_:
                    case FallbackCertificationBatchStatus.REJECTED | FallbackCertificationBatchStatus.WITHDRAWN:
                        return True
                return False
            case FallbackCertificationBatchStatus.REJECTED:
                match next_:
                    case FallbackCertificationBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCertificationBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback certification batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(float(self.quantity) * float(self.retries), 2)

    def copy(self) -> FallbackCertificationBatch:
        return FallbackCertificationBatch(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            retries=self.retries,
            rate=self.rate,
            cost=self.cost,
            segment=self.segment,
            partition=self.partition,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_certification_batch(code: str, title: str) -> FallbackCertificationBatch:
    """Starts a fallback certification batch in status proposed."""
    return FallbackCertificationBatch(
        code=code,
        title=title,
        window_days=0,
        retries=0,
        rate=0.0,
        cost=0.0,
        segment="",
        partition="",
        quantity=0,
        status=FallbackCertificationBatchStatus.PROPOSED,
    )


class FallbackCertificationBatchRule(Protocol):
    """A rule a fallback certification batch must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCertificationBatch) -> list[str]: ...


@dataclass
class FallbackCertificationBatchAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: FallbackCertificationBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is blocked"]
        return []


@dataclass
class FallbackCertificationBatchRequiredSegmentRule:
    message: str

    def check(self, item: FallbackCertificationBatch) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCertificationBatchCostRangeRule:
    min: float
    max: float

    def check(self, item: FallbackCertificationBatch) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class FallbackCertificationBatchRequiredCodeRule:
    message: str

    def check(self, item: FallbackCertificationBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCertificationBatchPartitionLengthRule:
    max_length: int

    def check(self, item: FallbackCertificationBatch) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCertificationBatchValidator:
    """Runs every rule of a fallback certification batch."""

    rules: list[FallbackCertificationBatchRule]

    def validate(self, item: FallbackCertificationBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackCertificationBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCertificationBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_certification_batch_validator() -> FallbackCertificationBatchValidator:
    return FallbackCertificationBatchValidator(
        rules=[FallbackCertificationBatchAllowedSegmentRule(allowed=["tiered"]), FallbackCertificationBatchRequiredSegmentRule(message="fallback certification batch needs this field"), FallbackCertificationBatchCostRangeRule(min=3.0, max=3000.5), FallbackCertificationBatchRequiredCodeRule(message="fallback certification batch needs a value"), FallbackCertificationBatchPartitionLengthRule(max_length=86400)],
    )


class FallbackCertificationBatchStore(Protocol):
    """Keeps fallback certification batches by code."""

    def find(self, code: str) -> FallbackCertificationBatch | None: ...

    def save(self, item: FallbackCertificationBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCertificationBatch]: ...


@dataclass
class MemoryFallbackCertificationBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCertificationBatch]
    order: list[str]

    def find(self, code: str) -> FallbackCertificationBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCertificationBatch) -> None:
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

    def list(self) -> list[FallbackCertificationBatch]:
        out: list[FallbackCertificationBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_certification_batch_store() -> FallbackCertificationBatchStore:
    return MemoryFallbackCertificationBatchStore(items={}, order=[])


@dataclass
class CachedFallbackCertificationBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCertificationBatchStore
    entries: dict[str, FallbackCertificationBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCertificationBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCertificationBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCertificationBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCertificationBatch]:
        return self.inner.list()


def new_cached_fallback_certification_batch_store(
    inner: MemoryFallbackCertificationBatchStore,
    ttl: int,
    clock: Clock,
) -> FallbackCertificationBatchStore:
    return CachedFallbackCertificationBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCertificationBatchQuery:
    """Selects fallback certification batches. Empty fields match all."""

    segment: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCertificationBatch) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCertificationBatch]) -> list[FallbackCertificationBatch]:
        matched: list[FallbackCertificationBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_certification_batches(
    store: FallbackCertificationBatchStore,
    query: FallbackCertificationBatchQuery,
) -> list[FallbackCertificationBatch]:
    return query.apply(store.list())


@dataclass
class FallbackCertificationBatchView:
    """How screens and exports show a fallback certification batch."""

    code_text: str
    title: str
    window_days: str
    retries: str
    rate_text: str
    cost_text: str
    segment_text: str
    partition_text: str
    quantity: str
    status_label: str


def to_fallback_certification_batch_view(item: FallbackCertificationBatch) -> FallbackCertificationBatchView:
    return FallbackCertificationBatchView(
        code_text=item.code,
        title=item.title,
        window_days=str(item.window_days),
        retries=str(item.retries),
        rate_text=format(item.rate, ".2f"),
        cost_text=format(item.cost, ".2f"),
        segment_text=item.segment,
        partition_text=truncate(item.partition, 80),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_certification_batch_views(
    items: list[FallbackCertificationBatch],
) -> list[FallbackCertificationBatchView]:
    views: list[FallbackCertificationBatchView] = []
    for item in items:
        views.append(to_fallback_certification_batch_view(item))
    return views


def sum_fallback_certification_batch_view(view: FallbackCertificationBatchView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_retries = int(view.retries)
    parsed_rate = float(view.rate_text)
    return float(parsed_window_days) + float(parsed_retries) + parsed_rate


@dataclass
class FallbackCertificationBatchReport:
    """Totals of fallback certification batches by segment."""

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


def build_fallback_certification_batch_report(
    title: str,
    items: list[FallbackCertificationBatch],
    clock: Clock,
) -> FallbackCertificationBatchReport:
    groups: dict[str, list[FallbackCertificationBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackCertificationBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return FallbackCertificationBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackCertificationBatchCoordinator:
    """Moves fallback certification batches through their life cycle and keeps a journal of what it did."""

    store: FallbackCertificationBatchStore
    validator: FallbackCertificationBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback certification batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCertificationBatchStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback certification batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCertificationBatchStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_fallback_certification_batch_coordinator(
    store: FallbackCertificationBatchStore,
    clock: Clock,
) -> FallbackCertificationBatchCoordinator:
    return FallbackCertificationBatchCoordinator(
        store=store,
        validator=default_fallback_certification_batch_validator(),
        clock=clock,
        journal=[],
    )


def fallback_certification_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87830.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87830.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_certification_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
