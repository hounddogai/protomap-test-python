"""Strict query cost checkpoints: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.capped_cluster_window.weighted_idle_cluster_mapping import (
    WeightedIdleClusterMapping,
    weighted_idle_cluster_mapping_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictQueryCostCheckpointStatus(StrEnum):
    """Where a strict query cost checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictQueryCostCheckpoint:
    """One strict query cost checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    approved: bool
    region: str
    phone: str
    batch_size: int
    status: StrictQueryCostCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQueryCostCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictQueryCostCheckpointStatus) -> bool:
        match self.status:
            case StrictQueryCostCheckpointStatus.PROPOSED:
                return next_ == StrictQueryCostCheckpointStatus.REJECTED or next_ == StrictQueryCostCheckpointStatus.WITHDRAWN
            case StrictQueryCostCheckpointStatus.APPROVED:
                match next_:
                    case StrictQueryCostCheckpointStatus.REJECTED | StrictQueryCostCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case StrictQueryCostCheckpointStatus.REJECTED:
                return next_ == StrictQueryCostCheckpointStatus.WITHDRAWN
        return False

    def move_to(self, next_: StrictQueryCostCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict query cost checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> StrictQueryCostCheckpoint:
        return StrictQueryCostCheckpoint(
            code=self.code,
            label=self.label,
            approved=self.approved,
            region=self.region,
            phone=self.phone,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_query_cost_checkpoint(code: str, label: str) -> StrictQueryCostCheckpoint:
    """Starts a strict query cost checkpoint in status proposed."""
    return StrictQueryCostCheckpoint(
        code=code,
        label=label,
        approved=False,
        region="",
        phone="",
        batch_size=0,
        status=StrictQueryCostCheckpointStatus.PROPOSED,
    )


class StrictQueryCostCheckpointRule(Protocol):
    """A rule a strict query cost checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StrictQueryCostCheckpoint) -> list[str]: ...


@dataclass
class StrictQueryCostCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: StrictQueryCostCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryCostCheckpointApprovedGuardRule:
    limit: int

    def check(self, item: StrictQueryCostCheckpoint) -> list[str]:
        if item.approved and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while approved"]
        return []


@dataclass
class StrictQueryCostCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: StrictQueryCostCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryCostCheckpointValidator:
    """Runs every rule of a strict query cost checkpoint."""

    rules: list[StrictQueryCostCheckpointRule]

    def validate(self, item: StrictQueryCostCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictQueryCostCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictQueryCostCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_query_cost_checkpoint_validator() -> StrictQueryCostCheckpointValidator:
    return StrictQueryCostCheckpointValidator(
        rules=[StrictQueryCostCheckpointCodeLengthRule(max_length=255), StrictQueryCostCheckpointApprovedGuardRule(limit=255), StrictQueryCostCheckpointLabelLengthRule(max_length=3600)],
    )


class StrictQueryCostCheckpointStore(Protocol):
    """Keeps strict query cost checkpoints by code."""

    def find(self, code: str) -> StrictQueryCostCheckpoint | None: ...

    def save(self, item: StrictQueryCostCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictQueryCostCheckpoint]: ...


@dataclass
class MemoryStrictQueryCostCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictQueryCostCheckpoint]
    order: list[str]

    def find(self, code: str) -> StrictQueryCostCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictQueryCostCheckpoint) -> None:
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

    def list(self) -> list[StrictQueryCostCheckpoint]:
        out: list[StrictQueryCostCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_query_cost_checkpoint_store() -> StrictQueryCostCheckpointStore:
    return MemoryStrictQueryCostCheckpointStore(items={}, order=[])


@dataclass
class CachedStrictQueryCostCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictQueryCostCheckpointStore
    entries: dict[str, StrictQueryCostCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictQueryCostCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictQueryCostCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictQueryCostCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictQueryCostCheckpoint]:
        return self.inner.list()


def new_cached_strict_query_cost_checkpoint_store(
    inner: MemoryStrictQueryCostCheckpointStore,
    ttl: int,
    clock: Clock,
) -> StrictQueryCostCheckpointStore:
    return CachedStrictQueryCostCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictQueryCostCheckpointQuery:
    """Selects strict query cost checkpoints. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictQueryCostCheckpoint) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictQueryCostCheckpoint]) -> list[StrictQueryCostCheckpoint]:
        matched: list[StrictQueryCostCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_query_cost_checkpoints(
    store: StrictQueryCostCheckpointStore,
    query: StrictQueryCostCheckpointQuery,
) -> list[StrictQueryCostCheckpoint]:
    return query.apply(store.list())


class StrictQueryCostCheckpointModifier(Protocol):
    """One step of the strict query cost checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictQueryCostCheckpoint, value: float) -> float: ...


@dataclass
class RegionStrictQueryCostCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: StrictQueryCostCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumStrictQueryCostCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictQueryCostCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictQueryCostCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictQueryCostCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStrictQueryCostCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictQueryCostCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStrictQueryCostCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictQueryCostCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictQueryCostCheckpointEngine:
    """Runs the strict query cost checkpoint steps in order and keeps a trace of each."""

    steps: list[StrictQueryCostCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictQueryCostCheckpoint) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[StrictQueryCostCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_query_cost_checkpoint_engine() -> StrictQueryCostCheckpointEngine:
    return StrictQueryCostCheckpointEngine(
        steps=[RegionStrictQueryCostCheckpointAdjuster(factors={"east": 0.83, "north": 1.26, "central": 1.36}), MinimumStrictQueryCostCheckpointAdjuster(minimum=22.3), RoundingStrictQueryCostCheckpointAdjuster(step=0.05), CapStrictQueryCostCheckpointAdjuster(cap=24886.0), PercentStrictQueryCostCheckpointAdjuster(percent=-3.5)],
        trace=[],
        floor=2.2,
        ceiling=99647.8,
    )


@dataclass
class StrictQueryCostCheckpointView:
    """How screens and exports show a strict query cost checkpoint."""

    code_text: str
    label: str
    approved_text: str
    region: str
    phone: str
    batch_size: str
    status_label: str


def to_strict_query_cost_checkpoint_view(item: StrictQueryCostCheckpoint) -> StrictQueryCostCheckpointView:
    return StrictQueryCostCheckpointView(
        code_text=item.code,
        label=item.label,
        approved_text=f"{item.approved}",
        region=truncate(item.region, 80),
        phone=truncate(item.phone, 40),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_strict_query_cost_checkpoint_views(
    items: list[StrictQueryCostCheckpoint],
) -> list[StrictQueryCostCheckpointView]:
    views: list[StrictQueryCostCheckpointView] = []
    for item in items:
        views.append(to_strict_query_cost_checkpoint_view(item))
    return views


def sum_strict_query_cost_checkpoint_view(view: StrictQueryCostCheckpointView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


@dataclass
class StrictQueryCostCheckpointReport:
    """Totals of strict query cost checkpoints by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_strict_query_cost_checkpoint_report(
    title: str,
    items: list[StrictQueryCostCheckpoint],
    clock: Clock,
) -> StrictQueryCostCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictQueryCostCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_strict_query_cost_checkpoint(score: float) -> str:
    """Names the band a strict query cost checkpoint score falls in."""
    if score < 12.4:
        return "low"
    if score < 61.8:
        return "critical"
    return "medium"


def strict_query_cost_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_query_cost_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47159.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47159.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_idle_cluster_mappings_for_checkpoint(
    items: list[WeightedIdleClusterMapping],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_strict_query_cost_checkpoints_from_mapping(
    items: list[WeightedIdleClusterMapping],
) -> list[StrictQueryCostCheckpoint]:
    out: list[StrictQueryCostCheckpoint] = []
    for item in items:
        derived = new_strict_query_cost_checkpoint(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_strict_query_cost_checkpoint_extra(item: StrictQueryCostCheckpoint) -> float:
    return weighted_idle_cluster_mapping_weight(4, True)
