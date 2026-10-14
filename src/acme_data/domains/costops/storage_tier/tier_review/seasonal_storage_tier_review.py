"""Seasonal storage tier reviews: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalStorageTierReviewStatus(StrEnum):
    """Where a seasonal storage tier review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalStorageTierReview:
    """A seasonal storage tier review as the storage tier team keeps it."""

    code: str
    label: str
    expires_at: int
    phone: str
    row_count: int
    score: float
    channel: str
    null_ratio: float
    attempts: int
    drift: float
    margin: float
    status: SeasonalStorageTierReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStorageTierReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalStorageTierReviewStatus) -> bool:
        match self.status:
            case SeasonalStorageTierReviewStatus.REQUESTED:
                match next_:
                    case SeasonalStorageTierReviewStatus.REVOKED | SeasonalStorageTierReviewStatus.EXPIRED:
                        return True
                return False
            case SeasonalStorageTierReviewStatus.GRANTED:
                return next_ == SeasonalStorageTierReviewStatus.EXPIRED
            case SeasonalStorageTierReviewStatus.REVOKED:
                return next_ == SeasonalStorageTierReviewStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalStorageTierReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal storage tier review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal storage tier review'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.attempts) + self.score, 2)

    def copy(self) -> SeasonalStorageTierReview:
        return SeasonalStorageTierReview(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            phone=self.phone,
            row_count=self.row_count,
            score=self.score,
            channel=self.channel,
            null_ratio=self.null_ratio,
            attempts=self.attempts,
            drift=self.drift,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_storage_tier_review(code: str, label: str) -> SeasonalStorageTierReview:
    """Starts a seasonal storage tier review in status requested."""
    return SeasonalStorageTierReview(
        code=code,
        label=label,
        expires_at=0,
        phone="",
        row_count=0,
        score=0.0,
        channel="",
        null_ratio=0.0,
        attempts=0,
        drift=0.0,
        margin=0.0,
        status=SeasonalStorageTierReviewStatus.REQUESTED,
    )


class SeasonalStorageTierReviewRule(Protocol):
    """A rule a seasonal storage tier review must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStorageTierReview) -> list[str]: ...


@dataclass
class SeasonalStorageTierReviewCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalStorageTierReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalStorageTierReviewNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalStorageTierReview) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class SeasonalStorageTierReviewRequiredPhoneRule:
    message: str

    def check(self, item: SeasonalStorageTierReview) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStorageTierReviewValidator:
    """Runs every rule of a seasonal storage tier review."""

    rules: list[SeasonalStorageTierReviewRule]

    def validate(self, item: SeasonalStorageTierReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalStorageTierReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStorageTierReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_storage_tier_review_validator() -> SeasonalStorageTierReviewValidator:
    return SeasonalStorageTierReviewValidator(
        rules=[SeasonalStorageTierReviewCodePrefixRule(prefix="ACM"), SeasonalStorageTierReviewNullRatioRangeRule(min=2.8, max=3883.8), SeasonalStorageTierReviewRequiredPhoneRule(message="seasonal storage tier review needs this field")],
    )


class SeasonalStorageTierReviewStore(Protocol):
    """Keeps seasonal storage tier reviews by code."""

    def find(self, code: str) -> SeasonalStorageTierReview | None: ...

    def save(self, item: SeasonalStorageTierReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStorageTierReview]: ...


@dataclass
class MemorySeasonalStorageTierReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStorageTierReview]
    order: list[str]

    def find(self, code: str) -> SeasonalStorageTierReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStorageTierReview) -> None:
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

    def list(self) -> list[SeasonalStorageTierReview]:
        out: list[SeasonalStorageTierReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_storage_tier_review_store() -> SeasonalStorageTierReviewStore:
    return MemorySeasonalStorageTierReviewStore(items={}, order=[])


@dataclass
class CachedSeasonalStorageTierReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStorageTierReviewStore
    entries: dict[str, SeasonalStorageTierReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStorageTierReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStorageTierReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStorageTierReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStorageTierReview]:
        return self.inner.list()


def new_cached_seasonal_storage_tier_review_store(
    inner: MemorySeasonalStorageTierReviewStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStorageTierReviewStore:
    return CachedSeasonalStorageTierReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStorageTierReviewQuery:
    """Selects seasonal storage tier reviews. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStorageTierReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStorageTierReview]) -> list[SeasonalStorageTierReview]:
        matched: list[SeasonalStorageTierReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_storage_tier_reviews(
    store: SeasonalStorageTierReviewStore,
    query: SeasonalStorageTierReviewQuery,
) -> list[SeasonalStorageTierReview]:
    return query.apply(store.list())


@dataclass
class SeasonalStorageTierReviewReport:
    """Totals of seasonal storage tier reviews by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_seasonal_storage_tier_review_report(
    title: str,
    items: list[SeasonalStorageTierReview],
    clock: Clock,
) -> SeasonalStorageTierReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalStorageTierReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalStorageTierReviewCoordinator:
    """Moves seasonal storage tier reviews through their life cycle and keeps a journal of what it did."""

    store: SeasonalStorageTierReviewStore
    validator: SeasonalStorageTierReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal storage tier review {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalStorageTierReviewStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal storage tier review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalStorageTierReviewStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_storage_tier_review_coordinator(
    store: SeasonalStorageTierReviewStore,
    clock: Clock,
) -> SeasonalStorageTierReviewCoordinator:
    return SeasonalStorageTierReviewCoordinator(
        store=store,
        validator=default_seasonal_storage_tier_review_validator(),
        clock=clock,
        journal=[],
    )


def classify_seasonal_storage_tier_review(score: float) -> str:
    """Names the band a seasonal storage tier review score falls in."""
    if score < 1.8:
        return "critical"
    if score < 44.7:
        return "watch"
    return "elevated"


def seasonal_storage_tier_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def seasonal_storage_tier_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
