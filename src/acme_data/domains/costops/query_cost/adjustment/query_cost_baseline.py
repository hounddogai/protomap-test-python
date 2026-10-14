"""Query cost baselines: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.policy.adaptive_warehouse_credit_rollup import (
    AdaptiveWarehouseCreditRollup,
)
from acme_data.domains.costops.warehouse_credit.policy.fallback_warehouse_credit_tier import (
    classify_fallback_warehouse_credit_tier,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class QueryCostBaselineStatus(StrEnum):
    """Where a query cost baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QueryCostBaseline:
    """One query cost baseline, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    category: str
    active: bool
    budget: float
    accuracy: float
    visible: bool
    tags: list[str]
    status: QueryCostBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QueryCostBaselineStatus) -> bool:
        match self.status:
            case QueryCostBaselineStatus.OPEN:
                match next_:
                    case QueryCostBaselineStatus.RESOLVED | QueryCostBaselineStatus.REOPENED:
                        return True
                return False
            case QueryCostBaselineStatus.IN_REVIEW:
                match next_:
                    case QueryCostBaselineStatus.RESOLVED:
                        return True
                return False
            case QueryCostBaselineStatus.RESOLVED:
                match next_:
                    case QueryCostBaselineStatus.REOPENED:
                        return True
                return False
            case QueryCostBaselineStatus.REOPENED:
                return next_ == QueryCostBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: QueryCostBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(self.budget - self.accuracy, 2)

    def copy(self) -> QueryCostBaseline:
        return QueryCostBaseline(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            category=self.category,
            active=self.active,
            budget=self.budget,
            accuracy=self.accuracy,
            visible=self.visible,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_query_cost_baseline(code: str, title: str) -> QueryCostBaseline:
    """Starts a query cost baseline in status open."""
    return QueryCostBaseline(
        code=code,
        title=title,
        watermark=0,
        category="",
        active=False,
        budget=0.0,
        accuracy=0.0,
        visible=False,
        tags=[],
        status=QueryCostBaselineStatus.OPEN,
    )


class QueryCostBaselineRule(Protocol):
    """A rule a query cost baseline must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostBaseline) -> list[str]: ...


@dataclass
class QueryCostBaselineTitleLengthRule:
    max_length: int

    def check(self, item: QueryCostBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostBaselineTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: QueryCostBaseline) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class QueryCostBaselineActiveGuardRule:
    limit: int

    def check(self, item: QueryCostBaseline) -> list[str]:
        if item.active and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while active"]
        return []


@dataclass
class QueryCostBaselineRequiredCategoryRule:
    message: str

    def check(self, item: QueryCostBaseline) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostBaselineValidator:
    """Runs every rule of a query cost baseline."""

    rules: list[QueryCostBaselineRule]

    def validate(self, item: QueryCostBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_baseline_validator() -> QueryCostBaselineValidator:
    return QueryCostBaselineValidator(
        rules=[QueryCostBaselineTitleLengthRule(max_length=120), QueryCostBaselineTagsLimitRule(max_count=255, banned=["tiered", "primary", "weighted"]), QueryCostBaselineActiveGuardRule(limit=16), QueryCostBaselineRequiredCategoryRule(message="query cost baseline needs this field")],
    )


class QueryCostBaselineStore(Protocol):
    """Keeps query cost baselines by code."""

    def find(self, code: str) -> QueryCostBaseline | None: ...

    def save(self, item: QueryCostBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostBaseline]: ...


@dataclass
class MemoryQueryCostBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostBaseline]
    order: list[str]

    def find(self, code: str) -> QueryCostBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostBaseline) -> None:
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

    def list(self) -> list[QueryCostBaseline]:
        out: list[QueryCostBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_baseline_store() -> QueryCostBaselineStore:
    return MemoryQueryCostBaselineStore(items={}, order=[])


@dataclass
class CachedQueryCostBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostBaselineStore
    entries: dict[str, QueryCostBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostBaseline]:
        return self.inner.list()


def new_cached_query_cost_baseline_store(
    inner: MemoryQueryCostBaselineStore,
    ttl: int,
    clock: Clock,
) -> QueryCostBaselineStore:
    return CachedQueryCostBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostBaselineQuery:
    """Selects query cost baselines. Empty fields match all."""

    category: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostBaseline) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostBaseline]) -> list[QueryCostBaseline]:
        matched: list[QueryCostBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_baselines(
    store: QueryCostBaselineStore,
    query: QueryCostBaselineQuery,
) -> list[QueryCostBaseline]:
    return query.apply(store.list())


class QueryCostBaselineModifier(Protocol):
    """One step of the query cost baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostBaseline, value: float) -> float: ...


@dataclass
class CategoryQueryCostBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: QueryCostBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryCostBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentQueryCostBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostBaselineBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: QueryCostBaseline, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CapQueryCostBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumQueryCostBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryCostBaselineEngine:
    """Runs the query cost baseline steps in order and keeps a trace of each."""

    steps: list[QueryCostBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryCostBaseline) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_cost_baseline_engine() -> QueryCostBaselineEngine:
    return QueryCostBaselineEngine(
        steps=[CategoryQueryCostBaselineAdjuster(factors={"central": 1.15, "north": 0.78, "online": 0.94}), RoundingQueryCostBaselineAdjuster(step=0.1), PercentQueryCostBaselineAdjuster(percent=24.4), QueryCostBaselineBudgetOffsetAdjuster(weight=0.47), CapQueryCostBaselineAdjuster(cap=18330.0), MinimumQueryCostBaselineAdjuster(minimum=48.9)],
        trace=[],
        floor=3.1,
        ceiling=41978.2,
    )


def classify_query_cost_baseline(score: float) -> str:
    """Names the band a query cost baseline score falls in."""
    if score < 20.5:
        return "critical"
    if score < 34.0:
        return "watch"
    if score < 51.0:
        return "minimal"
    if score < 95.8:
        return "elevated"
    return "medium"


def normalize_query_cost_baseline_code(code: str) -> str:
    """Puts a query cost baseline code in its canonical QCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCB-"):
        return clean
    return f"QCB-{clean.replace(' ', '-')}"


def merge_query_cost_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_warehouse_credit_rollups_for_baseline(
    items: list[AdaptiveWarehouseCreditRollup],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_query_cost_baselines_from_rollup(items: list[AdaptiveWarehouseCreditRollup]) -> list[QueryCostBaseline]:
    out: list[QueryCostBaseline] = []
    for item in items:
        derived = new_query_cost_baseline(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_query_cost_baseline(item: QueryCostBaseline) -> str:
    return classify_fallback_warehouse_credit_tier(item.weighted_total())
