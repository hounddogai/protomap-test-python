"""Sync run reviews: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SyncRunReviewStatus(StrEnum):
    """Where a sync run review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SyncRunReview:
    """A sync run review as the sync run team keeps it."""

    code: str
    name: str
    job_id: str
    starts_at: int
    ratio: float
    checksum: str
    ceiling: float
    pinned: bool
    status: SyncRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SyncRunReviewStatus) -> bool:
        match self.status:
            case SyncRunReviewStatus.CREATED:
                return next_ == SyncRunReviewStatus.RETIRED
            case SyncRunReviewStatus.VALIDATED:
                match next_:
                    case SyncRunReviewStatus.RETIRED:
                        return True
                return False
            case SyncRunReviewStatus.PUBLISHED:
                return next_ == SyncRunReviewStatus.RETIRED
        return False

    def move_to(self, next_: SyncRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(float(self.starts_at) + self.ceiling, 2)

    def copy(self) -> SyncRunReview:
        return SyncRunReview(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            starts_at=self.starts_at,
            ratio=self.ratio,
            checksum=self.checksum,
            ceiling=self.ceiling,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_review(code: str, name: str) -> SyncRunReview:
    """Starts a sync run review in status created."""
    return SyncRunReview(
        code=code,
        name=name,
        job_id="",
        starts_at=0,
        ratio=0.0,
        checksum="",
        ceiling=0.0,
        pinned=False,
        status=SyncRunReviewStatus.CREATED,
    )


class SyncRunReviewRule(Protocol):
    """A rule a sync run review must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunReview) -> list[str]: ...


@dataclass
class SyncRunReviewCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunReviewRequiredJobIdRule:
    message: str

    def check(self, item: SyncRunReview) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunReviewPinnedGuardRule:
    limit: int

    def check(self, item: SyncRunReview) -> list[str]:
        if item.pinned and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class SyncRunReviewRatioRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunReview) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class SyncRunReviewNameLengthRule:
    max_length: int

    def check(self, item: SyncRunReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunReviewCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunReviewValidator:
    """Runs every rule of a sync run review."""

    rules: list[SyncRunReviewRule]

    def validate(self, item: SyncRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_review_validator() -> SyncRunReviewValidator:
    return SyncRunReviewValidator(
        rules=[SyncRunReviewCodeLengthRule(max_length=255), SyncRunReviewRequiredJobIdRule(message="sync run review needs this field"), SyncRunReviewPinnedGuardRule(limit=255), SyncRunReviewRatioRangeRule(min=3.8, max=1843.8), SyncRunReviewNameLengthRule(max_length=1000), SyncRunReviewCodePrefixRule(prefix="X")],
    )


class SyncRunReviewStore(Protocol):
    """Keeps sync run reviews by code."""

    def find(self, code: str) -> SyncRunReview | None: ...

    def save(self, item: SyncRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunReview]: ...


@dataclass
class MemorySyncRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunReview]
    order: list[str]

    def find(self, code: str) -> SyncRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunReview) -> None:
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

    def list(self) -> list[SyncRunReview]:
        out: list[SyncRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_review_store() -> SyncRunReviewStore:
    return MemorySyncRunReviewStore(items={}, order=[])


@dataclass
class CachedSyncRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunReviewStore
    entries: dict[str, SyncRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunReview]:
        return self.inner.list()


def new_cached_sync_run_review_store(inner: MemorySyncRunReviewStore, ttl: int, clock: Clock) -> SyncRunReviewStore:
    return CachedSyncRunReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunReviewQuery:
    """Selects sync run reviews. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunReview]) -> list[SyncRunReview]:
        matched: list[SyncRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_reviews(store: SyncRunReviewStore, query: SyncRunReviewQuery) -> list[SyncRunReview]:
    return query.apply(store.list())


@dataclass
class SyncRunReviewView:
    """How screens and exports show a sync run review."""

    code_text: str
    name: str
    job_id: str
    starts_at: str
    ratio_text: str
    checksum: str
    ceiling: str
    pinned: str
    status_label: str


def to_sync_run_review_view(item: SyncRunReview) -> SyncRunReviewView:
    return SyncRunReviewView(
        code_text=truncate(item.code, 64),
        name=item.name,
        job_id=item.job_id,
        starts_at=str(item.starts_at),
        ratio_text=format(item.ratio, ".2f"),
        checksum=item.checksum,
        ceiling=format(item.ceiling, ".2f"),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_review_views(items: list[SyncRunReview]) -> list[SyncRunReviewView]:
    views: list[SyncRunReviewView] = []
    for item in items:
        views.append(to_sync_run_review_view(item))
    return views


def sum_sync_run_review_view(view: SyncRunReviewView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_ratio = float(view.ratio_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_starts_at) + parsed_ratio + parsed_ceiling


def probe_sync_run_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_sync_run_review(score: float) -> str:
    """Names the band a sync run review score falls in."""
    if score < 51.5:
        return "high"
    if score < 81.9:
        return "elevated"
    if score < 84.4:
        return "watch"
    return "minimal"


def sync_run_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
