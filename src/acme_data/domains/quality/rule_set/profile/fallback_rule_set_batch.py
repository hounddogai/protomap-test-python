"""Fallback rule set batches: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.digest.fallback_quarantine_reservation import (
    FallbackQuarantineReservation,
    fallback_quarantine_reservation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackRuleSetBatchStatus(StrEnum):
    """Where a fallback rule set batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackRuleSetBatch:
    """A fallback rule set batch. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    active: bool
    window_days: int
    name: str
    attempts: int
    external_ref: str
    status: FallbackRuleSetBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRuleSetBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackRuleSetBatchStatus) -> bool:
        match self.status:
            case FallbackRuleSetBatchStatus.CREATED:
                match next_:
                    case FallbackRuleSetBatchStatus.VALIDATED:
                        return True
                return False
            case FallbackRuleSetBatchStatus.VALIDATED:
                match next_:
                    case FallbackRuleSetBatchStatus.PUBLISHED | FallbackRuleSetBatchStatus.RETIRED:
                        return True
                return False
            case FallbackRuleSetBatchStatus.PUBLISHED:
                match next_:
                    case FallbackRuleSetBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackRuleSetBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rule set batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(float(self.window_days) + float(self.attempts), 2)

    def copy(self) -> FallbackRuleSetBatch:
        return FallbackRuleSetBatch(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            active=self.active,
            window_days=self.window_days,
            name=self.name,
            attempts=self.attempts,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_rule_set_batch(code: str, label: str) -> FallbackRuleSetBatch:
    """Starts a fallback rule set batch in status created."""
    return FallbackRuleSetBatch(
        code=code,
        label=label,
        schema_version=0,
        active=False,
        window_days=0,
        name="",
        attempts=0,
        external_ref="",
        status=FallbackRuleSetBatchStatus.CREATED,
    )


class FallbackRuleSetBatchRule(Protocol):
    """A rule a fallback rule set batch must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRuleSetBatch) -> list[str]: ...


@dataclass
class FallbackRuleSetBatchLabelLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetBatchCodeLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetBatchNameLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetBatchExternalRefLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetBatch) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetBatchValidator:
    """Runs every rule of a fallback rule set batch."""

    rules: list[FallbackRuleSetBatchRule]

    def validate(self, item: FallbackRuleSetBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackRuleSetBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRuleSetBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rule_set_batch_validator() -> FallbackRuleSetBatchValidator:
    return FallbackRuleSetBatchValidator(
        rules=[FallbackRuleSetBatchLabelLengthRule(max_length=86400), FallbackRuleSetBatchCodeLengthRule(max_length=80), FallbackRuleSetBatchNameLengthRule(max_length=64), FallbackRuleSetBatchExternalRefLengthRule(max_length=80)],
    )


class FallbackRuleSetBatchStore(Protocol):
    """Keeps fallback rule set batches by code."""

    def find(self, code: str) -> FallbackRuleSetBatch | None: ...

    def save(self, item: FallbackRuleSetBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRuleSetBatch]: ...


@dataclass
class MemoryFallbackRuleSetBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRuleSetBatch]
    order: list[str]

    def find(self, code: str) -> FallbackRuleSetBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRuleSetBatch) -> None:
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

    def list(self) -> list[FallbackRuleSetBatch]:
        out: list[FallbackRuleSetBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_rule_set_batch_store() -> FallbackRuleSetBatchStore:
    return MemoryFallbackRuleSetBatchStore(items={}, order=[])


@dataclass
class CachedFallbackRuleSetBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRuleSetBatchStore
    entries: dict[str, FallbackRuleSetBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRuleSetBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRuleSetBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRuleSetBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRuleSetBatch]:
        return self.inner.list()


def new_cached_fallback_rule_set_batch_store(
    inner: MemoryFallbackRuleSetBatchStore,
    ttl: int,
    clock: Clock,
) -> FallbackRuleSetBatchStore:
    return CachedFallbackRuleSetBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRuleSetBatchQuery:
    """Selects fallback rule set batches. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRuleSetBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRuleSetBatch]) -> list[FallbackRuleSetBatch]:
        matched: list[FallbackRuleSetBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_rule_set_batches(
    store: FallbackRuleSetBatchStore,
    query: FallbackRuleSetBatchQuery,
) -> list[FallbackRuleSetBatch]:
    return query.apply(store.list())


@dataclass
class FallbackRuleSetBatchView:
    """How screens and exports show a fallback rule set batch."""

    code: str
    label_text: str
    schema_version: str
    active: str
    window_days: str
    name: str
    attempts: str
    external_ref: str
    status_label: str


def to_fallback_rule_set_batch_view(item: FallbackRuleSetBatch) -> FallbackRuleSetBatchView:
    return FallbackRuleSetBatchView(
        code=item.code,
        label_text=item.label,
        schema_version=str(item.schema_version),
        active=f"{item.active}",
        window_days=str(item.window_days),
        name=item.name,
        attempts=str(item.attempts),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_rule_set_batch_views(items: list[FallbackRuleSetBatch]) -> list[FallbackRuleSetBatchView]:
    views: list[FallbackRuleSetBatchView] = []
    for item in items:
        views.append(to_fallback_rule_set_batch_view(item))
    return views


def sum_fallback_rule_set_batch_view(view: FallbackRuleSetBatchView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_window_days = int(view.window_days)
    parsed_attempts = int(view.attempts)
    return float(parsed_schema_version) + float(parsed_window_days) + float(parsed_attempts)


def classify_fallback_rule_set_batch(score: float) -> str:
    """Names the band a fallback rule set batch score falls in."""
    if score < 13.4:
        return "watch"
    if score < 33.5:
        return "critical"
    if score < 43.0:
        return "ok"
    return "medium"


def fallback_rule_set_batch_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def fallback_rule_set_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_fallback_quarantine_reservations_for_batch(
    items: list[FallbackQuarantineReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_fallback_rule_set_batches_from_reservation(
    items: list[FallbackQuarantineReservation],
) -> list[FallbackRuleSetBatch]:
    out: list[FallbackRuleSetBatch] = []
    for item in items:
        derived = new_fallback_rule_set_batch(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_fallback_rule_set_batch(item: FallbackRuleSetBatch) -> float:
    return fallback_quarantine_reservation_weight(7, True)
