"""Rollback groups: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.threshold.deployment_forecast import classify_deployment_forecast
from acme_data.domains.mlops.deployment.threshold.primary_deployment_ledger import PrimaryDeploymentLedger
from acme_data.domains.mlops.shadow.targets.tiered_shadow_bundle import TieredShadowBundle
from acme_data.domains.mlops.shadow.targets.weighted_shadow_milestone import weighted_shadow_milestone_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackGroupStatus(StrEnum):
    """Where a rollback group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackGroup:
    """A rollback group. Its code is unique within a tenant."""

    code: str
    label: str
    notes: str
    updated_at: int
    model_id: str
    sample_rate: float
    cost: float
    timezone: str
    batch_size: int
    rate: float
    pinned: bool
    status: RollbackGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackGroupStatus) -> bool:
        match self.status:
            case RollbackGroupStatus.PROPOSED:
                match next_:
                    case RollbackGroupStatus.WITHDRAWN:
                        return True
                return False
            case RollbackGroupStatus.APPROVED:
                return next_ == RollbackGroupStatus.WITHDRAWN
            case RollbackGroupStatus.REJECTED:
                return next_ == RollbackGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollbackGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.batch_size) - self.sample_rate, 2)

    def copy(self) -> RollbackGroup:
        return RollbackGroup(
            code=self.code,
            label=self.label,
            notes=self.notes,
            updated_at=self.updated_at,
            model_id=self.model_id,
            sample_rate=self.sample_rate,
            cost=self.cost,
            timezone=self.timezone,
            batch_size=self.batch_size,
            rate=self.rate,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_group(code: str, label: str) -> RollbackGroup:
    """Starts a rollback group in status proposed."""
    return RollbackGroup(
        code=code,
        label=label,
        notes="",
        updated_at=0,
        model_id="",
        sample_rate=0.0,
        cost=0.0,
        timezone="",
        batch_size=0,
        rate=0.0,
        pinned=False,
        status=RollbackGroupStatus.PROPOSED,
    )


class RollbackGroupStore(Protocol):
    """Keeps rollback groups by code."""

    def find(self, code: str) -> RollbackGroup | None: ...

    def save(self, item: RollbackGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackGroup]: ...


@dataclass
class MemoryRollbackGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackGroup]
    order: list[str]

    def find(self, code: str) -> RollbackGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackGroup) -> None:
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

    def list(self) -> list[RollbackGroup]:
        out: list[RollbackGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_group_store() -> RollbackGroupStore:
    return MemoryRollbackGroupStore(items={}, order=[])


@dataclass
class CachedRollbackGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackGroupStore
    entries: dict[str, RollbackGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackGroup]:
        return self.inner.list()


def new_cached_rollback_group_store(inner: MemoryRollbackGroupStore, ttl: int, clock: Clock) -> RollbackGroupStore:
    return CachedRollbackGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackGroupQuery:
    """Selects rollback groups. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackGroup]) -> list[RollbackGroup]:
        matched: list[RollbackGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_groups(store: RollbackGroupStore, query: RollbackGroupQuery) -> list[RollbackGroup]:
    return query.apply(store.list())


class RollbackGroupAdjuster(Protocol):
    """One step of the rollback group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackGroup, value: float) -> float: ...


@dataclass
class RoundingRollbackGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollbackGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRollbackGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRollbackGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollbackGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollbackGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollbackGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollbackGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollbackGroupEngine:
    """Runs the rollback group steps in order and keeps a trace of each."""

    steps: list[RollbackGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollbackGroup) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rollback_group_engine(flags: Registry) -> RollbackGroupEngine:
    return RollbackGroupEngine(
        steps=[RoundingRollbackGroupAdjuster(step=1.0), FlaggedRollbackGroupAdjuster(flags=flags, flag="rollback-group-pending", percent=4.7), LabelRollbackGroupAdjuster(factors={"south": 0.98, "east": 1.02}), TieredRollbackGroupAdjuster(bounds=[1203.0, 6273.0, 8944.0], rates=[0.93, 1.06, 1.17]), MinimumRollbackGroupAdjuster(minimum=37.6), CapRollbackGroupAdjuster(cap=23631.0)],
        trace=[],
        floor=4.6,
        ceiling=36746.1,
    )


@dataclass
class RollbackGroupView:
    """How screens and exports show a rollback group."""

    code_text: str
    label_text: str
    notes: str
    updated_at_text: str
    model_id: str
    sample_rate: str
    cost: str
    timezone: str
    batch_size: str
    rate: str
    pinned: str
    status_label: str


def to_rollback_group_view(item: RollbackGroup) -> RollbackGroupView:
    return RollbackGroupView(
        code_text=item.code,
        label_text=item.label,
        notes=item.notes,
        updated_at_text=str(item.updated_at),
        model_id=truncate(item.model_id, 64),
        sample_rate=format(item.sample_rate, ".2f"),
        cost=format(item.cost, ".2f"),
        timezone=item.timezone,
        batch_size=str(item.batch_size),
        rate=format(item.rate, ".2f"),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_rollback_group_views(items: list[RollbackGroup]) -> list[RollbackGroupView]:
    views: list[RollbackGroupView] = []
    for item in items:
        views.append(to_rollback_group_view(item))
    return views


def sum_rollback_group_view(view: RollbackGroupView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_cost = float(view.cost)
    return float(parsed_updated_at) + parsed_sample_rate + parsed_cost


@dataclass
class RollbackGroupReport:
    """Totals of rollback groups by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rollback_group_report(title: str, items: list[RollbackGroup], clock: Clock) -> RollbackGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return RollbackGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rollback_group_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_rollback_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_shadow_bundles_for_group(items: list[TieredShadowBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_rollback_groups_from_bundle(items: list[TieredShadowBundle]) -> list[RollbackGroup]:
    out: list[RollbackGroup] = []
    for item in items:
        derived = new_rollback_group(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_rollback_group(item: RollbackGroup) -> str:
    return weighted_shadow_milestone_bucket(item.projected_value())


def summarize_primary_deployment_ledgers_for_group(items: list[PrimaryDeploymentLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rollback_groups_from_ledger(items: list[PrimaryDeploymentLedger]) -> list[RollbackGroup]:
    out: list[RollbackGroup] = []
    for item in items:
        derived = new_rollback_group(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_rollback_group(item: RollbackGroup) -> str:
    return classify_deployment_forecast(item.projected_value())
