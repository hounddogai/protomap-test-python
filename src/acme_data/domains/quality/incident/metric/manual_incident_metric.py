"""Manual incident metrics: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.schedule.incident_schedule import (
    IncidentSchedule,
    normalize_incident_schedule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualIncidentMetricStatus(StrEnum):
    """Where a manual incident metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualIncidentMetric:
    """A manual incident metric. Its code is unique within a tenant."""

    code: str
    title: str
    active: bool
    score: float
    timezone: str
    limit: int
    status: ManualIncidentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIncidentMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualIncidentMetricStatus) -> bool:
        match self.status:
            case ManualIncidentMetricStatus.OPEN:
                return next_ == ManualIncidentMetricStatus.ARCHIVED
            case ManualIncidentMetricStatus.IN_REVIEW:
                match next_:
                    case ManualIncidentMetricStatus.REOPENED:
                        return True
                return False
            case ManualIncidentMetricStatus.RESOLVED:
                return next_ == ManualIncidentMetricStatus.REOPENED
            case ManualIncidentMetricStatus.REOPENED:
                return next_ == ManualIncidentMetricStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualIncidentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual incident metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_total(self) -> float:
        return round(self.score * float(self.limit), 2)

    def copy(self) -> ManualIncidentMetric:
        return ManualIncidentMetric(
            code=self.code,
            title=self.title,
            active=self.active,
            score=self.score,
            timezone=self.timezone,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_incident_metric(code: str, title: str) -> ManualIncidentMetric:
    """Starts a manual incident metric in status open."""
    return ManualIncidentMetric(
        code=code,
        title=title,
        active=False,
        score=0.0,
        timezone="",
        limit=0,
        status=ManualIncidentMetricStatus.OPEN,
    )


class ManualIncidentMetricRule(Protocol):
    """A rule a manual incident metric must pass. Check returns its problems, or none."""

    def check(self, item: ManualIncidentMetric) -> list[str]: ...


@dataclass
class ManualIncidentMetricRequiredTimezoneRule:
    message: str

    def check(self, item: ManualIncidentMetric) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIncidentMetricTimezoneLengthRule:
    max_length: int

    def check(self, item: ManualIncidentMetric) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIncidentMetricLimitRangeRule:
    min: int
    max: int

    def check(self, item: ManualIncidentMetric) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ManualIncidentMetricValidator:
    """Runs every rule of a manual incident metric."""

    rules: list[ManualIncidentMetricRule]

    def validate(self, item: ManualIncidentMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualIncidentMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualIncidentMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_incident_metric_validator() -> ManualIncidentMetricValidator:
    return ManualIncidentMetricValidator(
        rules=[ManualIncidentMetricRequiredTimezoneRule(message="manual incident metric needs a value"), ManualIncidentMetricTimezoneLengthRule(max_length=255), ManualIncidentMetricLimitRangeRule(min=16, max=255)],
    )


class ManualIncidentMetricStore(Protocol):
    """Keeps manual incident metrics by code."""

    def find(self, code: str) -> ManualIncidentMetric | None: ...

    def save(self, item: ManualIncidentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualIncidentMetric]: ...


@dataclass
class MemoryManualIncidentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualIncidentMetric]
    order: list[str]

    def find(self, code: str) -> ManualIncidentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualIncidentMetric) -> None:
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

    def list(self) -> list[ManualIncidentMetric]:
        out: list[ManualIncidentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_incident_metric_store() -> ManualIncidentMetricStore:
    return MemoryManualIncidentMetricStore(items={}, order=[])


@dataclass
class CachedManualIncidentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualIncidentMetricStore
    entries: dict[str, ManualIncidentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualIncidentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualIncidentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualIncidentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualIncidentMetric]:
        return self.inner.list()


def new_cached_manual_incident_metric_store(
    inner: MemoryManualIncidentMetricStore,
    ttl: int,
    clock: Clock,
) -> ManualIncidentMetricStore:
    return CachedManualIncidentMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualIncidentMetricQuery:
    """Selects manual incident metrics. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualIncidentMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualIncidentMetric]) -> list[ManualIncidentMetric]:
        matched: list[ManualIncidentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_incident_metrics(
    store: ManualIncidentMetricStore,
    query: ManualIncidentMetricQuery,
) -> list[ManualIncidentMetric]:
    return query.apply(store.list())


class ManualIncidentMetricStep(Protocol):
    """One step of the manual incident metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualIncidentMetric, value: float) -> float: ...


@dataclass
class CapManualIncidentMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualIncidentMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualIncidentMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualIncidentMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleManualIncidentMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualIncidentMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualIncidentMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualIncidentMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualIncidentMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualIncidentMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualIncidentMetricEngine:
    """Runs the manual incident metric steps in order and keeps a trace of each."""

    steps: list[ManualIncidentMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualIncidentMetric) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ManualIncidentMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_incident_metric_engine() -> ManualIncidentMetricEngine:
    return ManualIncidentMetricEngine(
        steps=[CapManualIncidentMetricAdjuster(cap=13002.0), PercentManualIncidentMetricAdjuster(percent=-9.7), TitleManualIncidentMetricAdjuster(factors={"retail": 1.26, "west": 1.36}), RoundingManualIncidentMetricAdjuster(step=0.25), TieredManualIncidentMetricAdjuster(bounds=[1493.0, 6960.0, 7944.0, 8518.0], rates=[0.92, 0.88, 0.98, 0.94])],
        trace=[],
        floor=2.4,
        ceiling=29662.8,
    )


@dataclass
class ManualIncidentMetricView:
    """How screens and exports show a manual incident metric."""

    code: str
    title: str
    active_text: str
    score: str
    timezone_text: str
    limit: str
    status_label: str


def to_manual_incident_metric_view(item: ManualIncidentMetric) -> ManualIncidentMetricView:
    return ManualIncidentMetricView(
        code=item.code,
        title=truncate(item.title, 120),
        active_text=f"{item.active}",
        score=format(item.score, ".2f"),
        timezone_text=item.timezone,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_manual_incident_metric_views(items: list[ManualIncidentMetric]) -> list[ManualIncidentMetricView]:
    views: list[ManualIncidentMetricView] = []
    for item in items:
        views.append(to_manual_incident_metric_view(item))
    return views


def sum_manual_incident_metric_view(view: ManualIncidentMetricView) -> float:
    parsed_score = float(view.score)
    parsed_limit = int(view.limit)
    return parsed_score + float(parsed_limit)


@dataclass
class ManualIncidentMetricCoordinator:
    """Moves manual incident metrics through their life cycle and keeps a journal of what it did."""

    store: ManualIncidentMetricStore
    validator: ManualIncidentMetricValidator
    clock: Clock
    journal: list[str]
    engine: ManualIncidentMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual incident metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualIncidentMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual incident metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualIncidentMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual incident metric {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_manual_incident_metric_coordinator(
    store: ManualIncidentMetricStore,
    clock: Clock,
) -> ManualIncidentMetricCoordinator:
    return ManualIncidentMetricCoordinator(
        store=store,
        validator=default_manual_incident_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_incident_metric_engine(),
    )


def manual_incident_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_manual_incident_metric(score: float) -> str:
    """Names the band a manual incident metric score falls in."""
    if score < 29.0:
        return "low"
    if score < 39.6:
        return "critical"
    if score < 60.2:
        return "ok"
    return "minimal"


def normalize_manual_incident_metric_code(code: str) -> str:
    """Puts a manual incident metric code in its canonical MIM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MIM-"):
        return clean
    return f"MIM-{clean.replace(' ', '-')}"


def probe_manual_incident_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-incident-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_incident_schedules_for_metric(items: list[IncidentSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_manual_incident_metrics_from_schedule(items: list[IncidentSchedule]) -> list[ManualIncidentMetric]:
    out: list[ManualIncidentMetric] = []
    for item in items:
        derived = new_manual_incident_metric(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def rank_manual_incident_metric(item: ManualIncidentMetric) -> str:
    return normalize_incident_schedule_code(item.code)
