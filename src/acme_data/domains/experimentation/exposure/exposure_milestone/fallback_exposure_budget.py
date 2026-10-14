"""Fallback exposure budgets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackExposureBudgetStatus(StrEnum):
    """Where a fallback exposure budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackExposureBudget:
    """One fallback exposure budget, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    timezone: str
    attributes: dict[str, str]
    retries: int
    minimum: float
    created_at: int
    accuracy: float
    tags: list[str]
    summary: str
    status: FallbackExposureBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExposureBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackExposureBudgetStatus) -> bool:
        match self.status:
            case FallbackExposureBudgetStatus.PLANNED:
                match next_:
                    case FallbackExposureBudgetStatus.IN_PROGRESS | FallbackExposureBudgetStatus.COMPLETED:
                        return True
                return False
            case FallbackExposureBudgetStatus.SCHEDULED:
                match next_:
                    case FallbackExposureBudgetStatus.COMPLETED | FallbackExposureBudgetStatus.CANCELLED:
                        return True
                return False
            case FallbackExposureBudgetStatus.IN_PROGRESS:
                return next_ == FallbackExposureBudgetStatus.CANCELLED
            case FallbackExposureBudgetStatus.COMPLETED:
                match next_:
                    case FallbackExposureBudgetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackExposureBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback exposure budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(self.accuracy * float(self.retries), 2)

    def copy(self) -> FallbackExposureBudget:
        return FallbackExposureBudget(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            timezone=self.timezone,
            attributes=self.attributes,
            retries=self.retries,
            minimum=self.minimum,
            created_at=self.created_at,
            accuracy=self.accuracy,
            tags=self.tags,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_exposure_budget(code: str, title: str) -> FallbackExposureBudget:
    """Starts a fallback exposure budget in status planned."""
    return FallbackExposureBudget(
        code=code,
        title=title,
        watermark=0,
        timezone="",
        attributes={},
        retries=0,
        minimum=0.0,
        created_at=0,
        accuracy=0.0,
        tags=[],
        summary="",
        status=FallbackExposureBudgetStatus.PLANNED,
    )


class FallbackExposureBudgetRule(Protocol):
    """A rule a fallback exposure budget must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExposureBudget) -> list[str]: ...


@dataclass
class FallbackExposureBudgetCodeLengthRule:
    max_length: int

    def check(self, item: FallbackExposureBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExposureBudgetRequiredTimezoneRule:
    message: str

    def check(self, item: FallbackExposureBudget) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExposureBudgetTimezoneLengthRule:
    max_length: int

    def check(self, item: FallbackExposureBudget) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExposureBudgetRequiredTitleRule:
    message: str

    def check(self, item: FallbackExposureBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExposureBudgetAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: FallbackExposureBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is inconsistent"]
        return []


@dataclass
class FallbackExposureBudgetValidator:
    """Runs every rule of a fallback exposure budget."""

    rules: list[FallbackExposureBudgetRule]

    def validate(self, item: FallbackExposureBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackExposureBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExposureBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_exposure_budget_validator() -> FallbackExposureBudgetValidator:
    return FallbackExposureBudgetValidator(
        rules=[FallbackExposureBudgetCodeLengthRule(max_length=80), FallbackExposureBudgetRequiredTimezoneRule(message="fallback exposure budget needs this field"), FallbackExposureBudgetTimezoneLengthRule(max_length=120), FallbackExposureBudgetRequiredTitleRule(message="fallback exposure budget needs a value"), FallbackExposureBudgetAllowedSummaryRule(allowed=["rolling", "default"])],
    )


class FallbackExposureBudgetStore(Protocol):
    """Keeps fallback exposure budgets by code."""

    def find(self, code: str) -> FallbackExposureBudget | None: ...

    def save(self, item: FallbackExposureBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExposureBudget]: ...


@dataclass
class MemoryFallbackExposureBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExposureBudget]
    order: list[str]

    def find(self, code: str) -> FallbackExposureBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExposureBudget) -> None:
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

    def list(self) -> list[FallbackExposureBudget]:
        out: list[FallbackExposureBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_exposure_budget_store() -> FallbackExposureBudgetStore:
    return MemoryFallbackExposureBudgetStore(items={}, order=[])


@dataclass
class CachedFallbackExposureBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExposureBudgetStore
    entries: dict[str, FallbackExposureBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExposureBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExposureBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExposureBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExposureBudget]:
        return self.inner.list()


def new_cached_fallback_exposure_budget_store(
    inner: MemoryFallbackExposureBudgetStore,
    ttl: int,
    clock: Clock,
) -> FallbackExposureBudgetStore:
    return CachedFallbackExposureBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExposureBudgetQuery:
    """Selects fallback exposure budgets. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExposureBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExposureBudget]) -> list[FallbackExposureBudget]:
        matched: list[FallbackExposureBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_exposure_budgets(
    store: FallbackExposureBudgetStore,
    query: FallbackExposureBudgetQuery,
) -> list[FallbackExposureBudget]:
    return query.apply(store.list())


@dataclass
class FallbackExposureBudgetView:
    """How screens and exports show a fallback exposure budget."""

    code: str
    title_text: str
    watermark: str
    timezone: str
    retries_text: str
    minimum: str
    created_at_text: str
    accuracy_text: str
    summary: str
    status_label: str


def to_fallback_exposure_budget_view(item: FallbackExposureBudget) -> FallbackExposureBudgetView:
    return FallbackExposureBudgetView(
        code=item.code,
        title_text=item.title,
        watermark=str(item.watermark),
        timezone=item.timezone,
        retries_text=str(item.retries),
        minimum=format(item.minimum, ".2f"),
        created_at_text=str(item.created_at),
        accuracy_text=format(item.accuracy, ".2f"),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_exposure_budget_views(items: list[FallbackExposureBudget]) -> list[FallbackExposureBudgetView]:
    views: list[FallbackExposureBudgetView] = []
    for item in items:
        views.append(to_fallback_exposure_budget_view(item))
    return views


def sum_fallback_exposure_budget_view(view: FallbackExposureBudgetView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_retries = int(view.retries_text)
    parsed_minimum = float(view.minimum)
    return float(parsed_watermark) + float(parsed_retries) + parsed_minimum


@dataclass
class FallbackExposureBudgetReport:
    """Totals of fallback exposure budgets by title."""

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


def build_fallback_exposure_budget_report(
    title: str,
    items: list[FallbackExposureBudget],
    clock: Clock,
) -> FallbackExposureBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackExposureBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackExposureBudgetManager:
    """Moves fallback exposure budgets through their life cycle and keeps a journal of what it did."""

    store: FallbackExposureBudgetStore
    validator: FallbackExposureBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback exposure budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackExposureBudgetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback exposure budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackExposureBudgetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_exposure_budget_manager(
    store: FallbackExposureBudgetStore,
    clock: Clock,
) -> FallbackExposureBudgetManager:
    return FallbackExposureBudgetManager(
        store=store,
        validator=default_fallback_exposure_budget_validator(),
        clock=clock,
        journal=[],
    )


def classify_fallback_exposure_budget(score: float) -> str:
    """Names the band a fallback exposure budget score falls in."""
    if score < 12.9:
        return "high"
    if score < 22.7:
        return "low"
    if score < 52.3:
        return "ok"
    return "critical"


def merge_fallback_exposure_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_exposure_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91453.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91453.0:
            break
        spent += amount
        accepted += 1
    return accepted
