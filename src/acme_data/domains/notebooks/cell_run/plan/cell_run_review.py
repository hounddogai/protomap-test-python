"""Cell run reviews: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class CellRunReviewStatus(StrEnum):
    """Where a cell run review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CellRunReview:
    """A cell run review. Its code is unique within a tenant."""

    code: str
    name: str
    maximum: float
    label: str
    sample_rate: float
    status: CellRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CellRunReviewStatus) -> bool:
        match self.status:
            case CellRunReviewStatus.PLANNED:
                return next_ == CellRunReviewStatus.IN_PROGRESS or next_ == CellRunReviewStatus.COMPLETED
            case CellRunReviewStatus.SCHEDULED:
                match next_:
                    case CellRunReviewStatus.IN_PROGRESS:
                        return True
                return False
            case CellRunReviewStatus.IN_PROGRESS:
                match next_:
                    case CellRunReviewStatus.COMPLETED | CellRunReviewStatus.CANCELLED:
                        return True
                return False
            case CellRunReviewStatus.COMPLETED:
                match next_:
                    case CellRunReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_load(self) -> float:
        return round(self.sample_rate + self.maximum, 2)

    def copy(self) -> CellRunReview:
        return CellRunReview(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            label=self.label,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_review(code: str, name: str) -> CellRunReview:
    """Starts a cell run review in status planned."""
    return CellRunReview(
        code=code,
        name=name,
        maximum=0.0,
        label="",
        sample_rate=0.0,
        status=CellRunReviewStatus.PLANNED,
    )


class CellRunReviewRule(Protocol):
    """A rule a cell run review must pass. Check returns its problems, or none."""

    def check(self, item: CellRunReview) -> list[str]: ...


@dataclass
class CellRunReviewCodeLengthRule:
    max_length: int

    def check(self, item: CellRunReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CellRunReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class CellRunReviewCodePrefixRule:
    prefix: str

    def check(self, item: CellRunReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunReviewValidator:
    """Runs every rule of a cell run review."""

    rules: list[CellRunReviewRule]

    def validate(self, item: CellRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_review_validator() -> CellRunReviewValidator:
    return CellRunReviewValidator(
        rules=[CellRunReviewCodeLengthRule(max_length=86400), CellRunReviewAllowedCodeRule(allowed=[]), CellRunReviewCodePrefixRule(prefix="Q")],
    )


class CellRunReviewStore(Protocol):
    """Keeps cell run reviews by code."""

    def find(self, code: str) -> CellRunReview | None: ...

    def save(self, item: CellRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunReview]: ...


@dataclass
class MemoryCellRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunReview]
    order: list[str]

    def find(self, code: str) -> CellRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunReview) -> None:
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

    def list(self) -> list[CellRunReview]:
        out: list[CellRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_review_store() -> CellRunReviewStore:
    return MemoryCellRunReviewStore(items={}, order=[])


@dataclass
class CachedCellRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunReviewStore
    entries: dict[str, CellRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunReview]:
        return self.inner.list()


def new_cached_cell_run_review_store(inner: MemoryCellRunReviewStore, ttl: int, clock: Clock) -> CellRunReviewStore:
    return CachedCellRunReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunReviewQuery:
    """Selects cell run reviews. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunReview]) -> list[CellRunReview]:
        matched: list[CellRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_reviews(store: CellRunReviewStore, query: CellRunReviewQuery) -> list[CellRunReview]:
    return query.apply(store.list())


@dataclass
class CellRunReviewView:
    """How screens and exports show a cell run review."""

    code_text: str
    name: str
    maximum: str
    label: str
    sample_rate: str
    status_label: str


def to_cell_run_review_view(item: CellRunReview) -> CellRunReviewView:
    return CellRunReviewView(
        code_text=truncate(item.code, 80),
        name=item.name,
        maximum=format(item.maximum, ".2f"),
        label=truncate(item.label, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_review_views(items: list[CellRunReview]) -> list[CellRunReviewView]:
    views: list[CellRunReviewView] = []
    for item in items:
        views.append(to_cell_run_review_view(item))
    return views


def sum_cell_run_review_view(view: CellRunReviewView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_maximum + parsed_sample_rate


def normalize_cell_run_review_code(code: str) -> str:
    """Puts a cell run review code in its canonical CRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRR-"):
        return clean
    return f"CRR-{clean.replace(' ', '-')}"


def cell_run_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_cell_run_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
