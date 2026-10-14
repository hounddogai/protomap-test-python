"""Regional training run snapshots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RegionalTrainingRunSnapshotStatus(StrEnum):
    """Where a regional training run snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalTrainingRunSnapshot:
    """A regional training run snapshot as the training run team keeps it."""

    code: str
    label: str
    margin: float
    title: str
    ends_at: int
    score: float
    limit: int
    freshness_hours: int
    column: str
    status: RegionalTrainingRunSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTrainingRunSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalTrainingRunSnapshotStatus) -> bool:
        match self.status:
            case RegionalTrainingRunSnapshotStatus.DRAFT:
                match next_:
                    case RegionalTrainingRunSnapshotStatus.ACTIVE:
                        return True
                return False
            case RegionalTrainingRunSnapshotStatus.PENDING:
                return next_ == RegionalTrainingRunSnapshotStatus.SUSPENDED or next_ == RegionalTrainingRunSnapshotStatus.CLOSED
            case RegionalTrainingRunSnapshotStatus.ACTIVE:
                return next_ == RegionalTrainingRunSnapshotStatus.SUSPENDED or next_ == RegionalTrainingRunSnapshotStatus.CLOSED
            case RegionalTrainingRunSnapshotStatus.SUSPENDED:
                return next_ == RegionalTrainingRunSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: RegionalTrainingRunSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional training run snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(self.margin + float(self.ends_at), 2)

    def copy(self) -> RegionalTrainingRunSnapshot:
        return RegionalTrainingRunSnapshot(
            code=self.code,
            label=self.label,
            margin=self.margin,
            title=self.title,
            ends_at=self.ends_at,
            score=self.score,
            limit=self.limit,
            freshness_hours=self.freshness_hours,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_training_run_snapshot(code: str, label: str) -> RegionalTrainingRunSnapshot:
    """Starts a regional training run snapshot in status draft."""
    return RegionalTrainingRunSnapshot(
        code=code,
        label=label,
        margin=0.0,
        title="",
        ends_at=0,
        score=0.0,
        limit=0,
        freshness_hours=0,
        column="",
        status=RegionalTrainingRunSnapshotStatus.DRAFT,
    )


class RegionalTrainingRunSnapshotRule(Protocol):
    """A rule a regional training run snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTrainingRunSnapshot) -> list[str]: ...


@dataclass
class RegionalTrainingRunSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: RegionalTrainingRunSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTrainingRunSnapshotLimitRangeRule:
    min: int
    max: int

    def check(self, item: RegionalTrainingRunSnapshot) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class RegionalTrainingRunSnapshotScoreRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTrainingRunSnapshot) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RegionalTrainingRunSnapshotMarginRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTrainingRunSnapshot) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTrainingRunSnapshotEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalTrainingRunSnapshot) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class RegionalTrainingRunSnapshotValidator:
    """Runs every rule of a regional training run snapshot."""

    rules: list[RegionalTrainingRunSnapshotRule]

    def validate(self, item: RegionalTrainingRunSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalTrainingRunSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTrainingRunSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_training_run_snapshot_validator() -> RegionalTrainingRunSnapshotValidator:
    return RegionalTrainingRunSnapshotValidator(
        rules=[RegionalTrainingRunSnapshotCodeLengthRule(max_length=86400), RegionalTrainingRunSnapshotLimitRangeRule(min=16, max=32), RegionalTrainingRunSnapshotScoreRangeRule(min=2.6, max=3101.7), RegionalTrainingRunSnapshotMarginRangeRule(min=1.5, max=1943.5), RegionalTrainingRunSnapshotEndsAtRangeRule(min=80, max=86400)],
    )


class RegionalTrainingRunSnapshotStore(Protocol):
    """Keeps regional training run snapshots by code."""

    def find(self, code: str) -> RegionalTrainingRunSnapshot | None: ...

    def save(self, item: RegionalTrainingRunSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTrainingRunSnapshot]: ...


@dataclass
class MemoryRegionalTrainingRunSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTrainingRunSnapshot]
    order: list[str]

    def find(self, code: str) -> RegionalTrainingRunSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTrainingRunSnapshot) -> None:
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

    def list(self) -> list[RegionalTrainingRunSnapshot]:
        out: list[RegionalTrainingRunSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_training_run_snapshot_store() -> RegionalTrainingRunSnapshotStore:
    return MemoryRegionalTrainingRunSnapshotStore(items={}, order=[])


@dataclass
class CachedRegionalTrainingRunSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTrainingRunSnapshotStore
    entries: dict[str, RegionalTrainingRunSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTrainingRunSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTrainingRunSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTrainingRunSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTrainingRunSnapshot]:
        return self.inner.list()


def new_cached_regional_training_run_snapshot_store(
    inner: MemoryRegionalTrainingRunSnapshotStore,
    ttl: int,
    clock: Clock,
) -> RegionalTrainingRunSnapshotStore:
    return CachedRegionalTrainingRunSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTrainingRunSnapshotQuery:
    """Selects regional training run snapshots. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTrainingRunSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTrainingRunSnapshot]) -> list[RegionalTrainingRunSnapshot]:
        matched: list[RegionalTrainingRunSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_training_run_snapshots(
    store: RegionalTrainingRunSnapshotStore,
    query: RegionalTrainingRunSnapshotQuery,
) -> list[RegionalTrainingRunSnapshot]:
    return query.apply(store.list())


class RegionalTrainingRunSnapshotStep(Protocol):
    """One step of the regional training run snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTrainingRunSnapshot, value: float) -> float: ...


@dataclass
class LabelRegionalTrainingRunSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalTrainingRunSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalTrainingRunSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalTrainingRunSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalTrainingRunSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalTrainingRunSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRegionalTrainingRunSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalTrainingRunSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalTrainingRunSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalTrainingRunSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalTrainingRunSnapshotEngine:
    """Runs the regional training run snapshot steps in order and keeps a trace of each."""

    steps: list[RegionalTrainingRunSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalTrainingRunSnapshot) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalTrainingRunSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_training_run_snapshot_engine() -> RegionalTrainingRunSnapshotEngine:
    return RegionalTrainingRunSnapshotEngine(
        steps=[LabelRegionalTrainingRunSnapshotAdjuster(factors={"south": 1.09, "central": 0.82}), PercentRegionalTrainingRunSnapshotAdjuster(percent=-11.5), MinimumRegionalTrainingRunSnapshotAdjuster(minimum=49.0), RoundingRegionalTrainingRunSnapshotAdjuster(step=0.25), TieredRegionalTrainingRunSnapshotAdjuster(bounds=[241.0, 5359.0, 7992.0], rates=[0.83, 1.05, 1.17])],
        trace=[],
        floor=3.1,
        ceiling=62995.9,
    )


@dataclass
class RegionalTrainingRunSnapshotView:
    """How screens and exports show a regional training run snapshot."""

    code: str
    label: str
    margin: str
    title: str
    ends_at: str
    score: str
    limit: str
    freshness_hours_text: str
    column_text: str
    status_label: str


def to_regional_training_run_snapshot_view(item: RegionalTrainingRunSnapshot) -> RegionalTrainingRunSnapshotView:
    return RegionalTrainingRunSnapshotView(
        code=item.code,
        label=item.label,
        margin=format(item.margin, ".2f"),
        title=item.title,
        ends_at=str(item.ends_at),
        score=format(item.score, ".2f"),
        limit=str(item.limit),
        freshness_hours_text=str(item.freshness_hours),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_regional_training_run_snapshot_views(
    items: list[RegionalTrainingRunSnapshot],
) -> list[RegionalTrainingRunSnapshotView]:
    views: list[RegionalTrainingRunSnapshotView] = []
    for item in items:
        views.append(to_regional_training_run_snapshot_view(item))
    return views


def sum_regional_training_run_snapshot_view(view: RegionalTrainingRunSnapshotView) -> float:
    parsed_margin = float(view.margin)
    parsed_ends_at = int(view.ends_at)
    parsed_score = float(view.score)
    return parsed_margin + float(parsed_ends_at) + parsed_score


def regional_training_run_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_regional_training_run_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_training_run_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
