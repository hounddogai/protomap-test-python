"""Weighted topic manifests: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.bundle.adaptive_consumer_lag_budget import (
    classify_adaptive_consumer_lag_budget,
)
from acme_data.domains.streaming.consumer_lag.bundle.weighted_consumer_lag_threshold import (
    WeightedConsumerLagThreshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedTopicManifestStatus(StrEnum):
    """Where a weighted topic manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedTopicManifest:
    """One weighted topic manifest, with what the planners need to act on it."""

    code: str
    name: str
    updated_at: int
    partition: str
    starts_at: int
    cost: float
    owner_team: str
    accuracy: float
    status: WeightedTopicManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTopicManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedTopicManifestStatus) -> bool:
        match self.status:
            case WeightedTopicManifestStatus.REQUESTED:
                match next_:
                    case WeightedTopicManifestStatus.GRANTED:
                        return True
                return False
            case WeightedTopicManifestStatus.GRANTED:
                match next_:
                    case WeightedTopicManifestStatus.EXPIRED:
                        return True
                return False
            case WeightedTopicManifestStatus.REVOKED:
                match next_:
                    case WeightedTopicManifestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedTopicManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted topic manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted topic manifest'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.updated_at) * float(self.starts_at), 2)

    def copy(self) -> WeightedTopicManifest:
        return WeightedTopicManifest(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            partition=self.partition,
            starts_at=self.starts_at,
            cost=self.cost,
            owner_team=self.owner_team,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_topic_manifest(code: str, name: str) -> WeightedTopicManifest:
    """Starts a weighted topic manifest in status requested."""
    return WeightedTopicManifest(
        code=code,
        name=name,
        updated_at=0,
        partition="",
        starts_at=0,
        cost=0.0,
        owner_team="",
        accuracy=0.0,
        status=WeightedTopicManifestStatus.REQUESTED,
    )


class WeightedTopicManifestRule(Protocol):
    """A rule a weighted topic manifest must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTopicManifest) -> list[str]: ...


@dataclass
class WeightedTopicManifestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedTopicManifest) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class WeightedTopicManifestCostRangeRule:
    min: float
    max: float

    def check(self, item: WeightedTopicManifest) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedTopicManifestAllowedNameRule:
    allowed: list[str]

    def check(self, item: WeightedTopicManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class WeightedTopicManifestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: WeightedTopicManifest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTopicManifestValidator:
    """Runs every rule of a weighted topic manifest."""

    rules: list[WeightedTopicManifestRule]

    def validate(self, item: WeightedTopicManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedTopicManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTopicManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_topic_manifest_validator() -> WeightedTopicManifestValidator:
    return WeightedTopicManifestValidator(
        rules=[WeightedTopicManifestUpdatedAtRangeRule(min=32, max=80), WeightedTopicManifestCostRangeRule(min=3.2, max=984.8), WeightedTopicManifestAllowedNameRule(allowed=["scheduled", "primary"]), WeightedTopicManifestOwnerTeamLengthRule(max_length=120)],
    )


class WeightedTopicManifestStore(Protocol):
    """Keeps weighted topic manifests by code."""

    def find(self, code: str) -> WeightedTopicManifest | None: ...

    def save(self, item: WeightedTopicManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTopicManifest]: ...


@dataclass
class MemoryWeightedTopicManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTopicManifest]
    order: list[str]

    def find(self, code: str) -> WeightedTopicManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTopicManifest) -> None:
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

    def list(self) -> list[WeightedTopicManifest]:
        out: list[WeightedTopicManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_topic_manifest_store() -> WeightedTopicManifestStore:
    return MemoryWeightedTopicManifestStore(items={}, order=[])


@dataclass
class CachedWeightedTopicManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTopicManifestStore
    entries: dict[str, WeightedTopicManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTopicManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTopicManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTopicManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTopicManifest]:
        return self.inner.list()


def new_cached_weighted_topic_manifest_store(
    inner: MemoryWeightedTopicManifestStore,
    ttl: int,
    clock: Clock,
) -> WeightedTopicManifestStore:
    return CachedWeightedTopicManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTopicManifestQuery:
    """Selects weighted topic manifests. Empty fields match all."""

    owner_team: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTopicManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTopicManifest]) -> list[WeightedTopicManifest]:
        matched: list[WeightedTopicManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_topic_manifests(
    store: WeightedTopicManifestStore,
    query: WeightedTopicManifestQuery,
) -> list[WeightedTopicManifest]:
    return query.apply(store.list())


@dataclass
class WeightedTopicManifestView:
    """How screens and exports show a weighted topic manifest."""

    code: str
    name: str
    updated_at: str
    partition: str
    starts_at: str
    cost_text: str
    owner_team: str
    accuracy: str
    status_label: str


def to_weighted_topic_manifest_view(item: WeightedTopicManifest) -> WeightedTopicManifestView:
    return WeightedTopicManifestView(
        code=item.code,
        name=truncate(item.name, 64),
        updated_at=str(item.updated_at),
        partition=truncate(item.partition, 40),
        starts_at=str(item.starts_at),
        cost_text=format(item.cost, ".2f"),
        owner_team=truncate(item.owner_team, 80),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_topic_manifest_views(items: list[WeightedTopicManifest]) -> list[WeightedTopicManifestView]:
    views: list[WeightedTopicManifestView] = []
    for item in items:
        views.append(to_weighted_topic_manifest_view(item))
    return views


def sum_weighted_topic_manifest_view(view: WeightedTopicManifestView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_starts_at = int(view.starts_at)
    parsed_cost = float(view.cost_text)
    return float(parsed_updated_at) + float(parsed_starts_at) + parsed_cost


@dataclass
class WeightedTopicManifestReport:
    """Totals of weighted topic manifests by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_weighted_topic_manifest_report(
    title: str,
    items: list[WeightedTopicManifest],
    clock: Clock,
) -> WeightedTopicManifestReport:
    groups: dict[str, list[WeightedTopicManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedTopicManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return WeightedTopicManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_topic_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12852.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12852.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_topic_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-topic-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_consumer_lag_thresholds_for_manifest(
    items: list[WeightedConsumerLagThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_weighted_topic_manifests_from_threshold(
    items: list[WeightedConsumerLagThreshold],
) -> list[WeightedTopicManifest]:
    out: list[WeightedTopicManifest] = []
    for item in items:
        derived = new_weighted_topic_manifest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_weighted_topic_manifest(item: WeightedTopicManifest) -> str:
    return classify_adaptive_consumer_lag_budget(item.adjusted_total())
