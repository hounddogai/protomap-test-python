"""Primary consumer lag reviews: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryConsumerLagReviewStatus(StrEnum):
    """Where a primary consumer lag review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryConsumerLagReview:
    """A primary consumer lag review. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    contact_email: str
    phone: str
    floor_value: float
    reviewer: str
    status: PrimaryConsumerLagReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsumerLagReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsumerLagReviewStatus) -> bool:
        match self.status:
            case PrimaryConsumerLagReviewStatus.PLANNED:
                match next_:
                    case PrimaryConsumerLagReviewStatus.COMPLETED:
                        return True
                return False
            case PrimaryConsumerLagReviewStatus.SCHEDULED:
                return next_ == PrimaryConsumerLagReviewStatus.COMPLETED or next_ == PrimaryConsumerLagReviewStatus.CANCELLED
            case PrimaryConsumerLagReviewStatus.IN_PROGRESS:
                return next_ == PrimaryConsumerLagReviewStatus.CANCELLED
            case PrimaryConsumerLagReviewStatus.COMPLETED:
                match next_:
                    case PrimaryConsumerLagReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryConsumerLagReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consumer lag review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(self.budget * self.floor_value, 2)

    def copy(self) -> PrimaryConsumerLagReview:
        return PrimaryConsumerLagReview(
            code=self.code,
            name=self.name,
            budget=self.budget,
            contact_email=self.contact_email,
            phone=self.phone,
            floor_value=self.floor_value,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_consumer_lag_review(code: str, name: str) -> PrimaryConsumerLagReview:
    """Starts a primary consumer lag review in status planned."""
    return PrimaryConsumerLagReview(
        code=code,
        name=name,
        budget=0.0,
        contact_email="",
        phone="",
        floor_value=0.0,
        reviewer="",
        status=PrimaryConsumerLagReviewStatus.PLANNED,
    )


class PrimaryConsumerLagReviewRule(Protocol):
    """A rule a primary consumer lag review must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConsumerLagReview) -> list[str]: ...


@dataclass
class PrimaryConsumerLagReviewCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryConsumerLagReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsumerLagReviewAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: PrimaryConsumerLagReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is above maximum"]
        return []


@dataclass
class PrimaryConsumerLagReviewContactEmailLengthRule:
    max_length: int

    def check(self, item: PrimaryConsumerLagReview) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsumerLagReviewRequiredContactEmailRule:
    message: str

    def check(self, item: PrimaryConsumerLagReview) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsumerLagReviewCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryConsumerLagReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryConsumerLagReviewValidator:
    """Runs every rule of a primary consumer lag review."""

    rules: list[PrimaryConsumerLagReviewRule]

    def validate(self, item: PrimaryConsumerLagReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryConsumerLagReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConsumerLagReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_consumer_lag_review_validator() -> PrimaryConsumerLagReviewValidator:
    return PrimaryConsumerLagReviewValidator(
        rules=[PrimaryConsumerLagReviewCodeLengthRule(max_length=16), PrimaryConsumerLagReviewAllowedPhoneRule(allowed=[]), PrimaryConsumerLagReviewContactEmailLengthRule(max_length=86400), PrimaryConsumerLagReviewRequiredContactEmailRule(message="primary consumer lag review needs this field"), PrimaryConsumerLagReviewCodePrefixRule(prefix="Q")],
    )


class PrimaryConsumerLagReviewStore(Protocol):
    """Keeps primary consumer lag reviews by code."""

    def find(self, code: str) -> PrimaryConsumerLagReview | None: ...

    def save(self, item: PrimaryConsumerLagReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConsumerLagReview]: ...


@dataclass
class MemoryPrimaryConsumerLagReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConsumerLagReview]
    order: list[str]

    def find(self, code: str) -> PrimaryConsumerLagReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConsumerLagReview) -> None:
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

    def list(self) -> list[PrimaryConsumerLagReview]:
        out: list[PrimaryConsumerLagReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_consumer_lag_review_store() -> PrimaryConsumerLagReviewStore:
    return MemoryPrimaryConsumerLagReviewStore(items={}, order=[])


@dataclass
class CachedPrimaryConsumerLagReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConsumerLagReviewStore
    entries: dict[str, PrimaryConsumerLagReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConsumerLagReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConsumerLagReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConsumerLagReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConsumerLagReview]:
        return self.inner.list()


def new_cached_primary_consumer_lag_review_store(
    inner: MemoryPrimaryConsumerLagReviewStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConsumerLagReviewStore:
    return CachedPrimaryConsumerLagReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConsumerLagReviewQuery:
    """Selects primary consumer lag reviews. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConsumerLagReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConsumerLagReview]) -> list[PrimaryConsumerLagReview]:
        matched: list[PrimaryConsumerLagReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_consumer_lag_reviews(
    store: PrimaryConsumerLagReviewStore,
    query: PrimaryConsumerLagReviewQuery,
) -> list[PrimaryConsumerLagReview]:
    return query.apply(store.list())


@dataclass
class PrimaryConsumerLagReviewView:
    """How screens and exports show a primary consumer lag review."""

    code: str
    name: str
    budget: str
    contact_email: str
    phone: str
    floor_value: str
    reviewer_text: str
    status_label: str


def to_primary_consumer_lag_review_view(item: PrimaryConsumerLagReview) -> PrimaryConsumerLagReviewView:
    return PrimaryConsumerLagReviewView(
        code=truncate(item.code, 40),
        name=item.name,
        budget=format(item.budget, ".2f"),
        contact_email=truncate(item.contact_email, 64),
        phone=item.phone,
        floor_value=format(item.floor_value, ".2f"),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_primary_consumer_lag_review_views(
    items: list[PrimaryConsumerLagReview],
) -> list[PrimaryConsumerLagReviewView]:
    views: list[PrimaryConsumerLagReviewView] = []
    for item in items:
        views.append(to_primary_consumer_lag_review_view(item))
    return views


def sum_primary_consumer_lag_review_view(view: PrimaryConsumerLagReviewView) -> float:
    parsed_budget = float(view.budget)
    parsed_floor_value = float(view.floor_value)
    return parsed_budget + parsed_floor_value


@dataclass
class PrimaryConsumerLagReviewReport:
    """Totals of primary consumer lag reviews by name."""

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


def build_primary_consumer_lag_review_report(
    title: str,
    items: list[PrimaryConsumerLagReview],
    clock: Clock,
) -> PrimaryConsumerLagReviewReport:
    groups: dict[str, list[PrimaryConsumerLagReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryConsumerLagReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return PrimaryConsumerLagReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryConsumerLagReviewDesk:
    """Moves primary consumer lag reviews through their life cycle and keeps a journal of what it did."""

    store: PrimaryConsumerLagReviewStore
    validator: PrimaryConsumerLagReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consumer lag review {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryConsumerLagReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consumer lag review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryConsumerLagReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_primary_consumer_lag_review_desk(
    store: PrimaryConsumerLagReviewStore,
    clock: Clock,
) -> PrimaryConsumerLagReviewDesk:
    return PrimaryConsumerLagReviewDesk(
        store=store,
        validator=default_primary_consumer_lag_review_validator(),
        clock=clock,
        journal=[],
    )


def classify_primary_consumer_lag_review(score: float) -> str:
    """Names the band a primary consumer lag review score falls in."""
    if score < 46.8:
        return "critical"
    if score < 78.9:
        return "watch"
    return "minimal"


def primary_consumer_lag_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_consumer_lag_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10780.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10780.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_primary_consumer_lag_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
