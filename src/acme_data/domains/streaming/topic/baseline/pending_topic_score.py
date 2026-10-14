"""Pending topic scores: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingTopicScoreStatus(StrEnum):
    """Where a pending topic score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingTopicScore:
    """A pending topic score as the topic team keeps it."""

    code: str
    name: str
    cost: float
    margin: float
    starts_at: int
    column: str
    maximum: float
    score: float
    limit: int
    status: PendingTopicScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTopicScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingTopicScoreStatus) -> bool:
        match self.status:
            case PendingTopicScoreStatus.CREATED:
                match next_:
                    case PendingTopicScoreStatus.VALIDATED | PendingTopicScoreStatus.RETIRED:
                        return True
                return False
            case PendingTopicScoreStatus.VALIDATED:
                return next_ == PendingTopicScoreStatus.PUBLISHED or next_ == PendingTopicScoreStatus.RETIRED
            case PendingTopicScoreStatus.PUBLISHED:
                return next_ == PendingTopicScoreStatus.RETIRED
        return False

    def move_to(self, next_: PendingTopicScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending topic score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'pending topic score'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.limit) * self.margin, 2)

    def copy(self) -> PendingTopicScore:
        return PendingTopicScore(
            code=self.code,
            name=self.name,
            cost=self.cost,
            margin=self.margin,
            starts_at=self.starts_at,
            column=self.column,
            maximum=self.maximum,
            score=self.score,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_topic_score(code: str, name: str) -> PendingTopicScore:
    """Starts a pending topic score in status created."""
    return PendingTopicScore(
        code=code,
        name=name,
        cost=0.0,
        margin=0.0,
        starts_at=0,
        column="",
        maximum=0.0,
        score=0.0,
        limit=0,
        status=PendingTopicScoreStatus.CREATED,
    )


class PendingTopicScoreRule(Protocol):
    """A rule a pending topic score must pass. Check returns its problems, or none."""

    def check(self, item: PendingTopicScore) -> list[str]: ...


@dataclass
class PendingTopicScoreColumnLengthRule:
    max_length: int

    def check(self, item: PendingTopicScore) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTopicScoreMarginRangeRule:
    min: float
    max: float

    def check(self, item: PendingTopicScore) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingTopicScoreRequiredCodeRule:
    message: str

    def check(self, item: PendingTopicScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTopicScoreValidator:
    """Runs every rule of a pending topic score."""

    rules: list[PendingTopicScoreRule]

    def validate(self, item: PendingTopicScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingTopicScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTopicScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_topic_score_validator() -> PendingTopicScoreValidator:
    return PendingTopicScoreValidator(
        rules=[PendingTopicScoreColumnLengthRule(max_length=120), PendingTopicScoreMarginRangeRule(min=1.3, max=4886.0), PendingTopicScoreRequiredCodeRule(message="pending topic score needs this field")],
    )


class PendingTopicScoreStore(Protocol):
    """Keeps pending topic scores by code."""

    def find(self, code: str) -> PendingTopicScore | None: ...

    def save(self, item: PendingTopicScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingTopicScore]: ...


@dataclass
class MemoryPendingTopicScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingTopicScore]
    order: list[str]

    def find(self, code: str) -> PendingTopicScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingTopicScore) -> None:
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

    def list(self) -> list[PendingTopicScore]:
        out: list[PendingTopicScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_topic_score_store() -> PendingTopicScoreStore:
    return MemoryPendingTopicScoreStore(items={}, order=[])


@dataclass
class CachedPendingTopicScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingTopicScoreStore
    entries: dict[str, PendingTopicScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingTopicScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingTopicScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingTopicScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingTopicScore]:
        return self.inner.list()


def new_cached_pending_topic_score_store(
    inner: MemoryPendingTopicScoreStore,
    ttl: int,
    clock: Clock,
) -> PendingTopicScoreStore:
    return CachedPendingTopicScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PendingTopicScoreQuery:
    """Selects pending topic scores. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingTopicScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingTopicScore]) -> list[PendingTopicScore]:
        matched: list[PendingTopicScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_topic_scores(
    store: PendingTopicScoreStore,
    query: PendingTopicScoreQuery,
) -> list[PendingTopicScore]:
    return query.apply(store.list())


class PendingTopicScoreStep(Protocol):
    """One step of the pending topic score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingTopicScore, value: float) -> float: ...


@dataclass
class PendingTopicScoreCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: PendingTopicScore, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class NamePendingTopicScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingTopicScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPendingTopicScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingTopicScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingTopicScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingTopicScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingTopicScoreEngine:
    """Runs the pending topic score steps in order and keeps a trace of each."""

    steps: list[PendingTopicScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingTopicScore) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingTopicScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_topic_score_engine() -> PendingTopicScoreEngine:
    return PendingTopicScoreEngine(
        steps=[PendingTopicScoreCostOffsetAdjuster(weight=0.16), NamePendingTopicScoreAdjuster(factors={"north": 1.25, "central": 0.79}), MinimumPendingTopicScoreAdjuster(minimum=46.7), TieredPendingTopicScoreAdjuster(bounds=[1460.0, 3432.0, 7148.0, 7908.0], rates=[1.09, 0.89, 1.11, 0.9])],
        trace=[],
        floor=3.1,
        ceiling=81958.8,
    )


@dataclass
class PendingTopicScoreReport:
    """Totals of pending topic scores by name."""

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


def build_pending_topic_score_report(
    title: str,
    items: list[PendingTopicScore],
    clock: Clock,
) -> PendingTopicScoreReport:
    groups: dict[str, list[PendingTopicScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingTopicScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return PendingTopicScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_pending_topic_score_code(code: str) -> str:
    """Puts a pending topic score code in its canonical PTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PTS-"):
        return clean
    return f"PTS-{clean.replace(' ', '-')}"


def pending_topic_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81944.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81944.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_pending_topic_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_topic_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
