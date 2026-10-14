"""Tag policy reviews: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TagPolicyReviewStatus(StrEnum):
    """Where a tag policy review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TagPolicyReview:
    """The record of a tag policy review and its current status."""

    code: str
    title: str
    channel: str
    starts_at: int
    active: bool
    country: str
    row_count: int
    attempts: int
    status: TagPolicyReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyReviewStatus) -> bool:
        match self.status:
            case TagPolicyReviewStatus.DRAFT:
                return next_ == TagPolicyReviewStatus.PENDING or next_ == TagPolicyReviewStatus.ACTIVE
            case TagPolicyReviewStatus.PENDING:
                return next_ == TagPolicyReviewStatus.ACTIVE or next_ == TagPolicyReviewStatus.SUSPENDED
            case TagPolicyReviewStatus.ACTIVE:
                match next_:
                    case TagPolicyReviewStatus.SUSPENDED | TagPolicyReviewStatus.CLOSED:
                        return True
                return False
            case TagPolicyReviewStatus.SUSPENDED:
                match next_:
                    case TagPolicyReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'tag policy review'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.attempts) + float(self.starts_at), 2)

    def copy(self) -> TagPolicyReview:
        return TagPolicyReview(
            code=self.code,
            title=self.title,
            channel=self.channel,
            starts_at=self.starts_at,
            active=self.active,
            country=self.country,
            row_count=self.row_count,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tag_policy_review(code: str, title: str) -> TagPolicyReview:
    """Starts a tag policy review in status draft."""
    return TagPolicyReview(
        code=code,
        title=title,
        channel="",
        starts_at=0,
        active=False,
        country="",
        row_count=0,
        attempts=0,
        status=TagPolicyReviewStatus.DRAFT,
    )


class TagPolicyReviewRule(Protocol):
    """A rule a tag policy review must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyReview) -> list[str]: ...


@dataclass
class TagPolicyReviewStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyReview) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyReviewActiveGuardRule:
    limit: int

    def check(self, item: TagPolicyReview) -> list[str]:
        if item.active and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while active"]
        return []


@dataclass
class TagPolicyReviewCountryLengthRule:
    max_length: int

    def check(self, item: TagPolicyReview) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyReviewAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyReview) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyReviewValidator:
    """Runs every rule of a tag policy review."""

    rules: list[TagPolicyReviewRule]

    def validate(self, item: TagPolicyReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_review_validator() -> TagPolicyReviewValidator:
    return TagPolicyReviewValidator(
        rules=[TagPolicyReviewStartsAtRangeRule(min=32, max=80), TagPolicyReviewActiveGuardRule(limit=3600), TagPolicyReviewCountryLengthRule(max_length=16), TagPolicyReviewAttemptsRangeRule(min=32, max=120)],
    )


class TagPolicyReviewStore(Protocol):
    """Keeps tag policy reviews by code."""

    def find(self, code: str) -> TagPolicyReview | None: ...

    def save(self, item: TagPolicyReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyReview]: ...


@dataclass
class MemoryTagPolicyReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyReview]
    order: list[str]

    def find(self, code: str) -> TagPolicyReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyReview) -> None:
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

    def list(self) -> list[TagPolicyReview]:
        out: list[TagPolicyReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_review_store() -> TagPolicyReviewStore:
    return MemoryTagPolicyReviewStore(items={}, order=[])


@dataclass
class CachedTagPolicyReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyReviewStore
    entries: dict[str, TagPolicyReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyReview]:
        return self.inner.list()


def new_cached_tag_policy_review_store(
    inner: MemoryTagPolicyReviewStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyReviewStore:
    return CachedTagPolicyReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyReviewQuery:
    """Selects tag policy reviews. Empty fields match all."""

    channel: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyReview]) -> list[TagPolicyReview]:
        matched: list[TagPolicyReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_reviews(store: TagPolicyReviewStore, query: TagPolicyReviewQuery) -> list[TagPolicyReview]:
    return query.apply(store.list())


@dataclass
class TagPolicyReviewView:
    """How screens and exports show a tag policy review."""

    code: str
    title_text: str
    channel_text: str
    starts_at_text: str
    active: str
    country: str
    row_count: str
    attempts_text: str
    status_label: str


def to_tag_policy_review_view(item: TagPolicyReview) -> TagPolicyReviewView:
    return TagPolicyReviewView(
        code=item.code,
        title_text=item.title,
        channel_text=item.channel,
        starts_at_text=str(item.starts_at),
        active=f"{item.active}",
        country=item.country,
        row_count=str(item.row_count),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_review_views(items: list[TagPolicyReview]) -> list[TagPolicyReviewView]:
    views: list[TagPolicyReviewView] = []
    for item in items:
        views.append(to_tag_policy_review_view(item))
    return views


def sum_tag_policy_review_view(view: TagPolicyReviewView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_row_count = int(view.row_count)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_starts_at) + float(parsed_row_count) + float(parsed_attempts)


@dataclass
class TagPolicyReviewCoordinator:
    """Moves tag policy reviews through their life cycle and keeps a journal of what it did."""

    store: TagPolicyReviewStore
    validator: TagPolicyReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy review {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tag_policy_review_coordinator(store: TagPolicyReviewStore, clock: Clock) -> TagPolicyReviewCoordinator:
    return TagPolicyReviewCoordinator(
        store=store,
        validator=default_tag_policy_review_validator(),
        clock=clock,
        journal=[],
    )


def normalize_tag_policy_review_code(code: str) -> str:
    """Puts a tag policy review code in its canonical TPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPR-"):
        return clean
    return f"TPR-{clean.replace(' ', '-')}"


def tag_policy_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tag_policy_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2806.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2806.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tag_policy_review(score: float) -> str:
    """Names the band a tag policy review score falls in."""
    if score < 27.1:
        return "minimal"
    if score < 35.2:
        return "low"
    if score < 98.4:
        return "medium"
    return "high"
