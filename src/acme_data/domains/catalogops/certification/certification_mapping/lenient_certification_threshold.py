"""Lenient certification thresholds: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientCertificationThresholdStatus(StrEnum):
    """Where a lenient certification threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientCertificationThreshold:
    """A lenient certification threshold. Its code is unique within a tenant."""

    code: str
    title: str
    description: str
    starts_at: int
    discount: float
    watermark: int
    category: str
    phone: str
    version: int
    budget: float
    capacity: int
    status: LenientCertificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCertificationThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientCertificationThresholdStatus) -> bool:
        match self.status:
            case LenientCertificationThresholdStatus.DRAFT:
                match next_:
                    case LenientCertificationThresholdStatus.PENDING:
                        return True
                return False
            case LenientCertificationThresholdStatus.PENDING:
                match next_:
                    case LenientCertificationThresholdStatus.ACTIVE | LenientCertificationThresholdStatus.SUSPENDED:
                        return True
                return False
            case LenientCertificationThresholdStatus.ACTIVE:
                match next_:
                    case LenientCertificationThresholdStatus.SUSPENDED | LenientCertificationThresholdStatus.CLOSED:
                        return True
                return False
            case LenientCertificationThresholdStatus.SUSPENDED:
                return next_ == LenientCertificationThresholdStatus.CLOSED
        return False

    def move_to(self, next_: LenientCertificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient certification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(self.budget + self.discount, 2)

    def copy(self) -> LenientCertificationThreshold:
        return LenientCertificationThreshold(
            code=self.code,
            title=self.title,
            description=self.description,
            starts_at=self.starts_at,
            discount=self.discount,
            watermark=self.watermark,
            category=self.category,
            phone=self.phone,
            version=self.version,
            budget=self.budget,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_certification_threshold(code: str, title: str) -> LenientCertificationThreshold:
    """Starts a lenient certification threshold in status draft."""
    return LenientCertificationThreshold(
        code=code,
        title=title,
        description="",
        starts_at=0,
        discount=0.0,
        watermark=0,
        category="",
        phone="",
        version=0,
        budget=0.0,
        capacity=0,
        status=LenientCertificationThresholdStatus.DRAFT,
    )


class LenientCertificationThresholdRule(Protocol):
    """A rule a lenient certification threshold must pass. Check returns its problems, or none."""

    def check(self, item: LenientCertificationThreshold) -> list[str]: ...


@dataclass
class LenientCertificationThresholdVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientCertificationThreshold) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class LenientCertificationThresholdWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LenientCertificationThreshold) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCertificationThresholdCodeLengthRule:
    max_length: int

    def check(self, item: LenientCertificationThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCertificationThresholdValidator:
    """Runs every rule of a lenient certification threshold."""

    rules: list[LenientCertificationThresholdRule]

    def validate(self, item: LenientCertificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCertificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCertificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_certification_threshold_validator() -> LenientCertificationThresholdValidator:
    return LenientCertificationThresholdValidator(
        rules=[LenientCertificationThresholdVersionRangeRule(min=64, max=255), LenientCertificationThresholdWatermarkRangeRule(min=80, max=120), LenientCertificationThresholdCodeLengthRule(max_length=16)],
    )


class LenientCertificationThresholdStore(Protocol):
    """Keeps lenient certification thresholds by code."""

    def find(self, code: str) -> LenientCertificationThreshold | None: ...

    def save(self, item: LenientCertificationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCertificationThreshold]: ...


@dataclass
class MemoryLenientCertificationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCertificationThreshold]
    order: list[str]

    def find(self, code: str) -> LenientCertificationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCertificationThreshold) -> None:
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

    def list(self) -> list[LenientCertificationThreshold]:
        out: list[LenientCertificationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_certification_threshold_store() -> LenientCertificationThresholdStore:
    return MemoryLenientCertificationThresholdStore(items={}, order=[])


@dataclass
class CachedLenientCertificationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCertificationThresholdStore
    entries: dict[str, LenientCertificationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCertificationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCertificationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCertificationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCertificationThreshold]:
        return self.inner.list()


def new_cached_lenient_certification_threshold_store(
    inner: MemoryLenientCertificationThresholdStore,
    ttl: int,
    clock: Clock,
) -> LenientCertificationThresholdStore:
    return CachedLenientCertificationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCertificationThresholdQuery:
    """Selects lenient certification thresholds. Empty fields match all."""

    category: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCertificationThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCertificationThreshold]) -> list[LenientCertificationThreshold]:
        matched: list[LenientCertificationThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_certification_thresholds(
    store: LenientCertificationThresholdStore,
    query: LenientCertificationThresholdQuery,
) -> list[LenientCertificationThreshold]:
    return query.apply(store.list())


@dataclass
class LenientCertificationThresholdReport:
    """Totals of lenient certification thresholds by category."""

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


def build_lenient_certification_threshold_report(
    title: str,
    items: list[LenientCertificationThreshold],
    clock: Clock,
) -> LenientCertificationThresholdReport:
    groups: dict[str, list[LenientCertificationThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientCertificationThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return LenientCertificationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_certification_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_lenient_certification_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_certification_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
