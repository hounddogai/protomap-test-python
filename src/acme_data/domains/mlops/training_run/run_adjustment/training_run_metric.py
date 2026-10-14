"""Training run metrics: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TrainingRunMetricStatus(StrEnum):
    """Where a training run metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TrainingRunMetric:
    """A training run metric. Its code is unique within a tenant."""

    code: str
    title: str
    category: str
    rate: float
    maximum: float
    label: str
    status: TrainingRunMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunMetricStatus) -> bool:
        match self.status:
            case TrainingRunMetricStatus.CREATED:
                return next_ == TrainingRunMetricStatus.PUBLISHED or next_ == TrainingRunMetricStatus.RETIRED
            case TrainingRunMetricStatus.VALIDATED:
                match next_:
                    case TrainingRunMetricStatus.PUBLISHED | TrainingRunMetricStatus.RETIRED:
                        return True
                return False
            case TrainingRunMetricStatus.PUBLISHED:
                match next_:
                    case TrainingRunMetricStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(self.maximum + self.rate, 2)

    def copy(self) -> TrainingRunMetric:
        return TrainingRunMetric(
            code=self.code,
            title=self.title,
            category=self.category,
            rate=self.rate,
            maximum=self.maximum,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_training_run_metric(code: str, title: str) -> TrainingRunMetric:
    """Starts a training run metric in status created."""
    return TrainingRunMetric(
        code=code,
        title=title,
        category="",
        rate=0.0,
        maximum=0.0,
        label="",
        status=TrainingRunMetricStatus.CREATED,
    )


class TrainingRunMetricRule(Protocol):
    """A rule a training run metric must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunMetric) -> list[str]: ...


@dataclass
class TrainingRunMetricRateRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunMetric) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunMetricMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunMetric) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunMetricTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunMetricValidator:
    """Runs every rule of a training run metric."""

    rules: list[TrainingRunMetricRule]

    def validate(self, item: TrainingRunMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_metric_validator() -> TrainingRunMetricValidator:
    return TrainingRunMetricValidator(
        rules=[TrainingRunMetricRateRangeRule(min=9.7, max=2671.5), TrainingRunMetricMaximumRangeRule(min=4.6, max=779.2), TrainingRunMetricTitleLengthRule(max_length=120)],
    )


class TrainingRunMetricStore(Protocol):
    """Keeps training run metrics by code."""

    def find(self, code: str) -> TrainingRunMetric | None: ...

    def save(self, item: TrainingRunMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunMetric]: ...


@dataclass
class MemoryTrainingRunMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunMetric]
    order: list[str]

    def find(self, code: str) -> TrainingRunMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunMetric) -> None:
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

    def list(self) -> list[TrainingRunMetric]:
        out: list[TrainingRunMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_metric_store() -> TrainingRunMetricStore:
    return MemoryTrainingRunMetricStore(items={}, order=[])


@dataclass
class CachedTrainingRunMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunMetricStore
    entries: dict[str, TrainingRunMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunMetric]:
        return self.inner.list()


def new_cached_training_run_metric_store(
    inner: MemoryTrainingRunMetricStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunMetricStore:
    return CachedTrainingRunMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunMetricQuery:
    """Selects training run metrics. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunMetric]) -> list[TrainingRunMetric]:
        matched: list[TrainingRunMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_metrics(
    store: TrainingRunMetricStore,
    query: TrainingRunMetricQuery,
) -> list[TrainingRunMetric]:
    return query.apply(store.list())


class TrainingRunMetricFactor(Protocol):
    """One step of the training run metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunMetric, value: float) -> float: ...


@dataclass
class RoundingTrainingRunMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TrainingRunMetricRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TrainingRunMetric, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class CategoryTrainingRunMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: TrainingRunMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTrainingRunMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TrainingRunMetricEngine:
    """Runs the training run metric steps in order and keeps a trace of each."""

    steps: list[TrainingRunMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TrainingRunMetric) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_training_run_metric_engine() -> TrainingRunMetricEngine:
    return TrainingRunMetricEngine(
        steps=[RoundingTrainingRunMetricAdjuster(step=0.05), TrainingRunMetricRateOffsetAdjuster(weight=1.67), CategoryTrainingRunMetricAdjuster(factors={"central": 0.94}), CapTrainingRunMetricAdjuster(cap=22263.0)],
        trace=[],
        floor=1.4,
        ceiling=26960.0,
    )


@dataclass
class TrainingRunMetricView:
    """How screens and exports show a training run metric."""

    code: str
    title: str
    category: str
    rate_text: str
    maximum: str
    label: str
    status_label: str


def to_training_run_metric_view(item: TrainingRunMetric) -> TrainingRunMetricView:
    return TrainingRunMetricView(
        code=item.code,
        title=item.title,
        category=truncate(item.category, 64),
        rate_text=format(item.rate, ".2f"),
        maximum=format(item.maximum, ".2f"),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_training_run_metric_views(items: list[TrainingRunMetric]) -> list[TrainingRunMetricView]:
    views: list[TrainingRunMetricView] = []
    for item in items:
        views.append(to_training_run_metric_view(item))
    return views


def sum_training_run_metric_view(view: TrainingRunMetricView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_maximum = float(view.maximum)
    return parsed_rate + parsed_maximum


@dataclass
class TrainingRunMetricService:
    """Moves training run metrics through their life cycle and keeps a journal of what it did."""

    store: TrainingRunMetricStore
    validator: TrainingRunMetricValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunMetricStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunMetricStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run metric {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_training_run_metric_service(store: TrainingRunMetricStore, clock: Clock) -> TrainingRunMetricService:
    return TrainingRunMetricService(
        store=store,
        validator=default_training_run_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_metric_engine(),
    )


def normalize_training_run_metric_code(code: str) -> str:
    """Puts a training run metric code in its canonical TRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRM-"):
        return clean
    return f"TRM-{clean.replace(' ', '-')}"


def probe_training_run_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
