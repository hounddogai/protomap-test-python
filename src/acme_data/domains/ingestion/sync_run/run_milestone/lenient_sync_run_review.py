"""Lenient sync run reviews: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientSyncRunReviewStatus(StrEnum):
    """Where a lenient sync run review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientSyncRunReview:
    """A lenient sync run review as the sync run team keeps it."""

    code: str
    title: str
    schema_version: int
    country: str
    freshness_hours: int
    reviewer: str
    null_ratio: float
    amount: float
    currency: str
    archived: bool
    status: LenientSyncRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSyncRunReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientSyncRunReviewStatus) -> bool:
        match self.status:
            case LenientSyncRunReviewStatus.DRAFT:
                return next_ == LenientSyncRunReviewStatus.ACTIVE
            case LenientSyncRunReviewStatus.PENDING:
                return next_ == LenientSyncRunReviewStatus.ACTIVE or next_ == LenientSyncRunReviewStatus.CLOSED
            case LenientSyncRunReviewStatus.ACTIVE:
                return next_ == LenientSyncRunReviewStatus.CLOSED
            case LenientSyncRunReviewStatus.SUSPENDED:
                return next_ == LenientSyncRunReviewStatus.CLOSED
        return False

    def move_to(self, next_: LenientSyncRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient sync run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'lenient sync run review'} {self.code}"

    def effective_value(self) -> float:
        return round(self.amount - float(self.schema_version), 2)

    def copy(self) -> LenientSyncRunReview:
        return LenientSyncRunReview(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            country=self.country,
            freshness_hours=self.freshness_hours,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            amount=self.amount,
            currency=self.currency,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_sync_run_review(code: str, title: str) -> LenientSyncRunReview:
    """Starts a lenient sync run review in status draft."""
    return LenientSyncRunReview(
        code=code,
        title=title,
        schema_version=0,
        country="",
        freshness_hours=0,
        reviewer="",
        null_ratio=0.0,
        amount=0.0,
        currency="",
        archived=False,
        status=LenientSyncRunReviewStatus.DRAFT,
    )


class LenientSyncRunReviewRule(Protocol):
    """A rule a lenient sync run review must pass. Check returns its problems, or none."""

    def check(self, item: LenientSyncRunReview) -> list[str]: ...


@dataclass
class LenientSyncRunReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientSyncRunReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class LenientSyncRunReviewArchivedGuardRule:
    limit: int

    def check(self, item: LenientSyncRunReview) -> list[str]:
        if item.archived and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while archived"]
        return []


@dataclass
class LenientSyncRunReviewNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientSyncRunReview) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientSyncRunReviewValidator:
    """Runs every rule of a lenient sync run review."""

    rules: list[LenientSyncRunReviewRule]

    def validate(self, item: LenientSyncRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientSyncRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSyncRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_sync_run_review_validator() -> LenientSyncRunReviewValidator:
    return LenientSyncRunReviewValidator(
        rules=[LenientSyncRunReviewAllowedCodeRule(allowed=["scheduled", "adaptive", "regional"]), LenientSyncRunReviewArchivedGuardRule(limit=32), LenientSyncRunReviewNullRatioRangeRule(min=10.0, max=2425.0)],
    )


class LenientSyncRunReviewStore(Protocol):
    """Keeps lenient sync run reviews by code."""

    def find(self, code: str) -> LenientSyncRunReview | None: ...

    def save(self, item: LenientSyncRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSyncRunReview]: ...


@dataclass
class MemoryLenientSyncRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSyncRunReview]
    order: list[str]

    def find(self, code: str) -> LenientSyncRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSyncRunReview) -> None:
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

    def list(self) -> list[LenientSyncRunReview]:
        out: list[LenientSyncRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_sync_run_review_store() -> LenientSyncRunReviewStore:
    return MemoryLenientSyncRunReviewStore(items={}, order=[])


@dataclass
class CachedLenientSyncRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSyncRunReviewStore
    entries: dict[str, LenientSyncRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSyncRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSyncRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSyncRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSyncRunReview]:
        return self.inner.list()


def new_cached_lenient_sync_run_review_store(
    inner: MemoryLenientSyncRunReviewStore,
    ttl: int,
    clock: Clock,
) -> LenientSyncRunReviewStore:
    return CachedLenientSyncRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientSyncRunReviewQuery:
    """Selects lenient sync run reviews. Empty fields match all."""

    country: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSyncRunReview) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSyncRunReview]) -> list[LenientSyncRunReview]:
        matched: list[LenientSyncRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_sync_run_reviews(
    store: LenientSyncRunReviewStore,
    query: LenientSyncRunReviewQuery,
) -> list[LenientSyncRunReview]:
    return query.apply(store.list())


@dataclass
class LenientSyncRunReviewReport:
    """Totals of lenient sync run reviews by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_lenient_sync_run_review_report(
    title: str,
    items: list[LenientSyncRunReview],
    clock: Clock,
) -> LenientSyncRunReviewReport:
    groups: dict[str, list[LenientSyncRunReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientSyncRunReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return LenientSyncRunReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientSyncRunReviewWorkflow:
    """Moves lenient sync run reviews through their life cycle and keeps a journal of what it did."""

    store: LenientSyncRunReviewStore
    validator: LenientSyncRunReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient sync run review {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientSyncRunReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient sync run review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientSyncRunReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_lenient_sync_run_review_workflow(
    store: LenientSyncRunReviewStore,
    clock: Clock,
) -> LenientSyncRunReviewWorkflow:
    return LenientSyncRunReviewWorkflow(
        store=store,
        validator=default_lenient_sync_run_review_validator(),
        clock=clock,
        journal=[],
    )


def merge_lenient_sync_run_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_sync_run_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_lenient_sync_run_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-sync-run-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_sync_run_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
