"""Glossary term reviews: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GlossaryTermReviewStatus(StrEnum):
    """Where a glossary term review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlossaryTermReview:
    """A glossary term review. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    name: str
    currency: str
    timezone: str
    job_id: str
    notes: str
    bytes_scanned: int
    grace_days: int
    status: GlossaryTermReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermReviewStatus) -> bool:
        match self.status:
            case GlossaryTermReviewStatus.CREATED:
                match next_:
                    case GlossaryTermReviewStatus.PUBLISHED | GlossaryTermReviewStatus.RETIRED:
                        return True
                return False
            case GlossaryTermReviewStatus.VALIDATED:
                match next_:
                    case GlossaryTermReviewStatus.PUBLISHED | GlossaryTermReviewStatus.RETIRED:
                        return True
                return False
            case GlossaryTermReviewStatus.PUBLISHED:
                return next_ == GlossaryTermReviewStatus.RETIRED
        return False

    def move_to(self, next_: GlossaryTermReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(float(self.grace_days) - self.weight, 2)

    def copy(self) -> GlossaryTermReview:
        return GlossaryTermReview(
            code=self.code,
            title=self.title,
            weight=self.weight,
            name=self.name,
            currency=self.currency,
            timezone=self.timezone,
            job_id=self.job_id,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_glossary_term_review(code: str, title: str) -> GlossaryTermReview:
    """Starts a glossary term review in status created."""
    return GlossaryTermReview(
        code=code,
        title=title,
        weight=0.0,
        name="",
        currency="",
        timezone="",
        job_id="",
        notes="",
        bytes_scanned=0,
        grace_days=0,
        status=GlossaryTermReviewStatus.CREATED,
    )


class GlossaryTermReviewRule(Protocol):
    """A rule a glossary term review must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermReview) -> list[str]: ...


@dataclass
class GlossaryTermReviewBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermReview) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermReviewCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermReviewNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermReviewValidator:
    """Runs every rule of a glossary term review."""

    rules: list[GlossaryTermReviewRule]

    def validate(self, item: GlossaryTermReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_review_validator() -> GlossaryTermReviewValidator:
    return GlossaryTermReviewValidator(
        rules=[GlossaryTermReviewBytesScannedRangeRule(min=16, max=80), GlossaryTermReviewCodeLengthRule(max_length=86400), GlossaryTermReviewNameLengthRule(max_length=80)],
    )


class GlossaryTermReviewStore(Protocol):
    """Keeps glossary term reviews by code."""

    def find(self, code: str) -> GlossaryTermReview | None: ...

    def save(self, item: GlossaryTermReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermReview]: ...


@dataclass
class MemoryGlossaryTermReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermReview]
    order: list[str]

    def find(self, code: str) -> GlossaryTermReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermReview) -> None:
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

    def list(self) -> list[GlossaryTermReview]:
        out: list[GlossaryTermReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_review_store() -> GlossaryTermReviewStore:
    return MemoryGlossaryTermReviewStore(items={}, order=[])


@dataclass
class CachedGlossaryTermReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermReviewStore
    entries: dict[str, GlossaryTermReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermReview]:
        return self.inner.list()


def new_cached_glossary_term_review_store(
    inner: MemoryGlossaryTermReviewStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermReviewStore:
    return CachedGlossaryTermReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermReviewQuery:
    """Selects glossary term reviews. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermReview]) -> list[GlossaryTermReview]:
        matched: list[GlossaryTermReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_reviews(
    store: GlossaryTermReviewStore,
    query: GlossaryTermReviewQuery,
) -> list[GlossaryTermReview]:
    return query.apply(store.list())


@dataclass
class GlossaryTermReviewView:
    """How screens and exports show a glossary term review."""

    code_text: str
    title: str
    weight_text: str
    name: str
    currency: str
    timezone_text: str
    job_id: str
    notes: str
    bytes_scanned_text: str
    grace_days_text: str
    status_label: str


def to_glossary_term_review_view(item: GlossaryTermReview) -> GlossaryTermReviewView:
    return GlossaryTermReviewView(
        code_text=truncate(item.code, 80),
        title=item.title,
        weight_text=format(item.weight, ".2f"),
        name=item.name,
        currency=item.currency,
        timezone_text=truncate(item.timezone, 80),
        job_id=truncate(item.job_id, 64),
        notes=item.notes,
        bytes_scanned_text=str(item.bytes_scanned),
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_review_views(items: list[GlossaryTermReview]) -> list[GlossaryTermReviewView]:
    views: list[GlossaryTermReviewView] = []
    for item in items:
        views.append(to_glossary_term_review_view(item))
    return views


def sum_glossary_term_review_view(view: GlossaryTermReviewView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_weight + float(parsed_bytes_scanned) + float(parsed_grace_days)


@dataclass
class GlossaryTermReviewService:
    """Moves glossary term reviews through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermReviewStore
    validator: GlossaryTermReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term review {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermReviewStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermReviewStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_glossary_term_review_service(store: GlossaryTermReviewStore, clock: Clock) -> GlossaryTermReviewService:
    return GlossaryTermReviewService(
        store=store,
        validator=default_glossary_term_review_validator(),
        clock=clock,
        journal=[],
    )


def glossary_term_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def glossary_term_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_glossary_term_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_glossary_term_review(score: float) -> str:
    """Names the band a glossary term review score falls in."""
    if score < 49.3:
        return "minimal"
    if score < 81.7:
        return "watch"
    if score < 93.5:
        return "low"
    return "high"
