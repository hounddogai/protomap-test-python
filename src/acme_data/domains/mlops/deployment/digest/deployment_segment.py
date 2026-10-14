"""Deployment segments: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.baseline.lenient_rollback_schedule import (
    normalize_lenient_rollback_schedule_code,
)
from acme_data.domains.mlops.rollback.baseline.rollback_policy import RollbackPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DeploymentSegmentStatus(StrEnum):
    """Where a deployment segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentSegment:
    """A deployment segment as the deployment team keeps it."""

    code: str
    name: str
    threshold: float
    label: str
    currency: str
    ratio: float
    weight: float
    row_count: int
    schema_version: int
    status: DeploymentSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentSegmentStatus) -> bool:
        match self.status:
            case DeploymentSegmentStatus.PLANNED:
                return next_ == DeploymentSegmentStatus.CANCELLED
            case DeploymentSegmentStatus.SCHEDULED:
                return next_ == DeploymentSegmentStatus.CANCELLED
            case DeploymentSegmentStatus.IN_PROGRESS:
                return next_ == DeploymentSegmentStatus.COMPLETED or next_ == DeploymentSegmentStatus.CANCELLED
            case DeploymentSegmentStatus.COMPLETED:
                return next_ == DeploymentSegmentStatus.CANCELLED
        return False

    def move_to(self, next_: DeploymentSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(self.threshold * self.weight, 2)

    def copy(self) -> DeploymentSegment:
        return DeploymentSegment(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            label=self.label,
            currency=self.currency,
            ratio=self.ratio,
            weight=self.weight,
            row_count=self.row_count,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_segment(code: str, name: str) -> DeploymentSegment:
    """Starts a deployment segment in status planned."""
    return DeploymentSegment(
        code=code,
        name=name,
        threshold=0.0,
        label="",
        currency="",
        ratio=0.0,
        weight=0.0,
        row_count=0,
        schema_version=0,
        status=DeploymentSegmentStatus.PLANNED,
    )


class DeploymentSegmentRule(Protocol):
    """A rule a deployment segment must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentSegment) -> list[str]: ...


@dataclass
class DeploymentSegmentCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentSegmentRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentSegment) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class DeploymentSegmentRequiredCodeRule:
    message: str

    def check(self, item: DeploymentSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentSegmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentSegment) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class DeploymentSegmentValidator:
    """Runs every rule of a deployment segment."""

    rules: list[DeploymentSegmentRule]

    def validate(self, item: DeploymentSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_segment_validator() -> DeploymentSegmentValidator:
    return DeploymentSegmentValidator(
        rules=[DeploymentSegmentCodeLengthRule(max_length=64), DeploymentSegmentRatioRangeRule(min=9.3, max=3836.1), DeploymentSegmentRequiredCodeRule(message="deployment segment needs this field"), DeploymentSegmentRowCountRangeRule(min=16, max=64)],
    )


class DeploymentSegmentStore(Protocol):
    """Keeps deployment segments by code."""

    def find(self, code: str) -> DeploymentSegment | None: ...

    def save(self, item: DeploymentSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentSegment]: ...


@dataclass
class MemoryDeploymentSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentSegment]
    order: list[str]

    def find(self, code: str) -> DeploymentSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentSegment) -> None:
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

    def list(self) -> list[DeploymentSegment]:
        out: list[DeploymentSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_segment_store() -> DeploymentSegmentStore:
    return MemoryDeploymentSegmentStore(items={}, order=[])


@dataclass
class CachedDeploymentSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentSegmentStore
    entries: dict[str, DeploymentSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentSegment]:
        return self.inner.list()


def new_cached_deployment_segment_store(
    inner: MemoryDeploymentSegmentStore,
    ttl: int,
    clock: Clock,
) -> DeploymentSegmentStore:
    return CachedDeploymentSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentSegmentQuery:
    """Selects deployment segments. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentSegment]) -> list[DeploymentSegment]:
        matched: list[DeploymentSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_segments(
    store: DeploymentSegmentStore,
    query: DeploymentSegmentQuery,
) -> list[DeploymentSegment]:
    return query.apply(store.list())


class DeploymentSegmentStep(Protocol):
    """One step of the deployment segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentSegment, value: float) -> float: ...


@dataclass
class NameDeploymentSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeploymentSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDeploymentSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDeploymentSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDeploymentSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentSegmentEngine:
    """Runs the deployment segment steps in order and keeps a trace of each."""

    steps: list[DeploymentSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeploymentSegment) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_deployment_segment_engine() -> DeploymentSegmentEngine:
    return DeploymentSegmentEngine(
        steps=[NameDeploymentSegmentAdjuster(factors={"retail": 1.14, "online": 1.23}), MinimumDeploymentSegmentAdjuster(minimum=2.0), RoundingDeploymentSegmentAdjuster(step=0.25), CapDeploymentSegmentAdjuster(cap=17742.0)],
        trace=[],
        floor=1.5,
        ceiling=32275.1,
    )


@dataclass
class DeploymentSegmentCoordinator:
    """Moves deployment segments through their life cycle and keeps a journal of what it did."""

    store: DeploymentSegmentStore
    validator: DeploymentSegmentValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentSegmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentSegmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment segment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_deployment_segment_coordinator(store: DeploymentSegmentStore, clock: Clock) -> DeploymentSegmentCoordinator:
    return DeploymentSegmentCoordinator(
        store=store,
        validator=default_deployment_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_segment_engine(),
    )


def probe_deployment_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_deployment_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def deployment_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_rollback_policies_for_segment(items: list[RollbackPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_deployment_segments_from_policy(items: list[RollbackPolicy]) -> list[DeploymentSegment]:
    out: list[DeploymentSegment] = []
    for item in items:
        derived = new_deployment_segment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_deployment_segment(item: DeploymentSegment) -> str:
    return normalize_lenient_rollback_schedule_code(item.code)
