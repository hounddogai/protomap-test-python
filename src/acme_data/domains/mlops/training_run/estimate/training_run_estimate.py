"""Training run estimates: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_manifest.scheduled_training_run_plan import ScheduledTrainingRunPlan
from acme_data.domains.mlops.training_run.run_manifest.tiered_training_run_manifest import (
    classify_tiered_training_run_manifest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class TrainingRunEstimateStatus(StrEnum):
    """Where a training run estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TrainingRunEstimate:
    """A training run estimate as the training run team keeps it."""

    code: str
    title: str
    minimum: float
    locale: str
    batch_size: int
    row_count: int
    tags: list[str]
    pinned: bool
    null_ratio: float
    partition: str
    dataset_id: str
    status: TrainingRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunEstimateStatus) -> bool:
        match self.status:
            case TrainingRunEstimateStatus.PLANNED:
                return next_ == TrainingRunEstimateStatus.CANCELLED
            case TrainingRunEstimateStatus.SCHEDULED:
                return next_ == TrainingRunEstimateStatus.COMPLETED or next_ == TrainingRunEstimateStatus.CANCELLED
            case TrainingRunEstimateStatus.IN_PROGRESS:
                match next_:
                    case TrainingRunEstimateStatus.COMPLETED:
                        return True
                return False
            case TrainingRunEstimateStatus.COMPLETED:
                match next_:
                    case TrainingRunEstimateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(self.minimum - float(self.row_count), 2)

    def copy(self) -> TrainingRunEstimate:
        return TrainingRunEstimate(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            locale=self.locale,
            batch_size=self.batch_size,
            row_count=self.row_count,
            tags=self.tags,
            pinned=self.pinned,
            null_ratio=self.null_ratio,
            partition=self.partition,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_training_run_estimate(code: str, title: str) -> TrainingRunEstimate:
    """Starts a training run estimate in status planned."""
    return TrainingRunEstimate(
        code=code,
        title=title,
        minimum=0.0,
        locale="",
        batch_size=0,
        row_count=0,
        tags=[],
        pinned=False,
        null_ratio=0.0,
        partition="",
        dataset_id="",
        status=TrainingRunEstimateStatus.PLANNED,
    )


class TrainingRunEstimateRule(Protocol):
    """A rule a training run estimate must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunEstimate) -> list[str]: ...


@dataclass
class TrainingRunEstimateRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunEstimateRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunEstimate) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunEstimateCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TrainingRunEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class TrainingRunEstimateValidator:
    """Runs every rule of a training run estimate."""

    rules: list[TrainingRunEstimateRule]

    def validate(self, item: TrainingRunEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_estimate_validator() -> TrainingRunEstimateValidator:
    return TrainingRunEstimateValidator(
        rules=[TrainingRunEstimateRequiredCodeRule(message="training run estimate needs an entry"), TrainingRunEstimateRowCountRangeRule(min=16, max=64), TrainingRunEstimateCodePrefixRule(prefix="REF"), TrainingRunEstimateAllowedCodeRule(allowed=["tiered", "adaptive", "tiered"])],
    )


class TrainingRunEstimateStore(Protocol):
    """Keeps training run estimates by code."""

    def find(self, code: str) -> TrainingRunEstimate | None: ...

    def save(self, item: TrainingRunEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunEstimate]: ...


@dataclass
class MemoryTrainingRunEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunEstimate]
    order: list[str]

    def find(self, code: str) -> TrainingRunEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunEstimate) -> None:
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

    def list(self) -> list[TrainingRunEstimate]:
        out: list[TrainingRunEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_estimate_store() -> TrainingRunEstimateStore:
    return MemoryTrainingRunEstimateStore(items={}, order=[])


@dataclass
class CachedTrainingRunEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunEstimateStore
    entries: dict[str, TrainingRunEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunEstimate]:
        return self.inner.list()


def new_cached_training_run_estimate_store(
    inner: MemoryTrainingRunEstimateStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunEstimateStore:
    return CachedTrainingRunEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunEstimateQuery:
    """Selects training run estimates. Empty fields match all."""

    locale: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunEstimate]) -> list[TrainingRunEstimate]:
        matched: list[TrainingRunEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_estimates(
    store: TrainingRunEstimateStore,
    query: TrainingRunEstimateQuery,
) -> list[TrainingRunEstimate]:
    return query.apply(store.list())


class TrainingRunEstimateFactor(Protocol):
    """One step of the training run estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunEstimate, value: float) -> float: ...


@dataclass
class RoundingTrainingRunEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTrainingRunEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTrainingRunEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTrainingRunEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TrainingRunEstimateNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: TrainingRunEstimate, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class TrainingRunEstimateEngine:
    """Runs the training run estimate steps in order and keeps a trace of each."""

    steps: list[TrainingRunEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunEstimate) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[TrainingRunEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_estimate_engine() -> TrainingRunEstimateEngine:
    return TrainingRunEstimateEngine(
        steps=[RoundingTrainingRunEstimateAdjuster(step=0.1), MinimumTrainingRunEstimateAdjuster(minimum=45.5), TieredTrainingRunEstimateAdjuster(bounds=[1866.0, 2486.0, 3787.0], rates=[1.02, 1.04, 1.05]), PercentTrainingRunEstimateAdjuster(percent=-21.1), TrainingRunEstimateNullRatioOffsetAdjuster(weight=0.82)],
        trace=[],
        floor=4.3,
        ceiling=12473.8,
    )


@dataclass
class TrainingRunEstimateView:
    """How screens and exports show a training run estimate."""

    code_text: str
    title: str
    minimum: str
    locale: str
    batch_size: str
    row_count: str
    pinned: str
    null_ratio: str
    partition_text: str
    dataset_id: str
    status_label: str


def to_training_run_estimate_view(item: TrainingRunEstimate) -> TrainingRunEstimateView:
    return TrainingRunEstimateView(
        code_text=item.code,
        title=truncate(item.title, 120),
        minimum=format(item.minimum, ".2f"),
        locale=truncate(item.locale, 80),
        batch_size=str(item.batch_size),
        row_count=str(item.row_count),
        pinned=f"{item.pinned}",
        null_ratio=format(item.null_ratio, ".2f"),
        partition_text=truncate(item.partition, 120),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_training_run_estimate_views(items: list[TrainingRunEstimate]) -> list[TrainingRunEstimateView]:
    views: list[TrainingRunEstimateView] = []
    for item in items:
        views.append(to_training_run_estimate_view(item))
    return views


def sum_training_run_estimate_view(view: TrainingRunEstimateView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_batch_size = int(view.batch_size)
    parsed_row_count = int(view.row_count)
    return parsed_minimum + float(parsed_batch_size) + float(parsed_row_count)


def normalize_training_run_estimate_code(code: str) -> str:
    """Puts a training run estimate code in its canonical TRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRE-"):
        return clean
    return f"TRE-{clean.replace(' ', '-')}"


def training_run_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_training_run_plans_for_estimate(items: list[ScheduledTrainingRunPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_training_run_estimates_from_plan(items: list[ScheduledTrainingRunPlan]) -> list[TrainingRunEstimate]:
    out: list[TrainingRunEstimate] = []
    for item in items:
        derived = new_training_run_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_training_run_estimate(item: TrainingRunEstimate) -> str:
    return classify_tiered_training_run_manifest(item.net_exposure())
