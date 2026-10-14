"""Metric plans: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class MetricPlanStatus(StrEnum):
    """Where a metric plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MetricPlan:
    """A metric plan. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    capacity: int
    drift: float
    approved: bool
    bytes_scanned: int
    attempts: int
    locale: str
    summary: str
    region: str
    status: MetricPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MetricPlanStatus) -> bool:
        match self.status:
            case MetricPlanStatus.CREATED:
                match next_:
                    case MetricPlanStatus.RETIRED:
                        return True
                return False
            case MetricPlanStatus.VALIDATED:
                return next_ == MetricPlanStatus.PUBLISHED
            case MetricPlanStatus.PUBLISHED:
                return next_ == MetricPlanStatus.RETIRED
        return False

    def move_to(self, next_: MetricPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'metric plan'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.capacity) + float(self.bytes_scanned), 2)

    def copy(self) -> MetricPlan:
        return MetricPlan(
            code=self.code,
            label=self.label,
            column=self.column,
            capacity=self.capacity,
            drift=self.drift,
            approved=self.approved,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            locale=self.locale,
            summary=self.summary,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_metric_plan(code: str, label: str) -> MetricPlan:
    """Starts a metric plan in status created."""
    return MetricPlan(
        code=code,
        label=label,
        column="",
        capacity=0,
        drift=0.0,
        approved=False,
        bytes_scanned=0,
        attempts=0,
        locale="",
        summary="",
        region="",
        status=MetricPlanStatus.CREATED,
    )


class MetricPlanRule(Protocol):
    """A rule a metric plan must pass. Check returns its problems, or none."""

    def check(self, item: MetricPlan) -> list[str]: ...


@dataclass
class MetricPlanApprovedGuardRule:
    limit: int

    def check(self, item: MetricPlan) -> list[str]:
        if item.approved and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while approved"]
        return []


@dataclass
class MetricPlanAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: MetricPlan) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricPlanCodePrefixRule:
    prefix: str

    def check(self, item: MetricPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricPlanLocaleLengthRule:
    max_length: int

    def check(self, item: MetricPlan) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricPlanCodeLengthRule:
    max_length: int

    def check(self, item: MetricPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricPlanValidator:
    """Runs every rule of a metric plan."""

    rules: list[MetricPlanRule]

    def validate(self, item: MetricPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_plan_validator() -> MetricPlanValidator:
    return MetricPlanValidator(
        rules=[MetricPlanApprovedGuardRule(limit=255), MetricPlanAttemptsRangeRule(min=16, max=80), MetricPlanCodePrefixRule(prefix="Q"), MetricPlanLocaleLengthRule(max_length=80), MetricPlanCodeLengthRule(max_length=86400)],
    )


class MetricPlanStore(Protocol):
    """Keeps metric plans by code."""

    def find(self, code: str) -> MetricPlan | None: ...

    def save(self, item: MetricPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricPlan]: ...


@dataclass
class MemoryMetricPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricPlan]
    order: list[str]

    def find(self, code: str) -> MetricPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricPlan) -> None:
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

    def list(self) -> list[MetricPlan]:
        out: list[MetricPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_plan_store() -> MetricPlanStore:
    return MemoryMetricPlanStore(items={}, order=[])


@dataclass
class CachedMetricPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricPlanStore
    entries: dict[str, MetricPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricPlan]:
        return self.inner.list()


def new_cached_metric_plan_store(inner: MemoryMetricPlanStore, ttl: int, clock: Clock) -> MetricPlanStore:
    return CachedMetricPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricPlanQuery:
    """Selects metric plans. Empty fields match all."""

    locale: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricPlan) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricPlan]) -> list[MetricPlan]:
        matched: list[MetricPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_plans(store: MetricPlanStore, query: MetricPlanQuery) -> list[MetricPlan]:
    return query.apply(store.list())


class MetricPlanAdjuster(Protocol):
    """One step of the metric plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricPlan, value: float) -> float: ...


@dataclass
class LocaleMetricPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: MetricPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumMetricPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingMetricPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MetricPlanEngine:
    """Runs the metric plan steps in order and keeps a trace of each."""

    steps: list[MetricPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MetricPlan) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_metric_plan_engine() -> MetricPlanEngine:
    return MetricPlanEngine(
        steps=[LocaleMetricPlanAdjuster(factors={"north": 1.3, "east": 0.98}), MinimumMetricPlanAdjuster(minimum=31.0), RoundingMetricPlanAdjuster(step=0.05)],
        trace=[],
        floor=4.0,
        ceiling=77748.4,
    )


@dataclass
class MetricPlanView:
    """How screens and exports show a metric plan."""

    code: str
    label: str
    column: str
    capacity_text: str
    drift: str
    approved: str
    bytes_scanned: str
    attempts_text: str
    locale: str
    summary: str
    region_text: str
    status_label: str


def to_metric_plan_view(item: MetricPlan) -> MetricPlanView:
    return MetricPlanView(
        code=item.code,
        label=item.label,
        column=item.column,
        capacity_text=str(item.capacity),
        drift=format(item.drift, ".2f"),
        approved=f"{item.approved}",
        bytes_scanned=str(item.bytes_scanned),
        attempts_text=str(item.attempts),
        locale=item.locale,
        summary=item.summary,
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_metric_plan_views(items: list[MetricPlan]) -> list[MetricPlanView]:
    views: list[MetricPlanView] = []
    for item in items:
        views.append(to_metric_plan_view(item))
    return views


def sum_metric_plan_view(view: MetricPlanView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_drift = float(view.drift)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_capacity) + parsed_drift + float(parsed_bytes_scanned)


@dataclass
class MetricPlanCoordinator:
    """Moves metric plans through their life cycle and keeps a journal of what it did."""

    store: MetricPlanStore
    validator: MetricPlanValidator
    clock: Clock
    journal: list[str]
    engine: MetricPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricPlanStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricPlanStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric plan {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_metric_plan_coordinator(store: MetricPlanStore, clock: Clock) -> MetricPlanCoordinator:
    return MetricPlanCoordinator(
        store=store,
        validator=default_metric_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_plan_engine(),
    )


def classify_metric_plan(score: float) -> str:
    """Names the band a metric plan score falls in."""
    if score < 9.9:
        return "minimal"
    if score < 34.7:
        return "ok"
    if score < 36.4:
        return "high"
    if score < 89.6:
        return "low"
    return "critical"


def merge_metric_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def metric_plan_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def metric_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
