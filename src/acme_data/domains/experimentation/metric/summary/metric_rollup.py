"""Metric rollups: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricRollupStatus(StrEnum):
    """Where a metric rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MetricRollup:
    """One metric rollup, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    checksum: str
    bytes_scanned: int
    channel: str
    partition: str
    status: MetricRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MetricRollupStatus) -> bool:
        match self.status:
            case MetricRollupStatus.PROPOSED:
                return next_ == MetricRollupStatus.APPROVED
            case MetricRollupStatus.APPROVED:
                return next_ == MetricRollupStatus.REJECTED
            case MetricRollupStatus.REJECTED:
                match next_:
                    case MetricRollupStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MetricRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(float(self.bytes_scanned) - float(self.duration_minutes), 2)

    def copy(self) -> MetricRollup:
        return MetricRollup(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_metric_rollup(code: str, title: str) -> MetricRollup:
    """Starts a metric rollup in status proposed."""
    return MetricRollup(
        code=code,
        title=title,
        duration_minutes=0,
        checksum="",
        bytes_scanned=0,
        channel="",
        partition="",
        status=MetricRollupStatus.PROPOSED,
    )


class MetricRollupRule(Protocol):
    """A rule a metric rollup must pass. Check returns its problems, or none."""

    def check(self, item: MetricRollup) -> list[str]: ...


@dataclass
class MetricRollupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: MetricRollup) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class MetricRollupRequiredChannelRule:
    message: str

    def check(self, item: MetricRollup) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricRollupTitleLengthRule:
    max_length: int

    def check(self, item: MetricRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricRollupValidator:
    """Runs every rule of a metric rollup."""

    rules: list[MetricRollupRule]

    def validate(self, item: MetricRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_rollup_validator() -> MetricRollupValidator:
    return MetricRollupValidator(
        rules=[MetricRollupBytesScannedRangeRule(min=64, max=120), MetricRollupRequiredChannelRule(message="metric rollup needs a value"), MetricRollupTitleLengthRule(max_length=32)],
    )


class MetricRollupStore(Protocol):
    """Keeps metric rollups by code."""

    def find(self, code: str) -> MetricRollup | None: ...

    def save(self, item: MetricRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricRollup]: ...


@dataclass
class MemoryMetricRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricRollup]
    order: list[str]

    def find(self, code: str) -> MetricRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricRollup) -> None:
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

    def list(self) -> list[MetricRollup]:
        out: list[MetricRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_rollup_store() -> MetricRollupStore:
    return MemoryMetricRollupStore(items={}, order=[])


@dataclass
class CachedMetricRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricRollupStore
    entries: dict[str, MetricRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricRollup]:
        return self.inner.list()


def new_cached_metric_rollup_store(inner: MemoryMetricRollupStore, ttl: int, clock: Clock) -> MetricRollupStore:
    return CachedMetricRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricRollupQuery:
    """Selects metric rollups. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricRollup]) -> list[MetricRollup]:
        matched: list[MetricRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_rollups(store: MetricRollupStore, query: MetricRollupQuery) -> list[MetricRollup]:
    return query.apply(store.list())


class MetricRollupFactor(Protocol):
    """One step of the metric rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricRollup, value: float) -> float: ...


@dataclass
class TieredMetricRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentMetricRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMetricRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMetricRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MetricRollupEngine:
    """Runs the metric rollup steps in order and keeps a trace of each."""

    steps: list[MetricRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricRollup) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[MetricRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_rollup_engine() -> MetricRollupEngine:
    return MetricRollupEngine(
        steps=[TieredMetricRollupAdjuster(bounds=[6582.0, 7649.0, 9308.0, 9467.0], rates=[1.15, 1.04, 0.88, 1.06]), PercentMetricRollupAdjuster(percent=10.9), RoundingMetricRollupAdjuster(step=0.1), CapMetricRollupAdjuster(cap=13554.0)],
        trace=[],
        floor=0.2,
        ceiling=85769.8,
    )


@dataclass
class MetricRollupView:
    """How screens and exports show a metric rollup."""

    code: str
    title: str
    duration_minutes: str
    checksum: str
    bytes_scanned: str
    channel: str
    partition: str
    status_label: str


def to_metric_rollup_view(item: MetricRollup) -> MetricRollupView:
    return MetricRollupView(
        code=item.code,
        title=truncate(item.title, 40),
        duration_minutes=str(item.duration_minutes),
        checksum=item.checksum,
        bytes_scanned=str(item.bytes_scanned),
        channel=item.channel,
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_metric_rollup_views(items: list[MetricRollup]) -> list[MetricRollupView]:
    views: list[MetricRollupView] = []
    for item in items:
        views.append(to_metric_rollup_view(item))
    return views


def sum_metric_rollup_view(view: MetricRollupView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_duration_minutes) + float(parsed_bytes_scanned)


@dataclass
class MetricRollupReport:
    """Totals of metric rollups by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_metric_rollup_report(title: str, items: list[MetricRollup], clock: Clock) -> MetricRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return MetricRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def metric_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_metric_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
