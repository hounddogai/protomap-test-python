"""Scheduled rollback rollups: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledRollbackRollupStatus(StrEnum):
    """Where a scheduled rollback rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledRollbackRollup:
    """One scheduled rollback rollup, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    version: int
    drift: float
    dataset_id: str
    sample_rate: float
    batch_size: int
    source: str
    expires_at: int
    amount: float
    status: ScheduledRollbackRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledRollbackRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledRollbackRollupStatus) -> bool:
        match self.status:
            case ScheduledRollbackRollupStatus.DRAFT:
                return next_ == ScheduledRollbackRollupStatus.CLOSED
            case ScheduledRollbackRollupStatus.PENDING:
                match next_:
                    case ScheduledRollbackRollupStatus.CLOSED:
                        return True
                return False
            case ScheduledRollbackRollupStatus.ACTIVE:
                match next_:
                    case ScheduledRollbackRollupStatus.SUSPENDED:
                        return True
                return False
            case ScheduledRollbackRollupStatus.SUSPENDED:
                match next_:
                    case ScheduledRollbackRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledRollbackRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled rollback rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'scheduled rollback rollup'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) - self.amount, 2)

    def copy(self) -> ScheduledRollbackRollup:
        return ScheduledRollbackRollup(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            version=self.version,
            drift=self.drift,
            dataset_id=self.dataset_id,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            source=self.source,
            expires_at=self.expires_at,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_rollback_rollup(code: str, name: str) -> ScheduledRollbackRollup:
    """Starts a scheduled rollback rollup in status draft."""
    return ScheduledRollbackRollup(
        code=code,
        name=name,
        feature_name="",
        version=0,
        drift=0.0,
        dataset_id="",
        sample_rate=0.0,
        batch_size=0,
        source="",
        expires_at=0,
        amount=0.0,
        status=ScheduledRollbackRollupStatus.DRAFT,
    )


class ScheduledRollbackRollupRule(Protocol):
    """A rule a scheduled rollback rollup must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledRollbackRollup) -> list[str]: ...


@dataclass
class ScheduledRollbackRollupRequiredFeatureNameRule:
    message: str

    def check(self, item: ScheduledRollbackRollup) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledRollbackRollupBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledRollbackRollup) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledRollbackRollupDriftRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledRollbackRollup) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class ScheduledRollbackRollupSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledRollbackRollup) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledRollbackRollupValidator:
    """Runs every rule of a scheduled rollback rollup."""

    rules: list[ScheduledRollbackRollupRule]

    def validate(self, item: ScheduledRollbackRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledRollbackRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledRollbackRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_rollback_rollup_validator() -> ScheduledRollbackRollupValidator:
    return ScheduledRollbackRollupValidator(
        rules=[ScheduledRollbackRollupRequiredFeatureNameRule(message="scheduled rollback rollup needs this field"), ScheduledRollbackRollupBatchSizeRangeRule(min=255, max=86400), ScheduledRollbackRollupDriftRangeRule(min=3.4, max=3885.1), ScheduledRollbackRollupSampleRateRangeRule(min=8.4, max=421.5)],
    )


class ScheduledRollbackRollupStore(Protocol):
    """Keeps scheduled rollback rollups by code."""

    def find(self, code: str) -> ScheduledRollbackRollup | None: ...

    def save(self, item: ScheduledRollbackRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledRollbackRollup]: ...


@dataclass
class MemoryScheduledRollbackRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledRollbackRollup]
    order: list[str]

    def find(self, code: str) -> ScheduledRollbackRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledRollbackRollup) -> None:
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

    def list(self) -> list[ScheduledRollbackRollup]:
        out: list[ScheduledRollbackRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_rollback_rollup_store() -> ScheduledRollbackRollupStore:
    return MemoryScheduledRollbackRollupStore(items={}, order=[])


@dataclass
class CachedScheduledRollbackRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledRollbackRollupStore
    entries: dict[str, ScheduledRollbackRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledRollbackRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledRollbackRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledRollbackRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledRollbackRollup]:
        return self.inner.list()


def new_cached_scheduled_rollback_rollup_store(
    inner: MemoryScheduledRollbackRollupStore,
    ttl: int,
    clock: Clock,
) -> ScheduledRollbackRollupStore:
    return CachedScheduledRollbackRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledRollbackRollupQuery:
    """Selects scheduled rollback rollups. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledRollbackRollup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledRollbackRollup]) -> list[ScheduledRollbackRollup]:
        matched: list[ScheduledRollbackRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_rollback_rollups(
    store: ScheduledRollbackRollupStore,
    query: ScheduledRollbackRollupQuery,
) -> list[ScheduledRollbackRollup]:
    return query.apply(store.list())


class ScheduledRollbackRollupFactor(Protocol):
    """One step of the scheduled rollback rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledRollbackRollup, value: float) -> float: ...


@dataclass
class RoundingScheduledRollbackRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledRollbackRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledRollbackRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledRollbackRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledRollbackRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledRollbackRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledRollbackRollupDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ScheduledRollbackRollup, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class ScheduledRollbackRollupEngine:
    """Runs the scheduled rollback rollup steps in order and keeps a trace of each."""

    steps: list[ScheduledRollbackRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledRollbackRollup) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledRollbackRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_rollback_rollup_engine(flags: Registry) -> ScheduledRollbackRollupEngine:
    return ScheduledRollbackRollupEngine(
        steps=[RoundingScheduledRollbackRollupAdjuster(step=5.0), MinimumScheduledRollbackRollupAdjuster(minimum=31.6), FlaggedScheduledRollbackRollupAdjuster(flags=flags, flag="scheduled-rollback-rollup-legacy", percent=-4.4), ScheduledRollbackRollupDriftOffsetAdjuster(weight=0.67)],
        trace=[],
        floor=3.4,
        ceiling=24253.5,
    )


@dataclass
class ScheduledRollbackRollupView:
    """How screens and exports show a scheduled rollback rollup."""

    code: str
    name: str
    feature_name_text: str
    version: str
    drift_text: str
    dataset_id_text: str
    sample_rate: str
    batch_size: str
    source: str
    expires_at: str
    amount: str
    status_label: str


def to_scheduled_rollback_rollup_view(item: ScheduledRollbackRollup) -> ScheduledRollbackRollupView:
    return ScheduledRollbackRollupView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 80),
        feature_name_text=truncate(item.feature_name, 80),
        version=str(item.version),
        drift_text=format(item.drift, ".2f"),
        dataset_id_text=truncate(item.dataset_id, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        batch_size=str(item.batch_size),
        source=truncate(item.source, 120),
        expires_at=str(item.expires_at),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_rollback_rollup_views(items: list[ScheduledRollbackRollup]) -> list[ScheduledRollbackRollupView]:
    views: list[ScheduledRollbackRollupView] = []
    for item in items:
        views.append(to_scheduled_rollback_rollup_view(item))
    return views


def sum_scheduled_rollback_rollup_view(view: ScheduledRollbackRollupView) -> float:
    parsed_version = int(view.version)
    parsed_drift = float(view.drift_text)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_version) + parsed_drift + parsed_sample_rate


def scheduled_rollback_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def scheduled_rollback_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74315.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74315.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_rollback_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
