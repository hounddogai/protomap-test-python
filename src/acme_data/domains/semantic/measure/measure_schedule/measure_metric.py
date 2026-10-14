"""Measure metrics: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class MeasureMetricStatus(StrEnum):
    """Where a measure metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MeasureMetric:
    """The record of a measure metric and its current status."""

    code: str
    title: str
    summary: str
    drift: float
    description: str
    minimum: float
    status: MeasureMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MeasureMetricStatus) -> bool:
        match self.status:
            case MeasureMetricStatus.IDLE:
                return next_ == MeasureMetricStatus.READY or next_ == MeasureMetricStatus.STOPPED
            case MeasureMetricStatus.WARMING:
                match next_:
                    case MeasureMetricStatus.READY | MeasureMetricStatus.STOPPED:
                        return True
                return False
            case MeasureMetricStatus.READY:
                match next_:
                    case MeasureMetricStatus.STOPPED:
                        return True
                return False
            case MeasureMetricStatus.DRAINING:
                return next_ == MeasureMetricStatus.STOPPED
        return False

    def move_to(self, next_: MeasureMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'measure metric'} {self.code}"

    def effective_value(self) -> float:
        return round(self.drift + self.minimum, 2)

    def copy(self) -> MeasureMetric:
        return MeasureMetric(
            code=self.code,
            title=self.title,
            summary=self.summary,
            drift=self.drift,
            description=self.description,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_measure_metric(code: str, title: str) -> MeasureMetric:
    """Starts a measure metric in status idle."""
    return MeasureMetric(
        code=code,
        title=title,
        summary="",
        drift=0.0,
        description="",
        minimum=0.0,
        status=MeasureMetricStatus.IDLE,
    )


class MeasureMetricRule(Protocol):
    """A rule a measure metric must pass. Check returns its problems, or none."""

    def check(self, item: MeasureMetric) -> list[str]: ...


@dataclass
class MeasureMetricDescriptionLengthRule:
    max_length: int

    def check(self, item: MeasureMetric) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureMetricRequiredCodeRule:
    message: str

    def check(self, item: MeasureMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureMetricRequiredDescriptionRule:
    message: str

    def check(self, item: MeasureMetric) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureMetricRequiredSummaryRule:
    message: str

    def check(self, item: MeasureMetric) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureMetricAllowedTitleRule:
    allowed: list[str]

    def check(self, item: MeasureMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class MeasureMetricMinimumRangeRule:
    min: float
    max: float

    def check(self, item: MeasureMetric) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class MeasureMetricValidator:
    """Runs every rule of a measure metric."""

    rules: list[MeasureMetricRule]

    def validate(self, item: MeasureMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_metric_validator() -> MeasureMetricValidator:
    return MeasureMetricValidator(
        rules=[MeasureMetricDescriptionLengthRule(max_length=3600), MeasureMetricRequiredCodeRule(message="measure metric needs a value"), MeasureMetricRequiredDescriptionRule(message="measure metric needs this field"), MeasureMetricRequiredSummaryRule(message="measure metric needs this field"), MeasureMetricAllowedTitleRule(allowed=[]), MeasureMetricMinimumRangeRule(min=0.3, max=1154.9)],
    )


class MeasureMetricStore(Protocol):
    """Keeps measure metrics by code."""

    def find(self, code: str) -> MeasureMetric | None: ...

    def save(self, item: MeasureMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureMetric]: ...


@dataclass
class MemoryMeasureMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureMetric]
    order: list[str]

    def find(self, code: str) -> MeasureMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureMetric) -> None:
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

    def list(self) -> list[MeasureMetric]:
        out: list[MeasureMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_metric_store() -> MeasureMetricStore:
    return MemoryMeasureMetricStore(items={}, order=[])


@dataclass
class CachedMeasureMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureMetricStore
    entries: dict[str, MeasureMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureMetric]:
        return self.inner.list()


def new_cached_measure_metric_store(inner: MemoryMeasureMetricStore, ttl: int, clock: Clock) -> MeasureMetricStore:
    return CachedMeasureMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureMetricQuery:
    """Selects measure metrics. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureMetric]) -> list[MeasureMetric]:
        matched: list[MeasureMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_metrics(store: MeasureMetricStore, query: MeasureMetricQuery) -> list[MeasureMetric]:
    return query.apply(store.list())


class MeasureMetricModifier(Protocol):
    """One step of the measure metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureMetric, value: float) -> float: ...


@dataclass
class PercentMeasureMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedMeasureMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMeasureMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingMeasureMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleMeasureMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MeasureMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MeasureMetricEngine:
    """Runs the measure metric steps in order and keeps a trace of each."""

    steps: list[MeasureMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureMetric) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_metric_engine(flags: Registry) -> MeasureMetricEngine:
    return MeasureMetricEngine(
        steps=[PercentMeasureMetricAdjuster(percent=14.2), FlaggedMeasureMetricAdjuster(flags=flags, flag="measure-metric-pending", percent=6.7), TieredMeasureMetricAdjuster(bounds=[4048.0, 5312.0], rates=[1.18, 1.17]), RoundingMeasureMetricAdjuster(step=0.5), TitleMeasureMetricAdjuster(factors={"central": 0.77})],
        trace=[],
        floor=2.7,
        ceiling=37582.0,
    )


@dataclass
class MeasureMetricView:
    """How screens and exports show a measure metric."""

    code_text: str
    title: str
    summary_text: str
    drift: str
    description: str
    minimum: str
    status_label: str


def to_measure_metric_view(item: MeasureMetric) -> MeasureMetricView:
    return MeasureMetricView(
        code_text=item.code,
        title=item.title,
        summary_text=item.summary,
        drift=format(item.drift, ".2f"),
        description=item.description,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_measure_metric_views(items: list[MeasureMetric]) -> list[MeasureMetricView]:
    views: list[MeasureMetricView] = []
    for item in items:
        views.append(to_measure_metric_view(item))
    return views


def sum_measure_metric_view(view: MeasureMetricView) -> float:
    parsed_drift = float(view.drift)
    parsed_minimum = float(view.minimum)
    return parsed_drift + parsed_minimum


def measure_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18299.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18299.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_measure_metric_code(code: str) -> str:
    """Puts a measure metric code in its canonical MM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MM-"):
        return clean
    return f"MM-{clean.replace(' ', '-')}"
