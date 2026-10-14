"""Notebook reviews: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class NotebookReviewStatus(StrEnum):
    """Where a notebook review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class NotebookReview:
    """The record of a notebook review and its current status."""

    code: str
    title: str
    checksum: str
    minimum: float
    quantity: int
    status: NotebookReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: NotebookReviewStatus) -> bool:
        match self.status:
            case NotebookReviewStatus.PLANNED:
                match next_:
                    case NotebookReviewStatus.SCHEDULED | NotebookReviewStatus.IN_PROGRESS:
                        return True
                return False
            case NotebookReviewStatus.SCHEDULED:
                return next_ == NotebookReviewStatus.COMPLETED or next_ == NotebookReviewStatus.CANCELLED
            case NotebookReviewStatus.IN_PROGRESS:
                match next_:
                    case NotebookReviewStatus.CANCELLED:
                        return True
                return False
            case NotebookReviewStatus.COMPLETED:
                match next_:
                    case NotebookReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(float(self.quantity) + self.minimum, 2)

    def copy(self) -> NotebookReview:
        return NotebookReview(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            minimum=self.minimum,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_review(code: str, title: str) -> NotebookReview:
    """Starts a notebook review in status planned."""
    return NotebookReview(
        code=code,
        title=title,
        checksum="",
        minimum=0.0,
        quantity=0,
        status=NotebookReviewStatus.PLANNED,
    )


class NotebookReviewRule(Protocol):
    """A rule a notebook review must pass. Check returns its problems, or none."""

    def check(self, item: NotebookReview) -> list[str]: ...


@dataclass
class NotebookReviewRequiredChecksumRule:
    message: str

    def check(self, item: NotebookReview) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookReviewQuantityRangeRule:
    min: int
    max: int

    def check(self, item: NotebookReview) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookReviewRequiredCodeRule:
    message: str

    def check(self, item: NotebookReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookReviewChecksumLengthRule:
    max_length: int

    def check(self, item: NotebookReview) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookReviewTitleLengthRule:
    max_length: int

    def check(self, item: NotebookReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookReviewValidator:
    """Runs every rule of a notebook review."""

    rules: list[NotebookReviewRule]

    def validate(self, item: NotebookReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_review_validator() -> NotebookReviewValidator:
    return NotebookReviewValidator(
        rules=[NotebookReviewRequiredChecksumRule(message="notebook review needs an entry"), NotebookReviewQuantityRangeRule(min=64, max=120), NotebookReviewRequiredCodeRule(message="notebook review needs an entry"), NotebookReviewChecksumLengthRule(max_length=255), NotebookReviewTitleLengthRule(max_length=16)],
    )


class NotebookReviewStore(Protocol):
    """Keeps notebook reviews by code."""

    def find(self, code: str) -> NotebookReview | None: ...

    def save(self, item: NotebookReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookReview]: ...


@dataclass
class MemoryNotebookReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookReview]
    order: list[str]

    def find(self, code: str) -> NotebookReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookReview) -> None:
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

    def list(self) -> list[NotebookReview]:
        out: list[NotebookReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_review_store() -> NotebookReviewStore:
    return MemoryNotebookReviewStore(items={}, order=[])


@dataclass
class CachedNotebookReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookReviewStore
    entries: dict[str, NotebookReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookReview]:
        return self.inner.list()


def new_cached_notebook_review_store(
    inner: MemoryNotebookReviewStore,
    ttl: int,
    clock: Clock,
) -> NotebookReviewStore:
    return CachedNotebookReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookReviewQuery:
    """Selects notebook reviews. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookReview]) -> list[NotebookReview]:
        matched: list[NotebookReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_reviews(store: NotebookReviewStore, query: NotebookReviewQuery) -> list[NotebookReview]:
    return query.apply(store.list())


@dataclass
class NotebookReviewView:
    """How screens and exports show a notebook review."""

    code: str
    title: str
    checksum_text: str
    minimum: str
    quantity: str
    status_label: str


def to_notebook_review_view(item: NotebookReview) -> NotebookReviewView:
    return NotebookReviewView(
        code=item.code,
        title=truncate(item.title, 40),
        checksum_text=item.checksum,
        minimum=format(item.minimum, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_review_views(items: list[NotebookReview]) -> list[NotebookReviewView]:
    views: list[NotebookReviewView] = []
    for item in items:
        views.append(to_notebook_review_view(item))
    return views


def sum_notebook_review_view(view: NotebookReviewView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_quantity = int(view.quantity)
    return parsed_minimum + float(parsed_quantity)


@dataclass
class NotebookReviewReport:
    """Totals of notebook reviews by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_notebook_review_report(title: str, items: list[NotebookReview], clock: Clock) -> NotebookReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return NotebookReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookReviewService:
    """Moves notebook reviews through their life cycle and keeps a journal of what it did."""

    store: NotebookReviewStore
    validator: NotebookReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook review {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_notebook_review_service(store: NotebookReviewStore, clock: Clock) -> NotebookReviewService:
    return NotebookReviewService(
        store=store,
        validator=default_notebook_review_validator(),
        clock=clock,
        journal=[],
    )


def notebook_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_notebook_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_notebook_review_code(code: str) -> str:
    """Puts a notebook review code in its canonical NR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NR-"):
        return clean
    return f"NR-{clean.replace(' ', '-')}"
