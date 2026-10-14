"""Measure estimates: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class MeasureEstimateStatus(StrEnum):
    """Where a measure estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MeasureEstimate:
    """A measure estimate. Its code is unique within a tenant."""

    code: str
    label: str
    created_at: int
    locale: str
    segment: str
    status: MeasureEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MeasureEstimateStatus) -> bool:
        match self.status:
            case MeasureEstimateStatus.DRAFT:
                return next_ == MeasureEstimateStatus.PENDING or next_ == MeasureEstimateStatus.CLOSED
            case MeasureEstimateStatus.PENDING:
                return next_ == MeasureEstimateStatus.ACTIVE
            case MeasureEstimateStatus.ACTIVE:
                return next_ == MeasureEstimateStatus.CLOSED
            case MeasureEstimateStatus.SUSPENDED:
                match next_:
                    case MeasureEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'measure estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> MeasureEstimate:
        return MeasureEstimate(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            locale=self.locale,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_measure_estimate(code: str, label: str) -> MeasureEstimate:
    """Starts a measure estimate in status draft."""
    return MeasureEstimate(
        code=code,
        label=label,
        created_at=0,
        locale="",
        segment="",
        status=MeasureEstimateStatus.DRAFT,
    )


class MeasureEstimateRule(Protocol):
    """A rule a measure estimate must pass. Check returns its problems, or none."""

    def check(self, item: MeasureEstimate) -> list[str]: ...


@dataclass
class MeasureEstimateLocaleLengthRule:
    max_length: int

    def check(self, item: MeasureEstimate) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureEstimateCodeLengthRule:
    max_length: int

    def check(self, item: MeasureEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureEstimateCodePrefixRule:
    prefix: str

    def check(self, item: MeasureEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureEstimateCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MeasureEstimate) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureEstimateRequiredCodeRule:
    message: str

    def check(self, item: MeasureEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureEstimateValidator:
    """Runs every rule of a measure estimate."""

    rules: list[MeasureEstimateRule]

    def validate(self, item: MeasureEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_estimate_validator() -> MeasureEstimateValidator:
    return MeasureEstimateValidator(
        rules=[MeasureEstimateLocaleLengthRule(max_length=1000), MeasureEstimateCodeLengthRule(max_length=86400), MeasureEstimateCodePrefixRule(prefix="ACM"), MeasureEstimateCreatedAtRangeRule(min=64, max=80), MeasureEstimateRequiredCodeRule(message="measure estimate needs an entry")],
    )


class MeasureEstimateStore(Protocol):
    """Keeps measure estimates by code."""

    def find(self, code: str) -> MeasureEstimate | None: ...

    def save(self, item: MeasureEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureEstimate]: ...


@dataclass
class MemoryMeasureEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureEstimate]
    order: list[str]

    def find(self, code: str) -> MeasureEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureEstimate) -> None:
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

    def list(self) -> list[MeasureEstimate]:
        out: list[MeasureEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_estimate_store() -> MeasureEstimateStore:
    return MemoryMeasureEstimateStore(items={}, order=[])


@dataclass
class CachedMeasureEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureEstimateStore
    entries: dict[str, MeasureEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureEstimate]:
        return self.inner.list()


def new_cached_measure_estimate_store(
    inner: MemoryMeasureEstimateStore,
    ttl: int,
    clock: Clock,
) -> MeasureEstimateStore:
    return CachedMeasureEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureEstimateQuery:
    """Selects measure estimates. Empty fields match all."""

    locale: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureEstimate]) -> list[MeasureEstimate]:
        matched: list[MeasureEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_estimates(store: MeasureEstimateStore, query: MeasureEstimateQuery) -> list[MeasureEstimate]:
    return query.apply(store.list())


@dataclass
class MeasureEstimateView:
    """How screens and exports show a measure estimate."""

    code_text: str
    label: str
    created_at: str
    locale: str
    segment_text: str
    status_label: str


def to_measure_estimate_view(item: MeasureEstimate) -> MeasureEstimateView:
    return MeasureEstimateView(
        code_text=truncate(item.code, 120),
        label=item.label,
        created_at=str(item.created_at),
        locale=item.locale,
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_measure_estimate_views(items: list[MeasureEstimate]) -> list[MeasureEstimateView]:
    views: list[MeasureEstimateView] = []
    for item in items:
        views.append(to_measure_estimate_view(item))
    return views


def sum_measure_estimate_view(view: MeasureEstimateView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


def measure_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_measure_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def measure_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3162.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3162.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_measure_estimate(score: float) -> str:
    """Names the band a measure estimate score falls in."""
    if score < 2.7:
        return "medium"
    if score < 17.4:
        return "watch"
    if score < 24.1:
        return "elevated"
    if score < 31.3:
        return "ok"
    return "critical"
