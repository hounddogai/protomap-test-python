"""Tiered backfill variances: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class TieredBackfillVarianceStatus(StrEnum):
    """Where a tiered backfill variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredBackfillVariance:
    """The record of a tiered backfill variance and its current status."""

    code: str
    label: str
    active: bool
    updated_at: int
    region: str
    owner_id: str
    created_at: int
    segment: str
    job_id: str
    model_id: str
    status: TieredBackfillVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBackfillVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredBackfillVarianceStatus) -> bool:
        match self.status:
            case TieredBackfillVarianceStatus.OPEN:
                return next_ == TieredBackfillVarianceStatus.IN_REVIEW or next_ == TieredBackfillVarianceStatus.REOPENED
            case TieredBackfillVarianceStatus.IN_REVIEW:
                match next_:
                    case TieredBackfillVarianceStatus.RESOLVED | TieredBackfillVarianceStatus.REOPENED:
                        return True
                return False
            case TieredBackfillVarianceStatus.RESOLVED:
                match next_:
                    case TieredBackfillVarianceStatus.REOPENED | TieredBackfillVarianceStatus.ARCHIVED:
                        return True
                return False
            case TieredBackfillVarianceStatus.REOPENED:
                return next_ == TieredBackfillVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredBackfillVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered backfill variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.updated_at) + float(self.created_at), 2)

    def copy(self) -> TieredBackfillVariance:
        return TieredBackfillVariance(
            code=self.code,
            label=self.label,
            active=self.active,
            updated_at=self.updated_at,
            region=self.region,
            owner_id=self.owner_id,
            created_at=self.created_at,
            segment=self.segment,
            job_id=self.job_id,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_backfill_variance(code: str, label: str) -> TieredBackfillVariance:
    """Starts a tiered backfill variance in status open."""
    return TieredBackfillVariance(
        code=code,
        label=label,
        active=False,
        updated_at=0,
        region="",
        owner_id="",
        created_at=0,
        segment="",
        job_id="",
        model_id="",
        status=TieredBackfillVarianceStatus.OPEN,
    )


class TieredBackfillVarianceRule(Protocol):
    """A rule a tiered backfill variance must pass. Check returns its problems, or none."""

    def check(self, item: TieredBackfillVariance) -> list[str]: ...


@dataclass
class TieredBackfillVarianceOwnerIdLengthRule:
    max_length: int

    def check(self, item: TieredBackfillVariance) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBackfillVarianceRequiredOwnerIdRule:
    message: str

    def check(self, item: TieredBackfillVariance) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBackfillVarianceCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredBackfillVariance) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredBackfillVarianceAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TieredBackfillVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class TieredBackfillVarianceRequiredRegionRule:
    message: str

    def check(self, item: TieredBackfillVariance) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBackfillVarianceRequiredCodeRule:
    message: str

    def check(self, item: TieredBackfillVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBackfillVarianceValidator:
    """Runs every rule of a tiered backfill variance."""

    rules: list[TieredBackfillVarianceRule]

    def validate(self, item: TieredBackfillVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredBackfillVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredBackfillVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_backfill_variance_validator() -> TieredBackfillVarianceValidator:
    return TieredBackfillVarianceValidator(
        rules=[TieredBackfillVarianceOwnerIdLengthRule(max_length=16), TieredBackfillVarianceRequiredOwnerIdRule(message="tiered backfill variance needs a value"), TieredBackfillVarianceCreatedAtRangeRule(min=16, max=120), TieredBackfillVarianceAllowedLabelRule(allowed=["batched"]), TieredBackfillVarianceRequiredRegionRule(message="tiered backfill variance needs an entry"), TieredBackfillVarianceRequiredCodeRule(message="tiered backfill variance needs this field")],
    )


class TieredBackfillVarianceStore(Protocol):
    """Keeps tiered backfill variances by code."""

    def find(self, code: str) -> TieredBackfillVariance | None: ...

    def save(self, item: TieredBackfillVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredBackfillVariance]: ...


@dataclass
class MemoryTieredBackfillVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredBackfillVariance]
    order: list[str]

    def find(self, code: str) -> TieredBackfillVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredBackfillVariance) -> None:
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

    def list(self) -> list[TieredBackfillVariance]:
        out: list[TieredBackfillVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_backfill_variance_store() -> TieredBackfillVarianceStore:
    return MemoryTieredBackfillVarianceStore(items={}, order=[])


@dataclass
class CachedTieredBackfillVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredBackfillVarianceStore
    entries: dict[str, TieredBackfillVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredBackfillVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredBackfillVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredBackfillVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredBackfillVariance]:
        return self.inner.list()


def new_cached_tiered_backfill_variance_store(
    inner: MemoryTieredBackfillVarianceStore,
    ttl: int,
    clock: Clock,
) -> TieredBackfillVarianceStore:
    return CachedTieredBackfillVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredBackfillVarianceQuery:
    """Selects tiered backfill variances. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredBackfillVariance) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredBackfillVariance]) -> list[TieredBackfillVariance]:
        matched: list[TieredBackfillVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_backfill_variances(
    store: TieredBackfillVarianceStore,
    query: TieredBackfillVarianceQuery,
) -> list[TieredBackfillVariance]:
    return query.apply(store.list())


@dataclass
class TieredBackfillVarianceView:
    """How screens and exports show a tiered backfill variance."""

    code: str
    label: str
    active: str
    updated_at: str
    region: str
    owner_id: str
    created_at: str
    segment: str
    job_id: str
    model_id: str
    status_label: str


def to_tiered_backfill_variance_view(item: TieredBackfillVariance) -> TieredBackfillVarianceView:
    return TieredBackfillVarianceView(
        code=item.code,
        label=item.label,
        active=f"{item.active}",
        updated_at=str(item.updated_at),
        region=item.region,
        owner_id=item.owner_id,
        created_at=str(item.created_at),
        segment=truncate(item.segment, 120),
        job_id=item.job_id,
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_backfill_variance_views(items: list[TieredBackfillVariance]) -> list[TieredBackfillVarianceView]:
    views: list[TieredBackfillVarianceView] = []
    for item in items:
        views.append(to_tiered_backfill_variance_view(item))
    return views


def sum_tiered_backfill_variance_view(view: TieredBackfillVarianceView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_created_at = int(view.created_at)
    return float(parsed_updated_at) + float(parsed_created_at)


@dataclass
class TieredBackfillVarianceService:
    """Moves tiered backfill variances through their life cycle and keeps a journal of what it did."""

    store: TieredBackfillVarianceStore
    validator: TieredBackfillVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered backfill variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredBackfillVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered backfill variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredBackfillVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_backfill_variance_service(
    store: TieredBackfillVarianceStore,
    clock: Clock,
) -> TieredBackfillVarianceService:
    return TieredBackfillVarianceService(
        store=store,
        validator=default_tiered_backfill_variance_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_backfill_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_backfill_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23542.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23542.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_tiered_backfill_variance_code(code: str) -> str:
    """Puts a tiered backfill variance code in its canonical TBV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TBV-"):
        return clean
    return f"TBV-{clean.replace(' ', '-')}"
