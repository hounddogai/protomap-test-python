"""Analysis reviews: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class AnalysisReviewStatus(StrEnum):
    """Where a analysis review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AnalysisReview:
    """The record of a analysis review and its current status."""

    code: str
    title: str
    category: str
    reviewer: str
    null_ratio: float
    status: AnalysisReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisReviewStatus) -> bool:
        match self.status:
            case AnalysisReviewStatus.CREATED:
                match next_:
                    case AnalysisReviewStatus.PUBLISHED:
                        return True
                return False
            case AnalysisReviewStatus.VALIDATED:
                match next_:
                    case AnalysisReviewStatus.PUBLISHED | AnalysisReviewStatus.RETIRED:
                        return True
                return False
            case AnalysisReviewStatus.PUBLISHED:
                return next_ == AnalysisReviewStatus.RETIRED
        return False

    def move_to(self, next_: AnalysisReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> AnalysisReview:
        return AnalysisReview(
            code=self.code,
            title=self.title,
            category=self.category,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_analysis_review(code: str, title: str) -> AnalysisReview:
    """Starts a analysis review in status created."""
    return AnalysisReview(
        code=code,
        title=title,
        category="",
        reviewer="",
        null_ratio=0.0,
        status=AnalysisReviewStatus.CREATED,
    )


class AnalysisReviewRule(Protocol):
    """A rule a analysis review must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisReview) -> list[str]: ...


@dataclass
class AnalysisReviewCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisReviewTitleLengthRule:
    max_length: int

    def check(self, item: AnalysisReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisReviewRequiredCategoryRule:
    message: str

    def check(self, item: AnalysisReview) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisReviewCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisReviewCategoryLengthRule:
    max_length: int

    def check(self, item: AnalysisReview) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisReviewRequiredCodeRule:
    message: str

    def check(self, item: AnalysisReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisReviewValidator:
    """Runs every rule of a analysis review."""

    rules: list[AnalysisReviewRule]

    def validate(self, item: AnalysisReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_review_validator() -> AnalysisReviewValidator:
    return AnalysisReviewValidator(
        rules=[AnalysisReviewCodePrefixRule(prefix="ACM"), AnalysisReviewTitleLengthRule(max_length=32), AnalysisReviewRequiredCategoryRule(message="analysis review needs an entry"), AnalysisReviewCodeLengthRule(max_length=32), AnalysisReviewCategoryLengthRule(max_length=255), AnalysisReviewRequiredCodeRule(message="analysis review needs a value")],
    )


class AnalysisReviewStore(Protocol):
    """Keeps analysis reviews by code."""

    def find(self, code: str) -> AnalysisReview | None: ...

    def save(self, item: AnalysisReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisReview]: ...


@dataclass
class MemoryAnalysisReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisReview]
    order: list[str]

    def find(self, code: str) -> AnalysisReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisReview) -> None:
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

    def list(self) -> list[AnalysisReview]:
        out: list[AnalysisReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_review_store() -> AnalysisReviewStore:
    return MemoryAnalysisReviewStore(items={}, order=[])


@dataclass
class CachedAnalysisReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisReviewStore
    entries: dict[str, AnalysisReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisReview]:
        return self.inner.list()


def new_cached_analysis_review_store(
    inner: MemoryAnalysisReviewStore,
    ttl: int,
    clock: Clock,
) -> AnalysisReviewStore:
    return CachedAnalysisReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisReviewQuery:
    """Selects analysis reviews. Empty fields match all."""

    category: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisReview) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisReview]) -> list[AnalysisReview]:
        matched: list[AnalysisReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_reviews(store: AnalysisReviewStore, query: AnalysisReviewQuery) -> list[AnalysisReview]:
    return query.apply(store.list())


@dataclass
class AnalysisReviewDesk:
    """Moves analysis reviews through their life cycle and keeps a journal of what it did."""

    store: AnalysisReviewStore
    validator: AnalysisReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis review {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisReviewStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisReviewStatus.RETIRED)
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


def new_analysis_review_desk(store: AnalysisReviewStore, clock: Clock) -> AnalysisReviewDesk:
    return AnalysisReviewDesk(store=store, validator=default_analysis_review_validator(), clock=clock, journal=[])


def classify_analysis_review(score: float) -> str:
    """Names the band a analysis review score falls in."""
    if score < 25.6:
        return "elevated"
    if score < 61.2:
        return "watch"
    if score < 89.7:
        return "high"
    return "minimal"


def analysis_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74778.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74778.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_analysis_review_code(code: str) -> str:
    """Puts a analysis review code in its canonical AR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AR-"):
        return clean
    return f"AR-{clean.replace(' ', '-')}"


def analysis_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
