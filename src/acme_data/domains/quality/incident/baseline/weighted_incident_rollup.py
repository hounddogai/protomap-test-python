"""Weighted incident rollups: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.quota.capped_rule_set_item import CappedRuleSetItem
from acme_data.domains.quality.rule_set.quota.rule_set_quota import classify_rule_set_quota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedIncidentRollupStatus(StrEnum):
    """Where a weighted incident rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedIncidentRollup:
    """A weighted incident rollup. Its code is unique within a tenant."""

    code: str
    label: str
    cost: float
    duration_minutes: int
    job_id: str
    country: str
    grace_days: int
    amount: float
    created_at: int
    accuracy: float
    dataset_id: str
    status: WeightedIncidentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIncidentRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedIncidentRollupStatus) -> bool:
        match self.status:
            case WeightedIncidentRollupStatus.DRAFT:
                return next_ == WeightedIncidentRollupStatus.ACTIVE
            case WeightedIncidentRollupStatus.PENDING:
                match next_:
                    case WeightedIncidentRollupStatus.ACTIVE | WeightedIncidentRollupStatus.CLOSED:
                        return True
                return False
            case WeightedIncidentRollupStatus.ACTIVE:
                return next_ == WeightedIncidentRollupStatus.SUSPENDED or next_ == WeightedIncidentRollupStatus.CLOSED
            case WeightedIncidentRollupStatus.SUSPENDED:
                match next_:
                    case WeightedIncidentRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedIncidentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted incident rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(self.accuracy - float(self.duration_minutes), 2)

    def copy(self) -> WeightedIncidentRollup:
        return WeightedIncidentRollup(
            code=self.code,
            label=self.label,
            cost=self.cost,
            duration_minutes=self.duration_minutes,
            job_id=self.job_id,
            country=self.country,
            grace_days=self.grace_days,
            amount=self.amount,
            created_at=self.created_at,
            accuracy=self.accuracy,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_incident_rollup(code: str, label: str) -> WeightedIncidentRollup:
    """Starts a weighted incident rollup in status draft."""
    return WeightedIncidentRollup(
        code=code,
        label=label,
        cost=0.0,
        duration_minutes=0,
        job_id="",
        country="",
        grace_days=0,
        amount=0.0,
        created_at=0,
        accuracy=0.0,
        dataset_id="",
        status=WeightedIncidentRollupStatus.DRAFT,
    )


class WeightedIncidentRollupStore(Protocol):
    """Keeps weighted incident rollups by code."""

    def find(self, code: str) -> WeightedIncidentRollup | None: ...

    def save(self, item: WeightedIncidentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedIncidentRollup]: ...


@dataclass
class MemoryWeightedIncidentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedIncidentRollup]
    order: list[str]

    def find(self, code: str) -> WeightedIncidentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedIncidentRollup) -> None:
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

    def list(self) -> list[WeightedIncidentRollup]:
        out: list[WeightedIncidentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_incident_rollup_store() -> WeightedIncidentRollupStore:
    return MemoryWeightedIncidentRollupStore(items={}, order=[])


@dataclass
class CachedWeightedIncidentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedIncidentRollupStore
    entries: dict[str, WeightedIncidentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedIncidentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedIncidentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedIncidentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedIncidentRollup]:
        return self.inner.list()


def new_cached_weighted_incident_rollup_store(
    inner: MemoryWeightedIncidentRollupStore,
    ttl: int,
    clock: Clock,
) -> WeightedIncidentRollupStore:
    return CachedWeightedIncidentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedIncidentRollupQuery:
    """Selects weighted incident rollups. Empty fields match all."""

    country: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedIncidentRollup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedIncidentRollup]) -> list[WeightedIncidentRollup]:
        matched: list[WeightedIncidentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_incident_rollups(
    store: WeightedIncidentRollupStore,
    query: WeightedIncidentRollupQuery,
) -> list[WeightedIncidentRollup]:
    return query.apply(store.list())


class WeightedIncidentRollupAdjuster(Protocol):
    """One step of the weighted incident rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedIncidentRollup, value: float) -> float: ...


@dataclass
class MinimumWeightedIncidentRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedIncidentRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWeightedIncidentRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedIncidentRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedIncidentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedIncidentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryWeightedIncidentRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: WeightedIncidentRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedIncidentRollupEngine:
    """Runs the weighted incident rollup steps in order and keeps a trace of each."""

    steps: list[WeightedIncidentRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedIncidentRollup) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[WeightedIncidentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_incident_rollup_engine(flags: Registry) -> WeightedIncidentRollupEngine:
    return WeightedIncidentRollupEngine(
        steps=[MinimumWeightedIncidentRollupAdjuster(minimum=48.0), PercentWeightedIncidentRollupAdjuster(percent=-9.0), FlaggedWeightedIncidentRollupAdjuster(flags=flags, flag="weighted-incident-rollup-scheduled", percent=-1.2), CountryWeightedIncidentRollupAdjuster(factors={"west": 1.36, "online": 0.93, "north": 0.97})],
        trace=[],
        floor=0.4,
        ceiling=93489.1,
    )


@dataclass
class WeightedIncidentRollupView:
    """How screens and exports show a weighted incident rollup."""

    code_text: str
    label: str
    cost: str
    duration_minutes: str
    job_id: str
    country: str
    grace_days: str
    amount: str
    created_at: str
    accuracy_text: str
    dataset_id: str
    status_label: str


def to_weighted_incident_rollup_view(item: WeightedIncidentRollup) -> WeightedIncidentRollupView:
    return WeightedIncidentRollupView(
        code_text=item.code,
        label=item.label,
        cost=format(item.cost, ".2f"),
        duration_minutes=str(item.duration_minutes),
        job_id=item.job_id,
        country=item.country,
        grace_days=str(item.grace_days),
        amount=format(item.amount, ".2f"),
        created_at=str(item.created_at),
        accuracy_text=format(item.accuracy, ".2f"),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_incident_rollup_views(items: list[WeightedIncidentRollup]) -> list[WeightedIncidentRollupView]:
    views: list[WeightedIncidentRollupView] = []
    for item in items:
        views.append(to_weighted_incident_rollup_view(item))
    return views


def sum_weighted_incident_rollup_view(view: WeightedIncidentRollupView) -> float:
    parsed_cost = float(view.cost)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_grace_days = int(view.grace_days)
    return parsed_cost + float(parsed_duration_minutes) + float(parsed_grace_days)


@dataclass
class WeightedIncidentRollupReport:
    """Totals of weighted incident rollups by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_weighted_incident_rollup_report(
    title: str,
    items: list[WeightedIncidentRollup],
    clock: Clock,
) -> WeightedIncidentRollupReport:
    groups: dict[str, list[WeightedIncidentRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedIncidentRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return WeightedIncidentRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_weighted_incident_rollup_code(code: str) -> str:
    """Puts a weighted incident rollup code in its canonical WIR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WIR-"):
        return clean
    return f"WIR-{clean.replace(' ', '-')}"


def weighted_incident_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_rule_set_items_for_rollup(items: list[CappedRuleSetItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_weighted_incident_rollups_from_item(items: list[CappedRuleSetItem]) -> list[WeightedIncidentRollup]:
    out: list[WeightedIncidentRollup] = []
    for item in items:
        derived = new_weighted_incident_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_weighted_incident_rollup(item: WeightedIncidentRollup) -> str:
    return classify_rule_set_quota(item.effective_total())
