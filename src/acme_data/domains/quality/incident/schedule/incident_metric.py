"""Incident metrics: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentMetricStatus(StrEnum):
    """Where a incident metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class IncidentMetric:
    """A incident metric as the incident team keeps it."""

    code: str
    title: str
    revision: int
    sequence: int
    timezone: str
    column: str
    label: str
    segment: str
    expires_at: int
    minimum: float
    status: IncidentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: IncidentMetricStatus) -> bool:
        match self.status:
            case IncidentMetricStatus.PLANNED:
                match next_:
                    case IncidentMetricStatus.SCHEDULED:
                        return True
                return False
            case IncidentMetricStatus.SCHEDULED:
                return next_ == IncidentMetricStatus.COMPLETED or next_ == IncidentMetricStatus.CANCELLED
            case IncidentMetricStatus.IN_PROGRESS:
                return next_ == IncidentMetricStatus.COMPLETED
            case IncidentMetricStatus.COMPLETED:
                match next_:
                    case IncidentMetricStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'incident metric'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.revision) + float(self.expires_at), 2)

    def copy(self) -> IncidentMetric:
        return IncidentMetric(
            code=self.code,
            title=self.title,
            revision=self.revision,
            sequence=self.sequence,
            timezone=self.timezone,
            column=self.column,
            label=self.label,
            segment=self.segment,
            expires_at=self.expires_at,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_incident_metric(code: str, title: str) -> IncidentMetric:
    """Starts a incident metric in status planned."""
    return IncidentMetric(
        code=code,
        title=title,
        revision=0,
        sequence=0,
        timezone="",
        column="",
        label="",
        segment="",
        expires_at=0,
        minimum=0.0,
        status=IncidentMetricStatus.PLANNED,
    )


class IncidentMetricRule(Protocol):
    """A rule a incident metric must pass. Check returns its problems, or none."""

    def check(self, item: IncidentMetric) -> list[str]: ...


@dataclass
class IncidentMetricColumnLengthRule:
    max_length: int

    def check(self, item: IncidentMetric) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentMetricTimezoneLengthRule:
    max_length: int

    def check(self, item: IncidentMetric) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentMetricRequiredCodeRule:
    message: str

    def check(self, item: IncidentMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentMetricRevisionRangeRule:
    min: int
    max: int

    def check(self, item: IncidentMetric) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class IncidentMetricRequiredTitleRule:
    message: str

    def check(self, item: IncidentMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentMetricAllowedTitleRule:
    allowed: list[str]

    def check(self, item: IncidentMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class IncidentMetricValidator:
    """Runs every rule of a incident metric."""

    rules: list[IncidentMetricRule]

    def validate(self, item: IncidentMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_metric_validator() -> IncidentMetricValidator:
    return IncidentMetricValidator(
        rules=[IncidentMetricColumnLengthRule(max_length=86400), IncidentMetricTimezoneLengthRule(max_length=3600), IncidentMetricRequiredCodeRule(message="incident metric needs an entry"), IncidentMetricRevisionRangeRule(min=32, max=80), IncidentMetricRequiredTitleRule(message="incident metric needs an entry"), IncidentMetricAllowedTitleRule(allowed=["scheduled"])],
    )


class IncidentMetricStore(Protocol):
    """Keeps incident metrics by code."""

    def find(self, code: str) -> IncidentMetric | None: ...

    def save(self, item: IncidentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentMetric]: ...


@dataclass
class MemoryIncidentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentMetric]
    order: list[str]

    def find(self, code: str) -> IncidentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentMetric) -> None:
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

    def list(self) -> list[IncidentMetric]:
        out: list[IncidentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_metric_store() -> IncidentMetricStore:
    return MemoryIncidentMetricStore(items={}, order=[])


@dataclass
class CachedIncidentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentMetricStore
    entries: dict[str, IncidentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentMetric]:
        return self.inner.list()


def new_cached_incident_metric_store(
    inner: MemoryIncidentMetricStore,
    ttl: int,
    clock: Clock,
) -> IncidentMetricStore:
    return CachedIncidentMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentMetricQuery:
    """Selects incident metrics. Empty fields match all."""

    segment: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentMetric) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentMetric]) -> list[IncidentMetric]:
        matched: list[IncidentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_metrics(store: IncidentMetricStore, query: IncidentMetricQuery) -> list[IncidentMetric]:
    return query.apply(store.list())


class IncidentMetricAdjuster(Protocol):
    """One step of the incident metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentMetric, value: float) -> float: ...


@dataclass
class SegmentIncidentMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: IncidentMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumIncidentMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapIncidentMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredIncidentMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IncidentMetricEngine:
    """Runs the incident metric steps in order and keeps a trace of each."""

    steps: list[IncidentMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentMetric) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_metric_engine() -> IncidentMetricEngine:
    return IncidentMetricEngine(
        steps=[SegmentIncidentMetricAdjuster(factors={"central": 1.36, "east": 1.03, "west": 1.38}), MinimumIncidentMetricAdjuster(minimum=21.6), CapIncidentMetricAdjuster(cap=26018.0), TieredIncidentMetricAdjuster(bounds=[1818.0, 4931.0, 6716.0], rates=[1.1, 1.05, 0.98])],
        trace=[],
        floor=3.7,
        ceiling=63904.6,
    )


@dataclass
class IncidentMetricView:
    """How screens and exports show a incident metric."""

    code: str
    title_text: str
    revision_text: str
    sequence: str
    timezone: str
    column_text: str
    label: str
    segment: str
    expires_at: str
    minimum_text: str
    status_label: str


def to_incident_metric_view(item: IncidentMetric) -> IncidentMetricView:
    return IncidentMetricView(
        code=item.code,
        title_text=item.title,
        revision_text=str(item.revision),
        sequence=str(item.sequence),
        timezone=item.timezone,
        column_text=item.column,
        label=truncate(item.label, 64),
        segment=item.segment,
        expires_at=str(item.expires_at),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_incident_metric_views(items: list[IncidentMetric]) -> list[IncidentMetricView]:
    views: list[IncidentMetricView] = []
    for item in items:
        views.append(to_incident_metric_view(item))
    return views


def sum_incident_metric_view(view: IncidentMetricView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_sequence = int(view.sequence)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_revision) + float(parsed_sequence) + float(parsed_expires_at)


@dataclass
class IncidentMetricReport:
    """Totals of incident metrics by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_incident_metric_report(title: str, items: list[IncidentMetric], clock: Clock) -> IncidentMetricReport:
    groups: dict[str, list[IncidentMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return IncidentMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentMetricManager:
    """Moves incident metrics through their life cycle and keeps a journal of what it did."""

    store: IncidentMetricStore
    validator: IncidentMetricValidator
    clock: Clock
    journal: list[str]
    engine: IncidentMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentMetricStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentMetricStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident metric {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_incident_metric_manager(store: IncidentMetricStore, clock: Clock) -> IncidentMetricManager:
    return IncidentMetricManager(
        store=store,
        validator=default_incident_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_metric_engine(),
    )


def merge_incident_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def incident_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77132.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77132.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_incident_metric_code(code: str) -> str:
    """Puts a incident metric code in its canonical IM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IM-"):
        return clean
    return f"IM-{clean.replace(' ', '-')}"
