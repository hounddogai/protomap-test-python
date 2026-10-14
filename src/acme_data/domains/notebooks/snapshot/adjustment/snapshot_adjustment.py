"""Snapshot adjustments: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.template.export_variance import ExportVariance
from acme_data.domains.notebooks.export_item.template.seasonal_export_budget import seasonal_export_budget_bucket
from acme_data.domains.notebooks.notebook.ledger.notebook_threshold import NotebookThreshold
from acme_data.domains.notebooks.notebook.ledger.weighted_notebook_snapshot import (
    classify_weighted_notebook_snapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SnapshotAdjustmentStatus(StrEnum):
    """Where a snapshot adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SnapshotAdjustment:
    """One snapshot adjustment, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    reviewer: str
    revision: int
    status: SnapshotAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SnapshotAdjustmentStatus) -> bool:
        match self.status:
            case SnapshotAdjustmentStatus.NEW:
                return next_ == SnapshotAdjustmentStatus.RUNNING or next_ == SnapshotAdjustmentStatus.FAILED
            case SnapshotAdjustmentStatus.QUEUED:
                match next_:
                    case SnapshotAdjustmentStatus.DONE | SnapshotAdjustmentStatus.FAILED:
                        return True
                return False
            case SnapshotAdjustmentStatus.RUNNING:
                match next_:
                    case SnapshotAdjustmentStatus.FAILED:
                        return True
                return False
            case SnapshotAdjustmentStatus.DONE:
                return next_ == SnapshotAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: SnapshotAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'snapshot adjustment'} {self.code}"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> SnapshotAdjustment:
        return SnapshotAdjustment(
            code=self.code,
            label=self.label,
            description=self.description,
            reviewer=self.reviewer,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_snapshot_adjustment(code: str, label: str) -> SnapshotAdjustment:
    """Starts a snapshot adjustment in status new."""
    return SnapshotAdjustment(
        code=code,
        label=label,
        description="",
        reviewer="",
        revision=0,
        status=SnapshotAdjustmentStatus.NEW,
    )


class SnapshotAdjustmentRule(Protocol):
    """A rule a snapshot adjustment must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotAdjustment) -> list[str]: ...


@dataclass
class SnapshotAdjustmentDescriptionLengthRule:
    max_length: int

    def check(self, item: SnapshotAdjustment) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotAdjustmentRequiredReviewerRule:
    message: str

    def check(self, item: SnapshotAdjustment) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotAdjustmentValidator:
    """Runs every rule of a snapshot adjustment."""

    rules: list[SnapshotAdjustmentRule]

    def validate(self, item: SnapshotAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_adjustment_validator() -> SnapshotAdjustmentValidator:
    return SnapshotAdjustmentValidator(
        rules=[SnapshotAdjustmentDescriptionLengthRule(max_length=255), SnapshotAdjustmentCodeLengthRule(max_length=255), SnapshotAdjustmentRequiredReviewerRule(message="snapshot adjustment needs this field")],
    )


class SnapshotAdjustmentStore(Protocol):
    """Keeps snapshot adjustments by code."""

    def find(self, code: str) -> SnapshotAdjustment | None: ...

    def save(self, item: SnapshotAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotAdjustment]: ...


@dataclass
class MemorySnapshotAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotAdjustment]
    order: list[str]

    def find(self, code: str) -> SnapshotAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotAdjustment) -> None:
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

    def list(self) -> list[SnapshotAdjustment]:
        out: list[SnapshotAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_adjustment_store() -> SnapshotAdjustmentStore:
    return MemorySnapshotAdjustmentStore(items={}, order=[])


@dataclass
class CachedSnapshotAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotAdjustmentStore
    entries: dict[str, SnapshotAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotAdjustment]:
        return self.inner.list()


def new_cached_snapshot_adjustment_store(
    inner: MemorySnapshotAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> SnapshotAdjustmentStore:
    return CachedSnapshotAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SnapshotAdjustmentQuery:
    """Selects snapshot adjustments. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotAdjustment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotAdjustment]) -> list[SnapshotAdjustment]:
        matched: list[SnapshotAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_adjustments(
    store: SnapshotAdjustmentStore,
    query: SnapshotAdjustmentQuery,
) -> list[SnapshotAdjustment]:
    return query.apply(store.list())


class SnapshotAdjustmentStep(Protocol):
    """One step of the snapshot adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotAdjustment, value: float) -> float: ...


@dataclass
class RoundingSnapshotAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SnapshotAdjustmentRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: SnapshotAdjustment, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class LabelSnapshotAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SnapshotAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSnapshotAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSnapshotAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSnapshotAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotAdjustmentEngine:
    """Runs the snapshot adjustment steps in order and keeps a trace of each."""

    steps: list[SnapshotAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SnapshotAdjustment) -> float:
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

    def evaluate_all(self, items: list[SnapshotAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_snapshot_adjustment_engine() -> SnapshotAdjustmentEngine:
    return SnapshotAdjustmentEngine(
        steps=[RoundingSnapshotAdjustmentAdjuster(step=0.05), SnapshotAdjustmentRevisionOffsetAdjuster(weight=0.35), LabelSnapshotAdjustmentAdjuster(factors={"retail": 1.0, "west": 0.94, "central": 0.95}), TieredSnapshotAdjustmentAdjuster(bounds=[7740.0, 8872.0], rates=[1.12, 1.11]), CapSnapshotAdjustmentAdjuster(cap=27836.0), PercentSnapshotAdjustmentAdjuster(percent=6.1)],
        trace=[],
        floor=4.6,
        ceiling=23100.1,
    )


@dataclass
class SnapshotAdjustmentView:
    """How screens and exports show a snapshot adjustment."""

    code: str
    label: str
    description_text: str
    reviewer: str
    revision: str
    status_label: str


def to_snapshot_adjustment_view(item: SnapshotAdjustment) -> SnapshotAdjustmentView:
    return SnapshotAdjustmentView(
        code=item.code,
        label=item.label,
        description_text=truncate(item.description, 40),
        reviewer=item.reviewer,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_adjustment_views(items: list[SnapshotAdjustment]) -> list[SnapshotAdjustmentView]:
    views: list[SnapshotAdjustmentView] = []
    for item in items:
        views.append(to_snapshot_adjustment_view(item))
    return views


def sum_snapshot_adjustment_view(view: SnapshotAdjustmentView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


def probe_snapshot_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_snapshot_adjustment_code(code: str) -> str:
    """Puts a snapshot adjustment code in its canonical SA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SA-"):
        return clean
    return f"SA-{clean.replace(' ', '-')}"


def snapshot_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def snapshot_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78549.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78549.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_export_variances_for_adjustment(items: list[ExportVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_snapshot_adjustments_from_variance(items: list[ExportVariance]) -> list[SnapshotAdjustment]:
    out: list[SnapshotAdjustment] = []
    for item in items:
        derived = new_snapshot_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_snapshot_adjustment(item: SnapshotAdjustment) -> str:
    return seasonal_export_budget_bucket(item.measured_value())


def summarize_notebook_thresholds_for_adjustment(items: list[NotebookThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_snapshot_adjustments_from_threshold(items: list[NotebookThreshold]) -> list[SnapshotAdjustment]:
    out: list[SnapshotAdjustment] = []
    for item in items:
        derived = new_snapshot_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_snapshot_adjustment(item: SnapshotAdjustment) -> str:
    return classify_weighted_notebook_snapshot(item.measured_value())
