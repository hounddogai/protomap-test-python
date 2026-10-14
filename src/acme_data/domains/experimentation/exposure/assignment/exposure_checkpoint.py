"""Exposure checkpoints: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.audit.weighted_variant_policy import (
    WeightedVariantPolicy,
    classify_weighted_variant_policy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureCheckpointStatus(StrEnum):
    """Where a exposure checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExposureCheckpoint:
    """A exposure checkpoint as the exposure team keeps it."""

    code: str
    name: str
    summary: str
    sequence: int
    expires_at: int
    status: ExposureCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExposureCheckpointStatus) -> bool:
        match self.status:
            case ExposureCheckpointStatus.DRAFT:
                return next_ == ExposureCheckpointStatus.PENDING or next_ == ExposureCheckpointStatus.CLOSED
            case ExposureCheckpointStatus.PENDING:
                return next_ == ExposureCheckpointStatus.ACTIVE or next_ == ExposureCheckpointStatus.CLOSED
            case ExposureCheckpointStatus.ACTIVE:
                return next_ == ExposureCheckpointStatus.CLOSED
            case ExposureCheckpointStatus.SUSPENDED:
                match next_:
                    case ExposureCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'exposure checkpoint'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.expires_at) - float(self.sequence), 2)

    def copy(self) -> ExposureCheckpoint:
        return ExposureCheckpoint(
            code=self.code,
            name=self.name,
            summary=self.summary,
            sequence=self.sequence,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_exposure_checkpoint(code: str, name: str) -> ExposureCheckpoint:
    """Starts a exposure checkpoint in status draft."""
    return ExposureCheckpoint(
        code=code,
        name=name,
        summary="",
        sequence=0,
        expires_at=0,
        status=ExposureCheckpointStatus.DRAFT,
    )


class ExposureCheckpointRule(Protocol):
    """A rule a exposure checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ExposureCheckpoint) -> list[str]: ...


@dataclass
class ExposureCheckpointNameLengthRule:
    max_length: int

    def check(self, item: ExposureCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExposureCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class ExposureCheckpointRequiredCodeRule:
    message: str

    def check(self, item: ExposureCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureCheckpointValidator:
    """Runs every rule of a exposure checkpoint."""

    rules: list[ExposureCheckpointRule]

    def validate(self, item: ExposureCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_checkpoint_validator() -> ExposureCheckpointValidator:
    return ExposureCheckpointValidator(
        rules=[ExposureCheckpointNameLengthRule(max_length=3600), ExposureCheckpointAllowedNameRule(allowed=[]), ExposureCheckpointRequiredCodeRule(message="exposure checkpoint needs this field")],
    )


class ExposureCheckpointStore(Protocol):
    """Keeps exposure checkpoints by code."""

    def find(self, code: str) -> ExposureCheckpoint | None: ...

    def save(self, item: ExposureCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureCheckpoint]: ...


@dataclass
class MemoryExposureCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureCheckpoint]
    order: list[str]

    def find(self, code: str) -> ExposureCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureCheckpoint) -> None:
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

    def list(self) -> list[ExposureCheckpoint]:
        out: list[ExposureCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_checkpoint_store() -> ExposureCheckpointStore:
    return MemoryExposureCheckpointStore(items={}, order=[])


@dataclass
class CachedExposureCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureCheckpointStore
    entries: dict[str, ExposureCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureCheckpoint]:
        return self.inner.list()


def new_cached_exposure_checkpoint_store(
    inner: MemoryExposureCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ExposureCheckpointStore:
    return CachedExposureCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExposureCheckpointQuery:
    """Selects exposure checkpoints. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureCheckpoint]) -> list[ExposureCheckpoint]:
        matched: list[ExposureCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_checkpoints(
    store: ExposureCheckpointStore,
    query: ExposureCheckpointQuery,
) -> list[ExposureCheckpoint]:
    return query.apply(store.list())


class ExposureCheckpointFactor(Protocol):
    """One step of the exposure checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureCheckpoint, value: float) -> float: ...


@dataclass
class RoundingExposureCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameExposureCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ExposureCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExposureCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExposureCheckpointSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: ExposureCheckpoint, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class FlaggedExposureCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExposureCheckpointEngine:
    """Runs the exposure checkpoint steps in order and keeps a trace of each."""

    steps: list[ExposureCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExposureCheckpoint) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ExposureCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_exposure_checkpoint_engine(flags: Registry) -> ExposureCheckpointEngine:
    return ExposureCheckpointEngine(
        steps=[RoundingExposureCheckpointAdjuster(step=0.05), NameExposureCheckpointAdjuster(factors={"east": 0.9}), MinimumExposureCheckpointAdjuster(minimum=16.2), ExposureCheckpointSequenceOffsetAdjuster(weight=1.01), FlaggedExposureCheckpointAdjuster(flags=flags, flag="exposure-checkpoint-pending", percent=2.1)],
        trace=[],
        floor=3.2,
        ceiling=48066.4,
    )


@dataclass
class ExposureCheckpointReport:
    """Totals of exposure checkpoints by name."""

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


def build_exposure_checkpoint_report(
    title: str,
    items: list[ExposureCheckpoint],
    clock: Clock,
) -> ExposureCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ExposureCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureCheckpointManager:
    """Moves exposure checkpoints through their life cycle and keeps a journal of what it did."""

    store: ExposureCheckpointStore
    validator: ExposureCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: ExposureCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure checkpoint {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_exposure_checkpoint_manager(
    store: ExposureCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> ExposureCheckpointManager:
    return ExposureCheckpointManager(
        store=store,
        validator=default_exposure_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_checkpoint_engine(flags),
    )


def probe_exposure_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def exposure_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def exposure_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_weighted_variant_policies_for_checkpoint(items: list[WeightedVariantPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_exposure_checkpoints_from_policy(items: list[WeightedVariantPolicy]) -> list[ExposureCheckpoint]:
    out: list[ExposureCheckpoint] = []
    for item in items:
        derived = new_exposure_checkpoint(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_exposure_checkpoint(item: ExposureCheckpoint) -> str:
    return classify_weighted_variant_policy(item.weighted_load())
