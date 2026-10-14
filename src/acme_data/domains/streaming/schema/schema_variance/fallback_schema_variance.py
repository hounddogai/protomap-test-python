"""Fallback schema variances: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackSchemaVarianceStatus(StrEnum):
    """Where a fallback schema variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackSchemaVariance:
    """A fallback schema variance. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    segment: str
    archived: bool
    status: FallbackSchemaVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackSchemaVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackSchemaVarianceStatus) -> bool:
        match self.status:
            case FallbackSchemaVarianceStatus.OPEN:
                return next_ == FallbackSchemaVarianceStatus.IN_REVIEW
            case FallbackSchemaVarianceStatus.IN_REVIEW:
                return next_ == FallbackSchemaVarianceStatus.RESOLVED
            case FallbackSchemaVarianceStatus.RESOLVED:
                match next_:
                    case FallbackSchemaVarianceStatus.ARCHIVED:
                        return True
                return False
            case FallbackSchemaVarianceStatus.REOPENED:
                return next_ == FallbackSchemaVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackSchemaVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schema variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> FallbackSchemaVariance:
        return FallbackSchemaVariance(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            segment=self.segment,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_schema_variance(code: str, title: str) -> FallbackSchemaVariance:
    """Starts a fallback schema variance in status open."""
    return FallbackSchemaVariance(
        code=code,
        title=title,
        null_ratio=0.0,
        segment="",
        archived=False,
        status=FallbackSchemaVarianceStatus.OPEN,
    )


class FallbackSchemaVarianceRule(Protocol):
    """A rule a fallback schema variance must pass. Check returns its problems, or none."""

    def check(self, item: FallbackSchemaVariance) -> list[str]: ...


@dataclass
class FallbackSchemaVarianceNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: FallbackSchemaVariance) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackSchemaVarianceRequiredCodeRule:
    message: str

    def check(self, item: FallbackSchemaVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackSchemaVarianceTitleLengthRule:
    max_length: int

    def check(self, item: FallbackSchemaVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSchemaVarianceRequiredTitleRule:
    message: str

    def check(self, item: FallbackSchemaVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackSchemaVarianceValidator:
    """Runs every rule of a fallback schema variance."""

    rules: list[FallbackSchemaVarianceRule]

    def validate(self, item: FallbackSchemaVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackSchemaVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackSchemaVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schema_variance_validator() -> FallbackSchemaVarianceValidator:
    return FallbackSchemaVarianceValidator(
        rules=[FallbackSchemaVarianceNullRatioRangeRule(min=5.4, max=2963.7), FallbackSchemaVarianceRequiredCodeRule(message="fallback schema variance needs this field"), FallbackSchemaVarianceTitleLengthRule(max_length=80), FallbackSchemaVarianceRequiredTitleRule(message="fallback schema variance needs an entry")],
    )


class FallbackSchemaVarianceStore(Protocol):
    """Keeps fallback schema variances by code."""

    def find(self, code: str) -> FallbackSchemaVariance | None: ...

    def save(self, item: FallbackSchemaVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackSchemaVariance]: ...


@dataclass
class MemoryFallbackSchemaVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackSchemaVariance]
    order: list[str]

    def find(self, code: str) -> FallbackSchemaVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackSchemaVariance) -> None:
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

    def list(self) -> list[FallbackSchemaVariance]:
        out: list[FallbackSchemaVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_schema_variance_store() -> FallbackSchemaVarianceStore:
    return MemoryFallbackSchemaVarianceStore(items={}, order=[])


@dataclass
class CachedFallbackSchemaVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackSchemaVarianceStore
    entries: dict[str, FallbackSchemaVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackSchemaVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackSchemaVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackSchemaVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackSchemaVariance]:
        return self.inner.list()


def new_cached_fallback_schema_variance_store(
    inner: MemoryFallbackSchemaVarianceStore,
    ttl: int,
    clock: Clock,
) -> FallbackSchemaVarianceStore:
    return CachedFallbackSchemaVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackSchemaVarianceQuery:
    """Selects fallback schema variances. Empty fields match all."""

    segment: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackSchemaVariance) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackSchemaVariance]) -> list[FallbackSchemaVariance]:
        matched: list[FallbackSchemaVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_schema_variances(
    store: FallbackSchemaVarianceStore,
    query: FallbackSchemaVarianceQuery,
) -> list[FallbackSchemaVariance]:
    return query.apply(store.list())


class FallbackSchemaVarianceFactor(Protocol):
    """One step of the fallback schema variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackSchemaVariance, value: float) -> float: ...


@dataclass
class MinimumFallbackSchemaVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackSchemaVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentFallbackSchemaVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackSchemaVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackSchemaVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackSchemaVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackSchemaVarianceEngine:
    """Runs the fallback schema variance steps in order and keeps a trace of each."""

    steps: list[FallbackSchemaVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackSchemaVariance) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackSchemaVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_schema_variance_engine() -> FallbackSchemaVarianceEngine:
    return FallbackSchemaVarianceEngine(
        steps=[MinimumFallbackSchemaVarianceAdjuster(minimum=41.6), PercentFallbackSchemaVarianceAdjuster(percent=22.4), CapFallbackSchemaVarianceAdjuster(cap=5611.0)],
        trace=[],
        floor=0.9,
        ceiling=41481.4,
    )


@dataclass
class FallbackSchemaVarianceView:
    """How screens and exports show a fallback schema variance."""

    code: str
    title_text: str
    null_ratio_text: str
    segment: str
    archived: str
    status_label: str


def to_fallback_schema_variance_view(item: FallbackSchemaVariance) -> FallbackSchemaVarianceView:
    return FallbackSchemaVarianceView(
        code=item.code,
        title_text=item.title,
        null_ratio_text=format(item.null_ratio, ".2f"),
        segment=item.segment,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_fallback_schema_variance_views(items: list[FallbackSchemaVariance]) -> list[FallbackSchemaVarianceView]:
    views: list[FallbackSchemaVarianceView] = []
    for item in items:
        views.append(to_fallback_schema_variance_view(item))
    return views


def sum_fallback_schema_variance_view(view: FallbackSchemaVarianceView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_null_ratio


@dataclass
class FallbackSchemaVarianceReport:
    """Totals of fallback schema variances by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_fallback_schema_variance_report(
    title: str,
    items: list[FallbackSchemaVariance],
    clock: Clock,
) -> FallbackSchemaVarianceReport:
    groups: dict[str, list[FallbackSchemaVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackSchemaVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return FallbackSchemaVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackSchemaVarianceDesk:
    """Moves fallback schema variances through their life cycle and keeps a journal of what it did."""

    store: FallbackSchemaVarianceStore
    validator: FallbackSchemaVarianceValidator
    clock: Clock
    journal: list[str]
    engine: FallbackSchemaVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackSchemaVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackSchemaVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema variance {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_fallback_schema_variance_desk(
    store: FallbackSchemaVarianceStore,
    clock: Clock,
) -> FallbackSchemaVarianceDesk:
    return FallbackSchemaVarianceDesk(
        store=store,
        validator=default_fallback_schema_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_schema_variance_engine(),
    )


def fallback_schema_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_fallback_schema_variance_code(code: str) -> str:
    """Puts a fallback schema variance code in its canonical FSV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSV-"):
        return clean
    return f"FSV-{clean.replace(' ', '-')}"


def classify_fallback_schema_variance(score: float) -> str:
    """Names the band a fallback schema variance score falls in."""
    if score < 26.2:
        return "high"
    if score < 28.9:
        return "medium"
    if score < 57.6:
        return "critical"
    if score < 60.3:
        return "minimal"
    return "watch"
