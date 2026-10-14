"""Metric exceptions: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class MetricExceptionStatus(StrEnum):
    """Where a metric exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MetricException:
    """A metric exception as the metric team keeps it."""

    code: str
    name: str
    segment: str
    description: str
    column: str
    row_count: int
    ratio: float
    amount: float
    batch_size: int
    status: MetricExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MetricExceptionStatus) -> bool:
        match self.status:
            case MetricExceptionStatus.DRAFT:
                match next_:
                    case MetricExceptionStatus.ACTIVE | MetricExceptionStatus.CLOSED:
                        return True
                return False
            case MetricExceptionStatus.PENDING:
                return next_ == MetricExceptionStatus.ACTIVE or next_ == MetricExceptionStatus.SUSPENDED
            case MetricExceptionStatus.ACTIVE:
                return next_ == MetricExceptionStatus.SUSPENDED
            case MetricExceptionStatus.SUSPENDED:
                match next_:
                    case MetricExceptionStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'metric exception'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.batch_size) + float(self.row_count), 2)

    def copy(self) -> MetricException:
        return MetricException(
            code=self.code,
            name=self.name,
            segment=self.segment,
            description=self.description,
            column=self.column,
            row_count=self.row_count,
            ratio=self.ratio,
            amount=self.amount,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_metric_exception(code: str, name: str) -> MetricException:
    """Starts a metric exception in status draft."""
    return MetricException(
        code=code,
        name=name,
        segment="",
        description="",
        column="",
        row_count=0,
        ratio=0.0,
        amount=0.0,
        batch_size=0,
        status=MetricExceptionStatus.DRAFT,
    )


class MetricExceptionRule(Protocol):
    """A rule a metric exception must pass. Check returns its problems, or none."""

    def check(self, item: MetricException) -> list[str]: ...


@dataclass
class MetricExceptionRequiredSegmentRule:
    message: str

    def check(self, item: MetricException) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricExceptionRequiredNameRule:
    message: str

    def check(self, item: MetricException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricExceptionAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: MetricException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is missing"]
        return []


@dataclass
class MetricExceptionDescriptionLengthRule:
    max_length: int

    def check(self, item: MetricException) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricExceptionNameLengthRule:
    max_length: int

    def check(self, item: MetricException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricExceptionRowCountRangeRule:
    min: int
    max: int

    def check(self, item: MetricException) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricExceptionValidator:
    """Runs every rule of a metric exception."""

    rules: list[MetricExceptionRule]

    def validate(self, item: MetricException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_exception_validator() -> MetricExceptionValidator:
    return MetricExceptionValidator(
        rules=[MetricExceptionRequiredSegmentRule(message="metric exception needs a value"), MetricExceptionRequiredNameRule(message="metric exception needs an entry"), MetricExceptionAllowedDescriptionRule(allowed=[]), MetricExceptionDescriptionLengthRule(max_length=3600), MetricExceptionNameLengthRule(max_length=1000), MetricExceptionRowCountRangeRule(min=120, max=255)],
    )


class MetricExceptionStore(Protocol):
    """Keeps metric exceptions by code."""

    def find(self, code: str) -> MetricException | None: ...

    def save(self, item: MetricException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricException]: ...


@dataclass
class MemoryMetricExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricException]
    order: list[str]

    def find(self, code: str) -> MetricException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricException) -> None:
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

    def list(self) -> list[MetricException]:
        out: list[MetricException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_exception_store() -> MetricExceptionStore:
    return MemoryMetricExceptionStore(items={}, order=[])


@dataclass
class CachedMetricExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricExceptionStore
    entries: dict[str, MetricException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricException]:
        return self.inner.list()


def new_cached_metric_exception_store(
    inner: MemoryMetricExceptionStore,
    ttl: int,
    clock: Clock,
) -> MetricExceptionStore:
    return CachedMetricExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricExceptionQuery:
    """Selects metric exceptions. Empty fields match all."""

    segment: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricException) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricException]) -> list[MetricException]:
        matched: list[MetricException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_exceptions(store: MetricExceptionStore, query: MetricExceptionQuery) -> list[MetricException]:
    return query.apply(store.list())


def metric_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def metric_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64525.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64525.0:
            break
        spent += amount
        accepted += 1
    return accepted
