"""Query cost targets: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.quota.chargeback_manifest import (
    ChargebackManifest,
    classify_chargeback_manifest,
)
from acme_data.domains.costops.warehouse_credit.preference.seasonal_warehouse_credit_notice import (
    classify_seasonal_warehouse_credit_notice,
)
from acme_data.domains.costops.warehouse_credit.preference.warehouse_credit_preference import (
    WarehouseCreditPreference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class QueryCostTargetStatus(StrEnum):
    """Where a query cost target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QueryCostTarget:
    """A query cost target as the query cost team keeps it."""

    code: str
    title: str
    drift: float
    ratio: float
    discount: float
    limit: int
    attributes: dict[str, str]
    status: QueryCostTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QueryCostTargetStatus) -> bool:
        match self.status:
            case QueryCostTargetStatus.OPEN:
                match next_:
                    case QueryCostTargetStatus.REOPENED:
                        return True
                return False
            case QueryCostTargetStatus.IN_REVIEW:
                match next_:
                    case QueryCostTargetStatus.RESOLVED | QueryCostTargetStatus.REOPENED:
                        return True
                return False
            case QueryCostTargetStatus.RESOLVED:
                return next_ == QueryCostTargetStatus.ARCHIVED
            case QueryCostTargetStatus.REOPENED:
                match next_:
                    case QueryCostTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(self.drift - float(self.limit), 2)

    def copy(self) -> QueryCostTarget:
        return QueryCostTarget(
            code=self.code,
            title=self.title,
            drift=self.drift,
            ratio=self.ratio,
            discount=self.discount,
            limit=self.limit,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_cost_target(code: str, title: str) -> QueryCostTarget:
    """Starts a query cost target in status open."""
    return QueryCostTarget(
        code=code,
        title=title,
        drift=0.0,
        ratio=0.0,
        discount=0.0,
        limit=0,
        attributes={},
        status=QueryCostTargetStatus.OPEN,
    )


class QueryCostTargetRule(Protocol):
    """A rule a query cost target must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostTarget) -> list[str]: ...


@dataclass
class QueryCostTargetLimitRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostTarget) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostTargetRatioRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostTarget) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostTargetTitleLengthRule:
    max_length: int

    def check(self, item: QueryCostTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostTargetValidator:
    """Runs every rule of a query cost target."""

    rules: list[QueryCostTargetRule]

    def validate(self, item: QueryCostTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_target_validator() -> QueryCostTargetValidator:
    return QueryCostTargetValidator(
        rules=[QueryCostTargetLimitRangeRule(min=16, max=1000), QueryCostTargetRatioRangeRule(min=5.2, max=2011.3), QueryCostTargetTitleLengthRule(max_length=32)],
    )


class QueryCostTargetStore(Protocol):
    """Keeps query cost targets by code."""

    def find(self, code: str) -> QueryCostTarget | None: ...

    def save(self, item: QueryCostTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostTarget]: ...


@dataclass
class MemoryQueryCostTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostTarget]
    order: list[str]

    def find(self, code: str) -> QueryCostTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostTarget) -> None:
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

    def list(self) -> list[QueryCostTarget]:
        out: list[QueryCostTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_target_store() -> QueryCostTargetStore:
    return MemoryQueryCostTargetStore(items={}, order=[])


@dataclass
class CachedQueryCostTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostTargetStore
    entries: dict[str, QueryCostTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostTarget]:
        return self.inner.list()


def new_cached_query_cost_target_store(
    inner: MemoryQueryCostTargetStore,
    ttl: int,
    clock: Clock,
) -> QueryCostTargetStore:
    return CachedQueryCostTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostTargetQuery:
    """Selects query cost targets. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostTarget]) -> list[QueryCostTarget]:
        matched: list[QueryCostTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_targets(store: QueryCostTargetStore, query: QueryCostTargetQuery) -> list[QueryCostTarget]:
    return query.apply(store.list())


class QueryCostTargetAdjuster(Protocol):
    """One step of the query cost target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostTarget, value: float) -> float: ...


@dataclass
class RoundingQueryCostTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleQueryCostTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QueryCostTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedQueryCostTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentQueryCostTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryCostTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryCostTargetEngine:
    """Runs the query cost target steps in order and keeps a trace of each."""

    steps: list[QueryCostTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryCostTarget) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_cost_target_engine(flags: Registry) -> QueryCostTargetEngine:
    return QueryCostTargetEngine(
        steps=[RoundingQueryCostTargetAdjuster(step=0.05), TitleQueryCostTargetAdjuster(factors={"north": 0.76, "south": 0.78}), FlaggedQueryCostTargetAdjuster(flags=flags, flag="query-cost-target-capped", percent=-8.5), PercentQueryCostTargetAdjuster(percent=13.5), MinimumQueryCostTargetAdjuster(minimum=1.0)],
        trace=[],
        floor=0.2,
        ceiling=67239.9,
    )


@dataclass
class QueryCostTargetWorkflow:
    """Moves query cost targets through their life cycle and keeps a journal of what it did."""

    store: QueryCostTargetStore
    validator: QueryCostTargetValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost target {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost target {code} not found")
        result = self.engine.evaluate(item)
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


def new_query_cost_target_workflow(
    store: QueryCostTargetStore,
    clock: Clock,
    flags: Registry,
) -> QueryCostTargetWorkflow:
    return QueryCostTargetWorkflow(
        store=store,
        validator=default_query_cost_target_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_target_engine(flags),
    )


def normalize_query_cost_target_code(code: str) -> str:
    """Puts a query cost target code in its canonical QCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCT-"):
        return clean
    return f"QCT-{clean.replace(' ', '-')}"


def merge_query_cost_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_chargeback_manifests_for_target(items: list[ChargebackManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_query_cost_targets_from_manifest(items: list[ChargebackManifest]) -> list[QueryCostTarget]:
    out: list[QueryCostTarget] = []
    for item in items:
        derived = new_query_cost_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_query_cost_target(item: QueryCostTarget) -> str:
    return classify_chargeback_manifest(item.weighted_load())


def summarize_warehouse_credit_preferences_for_target(items: list[WarehouseCreditPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_query_cost_targets_from_preference(items: list[WarehouseCreditPreference]) -> list[QueryCostTarget]:
    out: list[QueryCostTarget] = []
    for item in items:
        derived = new_query_cost_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_query_cost_target(item: QueryCostTarget) -> str:
    return classify_seasonal_warehouse_credit_notice(item.weighted_load())
