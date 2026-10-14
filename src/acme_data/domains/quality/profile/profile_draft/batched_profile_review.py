"""Batched profile reviews: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class BatchedProfileReviewStatus(StrEnum):
    """Where a batched profile review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedProfileReview:
    """The record of a batched profile review and its current status."""

    code: str
    title: str
    batch_size: int
    attributes: dict[str, str]
    tags: list[str]
    partition: str
    summary: str
    retries: int
    null_ratio: float
    category: str
    column: str
    status: BatchedProfileReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedProfileReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedProfileReviewStatus) -> bool:
        match self.status:
            case BatchedProfileReviewStatus.DRAFT:
                match next_:
                    case BatchedProfileReviewStatus.SUSPENDED:
                        return True
                return False
            case BatchedProfileReviewStatus.PENDING:
                return next_ == BatchedProfileReviewStatus.SUSPENDED or next_ == BatchedProfileReviewStatus.CLOSED
            case BatchedProfileReviewStatus.ACTIVE:
                return next_ == BatchedProfileReviewStatus.CLOSED
            case BatchedProfileReviewStatus.SUSPENDED:
                match next_:
                    case BatchedProfileReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedProfileReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched profile review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched profile review'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.null_ratio * float(self.batch_size), 2)

    def copy(self) -> BatchedProfileReview:
        return BatchedProfileReview(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            attributes=self.attributes,
            tags=self.tags,
            partition=self.partition,
            summary=self.summary,
            retries=self.retries,
            null_ratio=self.null_ratio,
            category=self.category,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_profile_review(code: str, title: str) -> BatchedProfileReview:
    """Starts a batched profile review in status draft."""
    return BatchedProfileReview(
        code=code,
        title=title,
        batch_size=0,
        attributes={},
        tags=[],
        partition="",
        summary="",
        retries=0,
        null_ratio=0.0,
        category="",
        column="",
        status=BatchedProfileReviewStatus.DRAFT,
    )


class BatchedProfileReviewRule(Protocol):
    """A rule a batched profile review must pass. Check returns its problems, or none."""

    def check(self, item: BatchedProfileReview) -> list[str]: ...


@dataclass
class BatchedProfileReviewRequiredTitleRule:
    message: str

    def check(self, item: BatchedProfileReview) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedProfileReviewPartitionLengthRule:
    max_length: int

    def check(self, item: BatchedProfileReview) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedProfileReviewCodePrefixRule:
    prefix: str

    def check(self, item: BatchedProfileReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedProfileReviewCodeLengthRule:
    max_length: int

    def check(self, item: BatchedProfileReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedProfileReviewRequiredPartitionRule:
    message: str

    def check(self, item: BatchedProfileReview) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedProfileReviewSummaryLengthRule:
    max_length: int

    def check(self, item: BatchedProfileReview) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedProfileReviewValidator:
    """Runs every rule of a batched profile review."""

    rules: list[BatchedProfileReviewRule]

    def validate(self, item: BatchedProfileReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedProfileReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedProfileReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_profile_review_validator() -> BatchedProfileReviewValidator:
    return BatchedProfileReviewValidator(
        rules=[BatchedProfileReviewRequiredTitleRule(message="batched profile review needs a value"), BatchedProfileReviewPartitionLengthRule(max_length=32), BatchedProfileReviewCodePrefixRule(prefix="ACM"), BatchedProfileReviewCodeLengthRule(max_length=80), BatchedProfileReviewRequiredPartitionRule(message="batched profile review needs this field"), BatchedProfileReviewSummaryLengthRule(max_length=64)],
    )


class BatchedProfileReviewStore(Protocol):
    """Keeps batched profile reviews by code."""

    def find(self, code: str) -> BatchedProfileReview | None: ...

    def save(self, item: BatchedProfileReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedProfileReview]: ...


@dataclass
class MemoryBatchedProfileReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedProfileReview]
    order: list[str]

    def find(self, code: str) -> BatchedProfileReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedProfileReview) -> None:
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

    def list(self) -> list[BatchedProfileReview]:
        out: list[BatchedProfileReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_profile_review_store() -> BatchedProfileReviewStore:
    return MemoryBatchedProfileReviewStore(items={}, order=[])


@dataclass
class CachedBatchedProfileReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedProfileReviewStore
    entries: dict[str, BatchedProfileReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedProfileReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedProfileReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedProfileReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedProfileReview]:
        return self.inner.list()


def new_cached_batched_profile_review_store(
    inner: MemoryBatchedProfileReviewStore,
    ttl: int,
    clock: Clock,
) -> BatchedProfileReviewStore:
    return CachedBatchedProfileReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedProfileReviewQuery:
    """Selects batched profile reviews. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedProfileReview) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedProfileReview]) -> list[BatchedProfileReview]:
        matched: list[BatchedProfileReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_profile_reviews(
    store: BatchedProfileReviewStore,
    query: BatchedProfileReviewQuery,
) -> list[BatchedProfileReview]:
    return query.apply(store.list())


@dataclass
class BatchedProfileReviewView:
    """How screens and exports show a batched profile review."""

    code: str
    title: str
    batch_size: str
    partition: str
    summary: str
    retries: str
    null_ratio: str
    category: str
    column: str
    status_label: str


def to_batched_profile_review_view(item: BatchedProfileReview) -> BatchedProfileReviewView:
    return BatchedProfileReviewView(
        code=truncate(item.code, 40),
        title=item.title,
        batch_size=str(item.batch_size),
        partition=truncate(item.partition, 40),
        summary=truncate(item.summary, 40),
        retries=str(item.retries),
        null_ratio=format(item.null_ratio, ".2f"),
        category=truncate(item.category, 40),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_batched_profile_review_views(items: list[BatchedProfileReview]) -> list[BatchedProfileReviewView]:
    views: list[BatchedProfileReviewView] = []
    for item in items:
        views.append(to_batched_profile_review_view(item))
    return views


def sum_batched_profile_review_view(view: BatchedProfileReviewView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_retries = int(view.retries)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_batch_size) + float(parsed_retries) + parsed_null_ratio


@dataclass
class BatchedProfileReviewDesk:
    """Moves batched profile reviews through their life cycle and keeps a journal of what it did."""

    store: BatchedProfileReviewStore
    validator: BatchedProfileReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched profile review {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedProfileReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched profile review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedProfileReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_batched_profile_review_desk(store: BatchedProfileReviewStore, clock: Clock) -> BatchedProfileReviewDesk:
    return BatchedProfileReviewDesk(
        store=store,
        validator=default_batched_profile_review_validator(),
        clock=clock,
        journal=[],
    )


def normalize_batched_profile_review_code(code: str) -> str:
    """Puts a batched profile review code in its canonical BPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BPR-"):
        return clean
    return f"BPR-{clean.replace(' ', '-')}"


def batched_profile_review_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_batched_profile_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_profile_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85488.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85488.0:
            break
        spent += amount
        accepted += 1
    return accepted
