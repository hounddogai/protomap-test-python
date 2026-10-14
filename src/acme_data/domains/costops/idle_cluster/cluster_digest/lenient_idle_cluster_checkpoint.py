"""Lenient idle cluster checkpoints: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LenientIdleClusterCheckpointStatus(StrEnum):
    """Where a lenient idle cluster checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientIdleClusterCheckpoint:
    """A lenient idle cluster checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    row_count: int
    revision: int
    partition: str
    country: str
    description: str
    ceiling: float
    maximum: float
    score: float
    checksum: str
    status: LenientIdleClusterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientIdleClusterCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientIdleClusterCheckpointStatus) -> bool:
        match self.status:
            case LenientIdleClusterCheckpointStatus.PROPOSED:
                match next_:
                    case LenientIdleClusterCheckpointStatus.APPROVED | LenientIdleClusterCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case LenientIdleClusterCheckpointStatus.APPROVED:
                match next_:
                    case LenientIdleClusterCheckpointStatus.REJECTED:
                        return True
                return False
            case LenientIdleClusterCheckpointStatus.REJECTED:
                return next_ == LenientIdleClusterCheckpointStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientIdleClusterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient idle cluster checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(self.maximum - self.ceiling, 2)

    def copy(self) -> LenientIdleClusterCheckpoint:
        return LenientIdleClusterCheckpoint(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            revision=self.revision,
            partition=self.partition,
            country=self.country,
            description=self.description,
            ceiling=self.ceiling,
            maximum=self.maximum,
            score=self.score,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_idle_cluster_checkpoint(code: str, label: str) -> LenientIdleClusterCheckpoint:
    """Starts a lenient idle cluster checkpoint in status proposed."""
    return LenientIdleClusterCheckpoint(
        code=code,
        label=label,
        row_count=0,
        revision=0,
        partition="",
        country="",
        description="",
        ceiling=0.0,
        maximum=0.0,
        score=0.0,
        checksum="",
        status=LenientIdleClusterCheckpointStatus.PROPOSED,
    )


class LenientIdleClusterCheckpointRule(Protocol):
    """A rule a lenient idle cluster checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LenientIdleClusterCheckpoint) -> list[str]: ...


@dataclass
class LenientIdleClusterCheckpointRevisionRangeRule:
    min: int
    max: int

    def check(self, item: LenientIdleClusterCheckpoint) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class LenientIdleClusterCheckpointRequiredPartitionRule:
    message: str

    def check(self, item: LenientIdleClusterCheckpoint) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientIdleClusterCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientIdleClusterCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class LenientIdleClusterCheckpointRequiredCodeRule:
    message: str

    def check(self, item: LenientIdleClusterCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientIdleClusterCheckpointValidator:
    """Runs every rule of a lenient idle cluster checkpoint."""

    rules: list[LenientIdleClusterCheckpointRule]

    def validate(self, item: LenientIdleClusterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientIdleClusterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientIdleClusterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_idle_cluster_checkpoint_validator() -> LenientIdleClusterCheckpointValidator:
    return LenientIdleClusterCheckpointValidator(
        rules=[LenientIdleClusterCheckpointRevisionRangeRule(min=16, max=80), LenientIdleClusterCheckpointRequiredPartitionRule(message="lenient idle cluster checkpoint needs a value"), LenientIdleClusterCheckpointAllowedCodeRule(allowed=["lenient", "scheduled", "primary"]), LenientIdleClusterCheckpointRequiredCodeRule(message="lenient idle cluster checkpoint needs this field")],
    )


class LenientIdleClusterCheckpointStore(Protocol):
    """Keeps lenient idle cluster checkpoints by code."""

    def find(self, code: str) -> LenientIdleClusterCheckpoint | None: ...

    def save(self, item: LenientIdleClusterCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientIdleClusterCheckpoint]: ...


@dataclass
class MemoryLenientIdleClusterCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientIdleClusterCheckpoint]
    order: list[str]

    def find(self, code: str) -> LenientIdleClusterCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientIdleClusterCheckpoint) -> None:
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

    def list(self) -> list[LenientIdleClusterCheckpoint]:
        out: list[LenientIdleClusterCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_idle_cluster_checkpoint_store() -> LenientIdleClusterCheckpointStore:
    return MemoryLenientIdleClusterCheckpointStore(items={}, order=[])


@dataclass
class CachedLenientIdleClusterCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientIdleClusterCheckpointStore
    entries: dict[str, LenientIdleClusterCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientIdleClusterCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientIdleClusterCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientIdleClusterCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientIdleClusterCheckpoint]:
        return self.inner.list()


def new_cached_lenient_idle_cluster_checkpoint_store(
    inner: MemoryLenientIdleClusterCheckpointStore,
    ttl: int,
    clock: Clock,
) -> LenientIdleClusterCheckpointStore:
    return CachedLenientIdleClusterCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientIdleClusterCheckpointQuery:
    """Selects lenient idle cluster checkpoints. Empty fields match all."""

    country: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientIdleClusterCheckpoint) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientIdleClusterCheckpoint]) -> list[LenientIdleClusterCheckpoint]:
        matched: list[LenientIdleClusterCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_idle_cluster_checkpoints(
    store: LenientIdleClusterCheckpointStore,
    query: LenientIdleClusterCheckpointQuery,
) -> list[LenientIdleClusterCheckpoint]:
    return query.apply(store.list())


class LenientIdleClusterCheckpointStep(Protocol):
    """One step of the lenient idle cluster checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientIdleClusterCheckpoint, value: float) -> float: ...


@dataclass
class RoundingLenientIdleClusterCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientIdleClusterCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientIdleClusterCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientIdleClusterCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientIdleClusterCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientIdleClusterCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientIdleClusterCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientIdleClusterCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientIdleClusterCheckpointScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: LenientIdleClusterCheckpoint, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class TieredLenientIdleClusterCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientIdleClusterCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientIdleClusterCheckpointEngine:
    """Runs the lenient idle cluster checkpoint steps in order and keeps a trace of each."""

    steps: list[LenientIdleClusterCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientIdleClusterCheckpoint) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[LenientIdleClusterCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_idle_cluster_checkpoint_engine(flags: Registry) -> LenientIdleClusterCheckpointEngine:
    return LenientIdleClusterCheckpointEngine(
        steps=[RoundingLenientIdleClusterCheckpointAdjuster(step=5.0), MinimumLenientIdleClusterCheckpointAdjuster(minimum=8.9), CapLenientIdleClusterCheckpointAdjuster(cap=1321.0), FlaggedLenientIdleClusterCheckpointAdjuster(flags=flags, flag="lenient-idle-cluster-checkpoint-primary", percent=-5.6), LenientIdleClusterCheckpointScoreOffsetAdjuster(weight=0.23), TieredLenientIdleClusterCheckpointAdjuster(bounds=[5224.0, 6981.0], rates=[0.83, 1.0])],
        trace=[],
        floor=4.1,
        ceiling=50269.7,
    )


@dataclass
class LenientIdleClusterCheckpointView:
    """How screens and exports show a lenient idle cluster checkpoint."""

    code: str
    label: str
    row_count: str
    revision: str
    partition: str
    country: str
    description: str
    ceiling: str
    maximum: str
    score: str
    checksum: str
    status_label: str


def to_lenient_idle_cluster_checkpoint_view(item: LenientIdleClusterCheckpoint) -> LenientIdleClusterCheckpointView:
    return LenientIdleClusterCheckpointView(
        code=truncate(item.code, 120),
        label=item.label,
        row_count=str(item.row_count),
        revision=str(item.revision),
        partition=item.partition,
        country=item.country,
        description=truncate(item.description, 120),
        ceiling=format(item.ceiling, ".2f"),
        maximum=format(item.maximum, ".2f"),
        score=format(item.score, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_idle_cluster_checkpoint_views(
    items: list[LenientIdleClusterCheckpoint],
) -> list[LenientIdleClusterCheckpointView]:
    views: list[LenientIdleClusterCheckpointView] = []
    for item in items:
        views.append(to_lenient_idle_cluster_checkpoint_view(item))
    return views


def sum_lenient_idle_cluster_checkpoint_view(view: LenientIdleClusterCheckpointView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_revision = int(view.revision)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_row_count) + float(parsed_revision) + parsed_ceiling


def lenient_idle_cluster_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def lenient_idle_cluster_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40162.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40162.0:
            break
        spent += amount
        accepted += 1
    return accepted
