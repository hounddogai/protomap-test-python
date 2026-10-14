"""Primary evaluation adjustments: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryEvaluationAdjustmentStatus(StrEnum):
    """Where a primary evaluation adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryEvaluationAdjustment:
    """A primary evaluation adjustment as the evaluation team keeps it."""

    code: str
    label: str
    schema_version: int
    source: str
    attempts: int
    unit: str
    created_at: int
    status: PrimaryEvaluationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryEvaluationAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryEvaluationAdjustmentStatus) -> bool:
        match self.status:
            case PrimaryEvaluationAdjustmentStatus.OPEN:
                return next_ == PrimaryEvaluationAdjustmentStatus.RESOLVED or next_ == PrimaryEvaluationAdjustmentStatus.ARCHIVED
            case PrimaryEvaluationAdjustmentStatus.IN_REVIEW:
                return next_ == PrimaryEvaluationAdjustmentStatus.RESOLVED
            case PrimaryEvaluationAdjustmentStatus.RESOLVED:
                return next_ == PrimaryEvaluationAdjustmentStatus.REOPENED or next_ == PrimaryEvaluationAdjustmentStatus.ARCHIVED
            case PrimaryEvaluationAdjustmentStatus.REOPENED:
                match next_:
                    case PrimaryEvaluationAdjustmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryEvaluationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary evaluation adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(float(self.attempts) - float(self.schema_version), 2)

    def copy(self) -> PrimaryEvaluationAdjustment:
        return PrimaryEvaluationAdjustment(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            source=self.source,
            attempts=self.attempts,
            unit=self.unit,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_evaluation_adjustment(code: str, label: str) -> PrimaryEvaluationAdjustment:
    """Starts a primary evaluation adjustment in status open."""
    return PrimaryEvaluationAdjustment(
        code=code,
        label=label,
        schema_version=0,
        source="",
        attempts=0,
        unit="",
        created_at=0,
        status=PrimaryEvaluationAdjustmentStatus.OPEN,
    )


class PrimaryEvaluationAdjustmentRule(Protocol):
    """A rule a primary evaluation adjustment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryEvaluationAdjustment) -> list[str]: ...


@dataclass
class PrimaryEvaluationAdjustmentAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PrimaryEvaluationAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class PrimaryEvaluationAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryEvaluationAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryEvaluationAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryEvaluationAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryEvaluationAdjustmentValidator:
    """Runs every rule of a primary evaluation adjustment."""

    rules: list[PrimaryEvaluationAdjustmentRule]

    def validate(self, item: PrimaryEvaluationAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryEvaluationAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryEvaluationAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_evaluation_adjustment_validator() -> PrimaryEvaluationAdjustmentValidator:
    return PrimaryEvaluationAdjustmentValidator(
        rules=[PrimaryEvaluationAdjustmentAllowedLabelRule(allowed=["seasonal", "legacy"]), PrimaryEvaluationAdjustmentCodeLengthRule(max_length=86400), PrimaryEvaluationAdjustmentRequiredCodeRule(message="primary evaluation adjustment needs a value")],
    )


class PrimaryEvaluationAdjustmentStore(Protocol):
    """Keeps primary evaluation adjustments by code."""

    def find(self, code: str) -> PrimaryEvaluationAdjustment | None: ...

    def save(self, item: PrimaryEvaluationAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryEvaluationAdjustment]: ...


@dataclass
class MemoryPrimaryEvaluationAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryEvaluationAdjustment]
    order: list[str]

    def find(self, code: str) -> PrimaryEvaluationAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryEvaluationAdjustment) -> None:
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

    def list(self) -> list[PrimaryEvaluationAdjustment]:
        out: list[PrimaryEvaluationAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_evaluation_adjustment_store() -> PrimaryEvaluationAdjustmentStore:
    return MemoryPrimaryEvaluationAdjustmentStore(items={}, order=[])


@dataclass
class CachedPrimaryEvaluationAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryEvaluationAdjustmentStore
    entries: dict[str, PrimaryEvaluationAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryEvaluationAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryEvaluationAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryEvaluationAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryEvaluationAdjustment]:
        return self.inner.list()


def new_cached_primary_evaluation_adjustment_store(
    inner: MemoryPrimaryEvaluationAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryEvaluationAdjustmentStore:
    return CachedPrimaryEvaluationAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryEvaluationAdjustmentQuery:
    """Selects primary evaluation adjustments. Empty fields match all."""

    source: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryEvaluationAdjustment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryEvaluationAdjustment]) -> list[PrimaryEvaluationAdjustment]:
        matched: list[PrimaryEvaluationAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_evaluation_adjustments(
    store: PrimaryEvaluationAdjustmentStore,
    query: PrimaryEvaluationAdjustmentQuery,
) -> list[PrimaryEvaluationAdjustment]:
    return query.apply(store.list())


def primary_evaluation_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def primary_evaluation_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_primary_evaluation_adjustment_code(code: str) -> str:
    """Puts a primary evaluation adjustment code in its canonical PEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEA-"):
        return clean
    return f"PEA-{clean.replace(' ', '-')}"
