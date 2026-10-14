"""Quarantine exceptions: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class QuarantineExceptionStatus(StrEnum):
    """Where a quarantine exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QuarantineException:
    """A quarantine exception. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    ratio: float
    tags: list[str]
    watermark: int
    status: QuarantineExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QuarantineExceptionStatus) -> bool:
        match self.status:
            case QuarantineExceptionStatus.PROPOSED:
                match next_:
                    case QuarantineExceptionStatus.APPROVED | QuarantineExceptionStatus.WITHDRAWN:
                        return True
                return False
            case QuarantineExceptionStatus.APPROVED:
                return next_ == QuarantineExceptionStatus.WITHDRAWN
            case QuarantineExceptionStatus.REJECTED:
                match next_:
                    case QuarantineExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.ratio - float(self.watermark), 2)

    def copy(self) -> QuarantineException:
        return QuarantineException(
            code=self.code,
            title=self.title,
            summary=self.summary,
            ratio=self.ratio,
            tags=self.tags,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_exception(code: str, title: str) -> QuarantineException:
    """Starts a quarantine exception in status proposed."""
    return QuarantineException(
        code=code,
        title=title,
        summary="",
        ratio=0.0,
        tags=[],
        watermark=0,
        status=QuarantineExceptionStatus.PROPOSED,
    )


class QuarantineExceptionRule(Protocol):
    """A rule a quarantine exception must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineException) -> list[str]: ...


@dataclass
class QuarantineExceptionWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineException) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineExceptionRequiredCodeRule:
    message: str

    def check(self, item: QuarantineException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineExceptionRequiredTitleRule:
    message: str

    def check(self, item: QuarantineException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineExceptionRatioRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineException) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineExceptionValidator:
    """Runs every rule of a quarantine exception."""

    rules: list[QuarantineExceptionRule]

    def validate(self, item: QuarantineException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_exception_validator() -> QuarantineExceptionValidator:
    return QuarantineExceptionValidator(
        rules=[QuarantineExceptionWatermarkRangeRule(min=64, max=86400), QuarantineExceptionRequiredCodeRule(message="quarantine exception needs this field"), QuarantineExceptionRequiredTitleRule(message="quarantine exception needs a value"), QuarantineExceptionRatioRangeRule(min=7.6, max=2823.0)],
    )


class QuarantineExceptionStore(Protocol):
    """Keeps quarantine exceptions by code."""

    def find(self, code: str) -> QuarantineException | None: ...

    def save(self, item: QuarantineException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineException]: ...


@dataclass
class MemoryQuarantineExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineException]
    order: list[str]

    def find(self, code: str) -> QuarantineException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineException) -> None:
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

    def list(self) -> list[QuarantineException]:
        out: list[QuarantineException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_exception_store() -> QuarantineExceptionStore:
    return MemoryQuarantineExceptionStore(items={}, order=[])


@dataclass
class CachedQuarantineExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineExceptionStore
    entries: dict[str, QuarantineException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineException]:
        return self.inner.list()


def new_cached_quarantine_exception_store(
    inner: MemoryQuarantineExceptionStore,
    ttl: int,
    clock: Clock,
) -> QuarantineExceptionStore:
    return CachedQuarantineExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantineExceptionQuery:
    """Selects quarantine exceptions. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineException]) -> list[QuarantineException]:
        matched: list[QuarantineException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_exceptions(
    store: QuarantineExceptionStore,
    query: QuarantineExceptionQuery,
) -> list[QuarantineException]:
    return query.apply(store.list())


def normalize_quarantine_exception_code(code: str) -> str:
    """Puts a quarantine exception code in its canonical QE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QE-"):
        return clean
    return f"QE-{clean.replace(' ', '-')}"


def quarantine_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
