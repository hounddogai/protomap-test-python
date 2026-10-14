"""Schema reviews: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.schedule.capped_replay_preference import CappedReplayPreference
from acme_data.domains.streaming.replay.schedule.scheduled_replay_schedule import classify_scheduled_replay_schedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchemaReviewStatus(StrEnum):
    """Where a schema review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SchemaReview:
    """One schema review, with what the planners need to act on it."""

    code: str
    title: str
    updated_at: int
    null_ratio: float
    cost: float
    starts_at: int
    summary: str
    status: SchemaReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SchemaReviewStatus) -> bool:
        match self.status:
            case SchemaReviewStatus.PLANNED:
                match next_:
                    case SchemaReviewStatus.IN_PROGRESS:
                        return True
                return False
            case SchemaReviewStatus.SCHEDULED:
                match next_:
                    case SchemaReviewStatus.COMPLETED | SchemaReviewStatus.CANCELLED:
                        return True
                return False
            case SchemaReviewStatus.IN_PROGRESS:
                return next_ == SchemaReviewStatus.CANCELLED
            case SchemaReviewStatus.COMPLETED:
                match next_:
                    case SchemaReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(float(self.updated_at) + float(self.starts_at), 2)

    def copy(self) -> SchemaReview:
        return SchemaReview(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            null_ratio=self.null_ratio,
            cost=self.cost,
            starts_at=self.starts_at,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schema_review(code: str, title: str) -> SchemaReview:
    """Starts a schema review in status planned."""
    return SchemaReview(
        code=code,
        title=title,
        updated_at=0,
        null_ratio=0.0,
        cost=0.0,
        starts_at=0,
        summary="",
        status=SchemaReviewStatus.PLANNED,
    )


class SchemaReviewRule(Protocol):
    """A rule a schema review must pass. Check returns its problems, or none."""

    def check(self, item: SchemaReview) -> list[str]: ...


@dataclass
class SchemaReviewRequiredCodeRule:
    message: str

    def check(self, item: SchemaReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaReviewSummaryLengthRule:
    max_length: int

    def check(self, item: SchemaReview) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaReviewRequiredSummaryRule:
    message: str

    def check(self, item: SchemaReview) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaReviewValidator:
    """Runs every rule of a schema review."""

    rules: list[SchemaReviewRule]

    def validate(self, item: SchemaReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_review_validator() -> SchemaReviewValidator:
    return SchemaReviewValidator(
        rules=[SchemaReviewRequiredCodeRule(message="schema review needs a value"), SchemaReviewSummaryLengthRule(max_length=120), SchemaReviewRequiredSummaryRule(message="schema review needs an entry")],
    )


class SchemaReviewStore(Protocol):
    """Keeps schema reviews by code."""

    def find(self, code: str) -> SchemaReview | None: ...

    def save(self, item: SchemaReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaReview]: ...


@dataclass
class MemorySchemaReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaReview]
    order: list[str]

    def find(self, code: str) -> SchemaReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaReview) -> None:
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

    def list(self) -> list[SchemaReview]:
        out: list[SchemaReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_review_store() -> SchemaReviewStore:
    return MemorySchemaReviewStore(items={}, order=[])


@dataclass
class CachedSchemaReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaReviewStore
    entries: dict[str, SchemaReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaReview]:
        return self.inner.list()


def new_cached_schema_review_store(inner: MemorySchemaReviewStore, ttl: int, clock: Clock) -> SchemaReviewStore:
    return CachedSchemaReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaReviewQuery:
    """Selects schema reviews. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaReview]) -> list[SchemaReview]:
        matched: list[SchemaReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_reviews(store: SchemaReviewStore, query: SchemaReviewQuery) -> list[SchemaReview]:
    return query.apply(store.list())


class SchemaReviewAdjuster(Protocol):
    """One step of the schema review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaReview, value: float) -> float: ...


@dataclass
class FlaggedSchemaReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSchemaReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSchemaReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleSchemaReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SchemaReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SchemaReviewEngine:
    """Runs the schema review steps in order and keeps a trace of each."""

    steps: list[SchemaReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaReview) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[SchemaReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_review_engine(flags: Registry) -> SchemaReviewEngine:
    return SchemaReviewEngine(
        steps=[FlaggedSchemaReviewAdjuster(flags=flags, flag="schema-review-manual", percent=8.6), TieredSchemaReviewAdjuster(bounds=[5247.0, 8917.0], rates=[1.05, 1.09]), CapSchemaReviewAdjuster(cap=21627.0), TitleSchemaReviewAdjuster(factors={"south": 0.89, "central": 1.16})],
        trace=[],
        floor=3.4,
        ceiling=23741.6,
    )


@dataclass
class SchemaReviewView:
    """How screens and exports show a schema review."""

    code: str
    title_text: str
    updated_at_text: str
    null_ratio: str
    cost: str
    starts_at: str
    summary_text: str
    status_label: str


def to_schema_review_view(item: SchemaReview) -> SchemaReviewView:
    return SchemaReviewView(
        code=item.code,
        title_text=truncate(item.title, 40),
        updated_at_text=str(item.updated_at),
        null_ratio=format(item.null_ratio, ".2f"),
        cost=format(item.cost, ".2f"),
        starts_at=str(item.starts_at),
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_schema_review_views(items: list[SchemaReview]) -> list[SchemaReviewView]:
    views: list[SchemaReviewView] = []
    for item in items:
        views.append(to_schema_review_view(item))
    return views


def sum_schema_review_view(view: SchemaReviewView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_null_ratio = float(view.null_ratio)
    parsed_cost = float(view.cost)
    return float(parsed_updated_at) + parsed_null_ratio + parsed_cost


@dataclass
class SchemaReviewReport:
    """Totals of schema reviews by title."""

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


def build_schema_review_report(title: str, items: list[SchemaReview], clock: Clock) -> SchemaReviewReport:
    groups: dict[str, list[SchemaReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return SchemaReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaReviewCoordinator:
    """Moves schema reviews through their life cycle and keeps a journal of what it did."""

    store: SchemaReviewStore
    validator: SchemaReviewValidator
    clock: Clock
    journal: list[str]
    engine: SchemaReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema review {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema review {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schema_review_coordinator(
    store: SchemaReviewStore,
    clock: Clock,
    flags: Registry,
) -> SchemaReviewCoordinator:
    return SchemaReviewCoordinator(
        store=store,
        validator=default_schema_review_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_review_engine(flags),
    )


def schema_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_schema_review(score: float) -> str:
    """Names the band a schema review score falls in."""
    if score < 37.8:
        return "ok"
    if score < 46.6:
        return "minimal"
    if score < 65.6:
        return "high"
    if score < 76.0:
        return "medium"
    return "low"


def normalize_schema_review_code(code: str) -> str:
    """Puts a schema review code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"


def schema_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_replay_preferences_for_review(items: list[CappedReplayPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_schema_reviews_from_preference(items: list[CappedReplayPreference]) -> list[SchemaReview]:
    out: list[SchemaReview] = []
    for item in items:
        derived = new_schema_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_schema_review(item: SchemaReview) -> str:
    return classify_scheduled_replay_schedule(item.effective_load())
