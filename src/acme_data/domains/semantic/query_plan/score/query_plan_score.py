"""Query plan scores: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.window.query_plan_window import (
    QueryPlanWindow,
    normalize_query_plan_window_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanScoreStatus(StrEnum):
    """Where a query plan score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryPlanScore:
    """A query plan score as the query plan team keeps it."""

    code: str
    title: str
    description: str
    created_at: int
    tags: list[str]
    sequence: int
    cost: float
    reviewer: str
    status: QueryPlanScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanScoreStatus) -> bool:
        match self.status:
            case QueryPlanScoreStatus.DRAFT:
                return next_ == QueryPlanScoreStatus.SUSPENDED
            case QueryPlanScoreStatus.PENDING:
                return next_ == QueryPlanScoreStatus.SUSPENDED
            case QueryPlanScoreStatus.ACTIVE:
                return next_ == QueryPlanScoreStatus.CLOSED
            case QueryPlanScoreStatus.SUSPENDED:
                return next_ == QueryPlanScoreStatus.CLOSED
        return False

    def move_to(self, next_: QueryPlanScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'query plan score'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.sequence) * float(self.created_at), 2)

    def copy(self) -> QueryPlanScore:
        return QueryPlanScore(
            code=self.code,
            title=self.title,
            description=self.description,
            created_at=self.created_at,
            tags=self.tags,
            sequence=self.sequence,
            cost=self.cost,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_plan_score(code: str, title: str) -> QueryPlanScore:
    """Starts a query plan score in status draft."""
    return QueryPlanScore(
        code=code,
        title=title,
        description="",
        created_at=0,
        tags=[],
        sequence=0,
        cost=0.0,
        reviewer="",
        status=QueryPlanScoreStatus.DRAFT,
    )


class QueryPlanScoreRule(Protocol):
    """A rule a query plan score must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanScore) -> list[str]: ...


@dataclass
class QueryPlanScoreCostRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanScore) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanScoreRequiredReviewerRule:
    message: str

    def check(self, item: QueryPlanScore) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanScoreTitleLengthRule:
    max_length: int

    def check(self, item: QueryPlanScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanScoreReviewerLengthRule:
    max_length: int

    def check(self, item: QueryPlanScore) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanScoreValidator:
    """Runs every rule of a query plan score."""

    rules: list[QueryPlanScoreRule]

    def validate(self, item: QueryPlanScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_score_validator() -> QueryPlanScoreValidator:
    return QueryPlanScoreValidator(
        rules=[QueryPlanScoreCostRangeRule(min=1.5, max=3770.6), QueryPlanScoreRequiredReviewerRule(message="query plan score needs a value"), QueryPlanScoreTitleLengthRule(max_length=255), QueryPlanScoreReviewerLengthRule(max_length=86400)],
    )


class QueryPlanScoreStore(Protocol):
    """Keeps query plan scores by code."""

    def find(self, code: str) -> QueryPlanScore | None: ...

    def save(self, item: QueryPlanScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanScore]: ...


@dataclass
class MemoryQueryPlanScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanScore]
    order: list[str]

    def find(self, code: str) -> QueryPlanScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanScore) -> None:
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

    def list(self) -> list[QueryPlanScore]:
        out: list[QueryPlanScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_score_store() -> QueryPlanScoreStore:
    return MemoryQueryPlanScoreStore(items={}, order=[])


@dataclass
class CachedQueryPlanScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanScoreStore
    entries: dict[str, QueryPlanScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanScore]:
        return self.inner.list()


def new_cached_query_plan_score_store(
    inner: MemoryQueryPlanScoreStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanScoreStore:
    return CachedQueryPlanScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanScoreQuery:
    """Selects query plan scores. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanScore]) -> list[QueryPlanScore]:
        matched: list[QueryPlanScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_scores(store: QueryPlanScoreStore, query: QueryPlanScoreQuery) -> list[QueryPlanScore]:
    return query.apply(store.list())


class QueryPlanScoreFactor(Protocol):
    """One step of the query plan score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanScore, value: float) -> float: ...


@dataclass
class PercentQueryPlanScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleQueryPlanScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QueryPlanScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredQueryPlanScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryPlanScoreEngine:
    """Runs the query plan score steps in order and keeps a trace of each."""

    steps: list[QueryPlanScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryPlanScore) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_plan_score_engine() -> QueryPlanScoreEngine:
    return QueryPlanScoreEngine(
        steps=[PercentQueryPlanScoreAdjuster(percent=-22.0), TitleQueryPlanScoreAdjuster(factors={"north": 0.87, "south": 1.03}), TieredQueryPlanScoreAdjuster(bounds=[1888.0, 4081.0, 4441.0, 7306.0], rates=[0.97, 0.84, 0.95, 1.04])],
        trace=[],
        floor=1.9,
        ceiling=98692.1,
    )


@dataclass
class QueryPlanScoreView:
    """How screens and exports show a query plan score."""

    code_text: str
    title_text: str
    description: str
    created_at: str
    sequence_text: str
    cost: str
    reviewer_text: str
    status_label: str


def to_query_plan_score_view(item: QueryPlanScore) -> QueryPlanScoreView:
    return QueryPlanScoreView(
        code_text=truncate(item.code, 64),
        title_text=truncate(item.title, 120),
        description=truncate(item.description, 64),
        created_at=str(item.created_at),
        sequence_text=str(item.sequence),
        cost=format(item.cost, ".2f"),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_score_views(items: list[QueryPlanScore]) -> list[QueryPlanScoreView]:
    views: list[QueryPlanScoreView] = []
    for item in items:
        views.append(to_query_plan_score_view(item))
    return views


def sum_query_plan_score_view(view: QueryPlanScoreView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_sequence = int(view.sequence_text)
    parsed_cost = float(view.cost)
    return float(parsed_created_at) + float(parsed_sequence) + parsed_cost


@dataclass
class QueryPlanScoreReport:
    """Totals of query plan scores by title."""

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


def build_query_plan_score_report(title: str, items: list[QueryPlanScore], clock: Clock) -> QueryPlanScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryPlanScoreManager:
    """Moves query plan scores through their life cycle and keeps a journal of what it did."""

    store: QueryPlanScoreStore
    validator: QueryPlanScoreValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan score {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanScoreStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanScoreStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan score {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_query_plan_score_manager(store: QueryPlanScoreStore, clock: Clock) -> QueryPlanScoreManager:
    return QueryPlanScoreManager(
        store=store,
        validator=default_query_plan_score_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_score_engine(),
    )


def query_plan_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def query_plan_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51209.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51209.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_query_plan_score_code(code: str) -> str:
    """Puts a query plan score code in its canonical QPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPS-"):
        return clean
    return f"QPS-{clean.replace(' ', '-')}"


def summarize_query_plan_windows_for_score(items: list[QueryPlanWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_query_plan_scores_from_window(items: list[QueryPlanWindow]) -> list[QueryPlanScore]:
    out: list[QueryPlanScore] = []
    for item in items:
        derived = new_query_plan_score(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_query_plan_score(item: QueryPlanScore) -> str:
    return normalize_query_plan_window_code(item.code)
