"""Fallback schema summaries: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackSchemaSummaryStatus(StrEnum):
    """Where a fallback schema summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackSchemaSummary:
    """A fallback schema summary as the schema team keeps it."""

    code: str
    name: str
    freshness_hours: int
    threshold: float
    batch_size: int
    status: FallbackSchemaSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackSchemaSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackSchemaSummaryStatus) -> bool:
        match self.status:
            case FallbackSchemaSummaryStatus.PLANNED:
                return next_ == FallbackSchemaSummaryStatus.SCHEDULED or next_ == FallbackSchemaSummaryStatus.COMPLETED
            case FallbackSchemaSummaryStatus.SCHEDULED:
                return next_ == FallbackSchemaSummaryStatus.CANCELLED
            case FallbackSchemaSummaryStatus.IN_PROGRESS:
                match next_:
                    case FallbackSchemaSummaryStatus.COMPLETED | FallbackSchemaSummaryStatus.CANCELLED:
                        return True
                return False
            case FallbackSchemaSummaryStatus.COMPLETED:
                return next_ == FallbackSchemaSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: FallbackSchemaSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schema summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback schema summary'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.batch_size) * self.threshold, 2)

    def copy(self) -> FallbackSchemaSummary:
        return FallbackSchemaSummary(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            threshold=self.threshold,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_schema_summary(code: str, name: str) -> FallbackSchemaSummary:
    """Starts a fallback schema summary in status planned."""
    return FallbackSchemaSummary(
        code=code,
        name=name,
        freshness_hours=0,
        threshold=0.0,
        batch_size=0,
        status=FallbackSchemaSummaryStatus.PLANNED,
    )


class FallbackSchemaSummaryRule(Protocol):
    """A rule a fallback schema summary must pass. Check returns its problems, or none."""

    def check(self, item: FallbackSchemaSummary) -> list[str]: ...


@dataclass
class FallbackSchemaSummaryAllowedNameRule:
    allowed: list[str]

    def check(self, item: FallbackSchemaSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class FallbackSchemaSummaryThresholdRangeRule:
    min: float
    max: float

    def check(self, item: FallbackSchemaSummary) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackSchemaSummaryFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: FallbackSchemaSummary) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class FallbackSchemaSummaryValidator:
    """Runs every rule of a fallback schema summary."""

    rules: list[FallbackSchemaSummaryRule]

    def validate(self, item: FallbackSchemaSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackSchemaSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackSchemaSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schema_summary_validator() -> FallbackSchemaSummaryValidator:
    return FallbackSchemaSummaryValidator(
        rules=[FallbackSchemaSummaryAllowedNameRule(allowed=[]), FallbackSchemaSummaryThresholdRangeRule(min=5.8, max=3563.4), FallbackSchemaSummaryFreshnessHoursRangeRule(min=120, max=3600)],
    )


class FallbackSchemaSummaryStore(Protocol):
    """Keeps fallback schema summaries by code."""

    def find(self, code: str) -> FallbackSchemaSummary | None: ...

    def save(self, item: FallbackSchemaSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackSchemaSummary]: ...


@dataclass
class MemoryFallbackSchemaSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackSchemaSummary]
    order: list[str]

    def find(self, code: str) -> FallbackSchemaSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackSchemaSummary) -> None:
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

    def list(self) -> list[FallbackSchemaSummary]:
        out: list[FallbackSchemaSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_schema_summary_store() -> FallbackSchemaSummaryStore:
    return MemoryFallbackSchemaSummaryStore(items={}, order=[])


@dataclass
class CachedFallbackSchemaSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackSchemaSummaryStore
    entries: dict[str, FallbackSchemaSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackSchemaSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackSchemaSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackSchemaSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackSchemaSummary]:
        return self.inner.list()


def new_cached_fallback_schema_summary_store(
    inner: MemoryFallbackSchemaSummaryStore,
    ttl: int,
    clock: Clock,
) -> FallbackSchemaSummaryStore:
    return CachedFallbackSchemaSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackSchemaSummaryQuery:
    """Selects fallback schema summaries. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackSchemaSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackSchemaSummary]) -> list[FallbackSchemaSummary]:
        matched: list[FallbackSchemaSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_schema_summaries(
    store: FallbackSchemaSummaryStore,
    query: FallbackSchemaSummaryQuery,
) -> list[FallbackSchemaSummary]:
    return query.apply(store.list())


@dataclass
class FallbackSchemaSummaryView:
    """How screens and exports show a fallback schema summary."""

    code_text: str
    name: str
    freshness_hours_text: str
    threshold: str
    batch_size_text: str
    status_label: str


def to_fallback_schema_summary_view(item: FallbackSchemaSummary) -> FallbackSchemaSummaryView:
    return FallbackSchemaSummaryView(
        code_text=item.code,
        name=item.name,
        freshness_hours_text=str(item.freshness_hours),
        threshold=format(item.threshold, ".2f"),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_schema_summary_views(items: list[FallbackSchemaSummary]) -> list[FallbackSchemaSummaryView]:
    views: list[FallbackSchemaSummaryView] = []
    for item in items:
        views.append(to_fallback_schema_summary_view(item))
    return views


def sum_fallback_schema_summary_view(view: FallbackSchemaSummaryView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_threshold = float(view.threshold)
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_freshness_hours) + parsed_threshold + float(parsed_batch_size)


@dataclass
class FallbackSchemaSummaryReport:
    """Totals of fallback schema summaries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_fallback_schema_summary_report(
    title: str,
    items: list[FallbackSchemaSummary],
    clock: Clock,
) -> FallbackSchemaSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackSchemaSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackSchemaSummaryWorkflow:
    """Moves fallback schema summaries through their life cycle and keeps a journal of what it did."""

    store: FallbackSchemaSummaryStore
    validator: FallbackSchemaSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackSchemaSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackSchemaSummaryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_fallback_schema_summary_workflow(
    store: FallbackSchemaSummaryStore,
    clock: Clock,
) -> FallbackSchemaSummaryWorkflow:
    return FallbackSchemaSummaryWorkflow(
        store=store,
        validator=default_fallback_schema_summary_validator(),
        clock=clock,
        journal=[],
    )


def fallback_schema_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def fallback_schema_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def fallback_schema_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54072.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54072.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_schema_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
