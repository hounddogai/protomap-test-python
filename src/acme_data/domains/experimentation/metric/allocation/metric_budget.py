"""Metric budgets: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.targets.experiment_target import experiment_target_bucket
from acme_data.domains.experimentation.experiment.targets.experiment_window import ExperimentWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricBudgetStatus(StrEnum):
    """Where a metric budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MetricBudget:
    """One metric budget, with what the planners need to act on it."""

    code: str
    label: str
    bytes_scanned: int
    capacity: int
    maximum: float
    country: str
    unit: str
    row_count: int
    limit: int
    score: float
    title: str
    status: MetricBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MetricBudgetStatus) -> bool:
        match self.status:
            case MetricBudgetStatus.NEW:
                return next_ == MetricBudgetStatus.QUEUED
            case MetricBudgetStatus.QUEUED:
                return next_ == MetricBudgetStatus.RUNNING or next_ == MetricBudgetStatus.FAILED
            case MetricBudgetStatus.RUNNING:
                return next_ == MetricBudgetStatus.FAILED
            case MetricBudgetStatus.DONE:
                match next_:
                    case MetricBudgetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(float(self.bytes_scanned) + self.score, 2)

    def copy(self) -> MetricBudget:
        return MetricBudget(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            capacity=self.capacity,
            maximum=self.maximum,
            country=self.country,
            unit=self.unit,
            row_count=self.row_count,
            limit=self.limit,
            score=self.score,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_metric_budget(code: str, label: str) -> MetricBudget:
    """Starts a metric budget in status new."""
    return MetricBudget(
        code=code,
        label=label,
        bytes_scanned=0,
        capacity=0,
        maximum=0.0,
        country="",
        unit="",
        row_count=0,
        limit=0,
        score=0.0,
        title="",
        status=MetricBudgetStatus.NEW,
    )


class MetricBudgetRule(Protocol):
    """A rule a metric budget must pass. Check returns its problems, or none."""

    def check(self, item: MetricBudget) -> list[str]: ...


@dataclass
class MetricBudgetRequiredCodeRule:
    message: str

    def check(self, item: MetricBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricBudgetRequiredLabelRule:
    message: str

    def check(self, item: MetricBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricBudgetRequiredUnitRule:
    message: str

    def check(self, item: MetricBudget) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricBudgetUnitLengthRule:
    max_length: int

    def check(self, item: MetricBudget) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricBudgetValidator:
    """Runs every rule of a metric budget."""

    rules: list[MetricBudgetRule]

    def validate(self, item: MetricBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_budget_validator() -> MetricBudgetValidator:
    return MetricBudgetValidator(
        rules=[MetricBudgetRequiredCodeRule(message="metric budget needs an entry"), MetricBudgetRequiredLabelRule(message="metric budget needs this field"), MetricBudgetRequiredUnitRule(message="metric budget needs an entry"), MetricBudgetUnitLengthRule(max_length=255)],
    )


class MetricBudgetStore(Protocol):
    """Keeps metric budgets by code."""

    def find(self, code: str) -> MetricBudget | None: ...

    def save(self, item: MetricBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricBudget]: ...


@dataclass
class MemoryMetricBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricBudget]
    order: list[str]

    def find(self, code: str) -> MetricBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricBudget) -> None:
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

    def list(self) -> list[MetricBudget]:
        out: list[MetricBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_budget_store() -> MetricBudgetStore:
    return MemoryMetricBudgetStore(items={}, order=[])


@dataclass
class CachedMetricBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricBudgetStore
    entries: dict[str, MetricBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricBudget]:
        return self.inner.list()


def new_cached_metric_budget_store(inner: MemoryMetricBudgetStore, ttl: int, clock: Clock) -> MetricBudgetStore:
    return CachedMetricBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricBudgetQuery:
    """Selects metric budgets. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricBudget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricBudget]) -> list[MetricBudget]:
        matched: list[MetricBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_budgets(store: MetricBudgetStore, query: MetricBudgetQuery) -> list[MetricBudget]:
    return query.apply(store.list())


class MetricBudgetModifier(Protocol):
    """One step of the metric budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricBudget, value: float) -> float: ...


@dataclass
class TieredMetricBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentMetricBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMetricBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumMetricBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMetricBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMetricBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MetricBudgetEngine:
    """Runs the metric budget steps in order and keeps a trace of each."""

    steps: list[MetricBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MetricBudget) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_metric_budget_engine(flags: Registry) -> MetricBudgetEngine:
    return MetricBudgetEngine(
        steps=[TieredMetricBudgetAdjuster(bounds=[4410.0, 4460.0, 6970.0, 7635.0], rates=[1.01, 0.88, 0.84, 1.14]), PercentMetricBudgetAdjuster(percent=20.4), CapMetricBudgetAdjuster(cap=43226.0), MinimumMetricBudgetAdjuster(minimum=9.0), FlaggedMetricBudgetAdjuster(flags=flags, flag="metric-budget-tiered", percent=-3.6), RoundingMetricBudgetAdjuster(step=5.0)],
        trace=[],
        floor=2.8,
        ceiling=70864.0,
    )


@dataclass
class MetricBudgetView:
    """How screens and exports show a metric budget."""

    code: str
    label: str
    bytes_scanned: str
    capacity: str
    maximum: str
    country_text: str
    unit: str
    row_count: str
    limit: str
    score: str
    title_text: str
    status_label: str


def to_metric_budget_view(item: MetricBudget) -> MetricBudgetView:
    return MetricBudgetView(
        code=item.code,
        label=item.label,
        bytes_scanned=str(item.bytes_scanned),
        capacity=str(item.capacity),
        maximum=format(item.maximum, ".2f"),
        country_text=truncate(item.country, 120),
        unit=item.unit,
        row_count=str(item.row_count),
        limit=str(item.limit),
        score=format(item.score, ".2f"),
        title_text=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_metric_budget_views(items: list[MetricBudget]) -> list[MetricBudgetView]:
    views: list[MetricBudgetView] = []
    for item in items:
        views.append(to_metric_budget_view(item))
    return views


def sum_metric_budget_view(view: MetricBudgetView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_capacity = int(view.capacity)
    parsed_maximum = float(view.maximum)
    return float(parsed_bytes_scanned) + float(parsed_capacity) + parsed_maximum


@dataclass
class MetricBudgetReport:
    """Totals of metric budgets by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_metric_budget_report(title: str, items: list[MetricBudget], clock: Clock) -> MetricBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return MetricBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MetricBudgetService:
    """Moves metric budgets through their life cycle and keeps a journal of what it did."""

    store: MetricBudgetStore
    validator: MetricBudgetValidator
    clock: Clock
    journal: list[str]
    engine: MetricBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricBudgetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricBudgetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric budget {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_metric_budget_service(store: MetricBudgetStore, clock: Clock, flags: Registry) -> MetricBudgetService:
    return MetricBudgetService(
        store=store,
        validator=default_metric_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_budget_engine(flags),
    )


def merge_metric_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_metric_budget_code(code: str) -> str:
    """Puts a metric budget code in its canonical MB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MB-"):
        return clean
    return f"MB-{clean.replace(' ', '-')}"


def metric_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def metric_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61769.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61769.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_experiment_windows_for_budget(items: list[ExperimentWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_metric_budgets_from_window(items: list[ExperimentWindow]) -> list[MetricBudget]:
    out: list[MetricBudget] = []
    for item in items:
        derived = new_metric_budget(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_metric_budget(item: MetricBudget) -> str:
    return experiment_target_bucket(item.adjusted_value())
