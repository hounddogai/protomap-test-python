"""Strict warehouse credit reviews: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictWarehouseCreditReviewStatus(StrEnum):
    """Where a strict warehouse credit review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictWarehouseCreditReview:
    """One strict warehouse credit review, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    tags: list[str]
    external_ref: str
    window_days: int
    owner_id: str
    updated_at: int
    version: int
    status: StrictWarehouseCreditReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictWarehouseCreditReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictWarehouseCreditReviewStatus) -> bool:
        match self.status:
            case StrictWarehouseCreditReviewStatus.DRAFT:
                return next_ == StrictWarehouseCreditReviewStatus.SUSPENDED or next_ == StrictWarehouseCreditReviewStatus.CLOSED
            case StrictWarehouseCreditReviewStatus.PENDING:
                match next_:
                    case StrictWarehouseCreditReviewStatus.SUSPENDED:
                        return True
                return False
            case StrictWarehouseCreditReviewStatus.ACTIVE:
                return next_ == StrictWarehouseCreditReviewStatus.SUSPENDED or next_ == StrictWarehouseCreditReviewStatus.CLOSED
            case StrictWarehouseCreditReviewStatus.SUSPENDED:
                return next_ == StrictWarehouseCreditReviewStatus.CLOSED
        return False

    def move_to(self, next_: StrictWarehouseCreditReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict warehouse credit review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.window_days) - float(self.version), 2)

    def copy(self) -> StrictWarehouseCreditReview:
        return StrictWarehouseCreditReview(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            tags=self.tags,
            external_ref=self.external_ref,
            window_days=self.window_days,
            owner_id=self.owner_id,
            updated_at=self.updated_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_warehouse_credit_review(code: str, title: str) -> StrictWarehouseCreditReview:
    """Starts a strict warehouse credit review in status draft."""
    return StrictWarehouseCreditReview(
        code=code,
        title=title,
        model_id="",
        tags=[],
        external_ref="",
        window_days=0,
        owner_id="",
        updated_at=0,
        version=0,
        status=StrictWarehouseCreditReviewStatus.DRAFT,
    )


class StrictWarehouseCreditReviewRule(Protocol):
    """A rule a strict warehouse credit review must pass. Check returns its problems, or none."""

    def check(self, item: StrictWarehouseCreditReview) -> list[str]: ...


@dataclass
class StrictWarehouseCreditReviewUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictWarehouseCreditReview) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class StrictWarehouseCreditReviewTitleLengthRule:
    max_length: int

    def check(self, item: StrictWarehouseCreditReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictWarehouseCreditReviewModelIdLengthRule:
    max_length: int

    def check(self, item: StrictWarehouseCreditReview) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictWarehouseCreditReviewWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictWarehouseCreditReview) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictWarehouseCreditReviewExternalRefLengthRule:
    max_length: int

    def check(self, item: StrictWarehouseCreditReview) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictWarehouseCreditReviewRequiredTitleRule:
    message: str

    def check(self, item: StrictWarehouseCreditReview) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictWarehouseCreditReviewValidator:
    """Runs every rule of a strict warehouse credit review."""

    rules: list[StrictWarehouseCreditReviewRule]

    def validate(self, item: StrictWarehouseCreditReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictWarehouseCreditReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictWarehouseCreditReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_warehouse_credit_review_validator() -> StrictWarehouseCreditReviewValidator:
    return StrictWarehouseCreditReviewValidator(
        rules=[StrictWarehouseCreditReviewUpdatedAtRangeRule(min=32, max=32), StrictWarehouseCreditReviewTitleLengthRule(max_length=64), StrictWarehouseCreditReviewModelIdLengthRule(max_length=64), StrictWarehouseCreditReviewWindowDaysRangeRule(min=32, max=255), StrictWarehouseCreditReviewExternalRefLengthRule(max_length=3600), StrictWarehouseCreditReviewRequiredTitleRule(message="strict warehouse credit review needs an entry")],
    )


class StrictWarehouseCreditReviewStore(Protocol):
    """Keeps strict warehouse credit reviews by code."""

    def find(self, code: str) -> StrictWarehouseCreditReview | None: ...

    def save(self, item: StrictWarehouseCreditReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictWarehouseCreditReview]: ...


@dataclass
class MemoryStrictWarehouseCreditReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictWarehouseCreditReview]
    order: list[str]

    def find(self, code: str) -> StrictWarehouseCreditReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictWarehouseCreditReview) -> None:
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

    def list(self) -> list[StrictWarehouseCreditReview]:
        out: list[StrictWarehouseCreditReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_warehouse_credit_review_store() -> StrictWarehouseCreditReviewStore:
    return MemoryStrictWarehouseCreditReviewStore(items={}, order=[])


@dataclass
class CachedStrictWarehouseCreditReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictWarehouseCreditReviewStore
    entries: dict[str, StrictWarehouseCreditReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictWarehouseCreditReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictWarehouseCreditReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictWarehouseCreditReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictWarehouseCreditReview]:
        return self.inner.list()


def new_cached_strict_warehouse_credit_review_store(
    inner: MemoryStrictWarehouseCreditReviewStore,
    ttl: int,
    clock: Clock,
) -> StrictWarehouseCreditReviewStore:
    return CachedStrictWarehouseCreditReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictWarehouseCreditReviewQuery:
    """Selects strict warehouse credit reviews. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictWarehouseCreditReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictWarehouseCreditReview]) -> list[StrictWarehouseCreditReview]:
        matched: list[StrictWarehouseCreditReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_warehouse_credit_reviews(
    store: StrictWarehouseCreditReviewStore,
    query: StrictWarehouseCreditReviewQuery,
) -> list[StrictWarehouseCreditReview]:
    return query.apply(store.list())


@dataclass
class StrictWarehouseCreditReviewView:
    """How screens and exports show a strict warehouse credit review."""

    code: str
    title_text: str
    model_id: str
    external_ref: str
    window_days_text: str
    owner_id: str
    updated_at: str
    version: str
    status_label: str


def to_strict_warehouse_credit_review_view(item: StrictWarehouseCreditReview) -> StrictWarehouseCreditReviewView:
    return StrictWarehouseCreditReviewView(
        code=item.code,
        title_text=truncate(item.title, 80),
        model_id=item.model_id,
        external_ref=truncate(item.external_ref, 64),
        window_days_text=str(item.window_days),
        owner_id=item.owner_id,
        updated_at=str(item.updated_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_strict_warehouse_credit_review_views(
    items: list[StrictWarehouseCreditReview],
) -> list[StrictWarehouseCreditReviewView]:
    views: list[StrictWarehouseCreditReviewView] = []
    for item in items:
        views.append(to_strict_warehouse_credit_review_view(item))
    return views


def sum_strict_warehouse_credit_review_view(view: StrictWarehouseCreditReviewView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_updated_at = int(view.updated_at)
    parsed_version = int(view.version)
    return float(parsed_window_days) + float(parsed_updated_at) + float(parsed_version)


@dataclass
class StrictWarehouseCreditReviewReport:
    """Totals of strict warehouse credit reviews by title."""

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


def build_strict_warehouse_credit_review_report(
    title: str,
    items: list[StrictWarehouseCreditReview],
    clock: Clock,
) -> StrictWarehouseCreditReviewReport:
    groups: dict[str, list[StrictWarehouseCreditReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictWarehouseCreditReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return StrictWarehouseCreditReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_warehouse_credit_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def strict_warehouse_credit_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81779.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81779.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_warehouse_credit_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_strict_warehouse_credit_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
