"""Certification exceptions: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CertificationExceptionStatus(StrEnum):
    """Where a certification exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationException:
    """A certification exception as the certification team keeps it."""

    code: str
    title: str
    margin: float
    created_at: int
    category: str
    notes: str
    status: CertificationExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationExceptionStatus) -> bool:
        match self.status:
            case CertificationExceptionStatus.OPEN:
                return next_ == CertificationExceptionStatus.RESOLVED or next_ == CertificationExceptionStatus.ARCHIVED
            case CertificationExceptionStatus.IN_REVIEW:
                match next_:
                    case CertificationExceptionStatus.REOPENED:
                        return True
                return False
            case CertificationExceptionStatus.RESOLVED:
                match next_:
                    case CertificationExceptionStatus.REOPENED:
                        return True
                return False
            case CertificationExceptionStatus.REOPENED:
                match next_:
                    case CertificationExceptionStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(self.margin + float(self.created_at), 2)

    def copy(self) -> CertificationException:
        return CertificationException(
            code=self.code,
            title=self.title,
            margin=self.margin,
            created_at=self.created_at,
            category=self.category,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_certification_exception(code: str, title: str) -> CertificationException:
    """Starts a certification exception in status open."""
    return CertificationException(
        code=code,
        title=title,
        margin=0.0,
        created_at=0,
        category="",
        notes="",
        status=CertificationExceptionStatus.OPEN,
    )


class CertificationExceptionStore(Protocol):
    """Keeps certification exceptions by code."""

    def find(self, code: str) -> CertificationException | None: ...

    def save(self, item: CertificationException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationException]: ...


@dataclass
class MemoryCertificationExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationException]
    order: list[str]

    def find(self, code: str) -> CertificationException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationException) -> None:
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

    def list(self) -> list[CertificationException]:
        out: list[CertificationException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_exception_store() -> CertificationExceptionStore:
    return MemoryCertificationExceptionStore(items={}, order=[])


@dataclass
class CachedCertificationExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationExceptionStore
    entries: dict[str, CertificationException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationException]:
        return self.inner.list()


def new_cached_certification_exception_store(
    inner: MemoryCertificationExceptionStore,
    ttl: int,
    clock: Clock,
) -> CertificationExceptionStore:
    return CachedCertificationExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationExceptionQuery:
    """Selects certification exceptions. Empty fields match all."""

    category: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationException) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationException]) -> list[CertificationException]:
        matched: list[CertificationException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_exceptions(
    store: CertificationExceptionStore,
    query: CertificationExceptionQuery,
) -> list[CertificationException]:
    return query.apply(store.list())


class CertificationExceptionAdjuster(Protocol):
    """One step of the certification exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationException, value: float) -> float: ...


@dataclass
class CategoryCertificationExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CertificationException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCertificationExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCertificationExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCertificationExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CertificationExceptionEngine:
    """Runs the certification exception steps in order and keeps a trace of each."""

    steps: list[CertificationExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CertificationException) -> float:
        current = item.weighted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_certification_exception_engine(flags: Registry) -> CertificationExceptionEngine:
    return CertificationExceptionEngine(
        steps=[CategoryCertificationExceptionAdjuster(factors={"central": 0.73}), FlaggedCertificationExceptionAdjuster(flags=flags, flag="certification-exception-seasonal", percent=2.7), RoundingCertificationExceptionAdjuster(step=0.05), CapCertificationExceptionAdjuster(cap=7560.0)],
        trace=[],
        floor=3.3,
        ceiling=92826.0,
    )


@dataclass
class CertificationExceptionView:
    """How screens and exports show a certification exception."""

    code: str
    title: str
    margin: str
    created_at: str
    category: str
    notes: str
    status_label: str


def to_certification_exception_view(item: CertificationException) -> CertificationExceptionView:
    return CertificationExceptionView(
        code=item.code,
        title=item.title,
        margin=format(item.margin, ".2f"),
        created_at=str(item.created_at),
        category=item.category,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_certification_exception_views(items: list[CertificationException]) -> list[CertificationExceptionView]:
    views: list[CertificationExceptionView] = []
    for item in items:
        views.append(to_certification_exception_view(item))
    return views


def sum_certification_exception_view(view: CertificationExceptionView) -> float:
    parsed_margin = float(view.margin)
    parsed_created_at = int(view.created_at)
    return parsed_margin + float(parsed_created_at)


def certification_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_certification_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def certification_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def certification_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
