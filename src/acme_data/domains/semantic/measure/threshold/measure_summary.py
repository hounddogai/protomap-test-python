"""Measure summaries: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.estimate.default_query_plan_rule import classify_default_query_plan_rule
from acme_data.domains.semantic.query_plan.estimate.query_plan_estimate import QueryPlanEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MeasureSummaryStatus(StrEnum):
    """Where a measure summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MeasureSummary:
    """One measure summary, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    notes: str
    job_id: str
    retries: int
    status: MeasureSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MeasureSummaryStatus) -> bool:
        match self.status:
            case MeasureSummaryStatus.CREATED:
                return next_ == MeasureSummaryStatus.VALIDATED
            case MeasureSummaryStatus.VALIDATED:
                return next_ == MeasureSummaryStatus.PUBLISHED
            case MeasureSummaryStatus.PUBLISHED:
                return next_ == MeasureSummaryStatus.RETIRED
        return False

    def move_to(self, next_: MeasureSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> MeasureSummary:
        return MeasureSummary(
            code=self.code,
            title=self.title,
            source=self.source,
            notes=self.notes,
            job_id=self.job_id,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_measure_summary(code: str, title: str) -> MeasureSummary:
    """Starts a measure summary in status created."""
    return MeasureSummary(
        code=code,
        title=title,
        source="",
        notes="",
        job_id="",
        retries=0,
        status=MeasureSummaryStatus.CREATED,
    )


class MeasureSummaryRule(Protocol):
    """A rule a measure summary must pass. Check returns its problems, or none."""

    def check(self, item: MeasureSummary) -> list[str]: ...


@dataclass
class MeasureSummaryNotesLengthRule:
    max_length: int

    def check(self, item: MeasureSummary) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureSummarySourceLengthRule:
    max_length: int

    def check(self, item: MeasureSummary) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureSummaryAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: MeasureSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is unknown"]
        return []


@dataclass
class MeasureSummaryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: MeasureSummary) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class MeasureSummaryValidator:
    """Runs every rule of a measure summary."""

    rules: list[MeasureSummaryRule]

    def validate(self, item: MeasureSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_summary_validator() -> MeasureSummaryValidator:
    return MeasureSummaryValidator(
        rules=[MeasureSummaryNotesLengthRule(max_length=16), MeasureSummarySourceLengthRule(max_length=32), MeasureSummaryAllowedJobIdRule(allowed=["seasonal", "seasonal", "manual"]), MeasureSummaryRetriesRangeRule(min=3600, max=86400)],
    )


class MeasureSummaryStore(Protocol):
    """Keeps measure summaries by code."""

    def find(self, code: str) -> MeasureSummary | None: ...

    def save(self, item: MeasureSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureSummary]: ...


@dataclass
class MemoryMeasureSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureSummary]
    order: list[str]

    def find(self, code: str) -> MeasureSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureSummary) -> None:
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

    def list(self) -> list[MeasureSummary]:
        out: list[MeasureSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_summary_store() -> MeasureSummaryStore:
    return MemoryMeasureSummaryStore(items={}, order=[])


@dataclass
class CachedMeasureSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureSummaryStore
    entries: dict[str, MeasureSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureSummary]:
        return self.inner.list()


def new_cached_measure_summary_store(
    inner: MemoryMeasureSummaryStore,
    ttl: int,
    clock: Clock,
) -> MeasureSummaryStore:
    return CachedMeasureSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureSummaryQuery:
    """Selects measure summaries. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureSummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureSummary]) -> list[MeasureSummary]:
        matched: list[MeasureSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_summaries(store: MeasureSummaryStore, query: MeasureSummaryQuery) -> list[MeasureSummary]:
    return query.apply(store.list())


class MeasureSummaryModifier(Protocol):
    """One step of the measure summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureSummary, value: float) -> float: ...


@dataclass
class RoundingMeasureSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceMeasureSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: MeasureSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapMeasureSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedMeasureSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentMeasureSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMeasureSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MeasureSummaryEngine:
    """Runs the measure summary steps in order and keeps a trace of each."""

    steps: list[MeasureSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MeasureSummary) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_measure_summary_engine(flags: Registry) -> MeasureSummaryEngine:
    return MeasureSummaryEngine(
        steps=[RoundingMeasureSummaryAdjuster(step=5.0), SourceMeasureSummaryAdjuster(factors={"north": 1.16, "south": 1.13}), CapMeasureSummaryAdjuster(cap=1268.0), FlaggedMeasureSummaryAdjuster(flags=flags, flag="measure-summary-seasonal", percent=2.1), PercentMeasureSummaryAdjuster(percent=-22.3), TieredMeasureSummaryAdjuster(bounds=[2550.0, 3979.0, 4467.0, 9238.0], rates=[1.11, 0.9, 0.89, 0.88])],
        trace=[],
        floor=1.6,
        ceiling=61680.5,
    )


@dataclass
class MeasureSummaryView:
    """How screens and exports show a measure summary."""

    code: str
    title: str
    source: str
    notes_text: str
    job_id_text: str
    retries_text: str
    status_label: str


def to_measure_summary_view(item: MeasureSummary) -> MeasureSummaryView:
    return MeasureSummaryView(
        code=item.code,
        title=item.title,
        source=truncate(item.source, 40),
        notes_text=item.notes,
        job_id_text=item.job_id,
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_measure_summary_views(items: list[MeasureSummary]) -> list[MeasureSummaryView]:
    views: list[MeasureSummaryView] = []
    for item in items:
        views.append(to_measure_summary_view(item))
    return views


def sum_measure_summary_view(view: MeasureSummaryView) -> float:
    parsed_retries = int(view.retries_text)
    return float(parsed_retries)


def probe_measure_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def measure_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_query_plan_estimates_for_summary(items: list[QueryPlanEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_measure_summaries_from_estimate(items: list[QueryPlanEstimate]) -> list[MeasureSummary]:
    out: list[MeasureSummary] = []
    for item in items:
        derived = new_measure_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_measure_summary(item: MeasureSummary) -> str:
    return classify_default_query_plan_rule(item.measured_value())
