"""Primary cell run reviews: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryCellRunReviewStatus(StrEnum):
    """Where a primary cell run review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryCellRunReview:
    """One primary cell run review, with what the planners need to act on it."""

    code: str
    label: str
    contact_email: str
    ends_at: int
    window_days: int
    retries: int
    created_at: int
    duration_minutes: int
    revision: int
    status: PrimaryCellRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCellRunReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCellRunReviewStatus) -> bool:
        match self.status:
            case PrimaryCellRunReviewStatus.PLANNED:
                return next_ == PrimaryCellRunReviewStatus.IN_PROGRESS or next_ == PrimaryCellRunReviewStatus.COMPLETED
            case PrimaryCellRunReviewStatus.SCHEDULED:
                return next_ == PrimaryCellRunReviewStatus.IN_PROGRESS or next_ == PrimaryCellRunReviewStatus.COMPLETED
            case PrimaryCellRunReviewStatus.IN_PROGRESS:
                match next_:
                    case PrimaryCellRunReviewStatus.COMPLETED | PrimaryCellRunReviewStatus.CANCELLED:
                        return True
                return False
            case PrimaryCellRunReviewStatus.COMPLETED:
                return next_ == PrimaryCellRunReviewStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryCellRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cell run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.ends_at) - float(self.window_days), 2)

    def copy(self) -> PrimaryCellRunReview:
        return PrimaryCellRunReview(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            ends_at=self.ends_at,
            window_days=self.window_days,
            retries=self.retries,
            created_at=self.created_at,
            duration_minutes=self.duration_minutes,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_cell_run_review(code: str, label: str) -> PrimaryCellRunReview:
    """Starts a primary cell run review in status planned."""
    return PrimaryCellRunReview(
        code=code,
        label=label,
        contact_email="",
        ends_at=0,
        window_days=0,
        retries=0,
        created_at=0,
        duration_minutes=0,
        revision=0,
        status=PrimaryCellRunReviewStatus.PLANNED,
    )


class PrimaryCellRunReviewRule(Protocol):
    """A rule a primary cell run review must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCellRunReview) -> list[str]: ...


@dataclass
class PrimaryCellRunReviewContactEmailLengthRule:
    max_length: int

    def check(self, item: PrimaryCellRunReview) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCellRunReviewCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryCellRunReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryCellRunReviewRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCellRunReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCellRunReviewLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryCellRunReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCellRunReviewAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: PrimaryCellRunReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is unknown"]
        return []


@dataclass
class PrimaryCellRunReviewCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryCellRunReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCellRunReviewValidator:
    """Runs every rule of a primary cell run review."""

    rules: list[PrimaryCellRunReviewRule]

    def validate(self, item: PrimaryCellRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCellRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCellRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cell_run_review_validator() -> PrimaryCellRunReviewValidator:
    return PrimaryCellRunReviewValidator(
        rules=[PrimaryCellRunReviewContactEmailLengthRule(max_length=1000), PrimaryCellRunReviewCodePrefixRule(prefix="REF"), PrimaryCellRunReviewRequiredCodeRule(message="primary cell run review needs this field"), PrimaryCellRunReviewLabelLengthRule(max_length=80), PrimaryCellRunReviewAllowedContactEmailRule(allowed=[]), PrimaryCellRunReviewCodeLengthRule(max_length=86400)],
    )


class PrimaryCellRunReviewStore(Protocol):
    """Keeps primary cell run reviews by code."""

    def find(self, code: str) -> PrimaryCellRunReview | None: ...

    def save(self, item: PrimaryCellRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCellRunReview]: ...


@dataclass
class MemoryPrimaryCellRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCellRunReview]
    order: list[str]

    def find(self, code: str) -> PrimaryCellRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCellRunReview) -> None:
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

    def list(self) -> list[PrimaryCellRunReview]:
        out: list[PrimaryCellRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_cell_run_review_store() -> PrimaryCellRunReviewStore:
    return MemoryPrimaryCellRunReviewStore(items={}, order=[])


@dataclass
class CachedPrimaryCellRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCellRunReviewStore
    entries: dict[str, PrimaryCellRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCellRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCellRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCellRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCellRunReview]:
        return self.inner.list()


def new_cached_primary_cell_run_review_store(
    inner: MemoryPrimaryCellRunReviewStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCellRunReviewStore:
    return CachedPrimaryCellRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCellRunReviewQuery:
    """Selects primary cell run reviews. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCellRunReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCellRunReview]) -> list[PrimaryCellRunReview]:
        matched: list[PrimaryCellRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_cell_run_reviews(
    store: PrimaryCellRunReviewStore,
    query: PrimaryCellRunReviewQuery,
) -> list[PrimaryCellRunReview]:
    return query.apply(store.list())


@dataclass
class PrimaryCellRunReviewView:
    """How screens and exports show a primary cell run review."""

    code: str
    label: str
    contact_email: str
    ends_at: str
    window_days: str
    retries: str
    created_at: str
    duration_minutes: str
    revision: str
    status_label: str


def to_primary_cell_run_review_view(item: PrimaryCellRunReview) -> PrimaryCellRunReviewView:
    return PrimaryCellRunReviewView(
        code=item.code,
        label=item.label,
        contact_email=item.contact_email,
        ends_at=str(item.ends_at),
        window_days=str(item.window_days),
        retries=str(item.retries),
        created_at=str(item.created_at),
        duration_minutes=str(item.duration_minutes),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_primary_cell_run_review_views(items: list[PrimaryCellRunReview]) -> list[PrimaryCellRunReviewView]:
    views: list[PrimaryCellRunReviewView] = []
    for item in items:
        views.append(to_primary_cell_run_review_view(item))
    return views


def sum_primary_cell_run_review_view(view: PrimaryCellRunReviewView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_window_days = int(view.window_days)
    parsed_retries = int(view.retries)
    return float(parsed_ends_at) + float(parsed_window_days) + float(parsed_retries)


@dataclass
class PrimaryCellRunReviewWorkflow:
    """Moves primary cell run reviews through their life cycle and keeps a journal of what it did."""

    store: PrimaryCellRunReviewStore
    validator: PrimaryCellRunReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cell run review {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryCellRunReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cell run review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryCellRunReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_cell_run_review_workflow(
    store: PrimaryCellRunReviewStore,
    clock: Clock,
) -> PrimaryCellRunReviewWorkflow:
    return PrimaryCellRunReviewWorkflow(
        store=store,
        validator=default_primary_cell_run_review_validator(),
        clock=clock,
        journal=[],
    )


def merge_primary_cell_run_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_cell_run_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_primary_cell_run_review_code(code: str) -> str:
    """Puts a primary cell run review code in its canonical PCRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCRR-"):
        return clean
    return f"PCRR-{clean.replace(' ', '-')}"
