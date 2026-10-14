"""Lenient rollback batches: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientRollbackBatchStatus(StrEnum):
    """Where a lenient rollback batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientRollbackBatch:
    """The record of a lenient rollback batch and its current status."""

    code: str
    title: str
    watermark: int
    checksum: str
    null_ratio: float
    limit: int
    drift: float
    contact_email: str
    ends_at: int
    status: LenientRollbackBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRollbackBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientRollbackBatchStatus) -> bool:
        match self.status:
            case LenientRollbackBatchStatus.OPEN:
                match next_:
                    case LenientRollbackBatchStatus.IN_REVIEW | LenientRollbackBatchStatus.RESOLVED:
                        return True
                return False
            case LenientRollbackBatchStatus.IN_REVIEW:
                match next_:
                    case LenientRollbackBatchStatus.REOPENED | LenientRollbackBatchStatus.ARCHIVED:
                        return True
                return False
            case LenientRollbackBatchStatus.RESOLVED:
                match next_:
                    case LenientRollbackBatchStatus.REOPENED | LenientRollbackBatchStatus.ARCHIVED:
                        return True
                return False
            case LenientRollbackBatchStatus.REOPENED:
                return next_ == LenientRollbackBatchStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientRollbackBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rollback batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_volume(self) -> float:
        return round(self.null_ratio - float(self.watermark), 2)

    def copy(self) -> LenientRollbackBatch:
        return LenientRollbackBatch(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            checksum=self.checksum,
            null_ratio=self.null_ratio,
            limit=self.limit,
            drift=self.drift,
            contact_email=self.contact_email,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_rollback_batch(code: str, title: str) -> LenientRollbackBatch:
    """Starts a lenient rollback batch in status open."""
    return LenientRollbackBatch(
        code=code,
        title=title,
        watermark=0,
        checksum="",
        null_ratio=0.0,
        limit=0,
        drift=0.0,
        contact_email="",
        ends_at=0,
        status=LenientRollbackBatchStatus.OPEN,
    )


class LenientRollbackBatchRule(Protocol):
    """A rule a lenient rollback batch must pass. Check returns its problems, or none."""

    def check(self, item: LenientRollbackBatch) -> list[str]: ...


@dataclass
class LenientRollbackBatchDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientRollbackBatch) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRollbackBatchContactEmailLengthRule:
    max_length: int

    def check(self, item: LenientRollbackBatch) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackBatchLimitRangeRule:
    min: int
    max: int

    def check(self, item: LenientRollbackBatch) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class LenientRollbackBatchRequiredTitleRule:
    message: str

    def check(self, item: LenientRollbackBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRollbackBatchWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LenientRollbackBatch) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRollbackBatchValidator:
    """Runs every rule of a lenient rollback batch."""

    rules: list[LenientRollbackBatchRule]

    def validate(self, item: LenientRollbackBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientRollbackBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRollbackBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rollback_batch_validator() -> LenientRollbackBatchValidator:
    return LenientRollbackBatchValidator(
        rules=[LenientRollbackBatchDriftRangeRule(min=1.0, max=4686.6), LenientRollbackBatchContactEmailLengthRule(max_length=32), LenientRollbackBatchLimitRangeRule(min=1000, max=1000), LenientRollbackBatchRequiredTitleRule(message="lenient rollback batch needs an entry"), LenientRollbackBatchWatermarkRangeRule(min=32, max=1000)],
    )


class LenientRollbackBatchStore(Protocol):
    """Keeps lenient rollback batches by code."""

    def find(self, code: str) -> LenientRollbackBatch | None: ...

    def save(self, item: LenientRollbackBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRollbackBatch]: ...


@dataclass
class MemoryLenientRollbackBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRollbackBatch]
    order: list[str]

    def find(self, code: str) -> LenientRollbackBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRollbackBatch) -> None:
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

    def list(self) -> list[LenientRollbackBatch]:
        out: list[LenientRollbackBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_rollback_batch_store() -> LenientRollbackBatchStore:
    return MemoryLenientRollbackBatchStore(items={}, order=[])


@dataclass
class CachedLenientRollbackBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRollbackBatchStore
    entries: dict[str, LenientRollbackBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRollbackBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRollbackBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRollbackBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRollbackBatch]:
        return self.inner.list()


def new_cached_lenient_rollback_batch_store(
    inner: MemoryLenientRollbackBatchStore,
    ttl: int,
    clock: Clock,
) -> LenientRollbackBatchStore:
    return CachedLenientRollbackBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRollbackBatchQuery:
    """Selects lenient rollback batches. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRollbackBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRollbackBatch]) -> list[LenientRollbackBatch]:
        matched: list[LenientRollbackBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_rollback_batches(
    store: LenientRollbackBatchStore,
    query: LenientRollbackBatchQuery,
) -> list[LenientRollbackBatch]:
    return query.apply(store.list())


@dataclass
class LenientRollbackBatchView:
    """How screens and exports show a lenient rollback batch."""

    code: str
    title: str
    watermark: str
    checksum: str
    null_ratio: str
    limit: str
    drift: str
    contact_email: str
    ends_at: str
    status_label: str


def to_lenient_rollback_batch_view(item: LenientRollbackBatch) -> LenientRollbackBatchView:
    return LenientRollbackBatchView(
        code=item.code,
        title=item.title,
        watermark=str(item.watermark),
        checksum=item.checksum,
        null_ratio=format(item.null_ratio, ".2f"),
        limit=str(item.limit),
        drift=format(item.drift, ".2f"),
        contact_email=truncate(item.contact_email, 80),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_rollback_batch_views(items: list[LenientRollbackBatch]) -> list[LenientRollbackBatchView]:
    views: list[LenientRollbackBatchView] = []
    for item in items:
        views.append(to_lenient_rollback_batch_view(item))
    return views


def sum_lenient_rollback_batch_view(view: LenientRollbackBatchView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_null_ratio = float(view.null_ratio)
    parsed_limit = int(view.limit)
    return float(parsed_watermark) + parsed_null_ratio + float(parsed_limit)


@dataclass
class LenientRollbackBatchService:
    """Moves lenient rollback batches through their life cycle and keeps a journal of what it did."""

    store: LenientRollbackBatchStore
    validator: LenientRollbackBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rollback batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientRollbackBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rollback batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientRollbackBatchStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_rollback_batch_service(
    store: LenientRollbackBatchStore,
    clock: Clock,
) -> LenientRollbackBatchService:
    return LenientRollbackBatchService(
        store=store,
        validator=default_lenient_rollback_batch_validator(),
        clock=clock,
        journal=[],
    )


def lenient_rollback_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_rollback_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_lenient_rollback_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-rollback-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
