"""Scheduled experiment adjustments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledExperimentAdjustmentStatus(StrEnum):
    """Where a scheduled experiment adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledExperimentAdjustment:
    """One scheduled experiment adjustment, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    checksum: str
    ratio: float
    cost: float
    timezone: str
    window_days: int
    retries: int
    margin: float
    status: ScheduledExperimentAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExperimentAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExperimentAdjustmentStatus) -> bool:
        match self.status:
            case ScheduledExperimentAdjustmentStatus.OPEN:
                return next_ == ScheduledExperimentAdjustmentStatus.RESOLVED
            case ScheduledExperimentAdjustmentStatus.IN_REVIEW:
                return next_ == ScheduledExperimentAdjustmentStatus.REOPENED or next_ == ScheduledExperimentAdjustmentStatus.ARCHIVED
            case ScheduledExperimentAdjustmentStatus.RESOLVED:
                return next_ == ScheduledExperimentAdjustmentStatus.REOPENED or next_ == ScheduledExperimentAdjustmentStatus.ARCHIVED
            case ScheduledExperimentAdjustmentStatus.REOPENED:
                return next_ == ScheduledExperimentAdjustmentStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledExperimentAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled experiment adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled experiment adjustment'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.window_days) * self.margin, 2)

    def copy(self) -> ScheduledExperimentAdjustment:
        return ScheduledExperimentAdjustment(
            code=self.code,
            title=self.title,
            currency=self.currency,
            checksum=self.checksum,
            ratio=self.ratio,
            cost=self.cost,
            timezone=self.timezone,
            window_days=self.window_days,
            retries=self.retries,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_experiment_adjustment(code: str, title: str) -> ScheduledExperimentAdjustment:
    """Starts a scheduled experiment adjustment in status open."""
    return ScheduledExperimentAdjustment(
        code=code,
        title=title,
        currency="",
        checksum="",
        ratio=0.0,
        cost=0.0,
        timezone="",
        window_days=0,
        retries=0,
        margin=0.0,
        status=ScheduledExperimentAdjustmentStatus.OPEN,
    )


class ScheduledExperimentAdjustmentStore(Protocol):
    """Keeps scheduled experiment adjustments by code."""

    def find(self, code: str) -> ScheduledExperimentAdjustment | None: ...

    def save(self, item: ScheduledExperimentAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExperimentAdjustment]: ...


@dataclass
class MemoryScheduledExperimentAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExperimentAdjustment]
    order: list[str]

    def find(self, code: str) -> ScheduledExperimentAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExperimentAdjustment) -> None:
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

    def list(self) -> list[ScheduledExperimentAdjustment]:
        out: list[ScheduledExperimentAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_experiment_adjustment_store() -> ScheduledExperimentAdjustmentStore:
    return MemoryScheduledExperimentAdjustmentStore(items={}, order=[])


@dataclass
class CachedScheduledExperimentAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExperimentAdjustmentStore
    entries: dict[str, ScheduledExperimentAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExperimentAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExperimentAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExperimentAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExperimentAdjustment]:
        return self.inner.list()


def new_cached_scheduled_experiment_adjustment_store(
    inner: MemoryScheduledExperimentAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExperimentAdjustmentStore:
    return CachedScheduledExperimentAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExperimentAdjustmentQuery:
    """Selects scheduled experiment adjustments. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExperimentAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExperimentAdjustment]) -> list[ScheduledExperimentAdjustment]:
        matched: list[ScheduledExperimentAdjustment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_experiment_adjustments(
    store: ScheduledExperimentAdjustmentStore,
    query: ScheduledExperimentAdjustmentQuery,
) -> list[ScheduledExperimentAdjustment]:
    return query.apply(store.list())


class ScheduledExperimentAdjustmentFactor(Protocol):
    """One step of the scheduled experiment adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExperimentAdjustment, value: float) -> float: ...


@dataclass
class RoundingScheduledExperimentAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledExperimentAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledExperimentAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledExperimentAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledExperimentAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledExperimentAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledExperimentAdjustmentWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ScheduledExperimentAdjustment, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class TitleScheduledExperimentAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledExperimentAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumScheduledExperimentAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledExperimentAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledExperimentAdjustmentEngine:
    """Runs the scheduled experiment adjustment steps in order and keeps a trace of each."""

    steps: list[ScheduledExperimentAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledExperimentAdjustment) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledExperimentAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_experiment_adjustment_engine(flags: Registry) -> ScheduledExperimentAdjustmentEngine:
    return ScheduledExperimentAdjustmentEngine(
        steps=[RoundingScheduledExperimentAdjustmentAdjuster(step=0.25), FlaggedScheduledExperimentAdjustmentAdjuster(flags=flags, flag="scheduled-experiment-adjustment-adaptive", percent=-0.8), CapScheduledExperimentAdjustmentAdjuster(cap=29718.0), ScheduledExperimentAdjustmentWindowDaysOffsetAdjuster(weight=0.43), TitleScheduledExperimentAdjustmentAdjuster(factors={"south": 1.34, "retail": 0.79, "central": 0.98}), MinimumScheduledExperimentAdjustmentAdjuster(minimum=3.7)],
        trace=[],
        floor=4.9,
        ceiling=82719.1,
    )


@dataclass
class ScheduledExperimentAdjustmentView:
    """How screens and exports show a scheduled experiment adjustment."""

    code: str
    title: str
    currency_text: str
    checksum: str
    ratio: str
    cost: str
    timezone: str
    window_days_text: str
    retries_text: str
    margin_text: str
    status_label: str


def to_scheduled_experiment_adjustment_view(
    item: ScheduledExperimentAdjustment,
) -> ScheduledExperimentAdjustmentView:
    return ScheduledExperimentAdjustmentView(
        code=truncate(item.code, 80),
        title=truncate(item.title, 40),
        currency_text=truncate(item.currency, 40),
        checksum=item.checksum,
        ratio=format(item.ratio, ".2f"),
        cost=format(item.cost, ".2f"),
        timezone=item.timezone,
        window_days_text=str(item.window_days),
        retries_text=str(item.retries),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_experiment_adjustment_views(
    items: list[ScheduledExperimentAdjustment],
) -> list[ScheduledExperimentAdjustmentView]:
    views: list[ScheduledExperimentAdjustmentView] = []
    for item in items:
        views.append(to_scheduled_experiment_adjustment_view(item))
    return views


def sum_scheduled_experiment_adjustment_view(view: ScheduledExperimentAdjustmentView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_cost = float(view.cost)
    parsed_window_days = int(view.window_days_text)
    return parsed_ratio + parsed_cost + float(parsed_window_days)


def scheduled_experiment_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_experiment_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86567.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86567.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_experiment_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_scheduled_experiment_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-experiment-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
