"""Default dimension reviews: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultDimensionReviewStatus(StrEnum):
    """Where a default dimension review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultDimensionReview:
    """The record of a default dimension review and its current status."""

    code: str
    title: str
    country: str
    window_days: int
    name: str
    status: DefaultDimensionReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDimensionReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultDimensionReviewStatus) -> bool:
        match self.status:
            case DefaultDimensionReviewStatus.OPEN:
                match next_:
                    case DefaultDimensionReviewStatus.ARCHIVED:
                        return True
                return False
            case DefaultDimensionReviewStatus.IN_REVIEW:
                return next_ == DefaultDimensionReviewStatus.REOPENED
            case DefaultDimensionReviewStatus.RESOLVED:
                return next_ == DefaultDimensionReviewStatus.REOPENED or next_ == DefaultDimensionReviewStatus.ARCHIVED
            case DefaultDimensionReviewStatus.REOPENED:
                match next_:
                    case DefaultDimensionReviewStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDimensionReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dimension review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> DefaultDimensionReview:
        return DefaultDimensionReview(
            code=self.code,
            title=self.title,
            country=self.country,
            window_days=self.window_days,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_dimension_review(code: str, title: str) -> DefaultDimensionReview:
    """Starts a default dimension review in status open."""
    return DefaultDimensionReview(
        code=code,
        title=title,
        country="",
        window_days=0,
        name="",
        status=DefaultDimensionReviewStatus.OPEN,
    )


class DefaultDimensionReviewRule(Protocol):
    """A rule a default dimension review must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDimensionReview) -> list[str]: ...


@dataclass
class DefaultDimensionReviewWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultDimensionReview) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DefaultDimensionReviewCodePrefixRule:
    prefix: str

    def check(self, item: DefaultDimensionReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultDimensionReviewCodeLengthRule:
    max_length: int

    def check(self, item: DefaultDimensionReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDimensionReviewCountryLengthRule:
    max_length: int

    def check(self, item: DefaultDimensionReview) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDimensionReviewRequiredTitleRule:
    message: str

    def check(self, item: DefaultDimensionReview) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDimensionReviewValidator:
    """Runs every rule of a default dimension review."""

    rules: list[DefaultDimensionReviewRule]

    def validate(self, item: DefaultDimensionReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDimensionReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDimensionReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dimension_review_validator() -> DefaultDimensionReviewValidator:
    return DefaultDimensionReviewValidator(
        rules=[DefaultDimensionReviewWindowDaysRangeRule(min=64, max=1000), DefaultDimensionReviewCodePrefixRule(prefix="Q"), DefaultDimensionReviewCodeLengthRule(max_length=1000), DefaultDimensionReviewCountryLengthRule(max_length=3600), DefaultDimensionReviewRequiredTitleRule(message="default dimension review needs an entry")],
    )


class DefaultDimensionReviewStore(Protocol):
    """Keeps default dimension reviews by code."""

    def find(self, code: str) -> DefaultDimensionReview | None: ...

    def save(self, item: DefaultDimensionReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDimensionReview]: ...


@dataclass
class MemoryDefaultDimensionReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDimensionReview]
    order: list[str]

    def find(self, code: str) -> DefaultDimensionReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDimensionReview) -> None:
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

    def list(self) -> list[DefaultDimensionReview]:
        out: list[DefaultDimensionReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_dimension_review_store() -> DefaultDimensionReviewStore:
    return MemoryDefaultDimensionReviewStore(items={}, order=[])


@dataclass
class CachedDefaultDimensionReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDimensionReviewStore
    entries: dict[str, DefaultDimensionReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDimensionReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDimensionReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDimensionReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDimensionReview]:
        return self.inner.list()


def new_cached_default_dimension_review_store(
    inner: MemoryDefaultDimensionReviewStore,
    ttl: int,
    clock: Clock,
) -> DefaultDimensionReviewStore:
    return CachedDefaultDimensionReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDimensionReviewQuery:
    """Selects default dimension reviews. Empty fields match all."""

    country: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDimensionReview) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDimensionReview]) -> list[DefaultDimensionReview]:
        matched: list[DefaultDimensionReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_dimension_reviews(
    store: DefaultDimensionReviewStore,
    query: DefaultDimensionReviewQuery,
) -> list[DefaultDimensionReview]:
    return query.apply(store.list())


@dataclass
class DefaultDimensionReviewView:
    """How screens and exports show a default dimension review."""

    code_text: str
    title: str
    country: str
    window_days: str
    name: str
    status_label: str


def to_default_dimension_review_view(item: DefaultDimensionReview) -> DefaultDimensionReviewView:
    return DefaultDimensionReviewView(
        code_text=item.code,
        title=item.title,
        country=item.country,
        window_days=str(item.window_days),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_default_dimension_review_views(items: list[DefaultDimensionReview]) -> list[DefaultDimensionReviewView]:
    views: list[DefaultDimensionReviewView] = []
    for item in items:
        views.append(to_default_dimension_review_view(item))
    return views


def sum_default_dimension_review_view(view: DefaultDimensionReviewView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class DefaultDimensionReviewReport:
    """Totals of default dimension reviews by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_default_dimension_review_report(
    title: str,
    items: list[DefaultDimensionReview],
    clock: Clock,
) -> DefaultDimensionReviewReport:
    groups: dict[str, list[DefaultDimensionReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultDimensionReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultDimensionReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultDimensionReviewCoordinator:
    """Moves default dimension reviews through their life cycle and keeps a journal of what it did."""

    store: DefaultDimensionReviewStore
    validator: DefaultDimensionReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dimension review {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDimensionReviewStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dimension review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDimensionReviewStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_default_dimension_review_coordinator(
    store: DefaultDimensionReviewStore,
    clock: Clock,
) -> DefaultDimensionReviewCoordinator:
    return DefaultDimensionReviewCoordinator(
        store=store,
        validator=default_default_dimension_review_validator(),
        clock=clock,
        journal=[],
    )


def classify_default_dimension_review(score: float) -> str:
    """Names the band a default dimension review score falls in."""
    if score < 28.8:
        return "low"
    if score < 58.8:
        return "minimal"
    return "watch"


def normalize_default_dimension_review_code(code: str) -> str:
    """Puts a default dimension review code in its canonical DDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DDR-"):
        return clean
    return f"DDR-{clean.replace(' ', '-')}"


def merge_default_dimension_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
