"""Experiment reviews: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExperimentReviewStatus(StrEnum):
    """Where a experiment review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExperimentReview:
    """A experiment review as the experiment team keeps it."""

    code: str
    name: str
    batch_size: int
    category: str
    label: str
    contact_email: str
    source: str
    floor_value: float
    status: ExperimentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentReviewStatus) -> bool:
        match self.status:
            case ExperimentReviewStatus.REQUESTED:
                return next_ == ExperimentReviewStatus.GRANTED or next_ == ExperimentReviewStatus.EXPIRED
            case ExperimentReviewStatus.GRANTED:
                match next_:
                    case ExperimentReviewStatus.REVOKED:
                        return True
                return False
            case ExperimentReviewStatus.REVOKED:
                match next_:
                    case ExperimentReviewStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'experiment review'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.batch_size) + self.floor_value, 2)

    def copy(self) -> ExperimentReview:
        return ExperimentReview(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            category=self.category,
            label=self.label,
            contact_email=self.contact_email,
            source=self.source,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_experiment_review(code: str, name: str) -> ExperimentReview:
    """Starts a experiment review in status requested."""
    return ExperimentReview(
        code=code,
        name=name,
        batch_size=0,
        category="",
        label="",
        contact_email="",
        source="",
        floor_value=0.0,
        status=ExperimentReviewStatus.REQUESTED,
    )


class ExperimentReviewRule(Protocol):
    """A rule a experiment review must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentReview) -> list[str]: ...


@dataclass
class ExperimentReviewLabelLengthRule:
    max_length: int

    def check(self, item: ExperimentReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentReviewRequiredCategoryRule:
    message: str

    def check(self, item: ExperimentReview) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentReviewNameLengthRule:
    max_length: int

    def check(self, item: ExperimentReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentReviewValidator:
    """Runs every rule of a experiment review."""

    rules: list[ExperimentReviewRule]

    def validate(self, item: ExperimentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_review_validator() -> ExperimentReviewValidator:
    return ExperimentReviewValidator(
        rules=[ExperimentReviewLabelLengthRule(max_length=64), ExperimentReviewRequiredCategoryRule(message="experiment review needs a value"), ExperimentReviewNameLengthRule(max_length=1000)],
    )


class ExperimentReviewStore(Protocol):
    """Keeps experiment reviews by code."""

    def find(self, code: str) -> ExperimentReview | None: ...

    def save(self, item: ExperimentReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentReview]: ...


@dataclass
class MemoryExperimentReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentReview]
    order: list[str]

    def find(self, code: str) -> ExperimentReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentReview) -> None:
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

    def list(self) -> list[ExperimentReview]:
        out: list[ExperimentReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_review_store() -> ExperimentReviewStore:
    return MemoryExperimentReviewStore(items={}, order=[])


@dataclass
class CachedExperimentReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentReviewStore
    entries: dict[str, ExperimentReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentReview]:
        return self.inner.list()


def new_cached_experiment_review_store(
    inner: MemoryExperimentReviewStore,
    ttl: int,
    clock: Clock,
) -> ExperimentReviewStore:
    return CachedExperimentReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentReviewQuery:
    """Selects experiment reviews. Empty fields match all."""

    category: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentReview) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentReview]) -> list[ExperimentReview]:
        matched: list[ExperimentReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_reviews(store: ExperimentReviewStore, query: ExperimentReviewQuery) -> list[ExperimentReview]:
    return query.apply(store.list())


@dataclass
class ExperimentReviewView:
    """How screens and exports show a experiment review."""

    code_text: str
    name: str
    batch_size_text: str
    category_text: str
    label_text: str
    contact_email: str
    source: str
    floor_value: str
    status_label: str


def to_experiment_review_view(item: ExperimentReview) -> ExperimentReviewView:
    return ExperimentReviewView(
        code_text=item.code,
        name=item.name,
        batch_size_text=str(item.batch_size),
        category_text=item.category,
        label_text=truncate(item.label, 40),
        contact_email=item.contact_email,
        source=truncate(item.source, 40),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_review_views(items: list[ExperimentReview]) -> list[ExperimentReviewView]:
    views: list[ExperimentReviewView] = []
    for item in items:
        views.append(to_experiment_review_view(item))
    return views


def sum_experiment_review_view(view: ExperimentReviewView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_batch_size) + parsed_floor_value


@dataclass
class ExperimentReviewDesk:
    """Moves experiment reviews through their life cycle and keeps a journal of what it did."""

    store: ExperimentReviewStore
    validator: ExperimentReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment review {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentReviewStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentReviewStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_experiment_review_desk(store: ExperimentReviewStore, clock: Clock) -> ExperimentReviewDesk:
    return ExperimentReviewDesk(
        store=store,
        validator=default_experiment_review_validator(),
        clock=clock,
        journal=[],
    )


def experiment_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23603.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23603.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_experiment_review(score: float) -> str:
    """Names the band a experiment review score falls in."""
    if score < 31.2:
        return "critical"
    if score < 49.8:
        return "minimal"
    return "ok"


def probe_experiment_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def experiment_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
