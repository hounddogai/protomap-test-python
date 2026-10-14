"""Certification reviews: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationReviewStatus(StrEnum):
    """Where a certification review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CertificationReview:
    """One certification review, with what the planners need to act on it."""

    code: str
    label: str
    rate: float
    discount: float
    cost: float
    description: str
    timezone: str
    status: CertificationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CertificationReviewStatus) -> bool:
        match self.status:
            case CertificationReviewStatus.DRAFT:
                match next_:
                    case CertificationReviewStatus.PENDING | CertificationReviewStatus.SUSPENDED:
                        return True
                return False
            case CertificationReviewStatus.PENDING:
                match next_:
                    case CertificationReviewStatus.ACTIVE | CertificationReviewStatus.CLOSED:
                        return True
                return False
            case CertificationReviewStatus.ACTIVE:
                return next_ == CertificationReviewStatus.SUSPENDED or next_ == CertificationReviewStatus.CLOSED
            case CertificationReviewStatus.SUSPENDED:
                match next_:
                    case CertificationReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(self.cost + self.rate, 2)

    def copy(self) -> CertificationReview:
        return CertificationReview(
            code=self.code,
            label=self.label,
            rate=self.rate,
            discount=self.discount,
            cost=self.cost,
            description=self.description,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_certification_review(code: str, label: str) -> CertificationReview:
    """Starts a certification review in status draft."""
    return CertificationReview(
        code=code,
        label=label,
        rate=0.0,
        discount=0.0,
        cost=0.0,
        description="",
        timezone="",
        status=CertificationReviewStatus.DRAFT,
    )


class CertificationReviewRule(Protocol):
    """A rule a certification review must pass. Check returns its problems, or none."""

    def check(self, item: CertificationReview) -> list[str]: ...


@dataclass
class CertificationReviewTimezoneLengthRule:
    max_length: int

    def check(self, item: CertificationReview) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationReviewRequiredDescriptionRule:
    message: str

    def check(self, item: CertificationReview) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationReviewRequiredCodeRule:
    message: str

    def check(self, item: CertificationReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationReviewRequiredLabelRule:
    message: str

    def check(self, item: CertificationReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationReviewRequiredTimezoneRule:
    message: str

    def check(self, item: CertificationReview) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationReviewLabelLengthRule:
    max_length: int

    def check(self, item: CertificationReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationReviewValidator:
    """Runs every rule of a certification review."""

    rules: list[CertificationReviewRule]

    def validate(self, item: CertificationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_review_validator() -> CertificationReviewValidator:
    return CertificationReviewValidator(
        rules=[CertificationReviewTimezoneLengthRule(max_length=16), CertificationReviewRequiredDescriptionRule(message="certification review needs a value"), CertificationReviewRequiredCodeRule(message="certification review needs this field"), CertificationReviewRequiredLabelRule(message="certification review needs this field"), CertificationReviewRequiredTimezoneRule(message="certification review needs this field"), CertificationReviewLabelLengthRule(max_length=86400)],
    )


class CertificationReviewStore(Protocol):
    """Keeps certification reviews by code."""

    def find(self, code: str) -> CertificationReview | None: ...

    def save(self, item: CertificationReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationReview]: ...


@dataclass
class MemoryCertificationReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationReview]
    order: list[str]

    def find(self, code: str) -> CertificationReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationReview) -> None:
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

    def list(self) -> list[CertificationReview]:
        out: list[CertificationReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_review_store() -> CertificationReviewStore:
    return MemoryCertificationReviewStore(items={}, order=[])


@dataclass
class CachedCertificationReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationReviewStore
    entries: dict[str, CertificationReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationReview]:
        return self.inner.list()


def new_cached_certification_review_store(
    inner: MemoryCertificationReviewStore,
    ttl: int,
    clock: Clock,
) -> CertificationReviewStore:
    return CachedCertificationReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationReviewQuery:
    """Selects certification reviews. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationReview]) -> list[CertificationReview]:
        matched: list[CertificationReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_reviews(
    store: CertificationReviewStore,
    query: CertificationReviewQuery,
) -> list[CertificationReview]:
    return query.apply(store.list())


@dataclass
class CertificationReviewReport:
    """Totals of certification reviews by label."""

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


def build_certification_review_report(
    title: str,
    items: list[CertificationReview],
    clock: Clock,
) -> CertificationReviewReport:
    groups: dict[str, list[CertificationReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return CertificationReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def certification_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76049.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76049.0:
            break
        spent += amount
        accepted += 1
    return accepted


def certification_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
