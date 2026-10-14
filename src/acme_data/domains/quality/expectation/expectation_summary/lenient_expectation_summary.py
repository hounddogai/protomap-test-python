"""Lenient expectation summaries: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientExpectationSummaryStatus(StrEnum):
    """Where a lenient expectation summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientExpectationSummary:
    """The record of a lenient expectation summary and its current status."""

    code: str
    label: str
    title: str
    null_ratio: float
    notes: str
    revision: int
    active: bool
    attempts: int
    drift: float
    status: LenientExpectationSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExpectationSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientExpectationSummaryStatus) -> bool:
        match self.status:
            case LenientExpectationSummaryStatus.CREATED:
                return next_ == LenientExpectationSummaryStatus.PUBLISHED
            case LenientExpectationSummaryStatus.VALIDATED:
                return next_ == LenientExpectationSummaryStatus.PUBLISHED
            case LenientExpectationSummaryStatus.PUBLISHED:
                match next_:
                    case LenientExpectationSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExpectationSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient expectation summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(self.null_ratio - self.drift, 2)

    def copy(self) -> LenientExpectationSummary:
        return LenientExpectationSummary(
            code=self.code,
            label=self.label,
            title=self.title,
            null_ratio=self.null_ratio,
            notes=self.notes,
            revision=self.revision,
            active=self.active,
            attempts=self.attempts,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_expectation_summary(code: str, label: str) -> LenientExpectationSummary:
    """Starts a lenient expectation summary in status created."""
    return LenientExpectationSummary(
        code=code,
        label=label,
        title="",
        null_ratio=0.0,
        notes="",
        revision=0,
        active=False,
        attempts=0,
        drift=0.0,
        status=LenientExpectationSummaryStatus.CREATED,
    )


class LenientExpectationSummaryRule(Protocol):
    """A rule a lenient expectation summary must pass. Check returns its problems, or none."""

    def check(self, item: LenientExpectationSummary) -> list[str]: ...


@dataclass
class LenientExpectationSummaryRevisionRangeRule:
    min: int
    max: int

    def check(self, item: LenientExpectationSummary) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientExpectationSummaryLabelLengthRule:
    max_length: int

    def check(self, item: LenientExpectationSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExpectationSummaryDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientExpectationSummary) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientExpectationSummaryRequiredTitleRule:
    message: str

    def check(self, item: LenientExpectationSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientExpectationSummaryCodeLengthRule:
    max_length: int

    def check(self, item: LenientExpectationSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExpectationSummaryValidator:
    """Runs every rule of a lenient expectation summary."""

    rules: list[LenientExpectationSummaryRule]

    def validate(self, item: LenientExpectationSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientExpectationSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExpectationSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_expectation_summary_validator() -> LenientExpectationSummaryValidator:
    return LenientExpectationSummaryValidator(
        rules=[LenientExpectationSummaryRevisionRangeRule(min=16, max=3600), LenientExpectationSummaryLabelLengthRule(max_length=86400), LenientExpectationSummaryDriftRangeRule(min=6.9, max=3442.5), LenientExpectationSummaryRequiredTitleRule(message="lenient expectation summary needs this field"), LenientExpectationSummaryCodeLengthRule(max_length=3600)],
    )


class LenientExpectationSummaryStore(Protocol):
    """Keeps lenient expectation summaries by code."""

    def find(self, code: str) -> LenientExpectationSummary | None: ...

    def save(self, item: LenientExpectationSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExpectationSummary]: ...


@dataclass
class MemoryLenientExpectationSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExpectationSummary]
    order: list[str]

    def find(self, code: str) -> LenientExpectationSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExpectationSummary) -> None:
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

    def list(self) -> list[LenientExpectationSummary]:
        out: list[LenientExpectationSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_expectation_summary_store() -> LenientExpectationSummaryStore:
    return MemoryLenientExpectationSummaryStore(items={}, order=[])


@dataclass
class CachedLenientExpectationSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExpectationSummaryStore
    entries: dict[str, LenientExpectationSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExpectationSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExpectationSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExpectationSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExpectationSummary]:
        return self.inner.list()


def new_cached_lenient_expectation_summary_store(
    inner: MemoryLenientExpectationSummaryStore,
    ttl: int,
    clock: Clock,
) -> LenientExpectationSummaryStore:
    return CachedLenientExpectationSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExpectationSummaryQuery:
    """Selects lenient expectation summaries. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExpectationSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExpectationSummary]) -> list[LenientExpectationSummary]:
        matched: list[LenientExpectationSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_expectation_summaries(
    store: LenientExpectationSummaryStore,
    query: LenientExpectationSummaryQuery,
) -> list[LenientExpectationSummary]:
    return query.apply(store.list())


@dataclass
class LenientExpectationSummaryView:
    """How screens and exports show a lenient expectation summary."""

    code_text: str
    label_text: str
    title: str
    null_ratio_text: str
    notes: str
    revision_text: str
    active: str
    attempts: str
    drift_text: str
    status_label: str


def to_lenient_expectation_summary_view(item: LenientExpectationSummary) -> LenientExpectationSummaryView:
    return LenientExpectationSummaryView(
        code_text=item.code,
        label_text=item.label,
        title=truncate(item.title, 120),
        null_ratio_text=format(item.null_ratio, ".2f"),
        notes=item.notes,
        revision_text=str(item.revision),
        active=f"{item.active}",
        attempts=str(item.attempts),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_expectation_summary_views(
    items: list[LenientExpectationSummary],
) -> list[LenientExpectationSummaryView]:
    views: list[LenientExpectationSummaryView] = []
    for item in items:
        views.append(to_lenient_expectation_summary_view(item))
    return views


def sum_lenient_expectation_summary_view(view: LenientExpectationSummaryView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_revision = int(view.revision_text)
    parsed_attempts = int(view.attempts)
    return parsed_null_ratio + float(parsed_revision) + float(parsed_attempts)


@dataclass
class LenientExpectationSummaryReport:
    """Totals of lenient expectation summaries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_expectation_summary_report(
    title: str,
    items: list[LenientExpectationSummary],
    clock: Clock,
) -> LenientExpectationSummaryReport:
    groups: dict[str, list[LenientExpectationSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientExpectationSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return LenientExpectationSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_expectation_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67915.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67915.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_expectation_summary_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def lenient_expectation_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
