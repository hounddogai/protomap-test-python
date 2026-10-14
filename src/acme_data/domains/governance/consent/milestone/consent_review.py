"""Consent reviews: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ConsentReviewStatus(StrEnum):
    """Where a consent review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConsentReview:
    """A consent review as the consent team keeps it."""

    code: str
    title: str
    name: str
    null_ratio: float
    version: int
    tags: list[str]
    feature_name: str
    starts_at: int
    accuracy: float
    source: str
    status: ConsentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConsentReviewStatus) -> bool:
        match self.status:
            case ConsentReviewStatus.NEW:
                match next_:
                    case ConsentReviewStatus.RUNNING:
                        return True
                return False
            case ConsentReviewStatus.QUEUED:
                return next_ == ConsentReviewStatus.RUNNING or next_ == ConsentReviewStatus.DONE
            case ConsentReviewStatus.RUNNING:
                match next_:
                    case ConsentReviewStatus.DONE:
                        return True
                return False
            case ConsentReviewStatus.DONE:
                return next_ == ConsentReviewStatus.FAILED
        return False

    def move_to(self, next_: ConsentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.starts_at) - float(self.version), 2)

    def copy(self) -> ConsentReview:
        return ConsentReview(
            code=self.code,
            title=self.title,
            name=self.name,
            null_ratio=self.null_ratio,
            version=self.version,
            tags=self.tags,
            feature_name=self.feature_name,
            starts_at=self.starts_at,
            accuracy=self.accuracy,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_consent_review(code: str, title: str) -> ConsentReview:
    """Starts a consent review in status new."""
    return ConsentReview(
        code=code,
        title=title,
        name="",
        null_ratio=0.0,
        version=0,
        tags=[],
        feature_name="",
        starts_at=0,
        accuracy=0.0,
        source="",
        status=ConsentReviewStatus.NEW,
    )


class ConsentReviewRule(Protocol):
    """A rule a consent review must pass. Check returns its problems, or none."""

    def check(self, item: ConsentReview) -> list[str]: ...


@dataclass
class ConsentReviewCodePrefixRule:
    prefix: str

    def check(self, item: ConsentReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentReviewRequiredNameRule:
    message: str

    def check(self, item: ConsentReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentReviewAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: ConsentReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is above maximum"]
        return []


@dataclass
class ConsentReviewValidator:
    """Runs every rule of a consent review."""

    rules: list[ConsentReviewRule]

    def validate(self, item: ConsentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_review_validator() -> ConsentReviewValidator:
    return ConsentReviewValidator(
        rules=[ConsentReviewCodePrefixRule(prefix="X"), ConsentReviewRequiredNameRule(message="consent review needs an entry"), ConsentReviewAllowedFeatureNameRule(allowed=[])],
    )


class ConsentReviewStore(Protocol):
    """Keeps consent reviews by code."""

    def find(self, code: str) -> ConsentReview | None: ...

    def save(self, item: ConsentReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentReview]: ...


@dataclass
class MemoryConsentReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentReview]
    order: list[str]

    def find(self, code: str) -> ConsentReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentReview) -> None:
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

    def list(self) -> list[ConsentReview]:
        out: list[ConsentReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_review_store() -> ConsentReviewStore:
    return MemoryConsentReviewStore(items={}, order=[])


@dataclass
class CachedConsentReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentReviewStore
    entries: dict[str, ConsentReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentReview]:
        return self.inner.list()


def new_cached_consent_review_store(inner: MemoryConsentReviewStore, ttl: int, clock: Clock) -> ConsentReviewStore:
    return CachedConsentReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentReviewQuery:
    """Selects consent reviews. Empty fields match all."""

    source: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentReview) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentReview]) -> list[ConsentReview]:
        matched: list[ConsentReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_reviews(store: ConsentReviewStore, query: ConsentReviewQuery) -> list[ConsentReview]:
    return query.apply(store.list())


@dataclass
class ConsentReviewView:
    """How screens and exports show a consent review."""

    code: str
    title_text: str
    name_text: str
    null_ratio: str
    version: str
    feature_name: str
    starts_at: str
    accuracy_text: str
    source: str
    status_label: str


def to_consent_review_view(item: ConsentReview) -> ConsentReviewView:
    return ConsentReviewView(
        code=truncate(item.code, 80),
        title_text=item.title,
        name_text=truncate(item.name, 80),
        null_ratio=format(item.null_ratio, ".2f"),
        version=str(item.version),
        feature_name=item.feature_name,
        starts_at=str(item.starts_at),
        accuracy_text=format(item.accuracy, ".2f"),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_consent_review_views(items: list[ConsentReview]) -> list[ConsentReviewView]:
    views: list[ConsentReviewView] = []
    for item in items:
        views.append(to_consent_review_view(item))
    return views


def sum_consent_review_view(view: ConsentReviewView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_version = int(view.version)
    parsed_starts_at = int(view.starts_at)
    return parsed_null_ratio + float(parsed_version) + float(parsed_starts_at)


@dataclass
class ConsentReviewDesk:
    """Moves consent reviews through their life cycle and keeps a journal of what it did."""

    store: ConsentReviewStore
    validator: ConsentReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent review {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentReviewStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentReviewStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_consent_review_desk(store: ConsentReviewStore, clock: Clock) -> ConsentReviewDesk:
    return ConsentReviewDesk(store=store, validator=default_consent_review_validator(), clock=clock, journal=[])


def consent_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def consent_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
