"""Analysis metrics: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisMetricStatus(StrEnum):
    """Where a analysis metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AnalysisMetric:
    """The record of a analysis metric and its current status."""

    code: str
    title: str
    weight: float
    rate: float
    approved: bool
    bytes_scanned: int
    unit: str
    status: AnalysisMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AnalysisMetricStatus) -> bool:
        match self.status:
            case AnalysisMetricStatus.IDLE:
                match next_:
                    case AnalysisMetricStatus.DRAINING | AnalysisMetricStatus.STOPPED:
                        return True
                return False
            case AnalysisMetricStatus.WARMING:
                return next_ == AnalysisMetricStatus.READY or next_ == AnalysisMetricStatus.STOPPED
            case AnalysisMetricStatus.READY:
                match next_:
                    case AnalysisMetricStatus.DRAINING:
                        return True
                return False
            case AnalysisMetricStatus.DRAINING:
                match next_:
                    case AnalysisMetricStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(self.rate * self.weight, 2)

    def copy(self) -> AnalysisMetric:
        return AnalysisMetric(
            code=self.code,
            title=self.title,
            weight=self.weight,
            rate=self.rate,
            approved=self.approved,
            bytes_scanned=self.bytes_scanned,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_analysis_metric(code: str, title: str) -> AnalysisMetric:
    """Starts a analysis metric in status idle."""
    return AnalysisMetric(
        code=code,
        title=title,
        weight=0.0,
        rate=0.0,
        approved=False,
        bytes_scanned=0,
        unit="",
        status=AnalysisMetricStatus.IDLE,
    )


class AnalysisMetricRule(Protocol):
    """A rule a analysis metric must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisMetric) -> list[str]: ...


@dataclass
class AnalysisMetricRateRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisMetric) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class AnalysisMetricTitleLengthRule:
    max_length: int

    def check(self, item: AnalysisMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisMetricApprovedGuardRule:
    limit: float

    def check(self, item: AnalysisMetric) -> list[str]:
        if item.approved and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while approved"]
        return []


@dataclass
class AnalysisMetricValidator:
    """Runs every rule of a analysis metric."""

    rules: list[AnalysisMetricRule]

    def validate(self, item: AnalysisMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_metric_validator() -> AnalysisMetricValidator:
    return AnalysisMetricValidator(
        rules=[AnalysisMetricRateRangeRule(min=7.5, max=187.7), AnalysisMetricTitleLengthRule(max_length=80), AnalysisMetricApprovedGuardRule(limit=4.1)],
    )


class AnalysisMetricStore(Protocol):
    """Keeps analysis metrics by code."""

    def find(self, code: str) -> AnalysisMetric | None: ...

    def save(self, item: AnalysisMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisMetric]: ...


@dataclass
class MemoryAnalysisMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisMetric]
    order: list[str]

    def find(self, code: str) -> AnalysisMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisMetric) -> None:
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

    def list(self) -> list[AnalysisMetric]:
        out: list[AnalysisMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_metric_store() -> AnalysisMetricStore:
    return MemoryAnalysisMetricStore(items={}, order=[])


@dataclass
class CachedAnalysisMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisMetricStore
    entries: dict[str, AnalysisMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisMetric]:
        return self.inner.list()


def new_cached_analysis_metric_store(
    inner: MemoryAnalysisMetricStore,
    ttl: int,
    clock: Clock,
) -> AnalysisMetricStore:
    return CachedAnalysisMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisMetricQuery:
    """Selects analysis metrics. Empty fields match all."""

    unit: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisMetric) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisMetric]) -> list[AnalysisMetric]:
        matched: list[AnalysisMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_metrics(store: AnalysisMetricStore, query: AnalysisMetricQuery) -> list[AnalysisMetric]:
    return query.apply(store.list())


class AnalysisMetricStep(Protocol):
    """One step of the analysis metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisMetric, value: float) -> float: ...


@dataclass
class CapAnalysisMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitAnalysisMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: AnalysisMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAnalysisMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AnalysisMetricRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: AnalysisMetric, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MinimumAnalysisMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AnalysisMetricEngine:
    """Runs the analysis metric steps in order and keeps a trace of each."""

    steps: list[AnalysisMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisMetric) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_metric_engine() -> AnalysisMetricEngine:
    return AnalysisMetricEngine(
        steps=[CapAnalysisMetricAdjuster(cap=24481.0), UnitAnalysisMetricAdjuster(factors={"retail": 1.33}), PercentAnalysisMetricAdjuster(percent=-24.0), AnalysisMetricRateOffsetAdjuster(weight=0.38), MinimumAnalysisMetricAdjuster(minimum=29.8)],
        trace=[],
        floor=2.6,
        ceiling=19061.8,
    )


@dataclass
class AnalysisMetricReport:
    """Totals of analysis metrics by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_analysis_metric_report(title: str, items: list[AnalysisMetric], clock: Clock) -> AnalysisMetricReport:
    groups: dict[str, list[AnalysisMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AnalysisMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return AnalysisMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisMetricDesk:
    """Moves analysis metrics through their life cycle and keeps a journal of what it did."""

    store: AnalysisMetricStore
    validator: AnalysisMetricValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis metric {code} not found")
        result = self.engine.run(item)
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


def new_analysis_metric_desk(store: AnalysisMetricStore, clock: Clock) -> AnalysisMetricDesk:
    return AnalysisMetricDesk(
        store=store,
        validator=default_analysis_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_metric_engine(),
    )


def merge_analysis_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_analysis_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
