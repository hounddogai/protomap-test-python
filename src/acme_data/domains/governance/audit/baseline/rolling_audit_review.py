"""Rolling audit reviews: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingAuditReviewStatus(StrEnum):
    """Where a rolling audit review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingAuditReview:
    """The record of a rolling audit review and its current status."""

    code: str
    label: str
    ends_at: int
    visible: bool
    attempts: int
    duration_minutes: int
    grace_days: int
    feature_name: str
    source: str
    segment: str
    status: RollingAuditReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAuditReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingAuditReviewStatus) -> bool:
        match self.status:
            case RollingAuditReviewStatus.PLANNED:
                match next_:
                    case RollingAuditReviewStatus.COMPLETED:
                        return True
                return False
            case RollingAuditReviewStatus.SCHEDULED:
                return next_ == RollingAuditReviewStatus.CANCELLED
            case RollingAuditReviewStatus.IN_PROGRESS:
                match next_:
                    case RollingAuditReviewStatus.COMPLETED | RollingAuditReviewStatus.CANCELLED:
                        return True
                return False
            case RollingAuditReviewStatus.COMPLETED:
                match next_:
                    case RollingAuditReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingAuditReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling audit review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(float(self.grace_days) * float(self.ends_at), 2)

    def copy(self) -> RollingAuditReview:
        return RollingAuditReview(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            visible=self.visible,
            attempts=self.attempts,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            feature_name=self.feature_name,
            source=self.source,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_audit_review(code: str, label: str) -> RollingAuditReview:
    """Starts a rolling audit review in status planned."""
    return RollingAuditReview(
        code=code,
        label=label,
        ends_at=0,
        visible=False,
        attempts=0,
        duration_minutes=0,
        grace_days=0,
        feature_name="",
        source="",
        segment="",
        status=RollingAuditReviewStatus.PLANNED,
    )


class RollingAuditReviewRule(Protocol):
    """A rule a rolling audit review must pass. Check returns its problems, or none."""

    def check(self, item: RollingAuditReview) -> list[str]: ...


@dataclass
class RollingAuditReviewFeatureNameLengthRule:
    max_length: int

    def check(self, item: RollingAuditReview) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAuditReviewEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingAuditReview) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class RollingAuditReviewGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RollingAuditReview) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class RollingAuditReviewRequiredLabelRule:
    message: str

    def check(self, item: RollingAuditReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAuditReviewRequiredFeatureNameRule:
    message: str

    def check(self, item: RollingAuditReview) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAuditReviewValidator:
    """Runs every rule of a rolling audit review."""

    rules: list[RollingAuditReviewRule]

    def validate(self, item: RollingAuditReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingAuditReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAuditReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_audit_review_validator() -> RollingAuditReviewValidator:
    return RollingAuditReviewValidator(
        rules=[RollingAuditReviewFeatureNameLengthRule(max_length=1000), RollingAuditReviewEndsAtRangeRule(min=1000, max=3600), RollingAuditReviewGraceDaysRangeRule(min=16, max=255), RollingAuditReviewRequiredLabelRule(message="rolling audit review needs a value"), RollingAuditReviewRequiredFeatureNameRule(message="rolling audit review needs an entry")],
    )


class RollingAuditReviewStore(Protocol):
    """Keeps rolling audit reviews by code."""

    def find(self, code: str) -> RollingAuditReview | None: ...

    def save(self, item: RollingAuditReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAuditReview]: ...


@dataclass
class MemoryRollingAuditReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAuditReview]
    order: list[str]

    def find(self, code: str) -> RollingAuditReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAuditReview) -> None:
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

    def list(self) -> list[RollingAuditReview]:
        out: list[RollingAuditReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_audit_review_store() -> RollingAuditReviewStore:
    return MemoryRollingAuditReviewStore(items={}, order=[])


@dataclass
class CachedRollingAuditReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAuditReviewStore
    entries: dict[str, RollingAuditReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAuditReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAuditReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAuditReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAuditReview]:
        return self.inner.list()


def new_cached_rolling_audit_review_store(
    inner: MemoryRollingAuditReviewStore,
    ttl: int,
    clock: Clock,
) -> RollingAuditReviewStore:
    return CachedRollingAuditReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAuditReviewQuery:
    """Selects rolling audit reviews. Empty fields match all."""

    source: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAuditReview) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAuditReview]) -> list[RollingAuditReview]:
        matched: list[RollingAuditReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_audit_reviews(
    store: RollingAuditReviewStore,
    query: RollingAuditReviewQuery,
) -> list[RollingAuditReview]:
    return query.apply(store.list())


@dataclass
class RollingAuditReviewView:
    """How screens and exports show a rolling audit review."""

    code: str
    label: str
    ends_at: str
    visible: str
    attempts: str
    duration_minutes: str
    grace_days: str
    feature_name_text: str
    source: str
    segment: str
    status_label: str


def to_rolling_audit_review_view(item: RollingAuditReview) -> RollingAuditReviewView:
    return RollingAuditReviewView(
        code=item.code,
        label=item.label,
        ends_at=str(item.ends_at),
        visible=f"{item.visible}",
        attempts=str(item.attempts),
        duration_minutes=str(item.duration_minutes),
        grace_days=str(item.grace_days),
        feature_name_text=truncate(item.feature_name, 80),
        source=item.source,
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_audit_review_views(items: list[RollingAuditReview]) -> list[RollingAuditReviewView]:
    views: list[RollingAuditReviewView] = []
    for item in items:
        views.append(to_rolling_audit_review_view(item))
    return views


def sum_rolling_audit_review_view(view: RollingAuditReviewView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_attempts = int(view.attempts)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_ends_at) + float(parsed_attempts) + float(parsed_duration_minutes)


@dataclass
class RollingAuditReviewReport:
    """Totals of rolling audit reviews by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_rolling_audit_review_report(
    title: str,
    items: list[RollingAuditReview],
    clock: Clock,
) -> RollingAuditReviewReport:
    groups: dict[str, list[RollingAuditReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingAuditReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return RollingAuditReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_audit_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66085.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66085.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_audit_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
