"""Partition plan reviews: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanReviewStatus(StrEnum):
    """Where a partition plan review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PartitionPlanReview:
    """A partition plan review. Its code is unique within a tenant."""

    code: str
    label: str
    row_count: int
    summary: str
    window_days: int
    starts_at: int
    sample_rate: float
    status: PartitionPlanReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanReviewStatus) -> bool:
        match self.status:
            case PartitionPlanReviewStatus.PLANNED:
                return next_ == PartitionPlanReviewStatus.SCHEDULED or next_ == PartitionPlanReviewStatus.CANCELLED
            case PartitionPlanReviewStatus.SCHEDULED:
                match next_:
                    case PartitionPlanReviewStatus.IN_PROGRESS | PartitionPlanReviewStatus.COMPLETED:
                        return True
                return False
            case PartitionPlanReviewStatus.IN_PROGRESS:
                match next_:
                    case PartitionPlanReviewStatus.CANCELLED:
                        return True
                return False
            case PartitionPlanReviewStatus.COMPLETED:
                match next_:
                    case PartitionPlanReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_value(self) -> float:
        return round(self.sample_rate + float(self.row_count), 2)

    def copy(self) -> PartitionPlanReview:
        return PartitionPlanReview(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            summary=self.summary,
            window_days=self.window_days,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_partition_plan_review(code: str, label: str) -> PartitionPlanReview:
    """Starts a partition plan review in status planned."""
    return PartitionPlanReview(
        code=code,
        label=label,
        row_count=0,
        summary="",
        window_days=0,
        starts_at=0,
        sample_rate=0.0,
        status=PartitionPlanReviewStatus.PLANNED,
    )


class PartitionPlanReviewRule(Protocol):
    """A rule a partition plan review must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanReview) -> list[str]: ...


@dataclass
class PartitionPlanReviewRequiredLabelRule:
    message: str

    def check(self, item: PartitionPlanReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanReviewAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PartitionPlanReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class PartitionPlanReviewSummaryLengthRule:
    max_length: int

    def check(self, item: PartitionPlanReview) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanReviewSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanReview) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanReviewValidator:
    """Runs every rule of a partition plan review."""

    rules: list[PartitionPlanReviewRule]

    def validate(self, item: PartitionPlanReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_review_validator() -> PartitionPlanReviewValidator:
    return PartitionPlanReviewValidator(
        rules=[PartitionPlanReviewRequiredLabelRule(message="partition plan review needs a value"), PartitionPlanReviewAllowedLabelRule(allowed=["legacy", "adaptive", "legacy"]), PartitionPlanReviewSummaryLengthRule(max_length=255), PartitionPlanReviewSampleRateRangeRule(min=0.6, max=898.2)],
    )


class PartitionPlanReviewStore(Protocol):
    """Keeps partition plan reviews by code."""

    def find(self, code: str) -> PartitionPlanReview | None: ...

    def save(self, item: PartitionPlanReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanReview]: ...


@dataclass
class MemoryPartitionPlanReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanReview]
    order: list[str]

    def find(self, code: str) -> PartitionPlanReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanReview) -> None:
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

    def list(self) -> list[PartitionPlanReview]:
        out: list[PartitionPlanReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_review_store() -> PartitionPlanReviewStore:
    return MemoryPartitionPlanReviewStore(items={}, order=[])


@dataclass
class CachedPartitionPlanReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanReviewStore
    entries: dict[str, PartitionPlanReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanReview]:
        return self.inner.list()


def new_cached_partition_plan_review_store(
    inner: MemoryPartitionPlanReviewStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanReviewStore:
    return CachedPartitionPlanReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanReviewQuery:
    """Selects partition plan reviews. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanReview]) -> list[PartitionPlanReview]:
        matched: list[PartitionPlanReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_reviews(
    store: PartitionPlanReviewStore,
    query: PartitionPlanReviewQuery,
) -> list[PartitionPlanReview]:
    return query.apply(store.list())


@dataclass
class PartitionPlanReviewView:
    """How screens and exports show a partition plan review."""

    code_text: str
    label: str
    row_count_text: str
    summary: str
    window_days_text: str
    starts_at: str
    sample_rate_text: str
    status_label: str


def to_partition_plan_review_view(item: PartitionPlanReview) -> PartitionPlanReviewView:
    return PartitionPlanReviewView(
        code_text=truncate(item.code, 64),
        label=truncate(item.label, 64),
        row_count_text=str(item.row_count),
        summary=truncate(item.summary, 120),
        window_days_text=str(item.window_days),
        starts_at=str(item.starts_at),
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_review_views(items: list[PartitionPlanReview]) -> list[PartitionPlanReviewView]:
    views: list[PartitionPlanReviewView] = []
    for item in items:
        views.append(to_partition_plan_review_view(item))
    return views


def sum_partition_plan_review_view(view: PartitionPlanReviewView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_window_days = int(view.window_days_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_row_count) + float(parsed_window_days) + float(parsed_starts_at)


@dataclass
class PartitionPlanReviewReport:
    """Totals of partition plan reviews by label."""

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


def build_partition_plan_review_report(
    title: str,
    items: list[PartitionPlanReview],
    clock: Clock,
) -> PartitionPlanReviewReport:
    groups: dict[str, list[PartitionPlanReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return PartitionPlanReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def partition_plan_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_partition_plan_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63902.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63902.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_partition_plan_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
