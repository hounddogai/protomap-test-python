"""Cache entry scores: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.group.lenient_view_target import LenientViewTarget
from acme_data.domains.semantic.view.group.weighted_view_window import normalize_weighted_view_window_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryScoreStatus(StrEnum):
    """Where a cache entry score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CacheEntryScore:
    """The record of a cache entry score and its current status."""

    code: str
    name: str
    source: str
    dataset_id: str
    cost: float
    margin: float
    budget: float
    quantity: int
    status: CacheEntryScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryScoreStatus) -> bool:
        match self.status:
            case CacheEntryScoreStatus.DRAFT:
                match next_:
                    case CacheEntryScoreStatus.CLOSED:
                        return True
                return False
            case CacheEntryScoreStatus.PENDING:
                match next_:
                    case CacheEntryScoreStatus.CLOSED:
                        return True
                return False
            case CacheEntryScoreStatus.ACTIVE:
                match next_:
                    case CacheEntryScoreStatus.SUSPENDED | CacheEntryScoreStatus.CLOSED:
                        return True
                return False
            case CacheEntryScoreStatus.SUSPENDED:
                return next_ == CacheEntryScoreStatus.CLOSED
        return False

    def move_to(self, next_: CacheEntryScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry score'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.cost + float(self.quantity), 2)

    def copy(self) -> CacheEntryScore:
        return CacheEntryScore(
            code=self.code,
            name=self.name,
            source=self.source,
            dataset_id=self.dataset_id,
            cost=self.cost,
            margin=self.margin,
            budget=self.budget,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cache_entry_score(code: str, name: str) -> CacheEntryScore:
    """Starts a cache entry score in status draft."""
    return CacheEntryScore(
        code=code,
        name=name,
        source="",
        dataset_id="",
        cost=0.0,
        margin=0.0,
        budget=0.0,
        quantity=0,
        status=CacheEntryScoreStatus.DRAFT,
    )


class CacheEntryScoreRule(Protocol):
    """A rule a cache entry score must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryScore) -> list[str]: ...


@dataclass
class CacheEntryScoreCostRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryScore) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryScoreCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryScoreAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: CacheEntryScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is not allowed"]
        return []


@dataclass
class CacheEntryScoreValidator:
    """Runs every rule of a cache entry score."""

    rules: list[CacheEntryScoreRule]

    def validate(self, item: CacheEntryScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_score_validator() -> CacheEntryScoreValidator:
    return CacheEntryScoreValidator(
        rules=[CacheEntryScoreCostRangeRule(min=1.7, max=1809.0), CacheEntryScoreCodeLengthRule(max_length=3600), CacheEntryScoreAllowedDatasetIdRule(allowed=["regional"])],
    )


class CacheEntryScoreStore(Protocol):
    """Keeps cache entry scores by code."""

    def find(self, code: str) -> CacheEntryScore | None: ...

    def save(self, item: CacheEntryScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryScore]: ...


@dataclass
class MemoryCacheEntryScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryScore]
    order: list[str]

    def find(self, code: str) -> CacheEntryScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryScore) -> None:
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

    def list(self) -> list[CacheEntryScore]:
        out: list[CacheEntryScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_score_store() -> CacheEntryScoreStore:
    return MemoryCacheEntryScoreStore(items={}, order=[])


@dataclass
class CachedCacheEntryScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryScoreStore
    entries: dict[str, CacheEntryScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryScore]:
        return self.inner.list()


def new_cached_cache_entry_score_store(
    inner: MemoryCacheEntryScoreStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryScoreStore:
    return CachedCacheEntryScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryScoreQuery:
    """Selects cache entry scores. Empty fields match all."""

    source: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryScore) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryScore]) -> list[CacheEntryScore]:
        matched: list[CacheEntryScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_scores(store: CacheEntryScoreStore, query: CacheEntryScoreQuery) -> list[CacheEntryScore]:
    return query.apply(store.list())


class CacheEntryScoreAdjuster(Protocol):
    """One step of the cache entry score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryScore, value: float) -> float: ...


@dataclass
class RoundingCacheEntryScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCacheEntryScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCacheEntryScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryScoreEngine:
    """Runs the cache entry score steps in order and keeps a trace of each."""

    steps: list[CacheEntryScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryScore) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_score_engine(flags: Registry) -> CacheEntryScoreEngine:
    return CacheEntryScoreEngine(
        steps=[RoundingCacheEntryScoreAdjuster(step=0.5), FlaggedCacheEntryScoreAdjuster(flags=flags, flag="cache-entry-score-capped", percent=-1.2), PercentCacheEntryScoreAdjuster(percent=18.7)],
        trace=[],
        floor=4.2,
        ceiling=23094.1,
    )


@dataclass
class CacheEntryScoreView:
    """How screens and exports show a cache entry score."""

    code_text: str
    name: str
    source_text: str
    dataset_id: str
    cost: str
    margin: str
    budget: str
    quantity: str
    status_label: str


def to_cache_entry_score_view(item: CacheEntryScore) -> CacheEntryScoreView:
    return CacheEntryScoreView(
        code_text=item.code,
        name=item.name,
        source_text=item.source,
        dataset_id=item.dataset_id,
        cost=format(item.cost, ".2f"),
        margin=format(item.margin, ".2f"),
        budget=format(item.budget, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_score_views(items: list[CacheEntryScore]) -> list[CacheEntryScoreView]:
    views: list[CacheEntryScoreView] = []
    for item in items:
        views.append(to_cache_entry_score_view(item))
    return views


def sum_cache_entry_score_view(view: CacheEntryScoreView) -> float:
    parsed_cost = float(view.cost)
    parsed_margin = float(view.margin)
    parsed_budget = float(view.budget)
    return parsed_cost + parsed_margin + parsed_budget


@dataclass
class CacheEntryScoreReport:
    """Totals of cache entry scores by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_cache_entry_score_report(title: str, items: list[CacheEntryScore], clock: Clock) -> CacheEntryScoreReport:
    groups: dict[str, list[CacheEntryScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return CacheEntryScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_cache_entry_score(score: float) -> str:
    """Names the band a cache entry score score falls in."""
    if score < 49.8:
        return "medium"
    if score < 79.9:
        return "high"
    if score < 97.1:
        return "critical"
    return "low"


def cache_entry_score_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_cache_entry_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_lenient_view_targets_for_score(items: list[LenientViewTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_cache_entry_scores_from_target(items: list[LenientViewTarget]) -> list[CacheEntryScore]:
    out: list[CacheEntryScore] = []
    for item in items:
        derived = new_cache_entry_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_cache_entry_score(item: CacheEntryScore) -> str:
    return normalize_weighted_view_window_code(item.code)
