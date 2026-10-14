"""Strict analysis checkpoints: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class StrictAnalysisCheckpointStatus(StrEnum):
    """Where a strict analysis checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictAnalysisCheckpoint:
    """A strict analysis checkpoint as the analysis team keeps it."""

    code: str
    name: str
    null_ratio: float
    sequence: int
    visible: bool
    drift: float
    status: StrictAnalysisCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAnalysisCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictAnalysisCheckpointStatus) -> bool:
        match self.status:
            case StrictAnalysisCheckpointStatus.OPEN:
                match next_:
                    case StrictAnalysisCheckpointStatus.ARCHIVED:
                        return True
                return False
            case StrictAnalysisCheckpointStatus.IN_REVIEW:
                return next_ == StrictAnalysisCheckpointStatus.RESOLVED or next_ == StrictAnalysisCheckpointStatus.ARCHIVED
            case StrictAnalysisCheckpointStatus.RESOLVED:
                match next_:
                    case StrictAnalysisCheckpointStatus.ARCHIVED:
                        return True
                return False
            case StrictAnalysisCheckpointStatus.REOPENED:
                match next_:
                    case StrictAnalysisCheckpointStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictAnalysisCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict analysis checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict analysis checkpoint'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.sequence) - self.drift, 2)

    def copy(self) -> StrictAnalysisCheckpoint:
        return StrictAnalysisCheckpoint(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            sequence=self.sequence,
            visible=self.visible,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_analysis_checkpoint(code: str, name: str) -> StrictAnalysisCheckpoint:
    """Starts a strict analysis checkpoint in status open."""
    return StrictAnalysisCheckpoint(
        code=code,
        name=name,
        null_ratio=0.0,
        sequence=0,
        visible=False,
        drift=0.0,
        status=StrictAnalysisCheckpointStatus.OPEN,
    )


class StrictAnalysisCheckpointRule(Protocol):
    """A rule a strict analysis checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StrictAnalysisCheckpoint) -> list[str]: ...


@dataclass
class StrictAnalysisCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: StrictAnalysisCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAnalysisCheckpointNameLengthRule:
    max_length: int

    def check(self, item: StrictAnalysisCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAnalysisCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: StrictAnalysisCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class StrictAnalysisCheckpointRequiredCodeRule:
    message: str

    def check(self, item: StrictAnalysisCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictAnalysisCheckpointValidator:
    """Runs every rule of a strict analysis checkpoint."""

    rules: list[StrictAnalysisCheckpointRule]

    def validate(self, item: StrictAnalysisCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictAnalysisCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictAnalysisCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_analysis_checkpoint_validator() -> StrictAnalysisCheckpointValidator:
    return StrictAnalysisCheckpointValidator(
        rules=[StrictAnalysisCheckpointCodeLengthRule(max_length=1000), StrictAnalysisCheckpointNameLengthRule(max_length=120), StrictAnalysisCheckpointAllowedNameRule(allowed=["pending", "manual"]), StrictAnalysisCheckpointRequiredCodeRule(message="strict analysis checkpoint needs a value")],
    )


class StrictAnalysisCheckpointStore(Protocol):
    """Keeps strict analysis checkpoints by code."""

    def find(self, code: str) -> StrictAnalysisCheckpoint | None: ...

    def save(self, item: StrictAnalysisCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictAnalysisCheckpoint]: ...


@dataclass
class MemoryStrictAnalysisCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictAnalysisCheckpoint]
    order: list[str]

    def find(self, code: str) -> StrictAnalysisCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictAnalysisCheckpoint) -> None:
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

    def list(self) -> list[StrictAnalysisCheckpoint]:
        out: list[StrictAnalysisCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_analysis_checkpoint_store() -> StrictAnalysisCheckpointStore:
    return MemoryStrictAnalysisCheckpointStore(items={}, order=[])


@dataclass
class CachedStrictAnalysisCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictAnalysisCheckpointStore
    entries: dict[str, StrictAnalysisCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictAnalysisCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictAnalysisCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictAnalysisCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictAnalysisCheckpoint]:
        return self.inner.list()


def new_cached_strict_analysis_checkpoint_store(
    inner: MemoryStrictAnalysisCheckpointStore,
    ttl: int,
    clock: Clock,
) -> StrictAnalysisCheckpointStore:
    return CachedStrictAnalysisCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictAnalysisCheckpointQuery:
    """Selects strict analysis checkpoints. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictAnalysisCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictAnalysisCheckpoint]) -> list[StrictAnalysisCheckpoint]:
        matched: list[StrictAnalysisCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_analysis_checkpoints(
    store: StrictAnalysisCheckpointStore,
    query: StrictAnalysisCheckpointQuery,
) -> list[StrictAnalysisCheckpoint]:
    return query.apply(store.list())


class StrictAnalysisCheckpointFactor(Protocol):
    """One step of the strict analysis checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictAnalysisCheckpoint, value: float) -> float: ...


@dataclass
class CapStrictAnalysisCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictAnalysisCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictAnalysisCheckpointDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: StrictAnalysisCheckpoint, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class PercentStrictAnalysisCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictAnalysisCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictAnalysisCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictAnalysisCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStrictAnalysisCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictAnalysisCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictAnalysisCheckpointEngine:
    """Runs the strict analysis checkpoint steps in order and keeps a trace of each."""

    steps: list[StrictAnalysisCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictAnalysisCheckpoint) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[StrictAnalysisCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_analysis_checkpoint_engine() -> StrictAnalysisCheckpointEngine:
    return StrictAnalysisCheckpointEngine(
        steps=[CapStrictAnalysisCheckpointAdjuster(cap=5361.0), StrictAnalysisCheckpointDriftOffsetAdjuster(weight=1.95), PercentStrictAnalysisCheckpointAdjuster(percent=4.6), TieredStrictAnalysisCheckpointAdjuster(bounds=[5057.0, 8335.0, 9786.0], rates=[1.15, 1.1, 0.87]), RoundingStrictAnalysisCheckpointAdjuster(step=0.5)],
        trace=[],
        floor=3.1,
        ceiling=62888.4,
    )


@dataclass
class StrictAnalysisCheckpointWorkflow:
    """Moves strict analysis checkpoints through their life cycle and keeps a journal of what it did."""

    store: StrictAnalysisCheckpointStore
    validator: StrictAnalysisCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: StrictAnalysisCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict analysis checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictAnalysisCheckpointStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict analysis checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictAnalysisCheckpointStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict analysis checkpoint {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_strict_analysis_checkpoint_workflow(
    store: StrictAnalysisCheckpointStore,
    clock: Clock,
) -> StrictAnalysisCheckpointWorkflow:
    return StrictAnalysisCheckpointWorkflow(
        store=store,
        validator=default_strict_analysis_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_analysis_checkpoint_engine(),
    )


def strict_analysis_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def strict_analysis_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_analysis_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12641.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12641.0:
            break
        spent += amount
        accepted += 1
    return accepted
