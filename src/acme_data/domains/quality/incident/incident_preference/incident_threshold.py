"""Incident thresholds: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentThresholdStatus(StrEnum):
    """Where a incident threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IncidentThreshold:
    """The record of a incident threshold and its current status."""

    code: str
    label: str
    job_id: str
    category: str
    region: str
    revision: int
    approved: bool
    status: IncidentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IncidentThresholdStatus) -> bool:
        match self.status:
            case IncidentThresholdStatus.DRAFT:
                match next_:
                    case IncidentThresholdStatus.PENDING:
                        return True
                return False
            case IncidentThresholdStatus.PENDING:
                match next_:
                    case IncidentThresholdStatus.ACTIVE | IncidentThresholdStatus.CLOSED:
                        return True
                return False
            case IncidentThresholdStatus.ACTIVE:
                return next_ == IncidentThresholdStatus.CLOSED
            case IncidentThresholdStatus.SUSPENDED:
                match next_:
                    case IncidentThresholdStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> IncidentThreshold:
        return IncidentThreshold(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            category=self.category,
            region=self.region,
            revision=self.revision,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_incident_threshold(code: str, label: str) -> IncidentThreshold:
    """Starts a incident threshold in status draft."""
    return IncidentThreshold(
        code=code,
        label=label,
        job_id="",
        category="",
        region="",
        revision=0,
        approved=False,
        status=IncidentThresholdStatus.DRAFT,
    )


class IncidentThresholdStore(Protocol):
    """Keeps incident thresholds by code."""

    def find(self, code: str) -> IncidentThreshold | None: ...

    def save(self, item: IncidentThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentThreshold]: ...


@dataclass
class MemoryIncidentThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentThreshold]
    order: list[str]

    def find(self, code: str) -> IncidentThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentThreshold) -> None:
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

    def list(self) -> list[IncidentThreshold]:
        out: list[IncidentThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_threshold_store() -> IncidentThresholdStore:
    return MemoryIncidentThresholdStore(items={}, order=[])


@dataclass
class CachedIncidentThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentThresholdStore
    entries: dict[str, IncidentThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentThreshold]:
        return self.inner.list()


def new_cached_incident_threshold_store(
    inner: MemoryIncidentThresholdStore,
    ttl: int,
    clock: Clock,
) -> IncidentThresholdStore:
    return CachedIncidentThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentThresholdQuery:
    """Selects incident thresholds. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentThreshold]) -> list[IncidentThreshold]:
        matched: list[IncidentThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_thresholds(
    store: IncidentThresholdStore,
    query: IncidentThresholdQuery,
) -> list[IncidentThreshold]:
    return query.apply(store.list())


class IncidentThresholdFactor(Protocol):
    """One step of the incident threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentThreshold, value: float) -> float: ...


@dataclass
class IncidentThresholdRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: IncidentThreshold, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentIncidentThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIncidentThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumIncidentThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedIncidentThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingIncidentThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class IncidentThresholdEngine:
    """Runs the incident threshold steps in order and keeps a trace of each."""

    steps: list[IncidentThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IncidentThreshold) -> float:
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

    def evaluate_all(self, items: list[IncidentThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_incident_threshold_engine(flags: Registry) -> IncidentThresholdEngine:
    return IncidentThresholdEngine(
        steps=[IncidentThresholdRevisionOffsetAdjuster(weight=1.53), PercentIncidentThresholdAdjuster(percent=-23.6), TieredIncidentThresholdAdjuster(bounds=[1824.0, 9798.0], rates=[0.94, 0.94]), MinimumIncidentThresholdAdjuster(minimum=44.2), FlaggedIncidentThresholdAdjuster(flags=flags, flag="incident-threshold-adaptive", percent=4.3), RoundingIncidentThresholdAdjuster(step=0.25)],
        trace=[],
        floor=1.6,
        ceiling=10673.2,
    )


@dataclass
class IncidentThresholdView:
    """How screens and exports show a incident threshold."""

    code: str
    label: str
    job_id_text: str
    category_text: str
    region: str
    revision: str
    approved: str
    status_label: str


def to_incident_threshold_view(item: IncidentThreshold) -> IncidentThresholdView:
    return IncidentThresholdView(
        code=item.code,
        label=item.label,
        job_id_text=item.job_id,
        category_text=item.category,
        region=truncate(item.region, 64),
        revision=str(item.revision),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_incident_threshold_views(items: list[IncidentThreshold]) -> list[IncidentThresholdView]:
    views: list[IncidentThresholdView] = []
    for item in items:
        views.append(to_incident_threshold_view(item))
    return views


def sum_incident_threshold_view(view: IncidentThresholdView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


@dataclass
class IncidentThresholdReport:
    """Totals of incident thresholds by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_incident_threshold_report(
    title: str,
    items: list[IncidentThreshold],
    clock: Clock,
) -> IncidentThresholdReport:
    groups: dict[str, list[IncidentThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return IncidentThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_incident_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_incident_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
