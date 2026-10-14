"""Metric summaries: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MetricSummaryStatus(StrEnum):
    """Where a metric summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MetricSummary:
    """A metric summary. Its code is unique within a tenant."""

    code: str
    label: str
    unit: str
    retries: int
    title: str
    sequence: int
    sample_rate: float
    weight: float
    country: str
    dataset_id: str
    category: str
    status: MetricSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MetricSummaryStatus) -> bool:
        match self.status:
            case MetricSummaryStatus.IDLE:
                match next_:
                    case MetricSummaryStatus.WARMING | MetricSummaryStatus.STOPPED:
                        return True
                return False
            case MetricSummaryStatus.WARMING:
                match next_:
                    case MetricSummaryStatus.DRAINING:
                        return True
                return False
            case MetricSummaryStatus.READY:
                return next_ == MetricSummaryStatus.STOPPED
            case MetricSummaryStatus.DRAINING:
                match next_:
                    case MetricSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.retries) * self.sample_rate, 2)

    def copy(self) -> MetricSummary:
        return MetricSummary(
            code=self.code,
            label=self.label,
            unit=self.unit,
            retries=self.retries,
            title=self.title,
            sequence=self.sequence,
            sample_rate=self.sample_rate,
            weight=self.weight,
            country=self.country,
            dataset_id=self.dataset_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_metric_summary(code: str, label: str) -> MetricSummary:
    """Starts a metric summary in status idle."""
    return MetricSummary(
        code=code,
        label=label,
        unit="",
        retries=0,
        title="",
        sequence=0,
        sample_rate=0.0,
        weight=0.0,
        country="",
        dataset_id="",
        category="",
        status=MetricSummaryStatus.IDLE,
    )


class MetricSummaryRule(Protocol):
    """A rule a metric summary must pass. Check returns its problems, or none."""

    def check(self, item: MetricSummary) -> list[str]: ...


@dataclass
class MetricSummaryLabelLengthRule:
    max_length: int

    def check(self, item: MetricSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricSummaryRequiredTitleRule:
    message: str

    def check(self, item: MetricSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricSummarySampleRateRangeRule:
    min: float
    max: float

    def check(self, item: MetricSummary) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class MetricSummaryAllowedUnitRule:
    allowed: list[str]

    def check(self, item: MetricSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is duplicated"]
        return []


@dataclass
class MetricSummaryRequiredCodeRule:
    message: str

    def check(self, item: MetricSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricSummaryValidator:
    """Runs every rule of a metric summary."""

    rules: list[MetricSummaryRule]

    def validate(self, item: MetricSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_summary_validator() -> MetricSummaryValidator:
    return MetricSummaryValidator(
        rules=[MetricSummaryLabelLengthRule(max_length=64), MetricSummaryRequiredTitleRule(message="metric summary needs this field"), MetricSummarySampleRateRangeRule(min=2.2, max=3735.2), MetricSummaryAllowedUnitRule(allowed=["fallback"]), MetricSummaryRequiredCodeRule(message="metric summary needs a value")],
    )


class MetricSummaryStore(Protocol):
    """Keeps metric summaries by code."""

    def find(self, code: str) -> MetricSummary | None: ...

    def save(self, item: MetricSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricSummary]: ...


@dataclass
class MemoryMetricSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricSummary]
    order: list[str]

    def find(self, code: str) -> MetricSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricSummary) -> None:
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

    def list(self) -> list[MetricSummary]:
        out: list[MetricSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_summary_store() -> MetricSummaryStore:
    return MemoryMetricSummaryStore(items={}, order=[])


@dataclass
class CachedMetricSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricSummaryStore
    entries: dict[str, MetricSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricSummary]:
        return self.inner.list()


def new_cached_metric_summary_store(inner: MemoryMetricSummaryStore, ttl: int, clock: Clock) -> MetricSummaryStore:
    return CachedMetricSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricSummaryQuery:
    """Selects metric summaries. Empty fields match all."""

    unit: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricSummary) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricSummary]) -> list[MetricSummary]:
        matched: list[MetricSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_summaries(store: MetricSummaryStore, query: MetricSummaryQuery) -> list[MetricSummary]:
    return query.apply(store.list())


class MetricSummaryAdjuster(Protocol):
    """One step of the metric summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricSummary, value: float) -> float: ...


@dataclass
class RoundingMetricSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumMetricSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MetricSummarySequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: MetricSummary, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CapMetricSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MetricSummaryEngine:
    """Runs the metric summary steps in order and keeps a trace of each."""

    steps: list[MetricSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricSummary) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[MetricSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_summary_engine() -> MetricSummaryEngine:
    return MetricSummaryEngine(
        steps=[RoundingMetricSummaryAdjuster(step=0.5), MinimumMetricSummaryAdjuster(minimum=15.5), MetricSummarySequenceOffsetAdjuster(weight=1.5), CapMetricSummaryAdjuster(cap=5641.0)],
        trace=[],
        floor=0.2,
        ceiling=46333.0,
    )


@dataclass
class MetricSummaryView:
    """How screens and exports show a metric summary."""

    code: str
    label: str
    unit_text: str
    retries: str
    title: str
    sequence: str
    sample_rate: str
    weight: str
    country_text: str
    dataset_id_text: str
    category: str
    status_label: str


def to_metric_summary_view(item: MetricSummary) -> MetricSummaryView:
    return MetricSummaryView(
        code=truncate(item.code, 120),
        label=item.label,
        unit_text=item.unit,
        retries=str(item.retries),
        title=item.title,
        sequence=str(item.sequence),
        sample_rate=format(item.sample_rate, ".2f"),
        weight=format(item.weight, ".2f"),
        country_text=item.country,
        dataset_id_text=item.dataset_id,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_metric_summary_views(items: list[MetricSummary]) -> list[MetricSummaryView]:
    views: list[MetricSummaryView] = []
    for item in items:
        views.append(to_metric_summary_view(item))
    return views


def sum_metric_summary_view(view: MetricSummaryView) -> float:
    parsed_retries = int(view.retries)
    parsed_sequence = int(view.sequence)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_retries) + float(parsed_sequence) + parsed_sample_rate


def probe_metric_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_metric_summary(score: float) -> str:
    """Names the band a metric summary score falls in."""
    if score < 17.2:
        return "medium"
    if score < 27.1:
        return "low"
    if score < 62.6:
        return "watch"
    if score < 74.6:
        return "ok"
    return "critical"


def merge_metric_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
