"""View checkpoints: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.entry.join_path_entry import JoinPathEntry, normalize_join_path_entry_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ViewCheckpointStatus(StrEnum):
    """Where a view checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ViewCheckpoint:
    """One view checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    category: str
    margin: float
    status: ViewCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ViewCheckpointStatus) -> bool:
        match self.status:
            case ViewCheckpointStatus.PROPOSED:
                return next_ == ViewCheckpointStatus.APPROVED
            case ViewCheckpointStatus.APPROVED:
                match next_:
                    case ViewCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case ViewCheckpointStatus.REJECTED:
                match next_:
                    case ViewCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ViewCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> ViewCheckpoint:
        return ViewCheckpoint(
            code=self.code,
            name=self.name,
            segment=self.segment,
            category=self.category,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_view_checkpoint(code: str, name: str) -> ViewCheckpoint:
    """Starts a view checkpoint in status proposed."""
    return ViewCheckpoint(
        code=code,
        name=name,
        segment="",
        category="",
        margin=0.0,
        status=ViewCheckpointStatus.PROPOSED,
    )


class ViewCheckpointRule(Protocol):
    """A rule a view checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ViewCheckpoint) -> list[str]: ...


@dataclass
class ViewCheckpointMarginRangeRule:
    min: float
    max: float

    def check(self, item: ViewCheckpoint) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: ViewCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: ViewCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewCheckpointValidator:
    """Runs every rule of a view checkpoint."""

    rules: list[ViewCheckpointRule]

    def validate(self, item: ViewCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_checkpoint_validator() -> ViewCheckpointValidator:
    return ViewCheckpointValidator(
        rules=[ViewCheckpointMarginRangeRule(min=5.9, max=2485.7), ViewCheckpointCodeLengthRule(max_length=1000), ViewCheckpointCodePrefixRule(prefix="X")],
    )


class ViewCheckpointStore(Protocol):
    """Keeps view checkpoints by code."""

    def find(self, code: str) -> ViewCheckpoint | None: ...

    def save(self, item: ViewCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewCheckpoint]: ...


@dataclass
class MemoryViewCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewCheckpoint]
    order: list[str]

    def find(self, code: str) -> ViewCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewCheckpoint) -> None:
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

    def list(self) -> list[ViewCheckpoint]:
        out: list[ViewCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_checkpoint_store() -> ViewCheckpointStore:
    return MemoryViewCheckpointStore(items={}, order=[])


@dataclass
class CachedViewCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewCheckpointStore
    entries: dict[str, ViewCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewCheckpoint]:
        return self.inner.list()


def new_cached_view_checkpoint_store(
    inner: MemoryViewCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ViewCheckpointStore:
    return CachedViewCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewCheckpointQuery:
    """Selects view checkpoints. Empty fields match all."""

    segment: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewCheckpoint) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewCheckpoint]) -> list[ViewCheckpoint]:
        matched: list[ViewCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_checkpoints(store: ViewCheckpointStore, query: ViewCheckpointQuery) -> list[ViewCheckpoint]:
    return query.apply(store.list())


class ViewCheckpointAdjuster(Protocol):
    """One step of the view checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewCheckpoint, value: float) -> float: ...


@dataclass
class ViewCheckpointMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ViewCheckpoint, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class TieredViewCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumViewCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentViewCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ViewCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentViewCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ViewCheckpointEngine:
    """Runs the view checkpoint steps in order and keeps a trace of each."""

    steps: list[ViewCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewCheckpoint) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_checkpoint_engine() -> ViewCheckpointEngine:
    return ViewCheckpointEngine(
        steps=[ViewCheckpointMarginOffsetAdjuster(weight=0.97), TieredViewCheckpointAdjuster(bounds=[5334.0, 7253.0, 8444.0], rates=[0.88, 1.09, 0.85]), MinimumViewCheckpointAdjuster(minimum=3.6), SegmentViewCheckpointAdjuster(factors={"east": 0.92}), PercentViewCheckpointAdjuster(percent=20.0)],
        trace=[],
        floor=3.9,
        ceiling=48000.8,
    )


def view_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76097.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76097.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_view_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_join_path_entries_for_checkpoint(items: list[JoinPathEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_view_checkpoints_from_entry(items: list[JoinPathEntry]) -> list[ViewCheckpoint]:
    out: list[ViewCheckpoint] = []
    for item in items:
        derived = new_view_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_view_checkpoint(item: ViewCheckpoint) -> str:
    return normalize_join_path_entry_code(item.code)
