"""Regional consent reviews: the record, its stores, reports, and policies."""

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


class RegionalConsentReviewStatus(StrEnum):
    """Where a regional consent review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalConsentReview:
    """A regional consent review as the consent team keeps it."""

    code: str
    label: str
    discount: float
    ratio: float
    budget: float
    margin: float
    visible: bool
    tags: list[str]
    capacity: int
    status: RegionalConsentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsentReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalConsentReviewStatus) -> bool:
        match self.status:
            case RegionalConsentReviewStatus.CREATED:
                match next_:
                    case RegionalConsentReviewStatus.RETIRED:
                        return True
                return False
            case RegionalConsentReviewStatus.VALIDATED:
                match next_:
                    case RegionalConsentReviewStatus.PUBLISHED:
                        return True
                return False
            case RegionalConsentReviewStatus.PUBLISHED:
                return next_ == RegionalConsentReviewStatus.RETIRED
        return False

    def move_to(self, next_: RegionalConsentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consent review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional consent review'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(self.discount + self.ratio, 2)

    def copy(self) -> RegionalConsentReview:
        return RegionalConsentReview(
            code=self.code,
            label=self.label,
            discount=self.discount,
            ratio=self.ratio,
            budget=self.budget,
            margin=self.margin,
            visible=self.visible,
            tags=self.tags,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_consent_review(code: str, label: str) -> RegionalConsentReview:
    """Starts a regional consent review in status created."""
    return RegionalConsentReview(
        code=code,
        label=label,
        discount=0.0,
        ratio=0.0,
        budget=0.0,
        margin=0.0,
        visible=False,
        tags=[],
        capacity=0,
        status=RegionalConsentReviewStatus.CREATED,
    )


class RegionalConsentReviewStore(Protocol):
    """Keeps regional consent reviews by code."""

    def find(self, code: str) -> RegionalConsentReview | None: ...

    def save(self, item: RegionalConsentReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConsentReview]: ...


@dataclass
class MemoryRegionalConsentReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConsentReview]
    order: list[str]

    def find(self, code: str) -> RegionalConsentReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConsentReview) -> None:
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

    def list(self) -> list[RegionalConsentReview]:
        out: list[RegionalConsentReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_consent_review_store() -> RegionalConsentReviewStore:
    return MemoryRegionalConsentReviewStore(items={}, order=[])


@dataclass
class CachedRegionalConsentReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConsentReviewStore
    entries: dict[str, RegionalConsentReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConsentReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConsentReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConsentReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConsentReview]:
        return self.inner.list()


def new_cached_regional_consent_review_store(
    inner: MemoryRegionalConsentReviewStore,
    ttl: int,
    clock: Clock,
) -> RegionalConsentReviewStore:
    return CachedRegionalConsentReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConsentReviewQuery:
    """Selects regional consent reviews. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConsentReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConsentReview]) -> list[RegionalConsentReview]:
        matched: list[RegionalConsentReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_consent_reviews(
    store: RegionalConsentReviewStore,
    query: RegionalConsentReviewQuery,
) -> list[RegionalConsentReview]:
    return query.apply(store.list())


@dataclass
class RegionalConsentReviewReport:
    """Totals of regional consent reviews by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_regional_consent_review_report(
    title: str,
    items: list[RegionalConsentReview],
    clock: Clock,
) -> RegionalConsentReviewReport:
    groups: dict[str, list[RegionalConsentReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalConsentReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return RegionalConsentReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_consent_review_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_regional_consent_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-consent-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_consent_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_consent_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
