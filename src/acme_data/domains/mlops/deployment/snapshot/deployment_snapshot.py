"""Deployment snapshots: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_review.batched_training_run_batch import BatchedTrainingRunBatch
from acme_data.domains.mlops.training_run.run_review.tiered_training_run_review import (
    tiered_training_run_review_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeploymentSnapshotStatus(StrEnum):
    """Where a deployment snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentSnapshot:
    """The record of a deployment snapshot and its current status."""

    code: str
    name: str
    cost: float
    ends_at: int
    accuracy: float
    weight: float
    ceiling: float
    status: DeploymentSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentSnapshotStatus) -> bool:
        match self.status:
            case DeploymentSnapshotStatus.PLANNED:
                return next_ == DeploymentSnapshotStatus.IN_PROGRESS or next_ == DeploymentSnapshotStatus.COMPLETED
            case DeploymentSnapshotStatus.SCHEDULED:
                match next_:
                    case DeploymentSnapshotStatus.CANCELLED:
                        return True
                return False
            case DeploymentSnapshotStatus.IN_PROGRESS:
                match next_:
                    case DeploymentSnapshotStatus.COMPLETED | DeploymentSnapshotStatus.CANCELLED:
                        return True
                return False
            case DeploymentSnapshotStatus.COMPLETED:
                match next_:
                    case DeploymentSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(self.ceiling * self.cost, 2)

    def copy(self) -> DeploymentSnapshot:
        return DeploymentSnapshot(
            code=self.code,
            name=self.name,
            cost=self.cost,
            ends_at=self.ends_at,
            accuracy=self.accuracy,
            weight=self.weight,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_snapshot(code: str, name: str) -> DeploymentSnapshot:
    """Starts a deployment snapshot in status planned."""
    return DeploymentSnapshot(
        code=code,
        name=name,
        cost=0.0,
        ends_at=0,
        accuracy=0.0,
        weight=0.0,
        ceiling=0.0,
        status=DeploymentSnapshotStatus.PLANNED,
    )


class DeploymentSnapshotRule(Protocol):
    """A rule a deployment snapshot must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentSnapshot) -> list[str]: ...


@dataclass
class DeploymentSnapshotAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentSnapshot) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentSnapshotWeightRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentSnapshot) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class DeploymentSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentSnapshotRequiredCodeRule:
    message: str

    def check(self, item: DeploymentSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentSnapshotValidator:
    """Runs every rule of a deployment snapshot."""

    rules: list[DeploymentSnapshotRule]

    def validate(self, item: DeploymentSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_snapshot_validator() -> DeploymentSnapshotValidator:
    return DeploymentSnapshotValidator(
        rules=[DeploymentSnapshotAccuracyRangeRule(min=2.3, max=2528.9), DeploymentSnapshotWeightRangeRule(min=1.6, max=1479.7), DeploymentSnapshotCodePrefixRule(prefix="X"), DeploymentSnapshotRequiredCodeRule(message="deployment snapshot needs this field")],
    )


class DeploymentSnapshotStore(Protocol):
    """Keeps deployment snapshots by code."""

    def find(self, code: str) -> DeploymentSnapshot | None: ...

    def save(self, item: DeploymentSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentSnapshot]: ...


@dataclass
class MemoryDeploymentSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentSnapshot]
    order: list[str]

    def find(self, code: str) -> DeploymentSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentSnapshot) -> None:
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

    def list(self) -> list[DeploymentSnapshot]:
        out: list[DeploymentSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_snapshot_store() -> DeploymentSnapshotStore:
    return MemoryDeploymentSnapshotStore(items={}, order=[])


@dataclass
class CachedDeploymentSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentSnapshotStore
    entries: dict[str, DeploymentSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentSnapshot]:
        return self.inner.list()


def new_cached_deployment_snapshot_store(
    inner: MemoryDeploymentSnapshotStore,
    ttl: int,
    clock: Clock,
) -> DeploymentSnapshotStore:
    return CachedDeploymentSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentSnapshotQuery:
    """Selects deployment snapshots. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentSnapshot]) -> list[DeploymentSnapshot]:
        matched: list[DeploymentSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_snapshots(
    store: DeploymentSnapshotStore,
    query: DeploymentSnapshotQuery,
) -> list[DeploymentSnapshot]:
    return query.apply(store.list())


class DeploymentSnapshotFactor(Protocol):
    """One step of the deployment snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentSnapshot, value: float) -> float: ...


@dataclass
class CapDeploymentSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDeploymentSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameDeploymentSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeploymentSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDeploymentSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeploymentSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeploymentSnapshotEngine:
    """Runs the deployment snapshot steps in order and keeps a trace of each."""

    steps: list[DeploymentSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentSnapshot) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_snapshot_engine(flags: Registry) -> DeploymentSnapshotEngine:
    return DeploymentSnapshotEngine(
        steps=[CapDeploymentSnapshotAdjuster(cap=12271.0), RoundingDeploymentSnapshotAdjuster(step=0.05), NameDeploymentSnapshotAdjuster(factors={"online": 1.02, "south": 1.34, "west": 1.27}), FlaggedDeploymentSnapshotAdjuster(flags=flags, flag="deployment-snapshot-primary", percent=7.7), TieredDeploymentSnapshotAdjuster(bounds=[266.0, 721.0, 4651.0, 4737.0], rates=[1.14, 0.84, 0.82, 0.99])],
        trace=[],
        floor=3.8,
        ceiling=57294.4,
    )


@dataclass
class DeploymentSnapshotReport:
    """Totals of deployment snapshots by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_deployment_snapshot_report(
    title: str,
    items: list[DeploymentSnapshot],
    clock: Clock,
) -> DeploymentSnapshotReport:
    groups: dict[str, list[DeploymentSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return DeploymentSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeploymentSnapshotService:
    """Moves deployment snapshots through their life cycle and keeps a journal of what it did."""

    store: DeploymentSnapshotStore
    validator: DeploymentSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentSnapshotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentSnapshotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment snapshot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_deployment_snapshot_service(
    store: DeploymentSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentSnapshotService:
    return DeploymentSnapshotService(
        store=store,
        validator=default_deployment_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_snapshot_engine(flags),
    )


def classify_deployment_snapshot(score: float) -> str:
    """Names the band a deployment snapshot score falls in."""
    if score < 3.5:
        return "ok"
    if score < 50.5:
        return "low"
    if score < 86.1:
        return "watch"
    return "medium"


def deployment_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56414.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56414.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_training_run_batches_for_snapshot(items: list[BatchedTrainingRunBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_deployment_snapshots_from_batch(items: list[BatchedTrainingRunBatch]) -> list[DeploymentSnapshot]:
    out: list[DeploymentSnapshot] = []
    for item in items:
        derived = new_deployment_snapshot(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_deployment_snapshot(item: DeploymentSnapshot) -> float:
    return tiered_training_run_review_weight(9, True)
