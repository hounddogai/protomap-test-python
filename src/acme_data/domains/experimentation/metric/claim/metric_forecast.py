"""Metric forecasts: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class MetricForecastStatus(StrEnum):
    """Where a metric forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MetricForecast:
    """One metric forecast, with what the planners need to act on it."""

    code: str
    label: str
    tags: list[str]
    title: str
    owner_id: str
    amount: float
    status: MetricForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MetricForecastStatus) -> bool:
        match self.status:
            case MetricForecastStatus.IDLE:
                match next_:
                    case MetricForecastStatus.READY | MetricForecastStatus.DRAINING:
                        return True
                return False
            case MetricForecastStatus.WARMING:
                return next_ == MetricForecastStatus.STOPPED
            case MetricForecastStatus.READY:
                return next_ == MetricForecastStatus.DRAINING or next_ == MetricForecastStatus.STOPPED
            case MetricForecastStatus.DRAINING:
                match next_:
                    case MetricForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'metric forecast'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> MetricForecast:
        return MetricForecast(
            code=self.code,
            label=self.label,
            tags=self.tags,
            title=self.title,
            owner_id=self.owner_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_metric_forecast(code: str, label: str) -> MetricForecast:
    """Starts a metric forecast in status idle."""
    return MetricForecast(
        code=code,
        label=label,
        tags=[],
        title="",
        owner_id="",
        amount=0.0,
        status=MetricForecastStatus.IDLE,
    )


class MetricForecastRule(Protocol):
    """A rule a metric forecast must pass. Check returns its problems, or none."""

    def check(self, item: MetricForecast) -> list[str]: ...


@dataclass
class MetricForecastTitleLengthRule:
    max_length: int

    def check(self, item: MetricForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricForecastTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: MetricForecast) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class MetricForecastOwnerIdLengthRule:
    max_length: int

    def check(self, item: MetricForecast) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricForecastCodePrefixRule:
    prefix: str

    def check(self, item: MetricForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricForecastRequiredLabelRule:
    message: str

    def check(self, item: MetricForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricForecastValidator:
    """Runs every rule of a metric forecast."""

    rules: list[MetricForecastRule]

    def validate(self, item: MetricForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_forecast_validator() -> MetricForecastValidator:
    return MetricForecastValidator(
        rules=[MetricForecastTitleLengthRule(max_length=32), MetricForecastTagsLimitRule(max_count=86400, banned=["scheduled"]), MetricForecastOwnerIdLengthRule(max_length=64), MetricForecastCodePrefixRule(prefix="OPS"), MetricForecastRequiredLabelRule(message="metric forecast needs this field")],
    )


class MetricForecastStore(Protocol):
    """Keeps metric forecasts by code."""

    def find(self, code: str) -> MetricForecast | None: ...

    def save(self, item: MetricForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricForecast]: ...


@dataclass
class MemoryMetricForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricForecast]
    order: list[str]

    def find(self, code: str) -> MetricForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricForecast) -> None:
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

    def list(self) -> list[MetricForecast]:
        out: list[MetricForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_forecast_store() -> MetricForecastStore:
    return MemoryMetricForecastStore(items={}, order=[])


@dataclass
class CachedMetricForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricForecastStore
    entries: dict[str, MetricForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricForecast]:
        return self.inner.list()


def new_cached_metric_forecast_store(
    inner: MemoryMetricForecastStore,
    ttl: int,
    clock: Clock,
) -> MetricForecastStore:
    return CachedMetricForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricForecastQuery:
    """Selects metric forecasts. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricForecast]) -> list[MetricForecast]:
        matched: list[MetricForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_forecasts(store: MetricForecastStore, query: MetricForecastQuery) -> list[MetricForecast]:
    return query.apply(store.list())


class MetricForecastAdjuster(Protocol):
    """One step of the metric forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricForecast, value: float) -> float: ...


@dataclass
class RoundingMetricForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentMetricForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedMetricForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMetricForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MetricForecastEngine:
    """Runs the metric forecast steps in order and keeps a trace of each."""

    steps: list[MetricForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MetricForecast) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[MetricForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_metric_forecast_engine(flags: Registry) -> MetricForecastEngine:
    return MetricForecastEngine(
        steps=[RoundingMetricForecastAdjuster(step=0.05), PercentMetricForecastAdjuster(percent=-17.1), FlaggedMetricForecastAdjuster(flags=flags, flag="metric-forecast-seasonal", percent=-0.4), CapMetricForecastAdjuster(cap=10666.0)],
        trace=[],
        floor=4.2,
        ceiling=67725.3,
    )


@dataclass
class MetricForecastView:
    """How screens and exports show a metric forecast."""

    code: str
    label_text: str
    title: str
    owner_id: str
    amount_text: str
    status_label: str


def to_metric_forecast_view(item: MetricForecast) -> MetricForecastView:
    return MetricForecastView(
        code=truncate(item.code, 80),
        label_text=item.label,
        title=item.title,
        owner_id=item.owner_id,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_metric_forecast_views(items: list[MetricForecast]) -> list[MetricForecastView]:
    views: list[MetricForecastView] = []
    for item in items:
        views.append(to_metric_forecast_view(item))
    return views


def sum_metric_forecast_view(view: MetricForecastView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class MetricForecastWorkflow:
    """Moves metric forecasts through their life cycle and keeps a journal of what it did."""

    store: MetricForecastStore
    validator: MetricForecastValidator
    clock: Clock
    journal: list[str]
    engine: MetricForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricForecastStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricForecastStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric forecast {code} not found")
        result = self.engine.compute(item)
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


def new_metric_forecast_workflow(
    store: MetricForecastStore,
    clock: Clock,
    flags: Registry,
) -> MetricForecastWorkflow:
    return MetricForecastWorkflow(
        store=store,
        validator=default_metric_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_forecast_engine(flags),
    )


def metric_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88947.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88947.0:
            break
        spent += amount
        accepted += 1
    return accepted


def metric_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
