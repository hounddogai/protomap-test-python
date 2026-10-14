"""Schedule metrics: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduleMetricStatus(StrEnum):
    """Where a schedule metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduleMetric:
    """A schedule metric. Its code is unique within a tenant."""

    code: str
    name: str
    capacity: int
    margin: float
    active: bool
    status: ScheduleMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduleMetricStatus) -> bool:
        match self.status:
            case ScheduleMetricStatus.NEW:
                match next_:
                    case ScheduleMetricStatus.QUEUED | ScheduleMetricStatus.DONE:
                        return True
                return False
            case ScheduleMetricStatus.QUEUED:
                return next_ == ScheduleMetricStatus.DONE
            case ScheduleMetricStatus.RUNNING:
                return next_ == ScheduleMetricStatus.DONE
            case ScheduleMetricStatus.DONE:
                return next_ == ScheduleMetricStatus.FAILED
        return False

    def move_to(self, next_: ScheduleMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(self.margin + float(self.capacity), 2)

    def copy(self) -> ScheduleMetric:
        return ScheduleMetric(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            margin=self.margin,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schedule_metric(code: str, name: str) -> ScheduleMetric:
    """Starts a schedule metric in status new."""
    return ScheduleMetric(
        code=code,
        name=name,
        capacity=0,
        margin=0.0,
        active=False,
        status=ScheduleMetricStatus.NEW,
    )


class ScheduleMetricRule(Protocol):
    """A rule a schedule metric must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleMetric) -> list[str]: ...


@dataclass
class ScheduleMetricRequiredNameRule:
    message: str

    def check(self, item: ScheduleMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleMetricCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleMetric) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ScheduleMetricMarginRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleMetric) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleMetricAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduleMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class ScheduleMetricCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleMetricValidator:
    """Runs every rule of a schedule metric."""

    rules: list[ScheduleMetricRule]

    def validate(self, item: ScheduleMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_metric_validator() -> ScheduleMetricValidator:
    return ScheduleMetricValidator(
        rules=[ScheduleMetricRequiredNameRule(message="schedule metric needs an entry"), ScheduleMetricCapacityRangeRule(min=80, max=120), ScheduleMetricMarginRangeRule(min=0.4, max=4774.7), ScheduleMetricAllowedCodeRule(allowed=[]), ScheduleMetricCodeLengthRule(max_length=255)],
    )


class ScheduleMetricStore(Protocol):
    """Keeps schedule metrics by code."""

    def find(self, code: str) -> ScheduleMetric | None: ...

    def save(self, item: ScheduleMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleMetric]: ...


@dataclass
class MemoryScheduleMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleMetric]
    order: list[str]

    def find(self, code: str) -> ScheduleMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleMetric) -> None:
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

    def list(self) -> list[ScheduleMetric]:
        out: list[ScheduleMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_metric_store() -> ScheduleMetricStore:
    return MemoryScheduleMetricStore(items={}, order=[])


@dataclass
class CachedScheduleMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleMetricStore
    entries: dict[str, ScheduleMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleMetric]:
        return self.inner.list()


def new_cached_schedule_metric_store(
    inner: MemoryScheduleMetricStore,
    ttl: int,
    clock: Clock,
) -> ScheduleMetricStore:
    return CachedScheduleMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleMetricQuery:
    """Selects schedule metrics. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleMetric]) -> list[ScheduleMetric]:
        matched: list[ScheduleMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_metrics(store: ScheduleMetricStore, query: ScheduleMetricQuery) -> list[ScheduleMetric]:
    return query.apply(store.list())


class ScheduleMetricFactor(Protocol):
    """One step of the schedule metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleMetric, value: float) -> float: ...


@dataclass
class MinimumScheduleMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduleMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduleMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduleMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameScheduleMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduleMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduleMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduleMetricEngine:
    """Runs the schedule metric steps in order and keeps a trace of each."""

    steps: list[ScheduleMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduleMetric) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schedule_metric_engine(flags: Registry) -> ScheduleMetricEngine:
    return ScheduleMetricEngine(
        steps=[MinimumScheduleMetricAdjuster(minimum=37.8), CapScheduleMetricAdjuster(cap=10121.0), FlaggedScheduleMetricAdjuster(flags=flags, flag="schedule-metric-global", percent=4.7), RoundingScheduleMetricAdjuster(step=0.5), NameScheduleMetricAdjuster(factors={"central": 0.78}), TieredScheduleMetricAdjuster(bounds=[202.0, 275.0, 779.0, 9272.0], rates=[1.18, 1.02, 0.88, 1.1])],
        trace=[],
        floor=4.6,
        ceiling=68368.7,
    )


@dataclass
class ScheduleMetricView:
    """How screens and exports show a schedule metric."""

    code: str
    name_text: str
    capacity_text: str
    margin: str
    active: str
    status_label: str


def to_schedule_metric_view(item: ScheduleMetric) -> ScheduleMetricView:
    return ScheduleMetricView(
        code=item.code,
        name_text=item.name,
        capacity_text=str(item.capacity),
        margin=format(item.margin, ".2f"),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_schedule_metric_views(items: list[ScheduleMetric]) -> list[ScheduleMetricView]:
    views: list[ScheduleMetricView] = []
    for item in items:
        views.append(to_schedule_metric_view(item))
    return views


def sum_schedule_metric_view(view: ScheduleMetricView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_margin = float(view.margin)
    return float(parsed_capacity) + parsed_margin


def schedule_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_schedule_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schedule_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8970.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8970.0:
            break
        spent += amount
        accepted += 1
    return accepted
