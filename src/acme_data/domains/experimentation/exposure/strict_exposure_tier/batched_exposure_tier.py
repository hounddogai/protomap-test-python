"""Batched exposure tiers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class BatchedExposureTierStatus(StrEnum):
    """Where a batched exposure tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedExposureTier:
    """A batched exposure tier as the exposure team keeps it."""

    code: str
    title: str
    limit: int
    notes: str
    bytes_scanned: int
    name: str
    region: str
    row_count: int
    accuracy: float
    category: str
    unit: str
    status: BatchedExposureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExposureTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedExposureTierStatus) -> bool:
        match self.status:
            case BatchedExposureTierStatus.OPEN:
                return next_ == BatchedExposureTierStatus.RESOLVED or next_ == BatchedExposureTierStatus.REOPENED
            case BatchedExposureTierStatus.IN_REVIEW:
                return next_ == BatchedExposureTierStatus.REOPENED or next_ == BatchedExposureTierStatus.ARCHIVED
            case BatchedExposureTierStatus.RESOLVED:
                match next_:
                    case BatchedExposureTierStatus.ARCHIVED:
                        return True
                return False
            case BatchedExposureTierStatus.REOPENED:
                match next_:
                    case BatchedExposureTierStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedExposureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched exposure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_load(self) -> float:
        return round(float(self.bytes_scanned) * float(self.limit), 2)

    def copy(self) -> BatchedExposureTier:
        return BatchedExposureTier(
            code=self.code,
            title=self.title,
            limit=self.limit,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            name=self.name,
            region=self.region,
            row_count=self.row_count,
            accuracy=self.accuracy,
            category=self.category,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_exposure_tier(code: str, title: str) -> BatchedExposureTier:
    """Starts a batched exposure tier in status open."""
    return BatchedExposureTier(
        code=code,
        title=title,
        limit=0,
        notes="",
        bytes_scanned=0,
        name="",
        region="",
        row_count=0,
        accuracy=0.0,
        category="",
        unit="",
        status=BatchedExposureTierStatus.OPEN,
    )


class BatchedExposureTierRule(Protocol):
    """A rule a batched exposure tier must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExposureTier) -> list[str]: ...


@dataclass
class BatchedExposureTierNotesLengthRule:
    max_length: int

    def check(self, item: BatchedExposureTier) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExposureTierRequiredNameRule:
    message: str

    def check(self, item: BatchedExposureTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposureTierAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: BatchedExposureTier) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class BatchedExposureTierNameLengthRule:
    max_length: int

    def check(self, item: BatchedExposureTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExposureTierRequiredNotesRule:
    message: str

    def check(self, item: BatchedExposureTier) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposureTierValidator:
    """Runs every rule of a batched exposure tier."""

    rules: list[BatchedExposureTierRule]

    def validate(self, item: BatchedExposureTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedExposureTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExposureTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_exposure_tier_validator() -> BatchedExposureTierValidator:
    return BatchedExposureTierValidator(
        rules=[BatchedExposureTierNotesLengthRule(max_length=120), BatchedExposureTierRequiredNameRule(message="batched exposure tier needs an entry"), BatchedExposureTierAccuracyRangeRule(min=4.0, max=679.3), BatchedExposureTierNameLengthRule(max_length=16), BatchedExposureTierRequiredNotesRule(message="batched exposure tier needs a value")],
    )


class BatchedExposureTierStore(Protocol):
    """Keeps batched exposure tiers by code."""

    def find(self, code: str) -> BatchedExposureTier | None: ...

    def save(self, item: BatchedExposureTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExposureTier]: ...


@dataclass
class MemoryBatchedExposureTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExposureTier]
    order: list[str]

    def find(self, code: str) -> BatchedExposureTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExposureTier) -> None:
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

    def list(self) -> list[BatchedExposureTier]:
        out: list[BatchedExposureTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_exposure_tier_store() -> BatchedExposureTierStore:
    return MemoryBatchedExposureTierStore(items={}, order=[])


@dataclass
class CachedBatchedExposureTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExposureTierStore
    entries: dict[str, BatchedExposureTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExposureTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExposureTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExposureTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExposureTier]:
        return self.inner.list()


def new_cached_batched_exposure_tier_store(
    inner: MemoryBatchedExposureTierStore,
    ttl: int,
    clock: Clock,
) -> BatchedExposureTierStore:
    return CachedBatchedExposureTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExposureTierQuery:
    """Selects batched exposure tiers. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExposureTier) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExposureTier]) -> list[BatchedExposureTier]:
        matched: list[BatchedExposureTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_exposure_tiers(
    store: BatchedExposureTierStore,
    query: BatchedExposureTierQuery,
) -> list[BatchedExposureTier]:
    return query.apply(store.list())


@dataclass
class BatchedExposureTierView:
    """How screens and exports show a batched exposure tier."""

    code: str
    title: str
    limit: str
    notes: str
    bytes_scanned_text: str
    name: str
    region: str
    row_count_text: str
    accuracy: str
    category: str
    unit_text: str
    status_label: str


def to_batched_exposure_tier_view(item: BatchedExposureTier) -> BatchedExposureTierView:
    return BatchedExposureTierView(
        code=truncate(item.code, 40),
        title=item.title,
        limit=str(item.limit),
        notes=item.notes,
        bytes_scanned_text=str(item.bytes_scanned),
        name=item.name,
        region=item.region,
        row_count_text=str(item.row_count),
        accuracy=format(item.accuracy, ".2f"),
        category=item.category,
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_batched_exposure_tier_views(items: list[BatchedExposureTier]) -> list[BatchedExposureTierView]:
    views: list[BatchedExposureTierView] = []
    for item in items:
        views.append(to_batched_exposure_tier_view(item))
    return views


def sum_batched_exposure_tier_view(view: BatchedExposureTierView) -> float:
    parsed_limit = int(view.limit)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_limit) + float(parsed_bytes_scanned) + float(parsed_row_count)


@dataclass
class BatchedExposureTierWorkflow:
    """Moves batched exposure tiers through their life cycle and keeps a journal of what it did."""

    store: BatchedExposureTierStore
    validator: BatchedExposureTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedExposureTierStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedExposureTierStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_exposure_tier_workflow(
    store: BatchedExposureTierStore,
    clock: Clock,
) -> BatchedExposureTierWorkflow:
    return BatchedExposureTierWorkflow(
        store=store,
        validator=default_batched_exposure_tier_validator(),
        clock=clock,
        journal=[],
    )


def batched_exposure_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_exposure_tier_code(code: str) -> str:
    """Puts a batched exposure tier code in its canonical BET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BET-"):
        return clean
    return f"BET-{clean.replace(' ', '-')}"
