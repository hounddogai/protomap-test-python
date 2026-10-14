"""Lenient evaluation metrics: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.schedule.rolling_evaluation_schedule import (
    RollingEvaluationSchedule,
    rolling_evaluation_schedule_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientEvaluationMetricStatus(StrEnum):
    """Where a lenient evaluation metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientEvaluationMetric:
    """A lenient evaluation metric as the evaluation team keeps it."""

    code: str
    title: str
    active: bool
    external_ref: str
    starts_at: int
    locale: str
    rate: float
    schema_version: int
    checksum: str
    reviewer: str
    status: LenientEvaluationMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientEvaluationMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientEvaluationMetricStatus) -> bool:
        match self.status:
            case LenientEvaluationMetricStatus.IDLE:
                match next_:
                    case LenientEvaluationMetricStatus.DRAINING | LenientEvaluationMetricStatus.STOPPED:
                        return True
                return False
            case LenientEvaluationMetricStatus.WARMING:
                match next_:
                    case LenientEvaluationMetricStatus.READY:
                        return True
                return False
            case LenientEvaluationMetricStatus.READY:
                return next_ == LenientEvaluationMetricStatus.DRAINING
            case LenientEvaluationMetricStatus.DRAINING:
                match next_:
                    case LenientEvaluationMetricStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientEvaluationMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient evaluation metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(float(self.starts_at) * self.rate, 2)

    def copy(self) -> LenientEvaluationMetric:
        return LenientEvaluationMetric(
            code=self.code,
            title=self.title,
            active=self.active,
            external_ref=self.external_ref,
            starts_at=self.starts_at,
            locale=self.locale,
            rate=self.rate,
            schema_version=self.schema_version,
            checksum=self.checksum,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_evaluation_metric(code: str, title: str) -> LenientEvaluationMetric:
    """Starts a lenient evaluation metric in status idle."""
    return LenientEvaluationMetric(
        code=code,
        title=title,
        active=False,
        external_ref="",
        starts_at=0,
        locale="",
        rate=0.0,
        schema_version=0,
        checksum="",
        reviewer="",
        status=LenientEvaluationMetricStatus.IDLE,
    )


class LenientEvaluationMetricRule(Protocol):
    """A rule a lenient evaluation metric must pass. Check returns its problems, or none."""

    def check(self, item: LenientEvaluationMetric) -> list[str]: ...


@dataclass
class LenientEvaluationMetricRequiredTitleRule:
    message: str

    def check(self, item: LenientEvaluationMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientEvaluationMetricExternalRefLengthRule:
    max_length: int

    def check(self, item: LenientEvaluationMetric) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientEvaluationMetricLocaleLengthRule:
    max_length: int

    def check(self, item: LenientEvaluationMetric) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientEvaluationMetricStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientEvaluationMetric) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LenientEvaluationMetricRequiredExternalRefRule:
    message: str

    def check(self, item: LenientEvaluationMetric) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientEvaluationMetricRequiredLocaleRule:
    message: str

    def check(self, item: LenientEvaluationMetric) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientEvaluationMetricValidator:
    """Runs every rule of a lenient evaluation metric."""

    rules: list[LenientEvaluationMetricRule]

    def validate(self, item: LenientEvaluationMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientEvaluationMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientEvaluationMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_evaluation_metric_validator() -> LenientEvaluationMetricValidator:
    return LenientEvaluationMetricValidator(
        rules=[LenientEvaluationMetricRequiredTitleRule(message="lenient evaluation metric needs a value"), LenientEvaluationMetricExternalRefLengthRule(max_length=32), LenientEvaluationMetricLocaleLengthRule(max_length=255), LenientEvaluationMetricStartsAtRangeRule(min=16, max=16), LenientEvaluationMetricRequiredExternalRefRule(message="lenient evaluation metric needs an entry"), LenientEvaluationMetricRequiredLocaleRule(message="lenient evaluation metric needs a value")],
    )


class LenientEvaluationMetricStore(Protocol):
    """Keeps lenient evaluation metrics by code."""

    def find(self, code: str) -> LenientEvaluationMetric | None: ...

    def save(self, item: LenientEvaluationMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientEvaluationMetric]: ...


@dataclass
class MemoryLenientEvaluationMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientEvaluationMetric]
    order: list[str]

    def find(self, code: str) -> LenientEvaluationMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientEvaluationMetric) -> None:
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

    def list(self) -> list[LenientEvaluationMetric]:
        out: list[LenientEvaluationMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_evaluation_metric_store() -> LenientEvaluationMetricStore:
    return MemoryLenientEvaluationMetricStore(items={}, order=[])


@dataclass
class CachedLenientEvaluationMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientEvaluationMetricStore
    entries: dict[str, LenientEvaluationMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientEvaluationMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientEvaluationMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientEvaluationMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientEvaluationMetric]:
        return self.inner.list()


def new_cached_lenient_evaluation_metric_store(
    inner: MemoryLenientEvaluationMetricStore,
    ttl: int,
    clock: Clock,
) -> LenientEvaluationMetricStore:
    return CachedLenientEvaluationMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientEvaluationMetricQuery:
    """Selects lenient evaluation metrics. Empty fields match all."""

    locale: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientEvaluationMetric) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientEvaluationMetric]) -> list[LenientEvaluationMetric]:
        matched: list[LenientEvaluationMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_evaluation_metrics(
    store: LenientEvaluationMetricStore,
    query: LenientEvaluationMetricQuery,
) -> list[LenientEvaluationMetric]:
    return query.apply(store.list())


class LenientEvaluationMetricModifier(Protocol):
    """One step of the lenient evaluation metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientEvaluationMetric, value: float) -> float: ...


@dataclass
class PercentLenientEvaluationMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientEvaluationMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientEvaluationMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientEvaluationMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientEvaluationMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientEvaluationMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientEvaluationMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientEvaluationMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientEvaluationMetricEngine:
    """Runs the lenient evaluation metric steps in order and keeps a trace of each."""

    steps: list[LenientEvaluationMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientEvaluationMetric) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientEvaluationMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_evaluation_metric_engine() -> LenientEvaluationMetricEngine:
    return LenientEvaluationMetricEngine(
        steps=[PercentLenientEvaluationMetricAdjuster(percent=14.2), CapLenientEvaluationMetricAdjuster(cap=33578.0), TieredLenientEvaluationMetricAdjuster(bounds=[583.0, 2148.0, 2300.0, 2992.0], rates=[1.07, 1.16, 0.91, 0.98]), MinimumLenientEvaluationMetricAdjuster(minimum=13.8)],
        trace=[],
        floor=4.4,
        ceiling=57146.3,
    )


@dataclass
class LenientEvaluationMetricView:
    """How screens and exports show a lenient evaluation metric."""

    code_text: str
    title: str
    active: str
    external_ref: str
    starts_at: str
    locale: str
    rate: str
    schema_version_text: str
    checksum: str
    reviewer: str
    status_label: str


def to_lenient_evaluation_metric_view(item: LenientEvaluationMetric) -> LenientEvaluationMetricView:
    return LenientEvaluationMetricView(
        code_text=item.code,
        title=item.title,
        active=f"{item.active}",
        external_ref=item.external_ref,
        starts_at=str(item.starts_at),
        locale=truncate(item.locale, 80),
        rate=format(item.rate, ".2f"),
        schema_version_text=str(item.schema_version),
        checksum=item.checksum,
        reviewer=truncate(item.reviewer, 120),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_evaluation_metric_views(items: list[LenientEvaluationMetric]) -> list[LenientEvaluationMetricView]:
    views: list[LenientEvaluationMetricView] = []
    for item in items:
        views.append(to_lenient_evaluation_metric_view(item))
    return views


def sum_lenient_evaluation_metric_view(view: LenientEvaluationMetricView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_rate = float(view.rate)
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_starts_at) + parsed_rate + float(parsed_schema_version)


@dataclass
class LenientEvaluationMetricReport:
    """Totals of lenient evaluation metrics by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_lenient_evaluation_metric_report(
    title: str,
    items: list[LenientEvaluationMetric],
    clock: Clock,
) -> LenientEvaluationMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientEvaluationMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientEvaluationMetricCoordinator:
    """Moves lenient evaluation metrics through their life cycle and keeps a journal of what it did."""

    store: LenientEvaluationMetricStore
    validator: LenientEvaluationMetricValidator
    clock: Clock
    journal: list[str]
    engine: LenientEvaluationMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient evaluation metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientEvaluationMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient evaluation metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientEvaluationMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient evaluation metric {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_evaluation_metric_coordinator(
    store: LenientEvaluationMetricStore,
    clock: Clock,
) -> LenientEvaluationMetricCoordinator:
    return LenientEvaluationMetricCoordinator(
        store=store,
        validator=default_lenient_evaluation_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_evaluation_metric_engine(),
    )


def lenient_evaluation_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_lenient_evaluation_metric(score: float) -> str:
    """Names the band a lenient evaluation metric score falls in."""
    if score < 81.0:
        return "high"
    if score < 96.7:
        return "critical"
    return "minimal"


def lenient_evaluation_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_lenient_evaluation_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-evaluation-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_evaluation_schedules_for_metric(items: list[RollingEvaluationSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_evaluation_metrics_from_schedule(
    items: list[RollingEvaluationSchedule],
) -> list[LenientEvaluationMetric]:
    out: list[LenientEvaluationMetric] = []
    for item in items:
        derived = new_lenient_evaluation_metric(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_lenient_evaluation_metric(item: LenientEvaluationMetric) -> float:
    return rolling_evaluation_schedule_weight(1, True)
