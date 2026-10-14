"""Training run forecasts: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.plan.deployment_ledger import (
    DeploymentLedger,
    normalize_deployment_ledger_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TrainingRunForecastStatus(StrEnum):
    """Where a training run forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TrainingRunForecast:
    """A training run forecast. Its code is unique within a tenant."""

    code: str
    title: str
    row_count: int
    segment: str
    discount: float
    region: str
    country: str
    accuracy: float
    status: TrainingRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunForecastStatus) -> bool:
        match self.status:
            case TrainingRunForecastStatus.NEW:
                return next_ == TrainingRunForecastStatus.RUNNING or next_ == TrainingRunForecastStatus.FAILED
            case TrainingRunForecastStatus.QUEUED:
                match next_:
                    case TrainingRunForecastStatus.RUNNING | TrainingRunForecastStatus.FAILED:
                        return True
                return False
            case TrainingRunForecastStatus.RUNNING:
                match next_:
                    case TrainingRunForecastStatus.DONE | TrainingRunForecastStatus.FAILED:
                        return True
                return False
            case TrainingRunForecastStatus.DONE:
                return next_ == TrainingRunForecastStatus.FAILED
        return False

    def move_to(self, next_: TrainingRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(float(self.row_count) + self.discount, 2)

    def copy(self) -> TrainingRunForecast:
        return TrainingRunForecast(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            segment=self.segment,
            discount=self.discount,
            region=self.region,
            country=self.country,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_training_run_forecast(code: str, title: str) -> TrainingRunForecast:
    """Starts a training run forecast in status new."""
    return TrainingRunForecast(
        code=code,
        title=title,
        row_count=0,
        segment="",
        discount=0.0,
        region="",
        country="",
        accuracy=0.0,
        status=TrainingRunForecastStatus.NEW,
    )


class TrainingRunForecastRule(Protocol):
    """A rule a training run forecast must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunForecast) -> list[str]: ...


@dataclass
class TrainingRunForecastAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunForecast) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunForecastAllowedRegionRule:
    allowed: list[str]

    def check(self, item: TrainingRunForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is expired"]
        return []


@dataclass
class TrainingRunForecastRegionLengthRule:
    max_length: int

    def check(self, item: TrainingRunForecast) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunForecastRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunForecast) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunForecastRequiredRegionRule:
    message: str

    def check(self, item: TrainingRunForecast) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunForecastDiscountRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunForecast) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunForecastValidator:
    """Runs every rule of a training run forecast."""

    rules: list[TrainingRunForecastRule]

    def validate(self, item: TrainingRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_forecast_validator() -> TrainingRunForecastValidator:
    return TrainingRunForecastValidator(
        rules=[TrainingRunForecastAccuracyRangeRule(min=4.7, max=1256.6), TrainingRunForecastAllowedRegionRule(allowed=["lenient", "tiered", "primary"]), TrainingRunForecastRegionLengthRule(max_length=120), TrainingRunForecastRowCountRangeRule(min=64, max=80), TrainingRunForecastRequiredRegionRule(message="training run forecast needs this field"), TrainingRunForecastDiscountRangeRule(min=5.9, max=129.4)],
    )


class TrainingRunForecastStore(Protocol):
    """Keeps training run forecasts by code."""

    def find(self, code: str) -> TrainingRunForecast | None: ...

    def save(self, item: TrainingRunForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunForecast]: ...


@dataclass
class MemoryTrainingRunForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunForecast]
    order: list[str]

    def find(self, code: str) -> TrainingRunForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunForecast) -> None:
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

    def list(self) -> list[TrainingRunForecast]:
        out: list[TrainingRunForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_forecast_store() -> TrainingRunForecastStore:
    return MemoryTrainingRunForecastStore(items={}, order=[])


@dataclass
class CachedTrainingRunForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunForecastStore
    entries: dict[str, TrainingRunForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunForecast]:
        return self.inner.list()


def new_cached_training_run_forecast_store(
    inner: MemoryTrainingRunForecastStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunForecastStore:
    return CachedTrainingRunForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunForecastQuery:
    """Selects training run forecasts. Empty fields match all."""

    segment: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunForecast) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunForecast]) -> list[TrainingRunForecast]:
        matched: list[TrainingRunForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_forecasts(
    store: TrainingRunForecastStore,
    query: TrainingRunForecastQuery,
) -> list[TrainingRunForecast]:
    return query.apply(store.list())


@dataclass
class TrainingRunForecastView:
    """How screens and exports show a training run forecast."""

    code_text: str
    title_text: str
    row_count_text: str
    segment: str
    discount: str
    region: str
    country_text: str
    accuracy_text: str
    status_label: str


def to_training_run_forecast_view(item: TrainingRunForecast) -> TrainingRunForecastView:
    return TrainingRunForecastView(
        code_text=item.code,
        title_text=truncate(item.title, 120),
        row_count_text=str(item.row_count),
        segment=item.segment,
        discount=format(item.discount, ".2f"),
        region=truncate(item.region, 80),
        country_text=item.country,
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_forecast_views(items: list[TrainingRunForecast]) -> list[TrainingRunForecastView]:
    views: list[TrainingRunForecastView] = []
    for item in items:
        views.append(to_training_run_forecast_view(item))
    return views


def sum_training_run_forecast_view(view: TrainingRunForecastView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_discount = float(view.discount)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_row_count) + parsed_discount + parsed_accuracy


@dataclass
class TrainingRunForecastReport:
    """Totals of training run forecasts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_training_run_forecast_report(
    title: str,
    items: list[TrainingRunForecast],
    clock: Clock,
) -> TrainingRunForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunForecastWorkflow:
    """Moves training run forecasts through their life cycle and keeps a journal of what it did."""

    store: TrainingRunForecastStore
    validator: TrainingRunForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunForecastStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunForecastStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_training_run_forecast_workflow(
    store: TrainingRunForecastStore,
    clock: Clock,
) -> TrainingRunForecastWorkflow:
    return TrainingRunForecastWorkflow(
        store=store,
        validator=default_training_run_forecast_validator(),
        clock=clock,
        journal=[],
    )


def merge_training_run_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def training_run_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_training_run_forecast(score: float) -> str:
    """Names the band a training run forecast score falls in."""
    if score < 50.2:
        return "watch"
    if score < 54.5:
        return "elevated"
    if score < 55.2:
        return "medium"
    if score < 62.5:
        return "minimal"
    return "ok"


def summarize_deployment_ledgers_for_forecast(items: list[DeploymentLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_training_run_forecasts_from_ledger(items: list[DeploymentLedger]) -> list[TrainingRunForecast]:
    out: list[TrainingRunForecast] = []
    for item in items:
        derived = new_training_run_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_training_run_forecast(item: TrainingRunForecast) -> str:
    return normalize_deployment_ledger_code(item.code)
