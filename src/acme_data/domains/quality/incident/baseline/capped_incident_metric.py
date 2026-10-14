"""Capped incident metrics: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedIncidentMetricStatus(StrEnum):
    """Where a capped incident metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedIncidentMetric:
    """One capped incident metric, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    null_ratio: float
    channel: str
    limit: int
    updated_at: int
    freshness_hours: int
    cost: float
    status: CappedIncidentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIncidentMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedIncidentMetricStatus) -> bool:
        match self.status:
            case CappedIncidentMetricStatus.PROPOSED:
                return next_ == CappedIncidentMetricStatus.APPROVED
            case CappedIncidentMetricStatus.APPROVED:
                return next_ == CappedIncidentMetricStatus.REJECTED or next_ == CappedIncidentMetricStatus.WITHDRAWN
            case CappedIncidentMetricStatus.REJECTED:
                return next_ == CappedIncidentMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedIncidentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped incident metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(float(self.limit) * float(self.freshness_hours), 2)

    def copy(self) -> CappedIncidentMetric:
        return CappedIncidentMetric(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            null_ratio=self.null_ratio,
            channel=self.channel,
            limit=self.limit,
            updated_at=self.updated_at,
            freshness_hours=self.freshness_hours,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_incident_metric(code: str, title: str) -> CappedIncidentMetric:
    """Starts a capped incident metric in status proposed."""
    return CappedIncidentMetric(
        code=code,
        title=title,
        duration_minutes=0,
        null_ratio=0.0,
        channel="",
        limit=0,
        updated_at=0,
        freshness_hours=0,
        cost=0.0,
        status=CappedIncidentMetricStatus.PROPOSED,
    )


class CappedIncidentMetricRule(Protocol):
    """A rule a capped incident metric must pass. Check returns its problems, or none."""

    def check(self, item: CappedIncidentMetric) -> list[str]: ...


@dataclass
class CappedIncidentMetricNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedIncidentMetric) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentMetricLimitRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentMetric) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentMetricRequiredChannelRule:
    message: str

    def check(self, item: CappedIncidentMetric) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentMetricUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentMetric) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class CappedIncidentMetricValidator:
    """Runs every rule of a capped incident metric."""

    rules: list[CappedIncidentMetricRule]

    def validate(self, item: CappedIncidentMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedIncidentMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIncidentMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_incident_metric_validator() -> CappedIncidentMetricValidator:
    return CappedIncidentMetricValidator(
        rules=[CappedIncidentMetricNullRatioRangeRule(min=6.6, max=3836.8), CappedIncidentMetricLimitRangeRule(min=32, max=120), CappedIncidentMetricRequiredChannelRule(message="capped incident metric needs this field"), CappedIncidentMetricUpdatedAtRangeRule(min=32, max=80)],
    )


class CappedIncidentMetricStore(Protocol):
    """Keeps capped incident metrics by code."""

    def find(self, code: str) -> CappedIncidentMetric | None: ...

    def save(self, item: CappedIncidentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIncidentMetric]: ...


@dataclass
class MemoryCappedIncidentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIncidentMetric]
    order: list[str]

    def find(self, code: str) -> CappedIncidentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIncidentMetric) -> None:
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

    def list(self) -> list[CappedIncidentMetric]:
        out: list[CappedIncidentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_incident_metric_store() -> CappedIncidentMetricStore:
    return MemoryCappedIncidentMetricStore(items={}, order=[])


@dataclass
class CachedCappedIncidentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIncidentMetricStore
    entries: dict[str, CappedIncidentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIncidentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIncidentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIncidentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIncidentMetric]:
        return self.inner.list()


def new_cached_capped_incident_metric_store(
    inner: MemoryCappedIncidentMetricStore,
    ttl: int,
    clock: Clock,
) -> CappedIncidentMetricStore:
    return CachedCappedIncidentMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIncidentMetricQuery:
    """Selects capped incident metrics. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIncidentMetric) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIncidentMetric]) -> list[CappedIncidentMetric]:
        matched: list[CappedIncidentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_incident_metrics(
    store: CappedIncidentMetricStore,
    query: CappedIncidentMetricQuery,
) -> list[CappedIncidentMetric]:
    return query.apply(store.list())


class CappedIncidentMetricStep(Protocol):
    """One step of the capped incident metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedIncidentMetric, value: float) -> float: ...


@dataclass
class CapCappedIncidentMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedIncidentMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCappedIncidentMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedIncidentMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedIncidentMetricCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: CappedIncidentMetric, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class CappedIncidentMetricEngine:
    """Runs the capped incident metric steps in order and keeps a trace of each."""

    steps: list[CappedIncidentMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedIncidentMetric) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedIncidentMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_incident_metric_engine() -> CappedIncidentMetricEngine:
    return CappedIncidentMetricEngine(
        steps=[CapCappedIncidentMetricAdjuster(cap=20371.0), RoundingCappedIncidentMetricAdjuster(step=0.1), CappedIncidentMetricCostOffsetAdjuster(weight=1.53)],
        trace=[],
        floor=0.7,
        ceiling=41855.1,
    )


@dataclass
class CappedIncidentMetricReport:
    """Totals of capped incident metrics by channel."""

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


def build_capped_incident_metric_report(
    title: str,
    items: list[CappedIncidentMetric],
    clock: Clock,
) -> CappedIncidentMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedIncidentMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_capped_incident_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_incident_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def capped_incident_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66032.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66032.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_incident_metric(score: float) -> str:
    """Names the band a capped incident metric score falls in."""
    if score < 25.1:
        return "high"
    if score < 45.1:
        return "medium"
    if score < 50.0:
        return "critical"
    if score < 87.3:
        return "elevated"
    return "ok"
