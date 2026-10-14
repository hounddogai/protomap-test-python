"""Lenient retention metrics: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientRetentionMetricStatus(StrEnum):
    """Where a lenient retention metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientRetentionMetric:
    """The record of a lenient retention metric and its current status."""

    code: str
    title: str
    unit: str
    attributes: dict[str, str]
    quantity: int
    version: int
    budget: float
    partition: str
    phone: str
    contact_email: str
    country: str
    status: LenientRetentionMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRetentionMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientRetentionMetricStatus) -> bool:
        match self.status:
            case LenientRetentionMetricStatus.IDLE:
                return next_ == LenientRetentionMetricStatus.WARMING
            case LenientRetentionMetricStatus.WARMING:
                return next_ == LenientRetentionMetricStatus.READY or next_ == LenientRetentionMetricStatus.STOPPED
            case LenientRetentionMetricStatus.READY:
                match next_:
                    case LenientRetentionMetricStatus.DRAINING | LenientRetentionMetricStatus.STOPPED:
                        return True
                return False
            case LenientRetentionMetricStatus.DRAINING:
                return next_ == LenientRetentionMetricStatus.STOPPED
        return False

    def move_to(self, next_: LenientRetentionMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient retention metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'lenient retention metric'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(self.budget - float(self.version), 2)

    def copy(self) -> LenientRetentionMetric:
        return LenientRetentionMetric(
            code=self.code,
            title=self.title,
            unit=self.unit,
            attributes=self.attributes,
            quantity=self.quantity,
            version=self.version,
            budget=self.budget,
            partition=self.partition,
            phone=self.phone,
            contact_email=self.contact_email,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_retention_metric(code: str, title: str) -> LenientRetentionMetric:
    """Starts a lenient retention metric in status idle."""
    return LenientRetentionMetric(
        code=code,
        title=title,
        unit="",
        attributes={},
        quantity=0,
        version=0,
        budget=0.0,
        partition="",
        phone="",
        contact_email="",
        country="",
        status=LenientRetentionMetricStatus.IDLE,
    )


class LenientRetentionMetricRule(Protocol):
    """A rule a lenient retention metric must pass. Check returns its problems, or none."""

    def check(self, item: LenientRetentionMetric) -> list[str]: ...


@dataclass
class LenientRetentionMetricCodePrefixRule:
    prefix: str

    def check(self, item: LenientRetentionMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientRetentionMetricCodeLengthRule:
    max_length: int

    def check(self, item: LenientRetentionMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRetentionMetricRequiredUnitRule:
    message: str

    def check(self, item: LenientRetentionMetric) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRetentionMetricVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientRetentionMetric) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class LenientRetentionMetricRequiredCodeRule:
    message: str

    def check(self, item: LenientRetentionMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRetentionMetricRequiredTitleRule:
    message: str

    def check(self, item: LenientRetentionMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRetentionMetricValidator:
    """Runs every rule of a lenient retention metric."""

    rules: list[LenientRetentionMetricRule]

    def validate(self, item: LenientRetentionMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRetentionMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRetentionMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_retention_metric_validator() -> LenientRetentionMetricValidator:
    return LenientRetentionMetricValidator(
        rules=[LenientRetentionMetricCodePrefixRule(prefix="ACM"), LenientRetentionMetricCodeLengthRule(max_length=1000), LenientRetentionMetricRequiredUnitRule(message="lenient retention metric needs an entry"), LenientRetentionMetricVersionRangeRule(min=16, max=86400), LenientRetentionMetricRequiredCodeRule(message="lenient retention metric needs an entry"), LenientRetentionMetricRequiredTitleRule(message="lenient retention metric needs a value")],
    )


class LenientRetentionMetricStore(Protocol):
    """Keeps lenient retention metrics by code."""

    def find(self, code: str) -> LenientRetentionMetric | None: ...

    def save(self, item: LenientRetentionMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRetentionMetric]: ...


@dataclass
class MemoryLenientRetentionMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRetentionMetric]
    order: list[str]

    def find(self, code: str) -> LenientRetentionMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRetentionMetric) -> None:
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

    def list(self) -> list[LenientRetentionMetric]:
        out: list[LenientRetentionMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_retention_metric_store() -> LenientRetentionMetricStore:
    return MemoryLenientRetentionMetricStore(items={}, order=[])


@dataclass
class CachedLenientRetentionMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRetentionMetricStore
    entries: dict[str, LenientRetentionMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRetentionMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRetentionMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRetentionMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRetentionMetric]:
        return self.inner.list()


def new_cached_lenient_retention_metric_store(
    inner: MemoryLenientRetentionMetricStore,
    ttl: int,
    clock: Clock,
) -> LenientRetentionMetricStore:
    return CachedLenientRetentionMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRetentionMetricQuery:
    """Selects lenient retention metrics. Empty fields match all."""

    unit: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRetentionMetric) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRetentionMetric]) -> list[LenientRetentionMetric]:
        matched: list[LenientRetentionMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_retention_metrics(
    store: LenientRetentionMetricStore,
    query: LenientRetentionMetricQuery,
) -> list[LenientRetentionMetric]:
    return query.apply(store.list())


def lenient_retention_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def lenient_retention_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43004.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43004.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_retention_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
