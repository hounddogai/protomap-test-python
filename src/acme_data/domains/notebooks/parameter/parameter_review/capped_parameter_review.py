"""Capped parameter reviews: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class CappedParameterReviewStatus(StrEnum):
    """Where a capped parameter review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedParameterReview:
    """One capped parameter review, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    schema_version: int
    locale: str
    description: str
    expires_at: int
    ratio: float
    status: CappedParameterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedParameterReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedParameterReviewStatus) -> bool:
        match self.status:
            case CappedParameterReviewStatus.PLANNED:
                match next_:
                    case CappedParameterReviewStatus.SCHEDULED | CappedParameterReviewStatus.CANCELLED:
                        return True
                return False
            case CappedParameterReviewStatus.SCHEDULED:
                return next_ == CappedParameterReviewStatus.IN_PROGRESS or next_ == CappedParameterReviewStatus.COMPLETED
            case CappedParameterReviewStatus.IN_PROGRESS:
                return next_ == CappedParameterReviewStatus.CANCELLED
            case CappedParameterReviewStatus.COMPLETED:
                return next_ == CappedParameterReviewStatus.CANCELLED
        return False

    def move_to(self, next_: CappedParameterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped parameter review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.expires_at) + float(self.schema_version), 2)

    def copy(self) -> CappedParameterReview:
        return CappedParameterReview(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            schema_version=self.schema_version,
            locale=self.locale,
            description=self.description,
            expires_at=self.expires_at,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_parameter_review(code: str, label: str) -> CappedParameterReview:
    """Starts a capped parameter review in status planned."""
    return CappedParameterReview(
        code=code,
        label=label,
        owner_team="",
        schema_version=0,
        locale="",
        description="",
        expires_at=0,
        ratio=0.0,
        status=CappedParameterReviewStatus.PLANNED,
    )


class CappedParameterReviewRule(Protocol):
    """A rule a capped parameter review must pass. Check returns its problems, or none."""

    def check(self, item: CappedParameterReview) -> list[str]: ...


@dataclass
class CappedParameterReviewLabelLengthRule:
    max_length: int

    def check(self, item: CappedParameterReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedParameterReviewExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedParameterReview) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedParameterReviewRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedParameterReview) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedParameterReviewOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CappedParameterReview) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedParameterReviewRequiredLocaleRule:
    message: str

    def check(self, item: CappedParameterReview) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedParameterReviewValidator:
    """Runs every rule of a capped parameter review."""

    rules: list[CappedParameterReviewRule]

    def validate(self, item: CappedParameterReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedParameterReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedParameterReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_parameter_review_validator() -> CappedParameterReviewValidator:
    return CappedParameterReviewValidator(
        rules=[CappedParameterReviewLabelLengthRule(max_length=86400), CappedParameterReviewExpiresAtRangeRule(min=120, max=255), CappedParameterReviewRatioRangeRule(min=9.0, max=755.0), CappedParameterReviewOwnerTeamLengthRule(max_length=32), CappedParameterReviewRequiredLocaleRule(message="capped parameter review needs an entry")],
    )


class CappedParameterReviewStore(Protocol):
    """Keeps capped parameter reviews by code."""

    def find(self, code: str) -> CappedParameterReview | None: ...

    def save(self, item: CappedParameterReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedParameterReview]: ...


@dataclass
class MemoryCappedParameterReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedParameterReview]
    order: list[str]

    def find(self, code: str) -> CappedParameterReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedParameterReview) -> None:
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

    def list(self) -> list[CappedParameterReview]:
        out: list[CappedParameterReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_parameter_review_store() -> CappedParameterReviewStore:
    return MemoryCappedParameterReviewStore(items={}, order=[])


@dataclass
class CachedCappedParameterReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedParameterReviewStore
    entries: dict[str, CappedParameterReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedParameterReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedParameterReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedParameterReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedParameterReview]:
        return self.inner.list()


def new_cached_capped_parameter_review_store(
    inner: MemoryCappedParameterReviewStore,
    ttl: int,
    clock: Clock,
) -> CappedParameterReviewStore:
    return CachedCappedParameterReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedParameterReviewQuery:
    """Selects capped parameter reviews. Empty fields match all."""

    owner_team: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedParameterReview) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedParameterReview]) -> list[CappedParameterReview]:
        matched: list[CappedParameterReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_parameter_reviews(
    store: CappedParameterReviewStore,
    query: CappedParameterReviewQuery,
) -> list[CappedParameterReview]:
    return query.apply(store.list())


@dataclass
class CappedParameterReviewView:
    """How screens and exports show a capped parameter review."""

    code: str
    label: str
    owner_team: str
    schema_version: str
    locale: str
    description: str
    expires_at: str
    ratio: str
    status_label: str


def to_capped_parameter_review_view(item: CappedParameterReview) -> CappedParameterReviewView:
    return CappedParameterReviewView(
        code=item.code,
        label=item.label,
        owner_team=item.owner_team,
        schema_version=str(item.schema_version),
        locale=item.locale,
        description=truncate(item.description, 80),
        expires_at=str(item.expires_at),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_parameter_review_views(items: list[CappedParameterReview]) -> list[CappedParameterReviewView]:
    views: list[CappedParameterReviewView] = []
    for item in items:
        views.append(to_capped_parameter_review_view(item))
    return views


def sum_capped_parameter_review_view(view: CappedParameterReviewView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_expires_at = int(view.expires_at)
    parsed_ratio = float(view.ratio)
    return float(parsed_schema_version) + float(parsed_expires_at) + parsed_ratio


@dataclass
class CappedParameterReviewManager:
    """Moves capped parameter reviews through their life cycle and keeps a journal of what it did."""

    store: CappedParameterReviewStore
    validator: CappedParameterReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped parameter review {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedParameterReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped parameter review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedParameterReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_parameter_review_manager(
    store: CappedParameterReviewStore,
    clock: Clock,
) -> CappedParameterReviewManager:
    return CappedParameterReviewManager(
        store=store,
        validator=default_capped_parameter_review_validator(),
        clock=clock,
        journal=[],
    )


def capped_parameter_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_capped_parameter_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
