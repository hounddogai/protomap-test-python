"""Capped expectation reviews: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_bundle.rolling_quarantine_group import RollingQuarantineGroup
from acme_data.domains.quality.quarantine.quarantine_bundle.weighted_quarantine_segment import (
    weighted_quarantine_segment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedExpectationReviewStatus(StrEnum):
    """Where a capped expectation review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedExpectationReview:
    """The record of a capped expectation review and its current status."""

    code: str
    name: str
    attempts: int
    batch_size: int
    channel: str
    model_id: str
    null_ratio: float
    summary: str
    status: CappedExpectationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExpectationReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedExpectationReviewStatus) -> bool:
        match self.status:
            case CappedExpectationReviewStatus.IDLE:
                return next_ == CappedExpectationReviewStatus.READY
            case CappedExpectationReviewStatus.WARMING:
                return next_ == CappedExpectationReviewStatus.DRAINING
            case CappedExpectationReviewStatus.READY:
                return next_ == CappedExpectationReviewStatus.DRAINING
            case CappedExpectationReviewStatus.DRAINING:
                return next_ == CappedExpectationReviewStatus.STOPPED
        return False

    def move_to(self, next_: CappedExpectationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped expectation review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.null_ratio - float(self.attempts), 2)

    def copy(self) -> CappedExpectationReview:
        return CappedExpectationReview(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            batch_size=self.batch_size,
            channel=self.channel,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_expectation_review(code: str, name: str) -> CappedExpectationReview:
    """Starts a capped expectation review in status idle."""
    return CappedExpectationReview(
        code=code,
        name=name,
        attempts=0,
        batch_size=0,
        channel="",
        model_id="",
        null_ratio=0.0,
        summary="",
        status=CappedExpectationReviewStatus.IDLE,
    )


class CappedExpectationReviewRule(Protocol):
    """A rule a capped expectation review must pass. Check returns its problems, or none."""

    def check(self, item: CappedExpectationReview) -> list[str]: ...


@dataclass
class CappedExpectationReviewRequiredModelIdRule:
    message: str

    def check(self, item: CappedExpectationReview) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExpectationReviewNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedExpectationReview) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class CappedExpectationReviewAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: CappedExpectationReview) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedExpectationReviewValidator:
    """Runs every rule of a capped expectation review."""

    rules: list[CappedExpectationReviewRule]

    def validate(self, item: CappedExpectationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedExpectationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExpectationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_expectation_review_validator() -> CappedExpectationReviewValidator:
    return CappedExpectationReviewValidator(
        rules=[CappedExpectationReviewRequiredModelIdRule(message="capped expectation review needs this field"), CappedExpectationReviewNullRatioRangeRule(min=4.1, max=4136.2), CappedExpectationReviewAttemptsRangeRule(min=32, max=86400)],
    )


class CappedExpectationReviewStore(Protocol):
    """Keeps capped expectation reviews by code."""

    def find(self, code: str) -> CappedExpectationReview | None: ...

    def save(self, item: CappedExpectationReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExpectationReview]: ...


@dataclass
class MemoryCappedExpectationReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExpectationReview]
    order: list[str]

    def find(self, code: str) -> CappedExpectationReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExpectationReview) -> None:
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

    def list(self) -> list[CappedExpectationReview]:
        out: list[CappedExpectationReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_expectation_review_store() -> CappedExpectationReviewStore:
    return MemoryCappedExpectationReviewStore(items={}, order=[])


@dataclass
class CachedCappedExpectationReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExpectationReviewStore
    entries: dict[str, CappedExpectationReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExpectationReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExpectationReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExpectationReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExpectationReview]:
        return self.inner.list()


def new_cached_capped_expectation_review_store(
    inner: MemoryCappedExpectationReviewStore,
    ttl: int,
    clock: Clock,
) -> CappedExpectationReviewStore:
    return CachedCappedExpectationReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExpectationReviewQuery:
    """Selects capped expectation reviews. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExpectationReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExpectationReview]) -> list[CappedExpectationReview]:
        matched: list[CappedExpectationReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_expectation_reviews(
    store: CappedExpectationReviewStore,
    query: CappedExpectationReviewQuery,
) -> list[CappedExpectationReview]:
    return query.apply(store.list())


@dataclass
class CappedExpectationReviewView:
    """How screens and exports show a capped expectation review."""

    code: str
    name: str
    attempts_text: str
    batch_size_text: str
    channel: str
    model_id: str
    null_ratio: str
    summary: str
    status_label: str


def to_capped_expectation_review_view(item: CappedExpectationReview) -> CappedExpectationReviewView:
    return CappedExpectationReviewView(
        code=item.code,
        name=item.name,
        attempts_text=str(item.attempts),
        batch_size_text=str(item.batch_size),
        channel=item.channel,
        model_id=item.model_id,
        null_ratio=format(item.null_ratio, ".2f"),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_capped_expectation_review_views(items: list[CappedExpectationReview]) -> list[CappedExpectationReviewView]:
    views: list[CappedExpectationReviewView] = []
    for item in items:
        views.append(to_capped_expectation_review_view(item))
    return views


def sum_capped_expectation_review_view(view: CappedExpectationReviewView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_batch_size = int(view.batch_size_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_attempts) + float(parsed_batch_size) + parsed_null_ratio


@dataclass
class CappedExpectationReviewReport:
    """Totals of capped expectation reviews by channel."""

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


def build_capped_expectation_review_report(
    title: str,
    items: list[CappedExpectationReview],
    clock: Clock,
) -> CappedExpectationReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedExpectationReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_expectation_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_expectation_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_capped_expectation_review_code(code: str) -> str:
    """Puts a capped expectation review code in its canonical CER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CER-"):
        return clean
    return f"CER-{clean.replace(' ', '-')}"


def summarize_rolling_quarantine_groups_for_review(items: list[RollingQuarantineGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_capped_expectation_reviews_from_group(
    items: list[RollingQuarantineGroup],
) -> list[CappedExpectationReview]:
    out: list[CappedExpectationReview] = []
    for item in items:
        derived = new_capped_expectation_review(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_capped_expectation_review(item: CappedExpectationReview) -> str:
    return weighted_quarantine_segment_bucket(item.adjusted_total())
