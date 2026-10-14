"""Seasonal dimension metrics: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalDimensionMetricStatus(StrEnum):
    """Where a seasonal dimension metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalDimensionMetric:
    """A seasonal dimension metric. Its code is unique within a tenant."""

    code: str
    label: str
    currency: str
    capacity: int
    archived: bool
    watermark: int
    status: SeasonalDimensionMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDimensionMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDimensionMetricStatus) -> bool:
        match self.status:
            case SeasonalDimensionMetricStatus.NEW:
                return next_ == SeasonalDimensionMetricStatus.DONE
            case SeasonalDimensionMetricStatus.QUEUED:
                return next_ == SeasonalDimensionMetricStatus.DONE or next_ == SeasonalDimensionMetricStatus.FAILED
            case SeasonalDimensionMetricStatus.RUNNING:
                return next_ == SeasonalDimensionMetricStatus.DONE or next_ == SeasonalDimensionMetricStatus.FAILED
            case SeasonalDimensionMetricStatus.DONE:
                match next_:
                    case SeasonalDimensionMetricStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDimensionMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal dimension metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.capacity) * float(self.watermark), 2)

    def copy(self) -> SeasonalDimensionMetric:
        return SeasonalDimensionMetric(
            code=self.code,
            label=self.label,
            currency=self.currency,
            capacity=self.capacity,
            archived=self.archived,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_dimension_metric(code: str, label: str) -> SeasonalDimensionMetric:
    """Starts a seasonal dimension metric in status new."""
    return SeasonalDimensionMetric(
        code=code,
        label=label,
        currency="",
        capacity=0,
        archived=False,
        watermark=0,
        status=SeasonalDimensionMetricStatus.NEW,
    )


class SeasonalDimensionMetricRule(Protocol):
    """A rule a seasonal dimension metric must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDimensionMetric) -> list[str]: ...


@dataclass
class SeasonalDimensionMetricWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDimensionMetric) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDimensionMetricCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalDimensionMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalDimensionMetricCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionMetricLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionMetricRequiredCodeRule:
    message: str

    def check(self, item: SeasonalDimensionMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDimensionMetricValidator:
    """Runs every rule of a seasonal dimension metric."""

    rules: list[SeasonalDimensionMetricRule]

    def validate(self, item: SeasonalDimensionMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalDimensionMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDimensionMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_dimension_metric_validator() -> SeasonalDimensionMetricValidator:
    return SeasonalDimensionMetricValidator(
        rules=[SeasonalDimensionMetricWatermarkRangeRule(min=255, max=255), SeasonalDimensionMetricCodePrefixRule(prefix="X"), SeasonalDimensionMetricCodeLengthRule(max_length=16), SeasonalDimensionMetricLabelLengthRule(max_length=3600), SeasonalDimensionMetricRequiredCodeRule(message="seasonal dimension metric needs a value")],
    )


class SeasonalDimensionMetricStore(Protocol):
    """Keeps seasonal dimension metrics by code."""

    def find(self, code: str) -> SeasonalDimensionMetric | None: ...

    def save(self, item: SeasonalDimensionMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDimensionMetric]: ...


@dataclass
class MemorySeasonalDimensionMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDimensionMetric]
    order: list[str]

    def find(self, code: str) -> SeasonalDimensionMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDimensionMetric) -> None:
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

    def list(self) -> list[SeasonalDimensionMetric]:
        out: list[SeasonalDimensionMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_dimension_metric_store() -> SeasonalDimensionMetricStore:
    return MemorySeasonalDimensionMetricStore(items={}, order=[])


@dataclass
class CachedSeasonalDimensionMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDimensionMetricStore
    entries: dict[str, SeasonalDimensionMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDimensionMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDimensionMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDimensionMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDimensionMetric]:
        return self.inner.list()


def new_cached_seasonal_dimension_metric_store(
    inner: MemorySeasonalDimensionMetricStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDimensionMetricStore:
    return CachedSeasonalDimensionMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDimensionMetricQuery:
    """Selects seasonal dimension metrics. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDimensionMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDimensionMetric]) -> list[SeasonalDimensionMetric]:
        matched: list[SeasonalDimensionMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_dimension_metrics(
    store: SeasonalDimensionMetricStore,
    query: SeasonalDimensionMetricQuery,
) -> list[SeasonalDimensionMetric]:
    return query.apply(store.list())


@dataclass
class SeasonalDimensionMetricView:
    """How screens and exports show a seasonal dimension metric."""

    code: str
    label: str
    currency: str
    capacity_text: str
    archived: str
    watermark: str
    status_label: str


def to_seasonal_dimension_metric_view(item: SeasonalDimensionMetric) -> SeasonalDimensionMetricView:
    return SeasonalDimensionMetricView(
        code=item.code,
        label=truncate(item.label, 80),
        currency=item.currency,
        capacity_text=str(item.capacity),
        archived=f"{item.archived}",
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_dimension_metric_views(items: list[SeasonalDimensionMetric]) -> list[SeasonalDimensionMetricView]:
    views: list[SeasonalDimensionMetricView] = []
    for item in items:
        views.append(to_seasonal_dimension_metric_view(item))
    return views


def sum_seasonal_dimension_metric_view(view: SeasonalDimensionMetricView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_capacity) + float(parsed_watermark)


@dataclass
class SeasonalDimensionMetricReport:
    """Totals of seasonal dimension metrics by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_seasonal_dimension_metric_report(
    title: str,
    items: list[SeasonalDimensionMetric],
    clock: Clock,
) -> SeasonalDimensionMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalDimensionMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_dimension_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_dimension_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_dimension_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73593.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73593.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_dimension_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
