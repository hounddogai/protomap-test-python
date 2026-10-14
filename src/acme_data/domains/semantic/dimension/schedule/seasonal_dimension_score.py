"""Seasonal dimension scores: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalDimensionScoreStatus(StrEnum):
    """Where a seasonal dimension score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalDimensionScore:
    """The record of a seasonal dimension score and its current status."""

    code: str
    title: str
    starts_at: int
    batch_size: int
    score: float
    amount: float
    description: str
    status: SeasonalDimensionScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDimensionScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDimensionScoreStatus) -> bool:
        match self.status:
            case SeasonalDimensionScoreStatus.IDLE:
                match next_:
                    case SeasonalDimensionScoreStatus.READY | SeasonalDimensionScoreStatus.DRAINING:
                        return True
                return False
            case SeasonalDimensionScoreStatus.WARMING:
                return next_ == SeasonalDimensionScoreStatus.READY or next_ == SeasonalDimensionScoreStatus.DRAINING
            case SeasonalDimensionScoreStatus.READY:
                return next_ == SeasonalDimensionScoreStatus.STOPPED
            case SeasonalDimensionScoreStatus.DRAINING:
                return next_ == SeasonalDimensionScoreStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalDimensionScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal dimension score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal dimension score'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.batch_size) - float(self.starts_at), 2)

    def copy(self) -> SeasonalDimensionScore:
        return SeasonalDimensionScore(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            batch_size=self.batch_size,
            score=self.score,
            amount=self.amount,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_dimension_score(code: str, title: str) -> SeasonalDimensionScore:
    """Starts a seasonal dimension score in status idle."""
    return SeasonalDimensionScore(
        code=code,
        title=title,
        starts_at=0,
        batch_size=0,
        score=0.0,
        amount=0.0,
        description="",
        status=SeasonalDimensionScoreStatus.IDLE,
    )


class SeasonalDimensionScoreRule(Protocol):
    """A rule a seasonal dimension score must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDimensionScore) -> list[str]: ...


@dataclass
class SeasonalDimensionScoreAmountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDimensionScore) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDimensionScoreTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionScoreRequiredCodeRule:
    message: str

    def check(self, item: SeasonalDimensionScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDimensionScoreValidator:
    """Runs every rule of a seasonal dimension score."""

    rules: list[SeasonalDimensionScoreRule]

    def validate(self, item: SeasonalDimensionScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDimensionScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDimensionScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_dimension_score_validator() -> SeasonalDimensionScoreValidator:
    return SeasonalDimensionScoreValidator(
        rules=[SeasonalDimensionScoreAmountRangeRule(min=3.9, max=871.9), SeasonalDimensionScoreTitleLengthRule(max_length=86400), SeasonalDimensionScoreRequiredCodeRule(message="seasonal dimension score needs this field")],
    )


class SeasonalDimensionScoreStore(Protocol):
    """Keeps seasonal dimension scores by code."""

    def find(self, code: str) -> SeasonalDimensionScore | None: ...

    def save(self, item: SeasonalDimensionScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDimensionScore]: ...


@dataclass
class MemorySeasonalDimensionScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDimensionScore]
    order: list[str]

    def find(self, code: str) -> SeasonalDimensionScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDimensionScore) -> None:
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

    def list(self) -> list[SeasonalDimensionScore]:
        out: list[SeasonalDimensionScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_dimension_score_store() -> SeasonalDimensionScoreStore:
    return MemorySeasonalDimensionScoreStore(items={}, order=[])


@dataclass
class CachedSeasonalDimensionScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDimensionScoreStore
    entries: dict[str, SeasonalDimensionScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDimensionScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDimensionScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDimensionScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDimensionScore]:
        return self.inner.list()


def new_cached_seasonal_dimension_score_store(
    inner: MemorySeasonalDimensionScoreStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDimensionScoreStore:
    return CachedSeasonalDimensionScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDimensionScoreQuery:
    """Selects seasonal dimension scores. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDimensionScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDimensionScore]) -> list[SeasonalDimensionScore]:
        matched: list[SeasonalDimensionScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_dimension_scores(
    store: SeasonalDimensionScoreStore,
    query: SeasonalDimensionScoreQuery,
) -> list[SeasonalDimensionScore]:
    return query.apply(store.list())


class SeasonalDimensionScoreStep(Protocol):
    """One step of the seasonal dimension score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDimensionScore, value: float) -> float: ...


@dataclass
class TitleSeasonalDimensionScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalDimensionScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalDimensionScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalDimensionScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalDimensionScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDimensionScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSeasonalDimensionScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalDimensionScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSeasonalDimensionScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalDimensionScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalDimensionScoreScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: SeasonalDimensionScore, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class SeasonalDimensionScoreEngine:
    """Runs the seasonal dimension score steps in order and keeps a trace of each."""

    steps: list[SeasonalDimensionScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalDimensionScore) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalDimensionScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_dimension_score_engine(flags: Registry) -> SeasonalDimensionScoreEngine:
    return SeasonalDimensionScoreEngine(
        steps=[TitleSeasonalDimensionScoreAdjuster(factors={"south": 1.14}), MinimumSeasonalDimensionScoreAdjuster(minimum=5.6), TieredSeasonalDimensionScoreAdjuster(bounds=[8519.0, 8988.0], rates=[0.82, 1.06]), FlaggedSeasonalDimensionScoreAdjuster(flags=flags, flag="seasonal-dimension-score-regional", percent=-8.5), PercentSeasonalDimensionScoreAdjuster(percent=15.7), SeasonalDimensionScoreScoreOffsetAdjuster(weight=0.38)],
        trace=[],
        floor=1.8,
        ceiling=7598.9,
    )


@dataclass
class SeasonalDimensionScoreView:
    """How screens and exports show a seasonal dimension score."""

    code: str
    title: str
    starts_at: str
    batch_size_text: str
    score: str
    amount: str
    description: str
    status_label: str


def to_seasonal_dimension_score_view(item: SeasonalDimensionScore) -> SeasonalDimensionScoreView:
    return SeasonalDimensionScoreView(
        code=item.code,
        title=truncate(item.title, 64),
        starts_at=str(item.starts_at),
        batch_size_text=str(item.batch_size),
        score=format(item.score, ".2f"),
        amount=format(item.amount, ".2f"),
        description=truncate(item.description, 80),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_dimension_score_views(items: list[SeasonalDimensionScore]) -> list[SeasonalDimensionScoreView]:
    views: list[SeasonalDimensionScoreView] = []
    for item in items:
        views.append(to_seasonal_dimension_score_view(item))
    return views


def sum_seasonal_dimension_score_view(view: SeasonalDimensionScoreView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_batch_size = int(view.batch_size_text)
    parsed_score = float(view.score)
    return float(parsed_starts_at) + float(parsed_batch_size) + parsed_score


@dataclass
class SeasonalDimensionScoreReport:
    """Totals of seasonal dimension scores by title."""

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


def build_seasonal_dimension_score_report(
    title: str,
    items: list[SeasonalDimensionScore],
    clock: Clock,
) -> SeasonalDimensionScoreReport:
    groups: dict[str, list[SeasonalDimensionScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalDimensionScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return SeasonalDimensionScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_dimension_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def seasonal_dimension_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
