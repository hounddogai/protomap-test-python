"""Weighted schema checkpoints: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.rollup.legacy_partition_plan_policy import (
    normalize_legacy_partition_plan_policy_code,
)
from acme_data.domains.streaming.partition_plan.rollup.manual_partition_plan_override import (
    ManualPartitionPlanOverride,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedSchemaCheckpointStatus(StrEnum):
    """Where a weighted schema checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedSchemaCheckpoint:
    """One weighted schema checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    updated_at: int
    created_at: int
    visible: bool
    status: WeightedSchemaCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedSchemaCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedSchemaCheckpointStatus) -> bool:
        match self.status:
            case WeightedSchemaCheckpointStatus.DRAFT:
                match next_:
                    case WeightedSchemaCheckpointStatus.SUSPENDED | WeightedSchemaCheckpointStatus.CLOSED:
                        return True
                return False
            case WeightedSchemaCheckpointStatus.PENDING:
                match next_:
                    case WeightedSchemaCheckpointStatus.ACTIVE | WeightedSchemaCheckpointStatus.CLOSED:
                        return True
                return False
            case WeightedSchemaCheckpointStatus.ACTIVE:
                return next_ == WeightedSchemaCheckpointStatus.CLOSED
            case WeightedSchemaCheckpointStatus.SUSPENDED:
                match next_:
                    case WeightedSchemaCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedSchemaCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted schema checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted schema checkpoint'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.updated_at) * float(self.created_at), 2)

    def copy(self) -> WeightedSchemaCheckpoint:
        return WeightedSchemaCheckpoint(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            created_at=self.created_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_schema_checkpoint(code: str, label: str) -> WeightedSchemaCheckpoint:
    """Starts a weighted schema checkpoint in status draft."""
    return WeightedSchemaCheckpoint(
        code=code,
        label=label,
        updated_at=0,
        created_at=0,
        visible=False,
        status=WeightedSchemaCheckpointStatus.DRAFT,
    )


class WeightedSchemaCheckpointRule(Protocol):
    """A rule a weighted schema checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: WeightedSchemaCheckpoint) -> list[str]: ...


@dataclass
class WeightedSchemaCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: WeightedSchemaCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSchemaCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: WeightedSchemaCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSchemaCheckpointUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedSchemaCheckpoint) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class WeightedSchemaCheckpointVisibleGuardRule:
    limit: int

    def check(self, item: WeightedSchemaCheckpoint) -> list[str]:
        if item.visible and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class WeightedSchemaCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedSchemaCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class WeightedSchemaCheckpointRequiredLabelRule:
    message: str

    def check(self, item: WeightedSchemaCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedSchemaCheckpointValidator:
    """Runs every rule of a weighted schema checkpoint."""

    rules: list[WeightedSchemaCheckpointRule]

    def validate(self, item: WeightedSchemaCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedSchemaCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedSchemaCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_schema_checkpoint_validator() -> WeightedSchemaCheckpointValidator:
    return WeightedSchemaCheckpointValidator(
        rules=[WeightedSchemaCheckpointLabelLengthRule(max_length=86400), WeightedSchemaCheckpointCodeLengthRule(max_length=32), WeightedSchemaCheckpointUpdatedAtRangeRule(min=80, max=80), WeightedSchemaCheckpointVisibleGuardRule(limit=16), WeightedSchemaCheckpointAllowedCodeRule(allowed=["manual", "global", "default"]), WeightedSchemaCheckpointRequiredLabelRule(message="weighted schema checkpoint needs this field")],
    )


class WeightedSchemaCheckpointStore(Protocol):
    """Keeps weighted schema checkpoints by code."""

    def find(self, code: str) -> WeightedSchemaCheckpoint | None: ...

    def save(self, item: WeightedSchemaCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedSchemaCheckpoint]: ...


@dataclass
class MemoryWeightedSchemaCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedSchemaCheckpoint]
    order: list[str]

    def find(self, code: str) -> WeightedSchemaCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedSchemaCheckpoint) -> None:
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

    def list(self) -> list[WeightedSchemaCheckpoint]:
        out: list[WeightedSchemaCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_schema_checkpoint_store() -> WeightedSchemaCheckpointStore:
    return MemoryWeightedSchemaCheckpointStore(items={}, order=[])


@dataclass
class CachedWeightedSchemaCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedSchemaCheckpointStore
    entries: dict[str, WeightedSchemaCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedSchemaCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedSchemaCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedSchemaCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedSchemaCheckpoint]:
        return self.inner.list()


def new_cached_weighted_schema_checkpoint_store(
    inner: MemoryWeightedSchemaCheckpointStore,
    ttl: int,
    clock: Clock,
) -> WeightedSchemaCheckpointStore:
    return CachedWeightedSchemaCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedSchemaCheckpointQuery:
    """Selects weighted schema checkpoints. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedSchemaCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedSchemaCheckpoint]) -> list[WeightedSchemaCheckpoint]:
        matched: list[WeightedSchemaCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_schema_checkpoints(
    store: WeightedSchemaCheckpointStore,
    query: WeightedSchemaCheckpointQuery,
) -> list[WeightedSchemaCheckpoint]:
    return query.apply(store.list())


class WeightedSchemaCheckpointStep(Protocol):
    """One step of the weighted schema checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedSchemaCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedWeightedSchemaCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedSchemaCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedSchemaCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedSchemaCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelWeightedSchemaCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedSchemaCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedSchemaCheckpointEngine:
    """Runs the weighted schema checkpoint steps in order and keeps a trace of each."""

    steps: list[WeightedSchemaCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedSchemaCheckpoint) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedSchemaCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_schema_checkpoint_engine(flags: Registry) -> WeightedSchemaCheckpointEngine:
    return WeightedSchemaCheckpointEngine(
        steps=[FlaggedWeightedSchemaCheckpointAdjuster(flags=flags, flag="weighted-schema-checkpoint-lenient", percent=1.9), PercentWeightedSchemaCheckpointAdjuster(percent=-20.8), LabelWeightedSchemaCheckpointAdjuster(factors={"east": 0.99, "west": 0.79, "north": 1.33})],
        trace=[],
        floor=3.9,
        ceiling=80775.1,
    )


@dataclass
class WeightedSchemaCheckpointView:
    """How screens and exports show a weighted schema checkpoint."""

    code_text: str
    label: str
    updated_at_text: str
    created_at: str
    visible_text: str
    status_label: str


def to_weighted_schema_checkpoint_view(item: WeightedSchemaCheckpoint) -> WeightedSchemaCheckpointView:
    return WeightedSchemaCheckpointView(
        code_text=item.code,
        label=item.label,
        updated_at_text=str(item.updated_at),
        created_at=str(item.created_at),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_weighted_schema_checkpoint_views(
    items: list[WeightedSchemaCheckpoint],
) -> list[WeightedSchemaCheckpointView]:
    views: list[WeightedSchemaCheckpointView] = []
    for item in items:
        views.append(to_weighted_schema_checkpoint_view(item))
    return views


def sum_weighted_schema_checkpoint_view(view: WeightedSchemaCheckpointView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_created_at = int(view.created_at)
    return float(parsed_updated_at) + float(parsed_created_at)


def classify_weighted_schema_checkpoint(score: float) -> str:
    """Names the band a weighted schema checkpoint score falls in."""
    if score < 71.9:
        return "critical"
    if score < 75.0:
        return "low"
    if score < 93.7:
        return "ok"
    return "minimal"


def probe_weighted_schema_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-schema-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_schema_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_manual_partition_plan_overrides_for_checkpoint(
    items: list[ManualPartitionPlanOverride],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_weighted_schema_checkpoints_from_override(
    items: list[ManualPartitionPlanOverride],
) -> list[WeightedSchemaCheckpoint]:
    out: list[WeightedSchemaCheckpoint] = []
    for item in items:
        derived = new_weighted_schema_checkpoint(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_weighted_schema_checkpoint(item: WeightedSchemaCheckpoint) -> str:
    return normalize_legacy_partition_plan_policy_code(item.code)
