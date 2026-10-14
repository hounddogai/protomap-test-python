"""Metric entries: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricEntryStatus(StrEnum):
    """Where a metric entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MetricEntry:
    """A metric entry as the metric team keeps it."""

    code: str
    title: str
    label: str
    source: str
    null_ratio: float
    status: MetricEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MetricEntryStatus) -> bool:
        match self.status:
            case MetricEntryStatus.NEW:
                match next_:
                    case MetricEntryStatus.RUNNING:
                        return True
                return False
            case MetricEntryStatus.QUEUED:
                return next_ == MetricEntryStatus.DONE
            case MetricEntryStatus.RUNNING:
                match next_:
                    case MetricEntryStatus.DONE:
                        return True
                return False
            case MetricEntryStatus.DONE:
                match next_:
                    case MetricEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'metric entry'} {self.code}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> MetricEntry:
        return MetricEntry(
            code=self.code,
            title=self.title,
            label=self.label,
            source=self.source,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_metric_entry(code: str, title: str) -> MetricEntry:
    """Starts a metric entry in status new."""
    return MetricEntry(code=code, title=title, label="", source="", null_ratio=0.0, status=MetricEntryStatus.NEW)


class MetricEntryRule(Protocol):
    """A rule a metric entry must pass. Check returns its problems, or none."""

    def check(self, item: MetricEntry) -> list[str]: ...


@dataclass
class MetricEntryNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: MetricEntry) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricEntryCodeLengthRule:
    max_length: int

    def check(self, item: MetricEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricEntryRequiredSourceRule:
    message: str

    def check(self, item: MetricEntry) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricEntryValidator:
    """Runs every rule of a metric entry."""

    rules: list[MetricEntryRule]

    def validate(self, item: MetricEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_entry_validator() -> MetricEntryValidator:
    return MetricEntryValidator(
        rules=[MetricEntryNullRatioRangeRule(min=4.2, max=1231.2), MetricEntryCodeLengthRule(max_length=80), MetricEntryRequiredSourceRule(message="metric entry needs an entry")],
    )


class MetricEntryStore(Protocol):
    """Keeps metric entries by code."""

    def find(self, code: str) -> MetricEntry | None: ...

    def save(self, item: MetricEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricEntry]: ...


@dataclass
class MemoryMetricEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricEntry]
    order: list[str]

    def find(self, code: str) -> MetricEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricEntry) -> None:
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

    def list(self) -> list[MetricEntry]:
        out: list[MetricEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_entry_store() -> MetricEntryStore:
    return MemoryMetricEntryStore(items={}, order=[])


@dataclass
class CachedMetricEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricEntryStore
    entries: dict[str, MetricEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricEntry]:
        return self.inner.list()


def new_cached_metric_entry_store(inner: MemoryMetricEntryStore, ttl: int, clock: Clock) -> MetricEntryStore:
    return CachedMetricEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricEntryQuery:
    """Selects metric entries. Empty fields match all."""

    source: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricEntry]) -> list[MetricEntry]:
        matched: list[MetricEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_entries(store: MetricEntryStore, query: MetricEntryQuery) -> list[MetricEntry]:
    return query.apply(store.list())


class MetricEntryStep(Protocol):
    """One step of the metric entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricEntry, value: float) -> float: ...


@dataclass
class TieredMetricEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapMetricEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceMetricEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: MetricEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MetricEntryNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: MetricEntry, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingMetricEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MetricEntryEngine:
    """Runs the metric entry steps in order and keeps a trace of each."""

    steps: list[MetricEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MetricEntry) -> float:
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

    def evaluate_all(self, items: list[MetricEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_metric_entry_engine() -> MetricEntryEngine:
    return MetricEntryEngine(
        steps=[TieredMetricEntryAdjuster(bounds=[1196.0, 3696.0, 8954.0], rates=[0.95, 1.16, 1.17]), CapMetricEntryAdjuster(cap=48526.0), SourceMetricEntryAdjuster(factors={"east": 0.8, "south": 1.38, "retail": 1.39}), MetricEntryNullRatioOffsetAdjuster(weight=1.26), RoundingMetricEntryAdjuster(step=0.05)],
        trace=[],
        floor=0.8,
        ceiling=22448.0,
    )


@dataclass
class MetricEntryView:
    """How screens and exports show a metric entry."""

    code_text: str
    title: str
    label_text: str
    source: str
    null_ratio: str
    status_label: str


def to_metric_entry_view(item: MetricEntry) -> MetricEntryView:
    return MetricEntryView(
        code_text=item.code,
        title=truncate(item.title, 40),
        label_text=truncate(item.label, 120),
        source=item.source,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_metric_entry_views(items: list[MetricEntry]) -> list[MetricEntryView]:
    views: list[MetricEntryView] = []
    for item in items:
        views.append(to_metric_entry_view(item))
    return views


def sum_metric_entry_view(view: MetricEntryView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    return parsed_null_ratio


@dataclass
class MetricEntryReport:
    """Totals of metric entries by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_metric_entry_report(title: str, items: list[MetricEntry], clock: Clock) -> MetricEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return MetricEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_metric_entry(score: float) -> str:
    """Names the band a metric entry score falls in."""
    if score < 14.2:
        return "ok"
    if score < 92.9:
        return "elevated"
    return "high"


def metric_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_metric_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
