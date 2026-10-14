"""Seasonal cursor reviews: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_window.seasonal_connector_record import (
    SeasonalConnectorRecord,
    classify_seasonal_connector_record,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalCursorReviewStatus(StrEnum):
    """Where a seasonal cursor review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalCursorReview:
    """A seasonal cursor review as the cursor team keeps it."""

    code: str
    name: str
    ceiling: float
    tags: list[str]
    window_days: int
    status: SeasonalCursorReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCursorReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCursorReviewStatus) -> bool:
        match self.status:
            case SeasonalCursorReviewStatus.CREATED:
                match next_:
                    case SeasonalCursorReviewStatus.PUBLISHED:
                        return True
                return False
            case SeasonalCursorReviewStatus.VALIDATED:
                return next_ == SeasonalCursorReviewStatus.PUBLISHED or next_ == SeasonalCursorReviewStatus.RETIRED
            case SeasonalCursorReviewStatus.PUBLISHED:
                match next_:
                    case SeasonalCursorReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalCursorReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cursor review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal cursor review'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.window_days) * self.ceiling, 2)

    def copy(self) -> SeasonalCursorReview:
        return SeasonalCursorReview(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            tags=self.tags,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_cursor_review(code: str, name: str) -> SeasonalCursorReview:
    """Starts a seasonal cursor review in status created."""
    return SeasonalCursorReview(
        code=code,
        name=name,
        ceiling=0.0,
        tags=[],
        window_days=0,
        status=SeasonalCursorReviewStatus.CREATED,
    )


class SeasonalCursorReviewRule(Protocol):
    """A rule a seasonal cursor review must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCursorReview) -> list[str]: ...


@dataclass
class SeasonalCursorReviewAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalCursorReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class SeasonalCursorReviewNameLengthRule:
    max_length: int

    def check(self, item: SeasonalCursorReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCursorReviewRequiredCodeRule:
    message: str

    def check(self, item: SeasonalCursorReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCursorReviewCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalCursorReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCursorReviewValidator:
    """Runs every rule of a seasonal cursor review."""

    rules: list[SeasonalCursorReviewRule]

    def validate(self, item: SeasonalCursorReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalCursorReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCursorReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cursor_review_validator() -> SeasonalCursorReviewValidator:
    return SeasonalCursorReviewValidator(
        rules=[SeasonalCursorReviewAllowedNameRule(allowed=["global", "batched"]), SeasonalCursorReviewNameLengthRule(max_length=3600), SeasonalCursorReviewRequiredCodeRule(message="seasonal cursor review needs this field"), SeasonalCursorReviewCodeLengthRule(max_length=64)],
    )


class SeasonalCursorReviewStore(Protocol):
    """Keeps seasonal cursor reviews by code."""

    def find(self, code: str) -> SeasonalCursorReview | None: ...

    def save(self, item: SeasonalCursorReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCursorReview]: ...


@dataclass
class MemorySeasonalCursorReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCursorReview]
    order: list[str]

    def find(self, code: str) -> SeasonalCursorReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCursorReview) -> None:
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

    def list(self) -> list[SeasonalCursorReview]:
        out: list[SeasonalCursorReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cursor_review_store() -> SeasonalCursorReviewStore:
    return MemorySeasonalCursorReviewStore(items={}, order=[])


@dataclass
class CachedSeasonalCursorReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCursorReviewStore
    entries: dict[str, SeasonalCursorReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCursorReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCursorReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCursorReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCursorReview]:
        return self.inner.list()


def new_cached_seasonal_cursor_review_store(
    inner: MemorySeasonalCursorReviewStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCursorReviewStore:
    return CachedSeasonalCursorReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCursorReviewQuery:
    """Selects seasonal cursor reviews. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCursorReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCursorReview]) -> list[SeasonalCursorReview]:
        matched: list[SeasonalCursorReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cursor_reviews(
    store: SeasonalCursorReviewStore,
    query: SeasonalCursorReviewQuery,
) -> list[SeasonalCursorReview]:
    return query.apply(store.list())


@dataclass
class SeasonalCursorReviewView:
    """How screens and exports show a seasonal cursor review."""

    code_text: str
    name: str
    ceiling_text: str
    window_days: str
    status_label: str


def to_seasonal_cursor_review_view(item: SeasonalCursorReview) -> SeasonalCursorReviewView:
    return SeasonalCursorReviewView(
        code_text=item.code,
        name=item.name,
        ceiling_text=format(item.ceiling, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_cursor_review_views(items: list[SeasonalCursorReview]) -> list[SeasonalCursorReviewView]:
    views: list[SeasonalCursorReviewView] = []
    for item in items:
        views.append(to_seasonal_cursor_review_view(item))
    return views


def sum_seasonal_cursor_review_view(view: SeasonalCursorReviewView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_window_days = int(view.window_days)
    return parsed_ceiling + float(parsed_window_days)


@dataclass
class SeasonalCursorReviewReport:
    """Totals of seasonal cursor reviews by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_seasonal_cursor_review_report(
    title: str,
    items: list[SeasonalCursorReview],
    clock: Clock,
) -> SeasonalCursorReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalCursorReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_cursor_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_seasonal_cursor_review(score: float) -> str:
    """Names the band a seasonal cursor review score falls in."""
    if score < 54.9:
        return "high"
    if score < 67.4:
        return "elevated"
    if score < 88.9:
        return "minimal"
    return "critical"


def summarize_seasonal_connector_records_for_review(items: list[SeasonalConnectorRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_seasonal_cursor_reviews_from_record(items: list[SeasonalConnectorRecord]) -> list[SeasonalCursorReview]:
    out: list[SeasonalCursorReview] = []
    for item in items:
        derived = new_seasonal_cursor_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_seasonal_cursor_review(item: SeasonalCursorReview) -> str:
    return classify_seasonal_connector_record(item.net_total())
