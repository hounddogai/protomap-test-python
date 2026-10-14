"""Adaptive quarantine checkpoints: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.score.default_quarantine_score import DefaultQuarantineScore
from acme_data.domains.quality.quarantine.score.scheduled_quarantine_rule import classify_scheduled_quarantine_rule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveQuarantineCheckpointStatus(StrEnum):
    """Where a adaptive quarantine checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveQuarantineCheckpoint:
    """A adaptive quarantine checkpoint as the quarantine team keeps it."""

    code: str
    label: str
    external_ref: str
    minimum: float
    budget: float
    updated_at: int
    rate: float
    status: AdaptiveQuarantineCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQuarantineCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQuarantineCheckpointStatus) -> bool:
        match self.status:
            case AdaptiveQuarantineCheckpointStatus.NEW:
                return next_ == AdaptiveQuarantineCheckpointStatus.RUNNING or next_ == AdaptiveQuarantineCheckpointStatus.FAILED
            case AdaptiveQuarantineCheckpointStatus.QUEUED:
                return next_ == AdaptiveQuarantineCheckpointStatus.RUNNING
            case AdaptiveQuarantineCheckpointStatus.RUNNING:
                return next_ == AdaptiveQuarantineCheckpointStatus.FAILED
            case AdaptiveQuarantineCheckpointStatus.DONE:
                return next_ == AdaptiveQuarantineCheckpointStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveQuarantineCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive quarantine checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(self.rate - float(self.updated_at), 2)

    def copy(self) -> AdaptiveQuarantineCheckpoint:
        return AdaptiveQuarantineCheckpoint(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            minimum=self.minimum,
            budget=self.budget,
            updated_at=self.updated_at,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_quarantine_checkpoint(code: str, label: str) -> AdaptiveQuarantineCheckpoint:
    """Starts a adaptive quarantine checkpoint in status new."""
    return AdaptiveQuarantineCheckpoint(
        code=code,
        label=label,
        external_ref="",
        minimum=0.0,
        budget=0.0,
        updated_at=0,
        rate=0.0,
        status=AdaptiveQuarantineCheckpointStatus.NEW,
    )


class AdaptiveQuarantineCheckpointRule(Protocol):
    """A rule a adaptive quarantine checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQuarantineCheckpoint) -> list[str]: ...


@dataclass
class AdaptiveQuarantineCheckpointRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveQuarantineCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQuarantineCheckpointBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveQuarantineCheckpoint) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveQuarantineCheckpointRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveQuarantineCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQuarantineCheckpointValidator:
    """Runs every rule of a adaptive quarantine checkpoint."""

    rules: list[AdaptiveQuarantineCheckpointRule]

    def validate(self, item: AdaptiveQuarantineCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveQuarantineCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQuarantineCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_quarantine_checkpoint_validator() -> AdaptiveQuarantineCheckpointValidator:
    return AdaptiveQuarantineCheckpointValidator(
        rules=[AdaptiveQuarantineCheckpointRequiredLabelRule(message="adaptive quarantine checkpoint needs a value"), AdaptiveQuarantineCheckpointBudgetRangeRule(min=4.2, max=1086.8), AdaptiveQuarantineCheckpointRequiredCodeRule(message="adaptive quarantine checkpoint needs a value")],
    )


class AdaptiveQuarantineCheckpointStore(Protocol):
    """Keeps adaptive quarantine checkpoints by code."""

    def find(self, code: str) -> AdaptiveQuarantineCheckpoint | None: ...

    def save(self, item: AdaptiveQuarantineCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveQuarantineCheckpoint]: ...


@dataclass
class MemoryAdaptiveQuarantineCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveQuarantineCheckpoint]
    order: list[str]

    def find(self, code: str) -> AdaptiveQuarantineCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveQuarantineCheckpoint) -> None:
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

    def list(self) -> list[AdaptiveQuarantineCheckpoint]:
        out: list[AdaptiveQuarantineCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_quarantine_checkpoint_store() -> AdaptiveQuarantineCheckpointStore:
    return MemoryAdaptiveQuarantineCheckpointStore(items={}, order=[])


@dataclass
class CachedAdaptiveQuarantineCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveQuarantineCheckpointStore
    entries: dict[str, AdaptiveQuarantineCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveQuarantineCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveQuarantineCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveQuarantineCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveQuarantineCheckpoint]:
        return self.inner.list()


def new_cached_adaptive_quarantine_checkpoint_store(
    inner: MemoryAdaptiveQuarantineCheckpointStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveQuarantineCheckpointStore:
    return CachedAdaptiveQuarantineCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveQuarantineCheckpointQuery:
    """Selects adaptive quarantine checkpoints. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveQuarantineCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveQuarantineCheckpoint]) -> list[AdaptiveQuarantineCheckpoint]:
        matched: list[AdaptiveQuarantineCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_quarantine_checkpoints(
    store: AdaptiveQuarantineCheckpointStore,
    query: AdaptiveQuarantineCheckpointQuery,
) -> list[AdaptiveQuarantineCheckpoint]:
    return query.apply(store.list())


class AdaptiveQuarantineCheckpointModifier(Protocol):
    """One step of the adaptive quarantine checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveQuarantineCheckpoint, value: float) -> float: ...


@dataclass
class MinimumAdaptiveQuarantineCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveQuarantineCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveQuarantineCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveQuarantineCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveQuarantineCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveQuarantineCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveQuarantineCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveQuarantineCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveQuarantineCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveQuarantineCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveQuarantineCheckpointEngine:
    """Runs the adaptive quarantine checkpoint steps in order and keeps a trace of each."""

    steps: list[AdaptiveQuarantineCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveQuarantineCheckpoint) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveQuarantineCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_quarantine_checkpoint_engine(flags: Registry) -> AdaptiveQuarantineCheckpointEngine:
    return AdaptiveQuarantineCheckpointEngine(
        steps=[MinimumAdaptiveQuarantineCheckpointAdjuster(minimum=1.5), FlaggedAdaptiveQuarantineCheckpointAdjuster(flags=flags, flag="adaptive-quarantine-checkpoint-strict", percent=8.3), TieredAdaptiveQuarantineCheckpointAdjuster(bounds=[1607.0, 5748.0, 8017.0, 8782.0], rates=[0.98, 0.98, 1.06, 0.82]), RoundingAdaptiveQuarantineCheckpointAdjuster(step=5.0), PercentAdaptiveQuarantineCheckpointAdjuster(percent=-13.7)],
        trace=[],
        floor=1.2,
        ceiling=35864.2,
    )


@dataclass
class AdaptiveQuarantineCheckpointWorkflow:
    """Moves adaptive quarantine checkpoints through their life cycle and keeps a journal of what it did."""

    store: AdaptiveQuarantineCheckpointStore
    validator: AdaptiveQuarantineCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveQuarantineCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive quarantine checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveQuarantineCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive quarantine checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveQuarantineCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive quarantine checkpoint {code} not found")
        result = self.engine.compute(item)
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


def new_adaptive_quarantine_checkpoint_workflow(
    store: AdaptiveQuarantineCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveQuarantineCheckpointWorkflow:
    return AdaptiveQuarantineCheckpointWorkflow(
        store=store,
        validator=default_adaptive_quarantine_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_quarantine_checkpoint_engine(flags),
    )


def adaptive_quarantine_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94150.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94150.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_quarantine_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def adaptive_quarantine_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_default_quarantine_scores_for_checkpoint(items: list[DefaultQuarantineScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_adaptive_quarantine_checkpoints_from_score(
    items: list[DefaultQuarantineScore],
) -> list[AdaptiveQuarantineCheckpoint]:
    out: list[AdaptiveQuarantineCheckpoint] = []
    for item in items:
        derived = new_adaptive_quarantine_checkpoint(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_adaptive_quarantine_checkpoint(item: AdaptiveQuarantineCheckpoint) -> str:
    return classify_scheduled_quarantine_rule(item.net_total())
