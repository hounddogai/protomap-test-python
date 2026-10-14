"""Check run variances: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.mapping.rule_set_entry import RuleSetEntry
from acme_data.domains.quality.rule_set.mapping.rule_set_mapping import classify_rule_set_mapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class CheckRunVarianceStatus(StrEnum):
    """Where a check run variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CheckRunVariance:
    """The record of a check run variance and its current status."""

    code: str
    name: str
    region: str
    schema_version: int
    budget: float
    floor_value: float
    country: str
    status: CheckRunVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CheckRunVarianceStatus) -> bool:
        match self.status:
            case CheckRunVarianceStatus.OPEN:
                match next_:
                    case CheckRunVarianceStatus.IN_REVIEW | CheckRunVarianceStatus.REOPENED:
                        return True
                return False
            case CheckRunVarianceStatus.IN_REVIEW:
                match next_:
                    case CheckRunVarianceStatus.REOPENED:
                        return True
                return False
            case CheckRunVarianceStatus.RESOLVED:
                return next_ == CheckRunVarianceStatus.REOPENED
            case CheckRunVarianceStatus.REOPENED:
                match next_:
                    case CheckRunVarianceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(self.budget - float(self.schema_version), 2)

    def copy(self) -> CheckRunVariance:
        return CheckRunVariance(
            code=self.code,
            name=self.name,
            region=self.region,
            schema_version=self.schema_version,
            budget=self.budget,
            floor_value=self.floor_value,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_check_run_variance(code: str, name: str) -> CheckRunVariance:
    """Starts a check run variance in status open."""
    return CheckRunVariance(
        code=code,
        name=name,
        region="",
        schema_version=0,
        budget=0.0,
        floor_value=0.0,
        country="",
        status=CheckRunVarianceStatus.OPEN,
    )


class CheckRunVarianceStore(Protocol):
    """Keeps check run variances by code."""

    def find(self, code: str) -> CheckRunVariance | None: ...

    def save(self, item: CheckRunVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunVariance]: ...


@dataclass
class MemoryCheckRunVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunVariance]
    order: list[str]

    def find(self, code: str) -> CheckRunVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunVariance) -> None:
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

    def list(self) -> list[CheckRunVariance]:
        out: list[CheckRunVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_variance_store() -> CheckRunVarianceStore:
    return MemoryCheckRunVarianceStore(items={}, order=[])


@dataclass
class CachedCheckRunVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunVarianceStore
    entries: dict[str, CheckRunVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunVariance]:
        return self.inner.list()


def new_cached_check_run_variance_store(
    inner: MemoryCheckRunVarianceStore,
    ttl: int,
    clock: Clock,
) -> CheckRunVarianceStore:
    return CachedCheckRunVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunVarianceQuery:
    """Selects check run variances. Empty fields match all."""

    region: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunVariance) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunVariance]) -> list[CheckRunVariance]:
        matched: list[CheckRunVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_variances(store: CheckRunVarianceStore, query: CheckRunVarianceQuery) -> list[CheckRunVariance]:
    return query.apply(store.list())


class CheckRunVarianceFactor(Protocol):
    """One step of the check run variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunVariance, value: float) -> float: ...


@dataclass
class CheckRunVarianceSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: CheckRunVariance, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class TieredCheckRunVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCheckRunVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunVarianceEngine:
    """Runs the check run variance steps in order and keeps a trace of each."""

    steps: list[CheckRunVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CheckRunVariance) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[CheckRunVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_check_run_variance_engine(flags: Registry) -> CheckRunVarianceEngine:
    return CheckRunVarianceEngine(
        steps=[CheckRunVarianceSchemaVersionOffsetAdjuster(weight=0.97), TieredCheckRunVarianceAdjuster(bounds=[22.0, 681.0, 759.0, 2108.0], rates=[1.05, 1.09, 0.84, 0.97]), FlaggedCheckRunVarianceAdjuster(flags=flags, flag="check-run-variance-weighted", percent=6.6)],
        trace=[],
        floor=0.7,
        ceiling=23381.2,
    )


@dataclass
class CheckRunVarianceView:
    """How screens and exports show a check run variance."""

    code: str
    name: str
    region: str
    schema_version: str
    budget: str
    floor_value: str
    country_text: str
    status_label: str


def to_check_run_variance_view(item: CheckRunVariance) -> CheckRunVarianceView:
    return CheckRunVarianceView(
        code=item.code,
        name=truncate(item.name, 80),
        region=item.region,
        schema_version=str(item.schema_version),
        budget=format(item.budget, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        country_text=truncate(item.country, 80),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_variance_views(items: list[CheckRunVariance]) -> list[CheckRunVarianceView]:
    views: list[CheckRunVarianceView] = []
    for item in items:
        views.append(to_check_run_variance_view(item))
    return views


def sum_check_run_variance_view(view: CheckRunVarianceView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_budget = float(view.budget)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_schema_version) + parsed_budget + parsed_floor_value


def check_run_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_check_run_variance(score: float) -> str:
    """Names the band a check run variance score falls in."""
    if score < 73.8:
        return "critical"
    if score < 77.6:
        return "low"
    return "high"


def check_run_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25778.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25778.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rule_set_entries_for_variance(items: list[RuleSetEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_check_run_variances_from_entry(items: list[RuleSetEntry]) -> list[CheckRunVariance]:
    out: list[CheckRunVariance] = []
    for item in items:
        derived = new_check_run_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_check_run_variance(item: CheckRunVariance) -> str:
    return classify_rule_set_mapping(item.effective_value())
