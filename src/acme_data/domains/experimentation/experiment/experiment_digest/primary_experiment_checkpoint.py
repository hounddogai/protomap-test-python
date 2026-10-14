"""Primary experiment checkpoints: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_draft.adaptive_experiment_ledger import (
    AdaptiveExperimentLedger,
)
from acme_data.domains.experimentation.experiment.experiment_draft.capped_experiment_request import (
    capped_experiment_request_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryExperimentCheckpointStatus(StrEnum):
    """Where a primary experiment checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryExperimentCheckpoint:
    """The record of a primary experiment checkpoint and its current status."""

    code: str
    name: str
    null_ratio: float
    ceiling: float
    owner_team: str
    currency: str
    maximum: float
    expires_at: int
    schema_version: int
    limit: int
    quantity: int
    status: PrimaryExperimentCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExperimentCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExperimentCheckpointStatus) -> bool:
        match self.status:
            case PrimaryExperimentCheckpointStatus.IDLE:
                return next_ == PrimaryExperimentCheckpointStatus.STOPPED
            case PrimaryExperimentCheckpointStatus.WARMING:
                return next_ == PrimaryExperimentCheckpointStatus.STOPPED
            case PrimaryExperimentCheckpointStatus.READY:
                return next_ == PrimaryExperimentCheckpointStatus.DRAINING
            case PrimaryExperimentCheckpointStatus.DRAINING:
                match next_:
                    case PrimaryExperimentCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExperimentCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary experiment checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'primary experiment checkpoint'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.quantity) * self.maximum, 2)

    def copy(self) -> PrimaryExperimentCheckpoint:
        return PrimaryExperimentCheckpoint(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            ceiling=self.ceiling,
            owner_team=self.owner_team,
            currency=self.currency,
            maximum=self.maximum,
            expires_at=self.expires_at,
            schema_version=self.schema_version,
            limit=self.limit,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_experiment_checkpoint(code: str, name: str) -> PrimaryExperimentCheckpoint:
    """Starts a primary experiment checkpoint in status idle."""
    return PrimaryExperimentCheckpoint(
        code=code,
        name=name,
        null_ratio=0.0,
        ceiling=0.0,
        owner_team="",
        currency="",
        maximum=0.0,
        expires_at=0,
        schema_version=0,
        limit=0,
        quantity=0,
        status=PrimaryExperimentCheckpointStatus.IDLE,
    )


class PrimaryExperimentCheckpointRule(Protocol):
    """A rule a primary experiment checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExperimentCheckpoint) -> list[str]: ...


@dataclass
class PrimaryExperimentCheckpointRequiredOwnerTeamRule:
    message: str

    def check(self, item: PrimaryExperimentCheckpoint) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExperimentCheckpointCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryExperimentCheckpoint) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryExperimentCheckpointRequiredCurrencyRule:
    message: str

    def check(self, item: PrimaryExperimentCheckpoint) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExperimentCheckpointValidator:
    """Runs every rule of a primary experiment checkpoint."""

    rules: list[PrimaryExperimentCheckpointRule]

    def validate(self, item: PrimaryExperimentCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExperimentCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExperimentCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_experiment_checkpoint_validator() -> PrimaryExperimentCheckpointValidator:
    return PrimaryExperimentCheckpointValidator(
        rules=[PrimaryExperimentCheckpointRequiredOwnerTeamRule(message="primary experiment checkpoint needs this field"), PrimaryExperimentCheckpointCeilingRangeRule(min=0.4, max=2920.2), PrimaryExperimentCheckpointRequiredCurrencyRule(message="primary experiment checkpoint needs an entry")],
    )


class PrimaryExperimentCheckpointStore(Protocol):
    """Keeps primary experiment checkpoints by code."""

    def find(self, code: str) -> PrimaryExperimentCheckpoint | None: ...

    def save(self, item: PrimaryExperimentCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExperimentCheckpoint]: ...


@dataclass
class MemoryPrimaryExperimentCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExperimentCheckpoint]
    order: list[str]

    def find(self, code: str) -> PrimaryExperimentCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExperimentCheckpoint) -> None:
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

    def list(self) -> list[PrimaryExperimentCheckpoint]:
        out: list[PrimaryExperimentCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_experiment_checkpoint_store() -> PrimaryExperimentCheckpointStore:
    return MemoryPrimaryExperimentCheckpointStore(items={}, order=[])


@dataclass
class CachedPrimaryExperimentCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExperimentCheckpointStore
    entries: dict[str, PrimaryExperimentCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExperimentCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExperimentCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExperimentCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExperimentCheckpoint]:
        return self.inner.list()


def new_cached_primary_experiment_checkpoint_store(
    inner: MemoryPrimaryExperimentCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExperimentCheckpointStore:
    return CachedPrimaryExperimentCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExperimentCheckpointQuery:
    """Selects primary experiment checkpoints. Empty fields match all."""

    owner_team: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExperimentCheckpoint) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExperimentCheckpoint]) -> list[PrimaryExperimentCheckpoint]:
        matched: list[PrimaryExperimentCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_experiment_checkpoints(
    store: PrimaryExperimentCheckpointStore,
    query: PrimaryExperimentCheckpointQuery,
) -> list[PrimaryExperimentCheckpoint]:
    return query.apply(store.list())


class PrimaryExperimentCheckpointStep(Protocol):
    """One step of the primary experiment checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryExperimentCheckpoint, value: float) -> float: ...


@dataclass
class PercentPrimaryExperimentCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryExperimentCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryExperimentCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryExperimentCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryExperimentCheckpointLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: PrimaryExperimentCheckpoint, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class OwnerTeamPrimaryExperimentCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PrimaryExperimentCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPrimaryExperimentCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryExperimentCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryExperimentCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryExperimentCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryExperimentCheckpointEngine:
    """Runs the primary experiment checkpoint steps in order and keeps a trace of each."""

    steps: list[PrimaryExperimentCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryExperimentCheckpoint) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryExperimentCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_experiment_checkpoint_engine() -> PrimaryExperimentCheckpointEngine:
    return PrimaryExperimentCheckpointEngine(
        steps=[PercentPrimaryExperimentCheckpointAdjuster(percent=4.9), MinimumPrimaryExperimentCheckpointAdjuster(minimum=44.4), PrimaryExperimentCheckpointLimitOffsetAdjuster(weight=0.57), OwnerTeamPrimaryExperimentCheckpointAdjuster(factors={"east": 1.37}), TieredPrimaryExperimentCheckpointAdjuster(bounds=[238.0, 6938.0, 8162.0], rates=[1.18, 0.94, 1.19]), RoundingPrimaryExperimentCheckpointAdjuster(step=5.0)],
        trace=[],
        floor=0.9,
        ceiling=29806.6,
    )


@dataclass
class PrimaryExperimentCheckpointDesk:
    """Moves primary experiment checkpoints through their life cycle and keeps a journal of what it did."""

    store: PrimaryExperimentCheckpointStore
    validator: PrimaryExperimentCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryExperimentCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary experiment checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryExperimentCheckpointStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary experiment checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryExperimentCheckpointStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary experiment checkpoint {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_primary_experiment_checkpoint_desk(
    store: PrimaryExperimentCheckpointStore,
    clock: Clock,
) -> PrimaryExperimentCheckpointDesk:
    return PrimaryExperimentCheckpointDesk(
        store=store,
        validator=default_primary_experiment_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_experiment_checkpoint_engine(),
    )


def primary_experiment_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_primary_experiment_checkpoint_code(code: str) -> str:
    """Puts a primary experiment checkpoint code in its canonical PEC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEC-"):
        return clean
    return f"PEC-{clean.replace(' ', '-')}"


def merge_primary_experiment_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_experiment_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-experiment-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_experiment_ledgers_for_checkpoint(items: list[AdaptiveExperimentLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_primary_experiment_checkpoints_from_ledger(
    items: list[AdaptiveExperimentLedger],
) -> list[PrimaryExperimentCheckpoint]:
    out: list[PrimaryExperimentCheckpoint] = []
    for item in items:
        derived = new_primary_experiment_checkpoint(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_primary_experiment_checkpoint(item: PrimaryExperimentCheckpoint) -> float:
    return capped_experiment_request_weight(3, True)
