"""Metric records: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MetricRecordStatus(StrEnum):
    """Where a metric record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MetricRecord:
    """A metric record. Its code is unique within a tenant."""

    code: str
    label: str
    limit: int
    segment: str
    contact_email: str
    unit: str
    discount: float
    margin: float
    threshold: float
    status: MetricRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MetricRecordStatus) -> bool:
        match self.status:
            case MetricRecordStatus.NEW:
                match next_:
                    case MetricRecordStatus.RUNNING:
                        return True
                return False
            case MetricRecordStatus.QUEUED:
                return next_ == MetricRecordStatus.DONE
            case MetricRecordStatus.RUNNING:
                match next_:
                    case MetricRecordStatus.FAILED:
                        return True
                return False
            case MetricRecordStatus.DONE:
                return next_ == MetricRecordStatus.FAILED
        return False

    def move_to(self, next_: MetricRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(self.discount - self.margin, 2)

    def copy(self) -> MetricRecord:
        return MetricRecord(
            code=self.code,
            label=self.label,
            limit=self.limit,
            segment=self.segment,
            contact_email=self.contact_email,
            unit=self.unit,
            discount=self.discount,
            margin=self.margin,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_metric_record(code: str, label: str) -> MetricRecord:
    """Starts a metric record in status new."""
    return MetricRecord(
        code=code,
        label=label,
        limit=0,
        segment="",
        contact_email="",
        unit="",
        discount=0.0,
        margin=0.0,
        threshold=0.0,
        status=MetricRecordStatus.NEW,
    )


class MetricRecordRule(Protocol):
    """A rule a metric record must pass. Check returns its problems, or none."""

    def check(self, item: MetricRecord) -> list[str]: ...


@dataclass
class MetricRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MetricRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class MetricRecordThresholdRangeRule:
    min: float
    max: float

    def check(self, item: MetricRecord) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class MetricRecordContactEmailLengthRule:
    max_length: int

    def check(self, item: MetricRecord) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricRecordLabelLengthRule:
    max_length: int

    def check(self, item: MetricRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricRecordCodePrefixRule:
    prefix: str

    def check(self, item: MetricRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricRecordValidator:
    """Runs every rule of a metric record."""

    rules: list[MetricRecordRule]

    def validate(self, item: MetricRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_record_validator() -> MetricRecordValidator:
    return MetricRecordValidator(
        rules=[MetricRecordAllowedCodeRule(allowed=["global"]), MetricRecordThresholdRangeRule(min=8.3, max=4222.6), MetricRecordContactEmailLengthRule(max_length=255), MetricRecordLabelLengthRule(max_length=80), MetricRecordCodePrefixRule(prefix="ACM")],
    )


class MetricRecordStore(Protocol):
    """Keeps metric records by code."""

    def find(self, code: str) -> MetricRecord | None: ...

    def save(self, item: MetricRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricRecord]: ...


@dataclass
class MemoryMetricRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricRecord]
    order: list[str]

    def find(self, code: str) -> MetricRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricRecord) -> None:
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

    def list(self) -> list[MetricRecord]:
        out: list[MetricRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_record_store() -> MetricRecordStore:
    return MemoryMetricRecordStore(items={}, order=[])


@dataclass
class CachedMetricRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricRecordStore
    entries: dict[str, MetricRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricRecord]:
        return self.inner.list()


def new_cached_metric_record_store(inner: MemoryMetricRecordStore, ttl: int, clock: Clock) -> MetricRecordStore:
    return CachedMetricRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricRecordQuery:
    """Selects metric records. Empty fields match all."""

    segment: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricRecord]) -> list[MetricRecord]:
        matched: list[MetricRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_records(store: MetricRecordStore, query: MetricRecordQuery) -> list[MetricRecord]:
    return query.apply(store.list())


def metric_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def metric_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_metric_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def metric_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88107.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88107.0:
            break
        spent += amount
        accepted += 1
    return accepted
