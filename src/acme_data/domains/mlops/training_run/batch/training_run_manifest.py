"""Training run manifests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunManifestStatus(StrEnum):
    """Where a training run manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TrainingRunManifest:
    """A training run manifest. Its code is unique within a tenant."""

    code: str
    title: str
    visible: bool
    floor_value: float
    active: bool
    partition: str
    grace_days: int
    quantity: int
    watermark: int
    cost: float
    status: TrainingRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunManifestStatus) -> bool:
        match self.status:
            case TrainingRunManifestStatus.IDLE:
                match next_:
                    case TrainingRunManifestStatus.WARMING | TrainingRunManifestStatus.STOPPED:
                        return True
                return False
            case TrainingRunManifestStatus.WARMING:
                return next_ == TrainingRunManifestStatus.DRAINING or next_ == TrainingRunManifestStatus.STOPPED
            case TrainingRunManifestStatus.READY:
                return next_ == TrainingRunManifestStatus.DRAINING or next_ == TrainingRunManifestStatus.STOPPED
            case TrainingRunManifestStatus.DRAINING:
                return next_ == TrainingRunManifestStatus.STOPPED
        return False

    def move_to(self, next_: TrainingRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.grace_days) + float(self.watermark), 2)

    def copy(self) -> TrainingRunManifest:
        return TrainingRunManifest(
            code=self.code,
            title=self.title,
            visible=self.visible,
            floor_value=self.floor_value,
            active=self.active,
            partition=self.partition,
            grace_days=self.grace_days,
            quantity=self.quantity,
            watermark=self.watermark,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_training_run_manifest(code: str, title: str) -> TrainingRunManifest:
    """Starts a training run manifest in status idle."""
    return TrainingRunManifest(
        code=code,
        title=title,
        visible=False,
        floor_value=0.0,
        active=False,
        partition="",
        grace_days=0,
        quantity=0,
        watermark=0,
        cost=0.0,
        status=TrainingRunManifestStatus.IDLE,
    )


class TrainingRunManifestRule(Protocol):
    """A rule a training run manifest must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunManifest) -> list[str]: ...


@dataclass
class TrainingRunManifestCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunManifestQuantityRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunManifest) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunManifestPartitionLengthRule:
    max_length: int

    def check(self, item: TrainingRunManifest) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunManifestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunManifest) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunManifestVisibleGuardRule:
    limit: float

    def check(self, item: TrainingRunManifest) -> list[str]:
        if item.visible and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while visible"]
        return []


@dataclass
class TrainingRunManifestCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunManifestValidator:
    """Runs every rule of a training run manifest."""

    rules: list[TrainingRunManifestRule]

    def validate(self, item: TrainingRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_manifest_validator() -> TrainingRunManifestValidator:
    return TrainingRunManifestValidator(
        rules=[TrainingRunManifestCodeLengthRule(max_length=16), TrainingRunManifestQuantityRangeRule(min=1000, max=1000), TrainingRunManifestPartitionLengthRule(max_length=3600), TrainingRunManifestGraceDaysRangeRule(min=64, max=120), TrainingRunManifestVisibleGuardRule(limit=6.0), TrainingRunManifestCodePrefixRule(prefix="OPS")],
    )


class TrainingRunManifestStore(Protocol):
    """Keeps training run manifests by code."""

    def find(self, code: str) -> TrainingRunManifest | None: ...

    def save(self, item: TrainingRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunManifest]: ...


@dataclass
class MemoryTrainingRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunManifest]
    order: list[str]

    def find(self, code: str) -> TrainingRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunManifest) -> None:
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

    def list(self) -> list[TrainingRunManifest]:
        out: list[TrainingRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_manifest_store() -> TrainingRunManifestStore:
    return MemoryTrainingRunManifestStore(items={}, order=[])


@dataclass
class CachedTrainingRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunManifestStore
    entries: dict[str, TrainingRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunManifest]:
        return self.inner.list()


def new_cached_training_run_manifest_store(
    inner: MemoryTrainingRunManifestStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunManifestStore:
    return CachedTrainingRunManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunManifestQuery:
    """Selects training run manifests. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunManifest]) -> list[TrainingRunManifest]:
        matched: list[TrainingRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_manifests(
    store: TrainingRunManifestStore,
    query: TrainingRunManifestQuery,
) -> list[TrainingRunManifest]:
    return query.apply(store.list())


class TrainingRunManifestModifier(Protocol):
    """One step of the training run manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunManifest, value: float) -> float: ...


@dataclass
class CapTrainingRunManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TrainingRunManifestCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: TrainingRunManifest, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class TieredTrainingRunManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TrainingRunManifestEngine:
    """Runs the training run manifest steps in order and keeps a trace of each."""

    steps: list[TrainingRunManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunManifest) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_manifest_engine() -> TrainingRunManifestEngine:
    return TrainingRunManifestEngine(
        steps=[CapTrainingRunManifestAdjuster(cap=9043.0), TrainingRunManifestCostOffsetAdjuster(weight=1.28), TieredTrainingRunManifestAdjuster(bounds=[1166.0, 6981.0, 9147.0], rates=[1.01, 1.03, 0.87])],
        trace=[],
        floor=0.8,
        ceiling=77749.2,
    )


@dataclass
class TrainingRunManifestView:
    """How screens and exports show a training run manifest."""

    code_text: str
    title: str
    visible: str
    floor_value: str
    active_text: str
    partition: str
    grace_days: str
    quantity_text: str
    watermark: str
    cost: str
    status_label: str


def to_training_run_manifest_view(item: TrainingRunManifest) -> TrainingRunManifestView:
    return TrainingRunManifestView(
        code_text=item.code,
        title=item.title,
        visible=f"{item.visible}",
        floor_value=format(item.floor_value, ".2f"),
        active_text=f"{item.active}",
        partition=item.partition,
        grace_days=str(item.grace_days),
        quantity_text=str(item.quantity),
        watermark=str(item.watermark),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_manifest_views(items: list[TrainingRunManifest]) -> list[TrainingRunManifestView]:
    views: list[TrainingRunManifestView] = []
    for item in items:
        views.append(to_training_run_manifest_view(item))
    return views


def sum_training_run_manifest_view(view: TrainingRunManifestView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_grace_days = int(view.grace_days)
    parsed_quantity = int(view.quantity_text)
    return parsed_floor_value + float(parsed_grace_days) + float(parsed_quantity)


@dataclass
class TrainingRunManifestReport:
    """Totals of training run manifests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_training_run_manifest_report(
    title: str,
    items: list[TrainingRunManifest],
    clock: Clock,
) -> TrainingRunManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunManifestWorkflow:
    """Moves training run manifests through their life cycle and keeps a journal of what it did."""

    store: TrainingRunManifestStore
    validator: TrainingRunManifestValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunManifestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunManifestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run manifest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_training_run_manifest_workflow(
    store: TrainingRunManifestStore,
    clock: Clock,
) -> TrainingRunManifestWorkflow:
    return TrainingRunManifestWorkflow(
        store=store,
        validator=default_training_run_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_manifest_engine(),
    )


def training_run_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def training_run_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def training_run_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71368.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71368.0:
            break
        spent += amount
        accepted += 1
    return accepted
