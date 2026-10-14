"""Strict notebook checkpoints: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.policy.notebook_metric import notebook_metric_weight
from acme_data.domains.notebooks.notebook.policy.scheduled_notebook_policy import ScheduledNotebookPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class StrictNotebookCheckpointStatus(StrEnum):
    """Where a strict notebook checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictNotebookCheckpoint:
    """A strict notebook checkpoint. Its code is unique within a tenant."""

    code: str
    name: str
    accuracy: float
    budget: float
    ends_at: int
    model_id: str
    status: StrictNotebookCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictNotebookCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictNotebookCheckpointStatus) -> bool:
        match self.status:
            case StrictNotebookCheckpointStatus.REQUESTED:
                match next_:
                    case StrictNotebookCheckpointStatus.REVOKED:
                        return True
                return False
            case StrictNotebookCheckpointStatus.GRANTED:
                return next_ == StrictNotebookCheckpointStatus.REVOKED or next_ == StrictNotebookCheckpointStatus.EXPIRED
            case StrictNotebookCheckpointStatus.REVOKED:
                return next_ == StrictNotebookCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: StrictNotebookCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict notebook checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(float(self.ends_at) + self.budget, 2)

    def copy(self) -> StrictNotebookCheckpoint:
        return StrictNotebookCheckpoint(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            budget=self.budget,
            ends_at=self.ends_at,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_notebook_checkpoint(code: str, name: str) -> StrictNotebookCheckpoint:
    """Starts a strict notebook checkpoint in status requested."""
    return StrictNotebookCheckpoint(
        code=code,
        name=name,
        accuracy=0.0,
        budget=0.0,
        ends_at=0,
        model_id="",
        status=StrictNotebookCheckpointStatus.REQUESTED,
    )


class StrictNotebookCheckpointRule(Protocol):
    """A rule a strict notebook checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StrictNotebookCheckpoint) -> list[str]: ...


@dataclass
class StrictNotebookCheckpointAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: StrictNotebookCheckpoint) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class StrictNotebookCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: StrictNotebookCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictNotebookCheckpointNameLengthRule:
    max_length: int

    def check(self, item: StrictNotebookCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictNotebookCheckpointValidator:
    """Runs every rule of a strict notebook checkpoint."""

    rules: list[StrictNotebookCheckpointRule]

    def validate(self, item: StrictNotebookCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictNotebookCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictNotebookCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_notebook_checkpoint_validator() -> StrictNotebookCheckpointValidator:
    return StrictNotebookCheckpointValidator(
        rules=[StrictNotebookCheckpointAccuracyRangeRule(min=3.5, max=514.7), StrictNotebookCheckpointCodePrefixRule(prefix="X"), StrictNotebookCheckpointNameLengthRule(max_length=32)],
    )


class StrictNotebookCheckpointStore(Protocol):
    """Keeps strict notebook checkpoints by code."""

    def find(self, code: str) -> StrictNotebookCheckpoint | None: ...

    def save(self, item: StrictNotebookCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictNotebookCheckpoint]: ...


@dataclass
class MemoryStrictNotebookCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictNotebookCheckpoint]
    order: list[str]

    def find(self, code: str) -> StrictNotebookCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictNotebookCheckpoint) -> None:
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

    def list(self) -> list[StrictNotebookCheckpoint]:
        out: list[StrictNotebookCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_notebook_checkpoint_store() -> StrictNotebookCheckpointStore:
    return MemoryStrictNotebookCheckpointStore(items={}, order=[])


@dataclass
class CachedStrictNotebookCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictNotebookCheckpointStore
    entries: dict[str, StrictNotebookCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictNotebookCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictNotebookCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictNotebookCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictNotebookCheckpoint]:
        return self.inner.list()


def new_cached_strict_notebook_checkpoint_store(
    inner: MemoryStrictNotebookCheckpointStore,
    ttl: int,
    clock: Clock,
) -> StrictNotebookCheckpointStore:
    return CachedStrictNotebookCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictNotebookCheckpointQuery:
    """Selects strict notebook checkpoints. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictNotebookCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictNotebookCheckpoint]) -> list[StrictNotebookCheckpoint]:
        matched: list[StrictNotebookCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_notebook_checkpoints(
    store: StrictNotebookCheckpointStore,
    query: StrictNotebookCheckpointQuery,
) -> list[StrictNotebookCheckpoint]:
    return query.apply(store.list())


class StrictNotebookCheckpointAdjuster(Protocol):
    """One step of the strict notebook checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictNotebookCheckpoint, value: float) -> float: ...


@dataclass
class StrictNotebookCheckpointEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: StrictNotebookCheckpoint, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class CapStrictNotebookCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictNotebookCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStrictNotebookCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictNotebookCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameStrictNotebookCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictNotebookCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictNotebookCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictNotebookCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictNotebookCheckpointEngine:
    """Runs the strict notebook checkpoint steps in order and keeps a trace of each."""

    steps: list[StrictNotebookCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictNotebookCheckpoint) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[StrictNotebookCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_notebook_checkpoint_engine() -> StrictNotebookCheckpointEngine:
    return StrictNotebookCheckpointEngine(
        steps=[StrictNotebookCheckpointEndsAtOffsetAdjuster(weight=1.86), CapStrictNotebookCheckpointAdjuster(cap=20601.0), PercentStrictNotebookCheckpointAdjuster(percent=15.4), NameStrictNotebookCheckpointAdjuster(factors={"east": 1.2, "north": 1.25}), TieredStrictNotebookCheckpointAdjuster(bounds=[1287.0, 5472.0, 8839.0], rates=[1.16, 0.97, 1.13])],
        trace=[],
        floor=4.0,
        ceiling=91787.6,
    )


@dataclass
class StrictNotebookCheckpointView:
    """How screens and exports show a strict notebook checkpoint."""

    code_text: str
    name: str
    accuracy: str
    budget: str
    ends_at: str
    model_id: str
    status_label: str


def to_strict_notebook_checkpoint_view(item: StrictNotebookCheckpoint) -> StrictNotebookCheckpointView:
    return StrictNotebookCheckpointView(
        code_text=item.code,
        name=item.name,
        accuracy=format(item.accuracy, ".2f"),
        budget=format(item.budget, ".2f"),
        ends_at=str(item.ends_at),
        model_id=truncate(item.model_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_strict_notebook_checkpoint_views(
    items: list[StrictNotebookCheckpoint],
) -> list[StrictNotebookCheckpointView]:
    views: list[StrictNotebookCheckpointView] = []
    for item in items:
        views.append(to_strict_notebook_checkpoint_view(item))
    return views


def sum_strict_notebook_checkpoint_view(view: StrictNotebookCheckpointView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_budget = float(view.budget)
    parsed_ends_at = int(view.ends_at)
    return parsed_accuracy + parsed_budget + float(parsed_ends_at)


def normalize_strict_notebook_checkpoint_code(code: str) -> str:
    """Puts a strict notebook checkpoint code in its canonical SNC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SNC-"):
        return clean
    return f"SNC-{clean.replace(' ', '-')}"


def strict_notebook_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37473.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37473.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_notebook_policies_for_checkpoint(items: list[ScheduledNotebookPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_strict_notebook_checkpoints_from_policy(
    items: list[ScheduledNotebookPolicy],
) -> list[StrictNotebookCheckpoint]:
    out: list[StrictNotebookCheckpoint] = []
    for item in items:
        derived = new_strict_notebook_checkpoint(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_strict_notebook_checkpoint(item: StrictNotebookCheckpoint) -> float:
    return notebook_metric_weight(5, True)
