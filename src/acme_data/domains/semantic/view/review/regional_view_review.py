"""Regional view reviews: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.measure_review.strict_measure_review import (
    StrictMeasureReview,
    strict_measure_review_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalViewReviewStatus(StrEnum):
    """Where a regional view review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalViewReview:
    """A regional view review as the view team keeps it."""

    code: str
    title: str
    label: str
    bytes_scanned: int
    external_ref: str
    status: RegionalViewReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalViewReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalViewReviewStatus) -> bool:
        match self.status:
            case RegionalViewReviewStatus.DRAFT:
                match next_:
                    case RegionalViewReviewStatus.SUSPENDED:
                        return True
                return False
            case RegionalViewReviewStatus.PENDING:
                return next_ == RegionalViewReviewStatus.CLOSED
            case RegionalViewReviewStatus.ACTIVE:
                return next_ == RegionalViewReviewStatus.SUSPENDED or next_ == RegionalViewReviewStatus.CLOSED
            case RegionalViewReviewStatus.SUSPENDED:
                match next_:
                    case RegionalViewReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalViewReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional view review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> RegionalViewReview:
        return RegionalViewReview(
            code=self.code,
            title=self.title,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_view_review(code: str, title: str) -> RegionalViewReview:
    """Starts a regional view review in status draft."""
    return RegionalViewReview(
        code=code,
        title=title,
        label="",
        bytes_scanned=0,
        external_ref="",
        status=RegionalViewReviewStatus.DRAFT,
    )


class RegionalViewReviewRule(Protocol):
    """A rule a regional view review must pass. Check returns its problems, or none."""

    def check(self, item: RegionalViewReview) -> list[str]: ...


@dataclass
class RegionalViewReviewCodeLengthRule:
    max_length: int

    def check(self, item: RegionalViewReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalViewReviewRequiredExternalRefRule:
    message: str

    def check(self, item: RegionalViewReview) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewReviewLabelLengthRule:
    max_length: int

    def check(self, item: RegionalViewReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalViewReviewValidator:
    """Runs every rule of a regional view review."""

    rules: list[RegionalViewReviewRule]

    def validate(self, item: RegionalViewReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalViewReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalViewReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_view_review_validator() -> RegionalViewReviewValidator:
    return RegionalViewReviewValidator(
        rules=[RegionalViewReviewCodeLengthRule(max_length=32), RegionalViewReviewRequiredExternalRefRule(message="regional view review needs a value"), RegionalViewReviewLabelLengthRule(max_length=1000)],
    )


class RegionalViewReviewStore(Protocol):
    """Keeps regional view reviews by code."""

    def find(self, code: str) -> RegionalViewReview | None: ...

    def save(self, item: RegionalViewReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalViewReview]: ...


@dataclass
class MemoryRegionalViewReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalViewReview]
    order: list[str]

    def find(self, code: str) -> RegionalViewReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalViewReview) -> None:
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

    def list(self) -> list[RegionalViewReview]:
        out: list[RegionalViewReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_view_review_store() -> RegionalViewReviewStore:
    return MemoryRegionalViewReviewStore(items={}, order=[])


@dataclass
class CachedRegionalViewReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalViewReviewStore
    entries: dict[str, RegionalViewReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalViewReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalViewReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalViewReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalViewReview]:
        return self.inner.list()


def new_cached_regional_view_review_store(
    inner: MemoryRegionalViewReviewStore,
    ttl: int,
    clock: Clock,
) -> RegionalViewReviewStore:
    return CachedRegionalViewReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalViewReviewQuery:
    """Selects regional view reviews. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalViewReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalViewReview]) -> list[RegionalViewReview]:
        matched: list[RegionalViewReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_view_reviews(
    store: RegionalViewReviewStore,
    query: RegionalViewReviewQuery,
) -> list[RegionalViewReview]:
    return query.apply(store.list())


@dataclass
class RegionalViewReviewView:
    """How screens and exports show a regional view review."""

    code_text: str
    title_text: str
    label: str
    bytes_scanned_text: str
    external_ref: str
    status_label: str


def to_regional_view_review_view(item: RegionalViewReview) -> RegionalViewReviewView:
    return RegionalViewReviewView(
        code_text=item.code,
        title_text=item.title,
        label=truncate(item.label, 80),
        bytes_scanned_text=str(item.bytes_scanned),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_regional_view_review_views(items: list[RegionalViewReview]) -> list[RegionalViewReviewView]:
    views: list[RegionalViewReviewView] = []
    for item in items:
        views.append(to_regional_view_review_view(item))
    return views


def sum_regional_view_review_view(view: RegionalViewReviewView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_bytes_scanned)


@dataclass
class RegionalViewReviewReport:
    """Totals of regional view reviews by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_regional_view_review_report(
    title: str,
    items: list[RegionalViewReview],
    clock: Clock,
) -> RegionalViewReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalViewReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalViewReviewService:
    """Moves regional view reviews through their life cycle and keeps a journal of what it did."""

    store: RegionalViewReviewStore
    validator: RegionalViewReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view review {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalViewReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalViewReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_regional_view_review_service(store: RegionalViewReviewStore, clock: Clock) -> RegionalViewReviewService:
    return RegionalViewReviewService(
        store=store,
        validator=default_regional_view_review_validator(),
        clock=clock,
        journal=[],
    )


def regional_view_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_regional_view_review(score: float) -> str:
    """Names the band a regional view review score falls in."""
    if score < 46.3:
        return "medium"
    if score < 78.0:
        return "watch"
    if score < 94.2:
        return "elevated"
    return "low"


def summarize_strict_measure_reviews_for_review(items: list[StrictMeasureReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_view_reviews_from_review(items: list[StrictMeasureReview]) -> list[RegionalViewReview]:
    out: list[RegionalViewReview] = []
    for item in items:
        derived = new_regional_view_review(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_regional_view_review(item: RegionalViewReview) -> str:
    return strict_measure_review_bucket(item.measured_value())
