"""Weighted guardrail checkpoints: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.plan.regional_metric_plan import RegionalMetricPlan
from acme_data.domains.experimentation.metric.plan.strict_metric_rollup import strict_metric_rollup_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedGuardrailCheckpointStatus(StrEnum):
    """Where a weighted guardrail checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedGuardrailCheckpoint:
    """One weighted guardrail checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    bytes_scanned: int
    column: str
    window_days: int
    dataset_id: str
    row_count: int
    reviewer: str
    status: WeightedGuardrailCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGuardrailCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedGuardrailCheckpointStatus) -> bool:
        match self.status:
            case WeightedGuardrailCheckpointStatus.OPEN:
                return next_ == WeightedGuardrailCheckpointStatus.IN_REVIEW
            case WeightedGuardrailCheckpointStatus.IN_REVIEW:
                match next_:
                    case WeightedGuardrailCheckpointStatus.RESOLVED:
                        return True
                return False
            case WeightedGuardrailCheckpointStatus.RESOLVED:
                match next_:
                    case WeightedGuardrailCheckpointStatus.REOPENED | WeightedGuardrailCheckpointStatus.ARCHIVED:
                        return True
                return False
            case WeightedGuardrailCheckpointStatus.REOPENED:
                return next_ == WeightedGuardrailCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedGuardrailCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted guardrail checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(float(self.bytes_scanned) + float(self.row_count), 2)

    def copy(self) -> WeightedGuardrailCheckpoint:
        return WeightedGuardrailCheckpoint(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_guardrail_checkpoint(code: str, label: str) -> WeightedGuardrailCheckpoint:
    """Starts a weighted guardrail checkpoint in status open."""
    return WeightedGuardrailCheckpoint(
        code=code,
        label=label,
        bytes_scanned=0,
        column="",
        window_days=0,
        dataset_id="",
        row_count=0,
        reviewer="",
        status=WeightedGuardrailCheckpointStatus.OPEN,
    )


class WeightedGuardrailCheckpointRule(Protocol):
    """A rule a weighted guardrail checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGuardrailCheckpoint) -> list[str]: ...


@dataclass
class WeightedGuardrailCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: WeightedGuardrailCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedGuardrailCheckpointRowCountRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGuardrailCheckpoint) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedGuardrailCheckpointDatasetIdLengthRule:
    max_length: int

    def check(self, item: WeightedGuardrailCheckpoint) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedGuardrailCheckpointAllowedColumnRule:
    allowed: list[str]

    def check(self, item: WeightedGuardrailCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is inconsistent"]
        return []


@dataclass
class WeightedGuardrailCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: WeightedGuardrailCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedGuardrailCheckpointBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGuardrailCheckpoint) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class WeightedGuardrailCheckpointValidator:
    """Runs every rule of a weighted guardrail checkpoint."""

    rules: list[WeightedGuardrailCheckpointRule]

    def validate(self, item: WeightedGuardrailCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedGuardrailCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGuardrailCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_guardrail_checkpoint_validator() -> WeightedGuardrailCheckpointValidator:
    return WeightedGuardrailCheckpointValidator(
        rules=[WeightedGuardrailCheckpointCodePrefixRule(prefix="OPS"), WeightedGuardrailCheckpointRowCountRangeRule(min=120, max=255), WeightedGuardrailCheckpointDatasetIdLengthRule(max_length=255), WeightedGuardrailCheckpointAllowedColumnRule(allowed=["rolling", "regional"]), WeightedGuardrailCheckpointCodeLengthRule(max_length=16), WeightedGuardrailCheckpointBytesScannedRangeRule(min=64, max=86400)],
    )


class WeightedGuardrailCheckpointStore(Protocol):
    """Keeps weighted guardrail checkpoints by code."""

    def find(self, code: str) -> WeightedGuardrailCheckpoint | None: ...

    def save(self, item: WeightedGuardrailCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGuardrailCheckpoint]: ...


@dataclass
class MemoryWeightedGuardrailCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGuardrailCheckpoint]
    order: list[str]

    def find(self, code: str) -> WeightedGuardrailCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGuardrailCheckpoint) -> None:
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

    def list(self) -> list[WeightedGuardrailCheckpoint]:
        out: list[WeightedGuardrailCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_guardrail_checkpoint_store() -> WeightedGuardrailCheckpointStore:
    return MemoryWeightedGuardrailCheckpointStore(items={}, order=[])


@dataclass
class CachedWeightedGuardrailCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGuardrailCheckpointStore
    entries: dict[str, WeightedGuardrailCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGuardrailCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGuardrailCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGuardrailCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGuardrailCheckpoint]:
        return self.inner.list()


def new_cached_weighted_guardrail_checkpoint_store(
    inner: MemoryWeightedGuardrailCheckpointStore,
    ttl: int,
    clock: Clock,
) -> WeightedGuardrailCheckpointStore:
    return CachedWeightedGuardrailCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGuardrailCheckpointQuery:
    """Selects weighted guardrail checkpoints. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGuardrailCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGuardrailCheckpoint]) -> list[WeightedGuardrailCheckpoint]:
        matched: list[WeightedGuardrailCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_guardrail_checkpoints(
    store: WeightedGuardrailCheckpointStore,
    query: WeightedGuardrailCheckpointQuery,
) -> list[WeightedGuardrailCheckpoint]:
    return query.apply(store.list())


class WeightedGuardrailCheckpointStep(Protocol):
    """One step of the weighted guardrail checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGuardrailCheckpoint, value: float) -> float: ...


@dataclass
class PercentWeightedGuardrailCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedGuardrailCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedGuardrailCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedGuardrailCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedGuardrailCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedGuardrailCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedWeightedGuardrailCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedGuardrailCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedGuardrailCheckpointBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: WeightedGuardrailCheckpoint, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class WeightedGuardrailCheckpointEngine:
    """Runs the weighted guardrail checkpoint steps in order and keeps a trace of each."""

    steps: list[WeightedGuardrailCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedGuardrailCheckpoint) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[WeightedGuardrailCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_guardrail_checkpoint_engine(flags: Registry) -> WeightedGuardrailCheckpointEngine:
    return WeightedGuardrailCheckpointEngine(
        steps=[PercentWeightedGuardrailCheckpointAdjuster(percent=14.2), TieredWeightedGuardrailCheckpointAdjuster(bounds=[3129.0, 7958.0, 7973.0, 8833.0], rates=[0.98, 1.01, 1.04, 0.93]), RoundingWeightedGuardrailCheckpointAdjuster(step=1.0), FlaggedWeightedGuardrailCheckpointAdjuster(flags=flags, flag="weighted-guardrail-checkpoint-global", percent=9.6), WeightedGuardrailCheckpointBytesScannedOffsetAdjuster(weight=0.5)],
        trace=[],
        floor=1.7,
        ceiling=39931.1,
    )


@dataclass
class WeightedGuardrailCheckpointView:
    """How screens and exports show a weighted guardrail checkpoint."""

    code_text: str
    label_text: str
    bytes_scanned: str
    column: str
    window_days: str
    dataset_id: str
    row_count: str
    reviewer_text: str
    status_label: str


def to_weighted_guardrail_checkpoint_view(item: WeightedGuardrailCheckpoint) -> WeightedGuardrailCheckpointView:
    return WeightedGuardrailCheckpointView(
        code_text=item.code,
        label_text=item.label,
        bytes_scanned=str(item.bytes_scanned),
        column=item.column,
        window_days=str(item.window_days),
        dataset_id=item.dataset_id,
        row_count=str(item.row_count),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_guardrail_checkpoint_views(
    items: list[WeightedGuardrailCheckpoint],
) -> list[WeightedGuardrailCheckpointView]:
    views: list[WeightedGuardrailCheckpointView] = []
    for item in items:
        views.append(to_weighted_guardrail_checkpoint_view(item))
    return views


def sum_weighted_guardrail_checkpoint_view(view: WeightedGuardrailCheckpointView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_window_days = int(view.window_days)
    parsed_row_count = int(view.row_count)
    return float(parsed_bytes_scanned) + float(parsed_window_days) + float(parsed_row_count)


@dataclass
class WeightedGuardrailCheckpointService:
    """Moves weighted guardrail checkpoints through their life cycle and keeps a journal of what it did."""

    store: WeightedGuardrailCheckpointStore
    validator: WeightedGuardrailCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: WeightedGuardrailCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted guardrail checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedGuardrailCheckpointStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted guardrail checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedGuardrailCheckpointStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted guardrail checkpoint {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_weighted_guardrail_checkpoint_service(
    store: WeightedGuardrailCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> WeightedGuardrailCheckpointService:
    return WeightedGuardrailCheckpointService(
        store=store,
        validator=default_weighted_guardrail_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_guardrail_checkpoint_engine(flags),
    )


def weighted_guardrail_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_guardrail_checkpoint(score: float) -> str:
    """Names the band a weighted guardrail checkpoint score falls in."""
    if score < 6.2:
        return "medium"
    if score < 16.3:
        return "high"
    if score < 28.5:
        return "ok"
    if score < 76.5:
        return "minimal"
    return "critical"


def summarize_regional_metric_plans_for_checkpoint(items: list[RegionalMetricPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_weighted_guardrail_checkpoints_from_plan(
    items: list[RegionalMetricPlan],
) -> list[WeightedGuardrailCheckpoint]:
    out: list[WeightedGuardrailCheckpoint] = []
    for item in items:
        derived = new_weighted_guardrail_checkpoint(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_weighted_guardrail_checkpoint(item: WeightedGuardrailCheckpoint) -> float:
    return strict_metric_rollup_weight(6, True)
