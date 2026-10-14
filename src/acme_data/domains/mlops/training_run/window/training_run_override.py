"""Training run overrides: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.manifests.deployment_policy import (
    DeploymentPolicy,
    normalize_deployment_policy_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TrainingRunOverrideStatus(StrEnum):
    """Where a training run override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TrainingRunOverride:
    """A training run override. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    updated_at: int
    description: str
    drift: float
    status: TrainingRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunOverrideStatus) -> bool:
        match self.status:
            case TrainingRunOverrideStatus.DRAFT:
                return next_ == TrainingRunOverrideStatus.PENDING
            case TrainingRunOverrideStatus.PENDING:
                return next_ == TrainingRunOverrideStatus.CLOSED
            case TrainingRunOverrideStatus.ACTIVE:
                match next_:
                    case TrainingRunOverrideStatus.SUSPENDED | TrainingRunOverrideStatus.CLOSED:
                        return True
                return False
            case TrainingRunOverrideStatus.SUSPENDED:
                return next_ == TrainingRunOverrideStatus.CLOSED
        return False

    def move_to(self, next_: TrainingRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(self.drift + float(self.updated_at), 2)

    def copy(self) -> TrainingRunOverride:
        return TrainingRunOverride(
            code=self.code,
            name=self.name,
            visible=self.visible,
            updated_at=self.updated_at,
            description=self.description,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_override(code: str, name: str) -> TrainingRunOverride:
    """Starts a training run override in status draft."""
    return TrainingRunOverride(
        code=code,
        name=name,
        visible=False,
        updated_at=0,
        description="",
        drift=0.0,
        status=TrainingRunOverrideStatus.DRAFT,
    )


class TrainingRunOverrideRule(Protocol):
    """A rule a training run override must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunOverride) -> list[str]: ...


@dataclass
class TrainingRunOverrideDriftRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunOverride) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunOverrideDescriptionLengthRule:
    max_length: int

    def check(self, item: TrainingRunOverride) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunOverrideRequiredNameRule:
    message: str

    def check(self, item: TrainingRunOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunOverrideValidator:
    """Runs every rule of a training run override."""

    rules: list[TrainingRunOverrideRule]

    def validate(self, item: TrainingRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_override_validator() -> TrainingRunOverrideValidator:
    return TrainingRunOverrideValidator(
        rules=[TrainingRunOverrideDriftRangeRule(min=1.9, max=1706.3), TrainingRunOverrideDescriptionLengthRule(max_length=64), TrainingRunOverrideRequiredNameRule(message="training run override needs an entry")],
    )


class TrainingRunOverrideStore(Protocol):
    """Keeps training run overrides by code."""

    def find(self, code: str) -> TrainingRunOverride | None: ...

    def save(self, item: TrainingRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunOverride]: ...


@dataclass
class MemoryTrainingRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunOverride]
    order: list[str]

    def find(self, code: str) -> TrainingRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunOverride) -> None:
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

    def list(self) -> list[TrainingRunOverride]:
        out: list[TrainingRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_override_store() -> TrainingRunOverrideStore:
    return MemoryTrainingRunOverrideStore(items={}, order=[])


@dataclass
class CachedTrainingRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunOverrideStore
    entries: dict[str, TrainingRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunOverride]:
        return self.inner.list()


def new_cached_training_run_override_store(
    inner: MemoryTrainingRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunOverrideStore:
    return CachedTrainingRunOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunOverrideQuery:
    """Selects training run overrides. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunOverride]) -> list[TrainingRunOverride]:
        matched: list[TrainingRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_overrides(
    store: TrainingRunOverrideStore,
    query: TrainingRunOverrideQuery,
) -> list[TrainingRunOverride]:
    return query.apply(store.list())


class TrainingRunOverrideAdjuster(Protocol):
    """One step of the training run override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunOverride, value: float) -> float: ...


@dataclass
class FlaggedTrainingRunOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameTrainingRunOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TrainingRunOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTrainingRunOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TrainingRunOverrideUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: TrainingRunOverride, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class PercentTrainingRunOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTrainingRunOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TrainingRunOverrideEngine:
    """Runs the training run override steps in order and keeps a trace of each."""

    steps: list[TrainingRunOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TrainingRunOverride) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[TrainingRunOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_training_run_override_engine(flags: Registry) -> TrainingRunOverrideEngine:
    return TrainingRunOverrideEngine(
        steps=[FlaggedTrainingRunOverrideAdjuster(flags=flags, flag="training-run-override-tiered", percent=-2.8), NameTrainingRunOverrideAdjuster(factors={"north": 0.74}), CapTrainingRunOverrideAdjuster(cap=42769.0), TrainingRunOverrideUpdatedAtOffsetAdjuster(weight=0.2), PercentTrainingRunOverrideAdjuster(percent=-5.7), MinimumTrainingRunOverrideAdjuster(minimum=46.1)],
        trace=[],
        floor=3.7,
        ceiling=27599.7,
    )


@dataclass
class TrainingRunOverrideManager:
    """Moves training run overrides through their life cycle and keeps a journal of what it did."""

    store: TrainingRunOverrideStore
    validator: TrainingRunOverrideValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run override {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run override {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_training_run_override_manager(
    store: TrainingRunOverrideStore,
    clock: Clock,
    flags: Registry,
) -> TrainingRunOverrideManager:
    return TrainingRunOverrideManager(
        store=store,
        validator=default_training_run_override_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_override_engine(flags),
    )


def probe_training_run_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def training_run_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_training_run_override_code(code: str) -> str:
    """Puts a training run override code in its canonical TRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRO-"):
        return clean
    return f"TRO-{clean.replace(' ', '-')}"


def summarize_deployment_policies_for_override(items: list[DeploymentPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_training_run_overrides_from_policy(items: list[DeploymentPolicy]) -> list[TrainingRunOverride]:
    out: list[TrainingRunOverride] = []
    for item in items:
        derived = new_training_run_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_training_run_override(item: TrainingRunOverride) -> str:
    return normalize_deployment_policy_code(item.code)
