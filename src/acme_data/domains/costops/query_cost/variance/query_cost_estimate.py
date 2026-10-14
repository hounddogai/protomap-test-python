"""Query cost estimates: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class QueryCostEstimateStatus(StrEnum):
    """Where a query cost estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryCostEstimate:
    """The record of a query cost estimate and its current status."""

    code: str
    label: str
    feature_name: str
    description: str
    window_days: int
    schema_version: int
    drift: float
    reviewer: str
    owner_team: str
    status: QueryCostEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryCostEstimateStatus) -> bool:
        match self.status:
            case QueryCostEstimateStatus.NEW:
                return next_ == QueryCostEstimateStatus.RUNNING
            case QueryCostEstimateStatus.QUEUED:
                return next_ == QueryCostEstimateStatus.FAILED
            case QueryCostEstimateStatus.RUNNING:
                match next_:
                    case QueryCostEstimateStatus.DONE:
                        return True
                return False
            case QueryCostEstimateStatus.DONE:
                return next_ == QueryCostEstimateStatus.FAILED
        return False

    def move_to(self, next_: QueryCostEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(float(self.schema_version) + self.drift, 2)

    def copy(self) -> QueryCostEstimate:
        return QueryCostEstimate(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            description=self.description,
            window_days=self.window_days,
            schema_version=self.schema_version,
            drift=self.drift,
            reviewer=self.reviewer,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_query_cost_estimate(code: str, label: str) -> QueryCostEstimate:
    """Starts a query cost estimate in status new."""
    return QueryCostEstimate(
        code=code,
        label=label,
        feature_name="",
        description="",
        window_days=0,
        schema_version=0,
        drift=0.0,
        reviewer="",
        owner_team="",
        status=QueryCostEstimateStatus.NEW,
    )


class QueryCostEstimateRule(Protocol):
    """A rule a query cost estimate must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostEstimate) -> list[str]: ...


@dataclass
class QueryCostEstimateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostEstimate) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostEstimateLabelLengthRule:
    max_length: int

    def check(self, item: QueryCostEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostEstimateRequiredDescriptionRule:
    message: str

    def check(self, item: QueryCostEstimate) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostEstimateDescriptionLengthRule:
    max_length: int

    def check(self, item: QueryCostEstimate) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostEstimateValidator:
    """Runs every rule of a query cost estimate."""

    rules: list[QueryCostEstimateRule]

    def validate(self, item: QueryCostEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_estimate_validator() -> QueryCostEstimateValidator:
    return QueryCostEstimateValidator(
        rules=[QueryCostEstimateSchemaVersionRangeRule(min=80, max=3600), QueryCostEstimateLabelLengthRule(max_length=86400), QueryCostEstimateRequiredDescriptionRule(message="query cost estimate needs an entry"), QueryCostEstimateDescriptionLengthRule(max_length=255)],
    )


class QueryCostEstimateStore(Protocol):
    """Keeps query cost estimates by code."""

    def find(self, code: str) -> QueryCostEstimate | None: ...

    def save(self, item: QueryCostEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostEstimate]: ...


@dataclass
class MemoryQueryCostEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostEstimate]
    order: list[str]

    def find(self, code: str) -> QueryCostEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostEstimate) -> None:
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

    def list(self) -> list[QueryCostEstimate]:
        out: list[QueryCostEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_estimate_store() -> QueryCostEstimateStore:
    return MemoryQueryCostEstimateStore(items={}, order=[])


@dataclass
class CachedQueryCostEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostEstimateStore
    entries: dict[str, QueryCostEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostEstimate]:
        return self.inner.list()


def new_cached_query_cost_estimate_store(
    inner: MemoryQueryCostEstimateStore,
    ttl: int,
    clock: Clock,
) -> QueryCostEstimateStore:
    return CachedQueryCostEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostEstimateQuery:
    """Selects query cost estimates. Empty fields match all."""

    owner_team: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostEstimate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostEstimate]) -> list[QueryCostEstimate]:
        matched: list[QueryCostEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_estimates(
    store: QueryCostEstimateStore,
    query: QueryCostEstimateQuery,
) -> list[QueryCostEstimate]:
    return query.apply(store.list())


class QueryCostEstimateFactor(Protocol):
    """One step of the query cost estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostEstimate, value: float) -> float: ...


@dataclass
class TieredQueryCostEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentQueryCostEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQueryCostEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryCostEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryCostEstimateEngine:
    """Runs the query cost estimate steps in order and keeps a trace of each."""

    steps: list[QueryCostEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryCostEstimate) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_cost_estimate_engine(flags: Registry) -> QueryCostEstimateEngine:
    return QueryCostEstimateEngine(
        steps=[TieredQueryCostEstimateAdjuster(bounds=[1022.0, 3265.0, 5862.0], rates=[1.07, 1.07, 1.14]), PercentQueryCostEstimateAdjuster(percent=-7.8), FlaggedQueryCostEstimateAdjuster(flags=flags, flag="query-cost-estimate-capped", percent=5.8), MinimumQueryCostEstimateAdjuster(minimum=4.7)],
        trace=[],
        floor=2.3,
        ceiling=6638.2,
    )


@dataclass
class QueryCostEstimateView:
    """How screens and exports show a query cost estimate."""

    code: str
    label: str
    feature_name_text: str
    description_text: str
    window_days: str
    schema_version_text: str
    drift: str
    reviewer: str
    owner_team: str
    status_label: str


def to_query_cost_estimate_view(item: QueryCostEstimate) -> QueryCostEstimateView:
    return QueryCostEstimateView(
        code=truncate(item.code, 64),
        label=item.label,
        feature_name_text=item.feature_name,
        description_text=truncate(item.description, 40),
        window_days=str(item.window_days),
        schema_version_text=str(item.schema_version),
        drift=format(item.drift, ".2f"),
        reviewer=item.reviewer,
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_estimate_views(items: list[QueryCostEstimate]) -> list[QueryCostEstimateView]:
    views: list[QueryCostEstimateView] = []
    for item in items:
        views.append(to_query_cost_estimate_view(item))
    return views


def sum_query_cost_estimate_view(view: QueryCostEstimateView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_schema_version = int(view.schema_version_text)
    parsed_drift = float(view.drift)
    return float(parsed_window_days) + float(parsed_schema_version) + parsed_drift


@dataclass
class QueryCostEstimateCoordinator:
    """Moves query cost estimates through their life cycle and keeps a journal of what it did."""

    store: QueryCostEstimateStore
    validator: QueryCostEstimateValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostEstimateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostEstimateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost estimate {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_query_cost_estimate_coordinator(
    store: QueryCostEstimateStore,
    clock: Clock,
    flags: Registry,
) -> QueryCostEstimateCoordinator:
    return QueryCostEstimateCoordinator(
        store=store,
        validator=default_query_cost_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_estimate_engine(flags),
    )


def merge_query_cost_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_query_cost_estimate(score: float) -> str:
    """Names the band a query cost estimate score falls in."""
    if score < 33.6:
        return "watch"
    if score < 34.1:
        return "low"
    if score < 34.9:
        return "medium"
    return "critical"


def query_cost_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def query_cost_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68260.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68260.0:
            break
        spent += amount
        accepted += 1
    return accepted
