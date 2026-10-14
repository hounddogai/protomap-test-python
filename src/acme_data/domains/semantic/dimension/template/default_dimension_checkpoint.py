"""Default dimension checkpoints: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultDimensionCheckpointStatus(StrEnum):
    """Where a default dimension checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultDimensionCheckpoint:
    """The record of a default dimension checkpoint and its current status."""

    code: str
    title: str
    owner_team: str
    ceiling: float
    drift: float
    cost: float
    sample_rate: float
    approved: bool
    margin: float
    updated_at: int
    status: DefaultDimensionCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDimensionCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultDimensionCheckpointStatus) -> bool:
        match self.status:
            case DefaultDimensionCheckpointStatus.REQUESTED:
                match next_:
                    case DefaultDimensionCheckpointStatus.REVOKED | DefaultDimensionCheckpointStatus.EXPIRED:
                        return True
                return False
            case DefaultDimensionCheckpointStatus.GRANTED:
                match next_:
                    case DefaultDimensionCheckpointStatus.REVOKED | DefaultDimensionCheckpointStatus.EXPIRED:
                        return True
                return False
            case DefaultDimensionCheckpointStatus.REVOKED:
                return next_ == DefaultDimensionCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultDimensionCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dimension checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'default dimension checkpoint'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.cost * self.sample_rate, 2)

    def copy(self) -> DefaultDimensionCheckpoint:
        return DefaultDimensionCheckpoint(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            ceiling=self.ceiling,
            drift=self.drift,
            cost=self.cost,
            sample_rate=self.sample_rate,
            approved=self.approved,
            margin=self.margin,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_dimension_checkpoint(code: str, title: str) -> DefaultDimensionCheckpoint:
    """Starts a default dimension checkpoint in status requested."""
    return DefaultDimensionCheckpoint(
        code=code,
        title=title,
        owner_team="",
        ceiling=0.0,
        drift=0.0,
        cost=0.0,
        sample_rate=0.0,
        approved=False,
        margin=0.0,
        updated_at=0,
        status=DefaultDimensionCheckpointStatus.REQUESTED,
    )


class DefaultDimensionCheckpointRule(Protocol):
    """A rule a default dimension checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDimensionCheckpoint) -> list[str]: ...


@dataclass
class DefaultDimensionCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: DefaultDimensionCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDimensionCheckpointApprovedGuardRule:
    limit: float

    def check(self, item: DefaultDimensionCheckpoint) -> list[str]:
        if item.approved and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while approved"]
        return []


@dataclass
class DefaultDimensionCheckpointDriftRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDimensionCheckpoint) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class DefaultDimensionCheckpointValidator:
    """Runs every rule of a default dimension checkpoint."""

    rules: list[DefaultDimensionCheckpointRule]

    def validate(self, item: DefaultDimensionCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDimensionCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDimensionCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dimension_checkpoint_validator() -> DefaultDimensionCheckpointValidator:
    return DefaultDimensionCheckpointValidator(
        rules=[DefaultDimensionCheckpointTitleLengthRule(max_length=16), DefaultDimensionCheckpointApprovedGuardRule(limit=4.7), DefaultDimensionCheckpointDriftRangeRule(min=7.2, max=3331.8)],
    )


class DefaultDimensionCheckpointStore(Protocol):
    """Keeps default dimension checkpoints by code."""

    def find(self, code: str) -> DefaultDimensionCheckpoint | None: ...

    def save(self, item: DefaultDimensionCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDimensionCheckpoint]: ...


@dataclass
class MemoryDefaultDimensionCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDimensionCheckpoint]
    order: list[str]

    def find(self, code: str) -> DefaultDimensionCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDimensionCheckpoint) -> None:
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

    def list(self) -> list[DefaultDimensionCheckpoint]:
        out: list[DefaultDimensionCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_dimension_checkpoint_store() -> DefaultDimensionCheckpointStore:
    return MemoryDefaultDimensionCheckpointStore(items={}, order=[])


@dataclass
class CachedDefaultDimensionCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDimensionCheckpointStore
    entries: dict[str, DefaultDimensionCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDimensionCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDimensionCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDimensionCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDimensionCheckpoint]:
        return self.inner.list()


def new_cached_default_dimension_checkpoint_store(
    inner: MemoryDefaultDimensionCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DefaultDimensionCheckpointStore:
    return CachedDefaultDimensionCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDimensionCheckpointQuery:
    """Selects default dimension checkpoints. Empty fields match all."""

    owner_team: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDimensionCheckpoint) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDimensionCheckpoint]) -> list[DefaultDimensionCheckpoint]:
        matched: list[DefaultDimensionCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_dimension_checkpoints(
    store: DefaultDimensionCheckpointStore,
    query: DefaultDimensionCheckpointQuery,
) -> list[DefaultDimensionCheckpoint]:
    return query.apply(store.list())


class DefaultDimensionCheckpointModifier(Protocol):
    """One step of the default dimension checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDimensionCheckpoint, value: float) -> float: ...


@dataclass
class DefaultDimensionCheckpointUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: DefaultDimensionCheckpoint, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapDefaultDimensionCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultDimensionCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultDimensionCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultDimensionCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamDefaultDimensionCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: DefaultDimensionCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultDimensionCheckpointEngine:
    """Runs the default dimension checkpoint steps in order and keeps a trace of each."""

    steps: list[DefaultDimensionCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultDimensionCheckpoint) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultDimensionCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_dimension_checkpoint_engine() -> DefaultDimensionCheckpointEngine:
    return DefaultDimensionCheckpointEngine(
        steps=[DefaultDimensionCheckpointUpdatedAtOffsetAdjuster(weight=2.0), CapDefaultDimensionCheckpointAdjuster(cap=42264.0), RoundingDefaultDimensionCheckpointAdjuster(step=0.05), OwnerTeamDefaultDimensionCheckpointAdjuster(factors={"west": 1.18, "north": 0.73})],
        trace=[],
        floor=4.4,
        ceiling=49226.9,
    )


def probe_default_dimension_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-dimension-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_dimension_checkpoint(score: float) -> str:
    """Names the band a default dimension checkpoint score falls in."""
    if score < 30.5:
        return "minimal"
    if score < 37.3:
        return "watch"
    if score < 88.7:
        return "low"
    return "high"


def normalize_default_dimension_checkpoint_code(code: str) -> str:
    """Puts a default dimension checkpoint code in its canonical DDC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DDC-"):
        return clean
    return f"DDC-{clean.replace(' ', '-')}"


def default_dimension_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
