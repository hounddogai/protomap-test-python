"""Pending incident estimates: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_forecast.global_check_run_checkpoint import (
    normalize_global_check_run_checkpoint_code,
)
from acme_data.domains.quality.check_run.run_forecast.pending_check_run_forecast import PendingCheckRunForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingIncidentEstimateStatus(StrEnum):
    """Where a pending incident estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingIncidentEstimate:
    """One pending incident estimate, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    priority: int
    expires_at: int
    retries: int
    version: int
    reviewer: str
    status: PendingIncidentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIncidentEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingIncidentEstimateStatus) -> bool:
        match self.status:
            case PendingIncidentEstimateStatus.PLANNED:
                return next_ == PendingIncidentEstimateStatus.COMPLETED
            case PendingIncidentEstimateStatus.SCHEDULED:
                match next_:
                    case PendingIncidentEstimateStatus.IN_PROGRESS | PendingIncidentEstimateStatus.CANCELLED:
                        return True
                return False
            case PendingIncidentEstimateStatus.IN_PROGRESS:
                return next_ == PendingIncidentEstimateStatus.COMPLETED or next_ == PendingIncidentEstimateStatus.CANCELLED
            case PendingIncidentEstimateStatus.COMPLETED:
                match next_:
                    case PendingIncidentEstimateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingIncidentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending incident estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(float(self.priority) + float(self.expires_at), 2)

    def copy(self) -> PendingIncidentEstimate:
        return PendingIncidentEstimate(
            code=self.code,
            name=self.name,
            channel=self.channel,
            priority=self.priority,
            expires_at=self.expires_at,
            retries=self.retries,
            version=self.version,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_incident_estimate(code: str, name: str) -> PendingIncidentEstimate:
    """Starts a pending incident estimate in status planned."""
    return PendingIncidentEstimate(
        code=code,
        name=name,
        channel="",
        priority=0,
        expires_at=0,
        retries=0,
        version=0,
        reviewer="",
        status=PendingIncidentEstimateStatus.PLANNED,
    )


class PendingIncidentEstimateRule(Protocol):
    """A rule a pending incident estimate must pass. Check returns its problems, or none."""

    def check(self, item: PendingIncidentEstimate) -> list[str]: ...


@dataclass
class PendingIncidentEstimateChannelLengthRule:
    max_length: int

    def check(self, item: PendingIncidentEstimate) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingIncidentEstimateRequiredCodeRule:
    message: str

    def check(self, item: PendingIncidentEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentEstimateCodePrefixRule:
    prefix: str

    def check(self, item: PendingIncidentEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingIncidentEstimateValidator:
    """Runs every rule of a pending incident estimate."""

    rules: list[PendingIncidentEstimateRule]

    def validate(self, item: PendingIncidentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingIncidentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingIncidentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_incident_estimate_validator() -> PendingIncidentEstimateValidator:
    return PendingIncidentEstimateValidator(
        rules=[PendingIncidentEstimateChannelLengthRule(max_length=1000), PendingIncidentEstimateRequiredCodeRule(message="pending incident estimate needs this field"), PendingIncidentEstimateCodePrefixRule(prefix="Q")],
    )


class PendingIncidentEstimateStore(Protocol):
    """Keeps pending incident estimates by code."""

    def find(self, code: str) -> PendingIncidentEstimate | None: ...

    def save(self, item: PendingIncidentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingIncidentEstimate]: ...


@dataclass
class MemoryPendingIncidentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingIncidentEstimate]
    order: list[str]

    def find(self, code: str) -> PendingIncidentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingIncidentEstimate) -> None:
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

    def list(self) -> list[PendingIncidentEstimate]:
        out: list[PendingIncidentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_incident_estimate_store() -> PendingIncidentEstimateStore:
    return MemoryPendingIncidentEstimateStore(items={}, order=[])


@dataclass
class CachedPendingIncidentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingIncidentEstimateStore
    entries: dict[str, PendingIncidentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingIncidentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingIncidentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingIncidentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingIncidentEstimate]:
        return self.inner.list()


def new_cached_pending_incident_estimate_store(
    inner: MemoryPendingIncidentEstimateStore,
    ttl: int,
    clock: Clock,
) -> PendingIncidentEstimateStore:
    return CachedPendingIncidentEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingIncidentEstimateQuery:
    """Selects pending incident estimates. Empty fields match all."""

    channel: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingIncidentEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingIncidentEstimate]) -> list[PendingIncidentEstimate]:
        matched: list[PendingIncidentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_incident_estimates(
    store: PendingIncidentEstimateStore,
    query: PendingIncidentEstimateQuery,
) -> list[PendingIncidentEstimate]:
    return query.apply(store.list())


class PendingIncidentEstimateStep(Protocol):
    """One step of the pending incident estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingIncidentEstimate, value: float) -> float: ...


@dataclass
class PercentPendingIncidentEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingIncidentEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingIncidentEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingIncidentEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingIncidentEstimateRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: PendingIncidentEstimate, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredPendingIncidentEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingIncidentEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingIncidentEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingIncidentEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingIncidentEstimateEngine:
    """Runs the pending incident estimate steps in order and keeps a trace of each."""

    steps: list[PendingIncidentEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingIncidentEstimate) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingIncidentEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_incident_estimate_engine() -> PendingIncidentEstimateEngine:
    return PendingIncidentEstimateEngine(
        steps=[PercentPendingIncidentEstimateAdjuster(percent=-20.4), CapPendingIncidentEstimateAdjuster(cap=29487.0), PendingIncidentEstimateRetriesOffsetAdjuster(weight=1.52), TieredPendingIncidentEstimateAdjuster(bounds=[241.0, 2098.0, 4451.0, 7156.0], rates=[1.2, 0.92, 1.1, 0.93]), MinimumPendingIncidentEstimateAdjuster(minimum=31.8)],
        trace=[],
        floor=3.2,
        ceiling=5625.6,
    )


@dataclass
class PendingIncidentEstimateView:
    """How screens and exports show a pending incident estimate."""

    code: str
    name: str
    channel: str
    priority: str
    expires_at_text: str
    retries: str
    version_text: str
    reviewer: str
    status_label: str


def to_pending_incident_estimate_view(item: PendingIncidentEstimate) -> PendingIncidentEstimateView:
    return PendingIncidentEstimateView(
        code=truncate(item.code, 40),
        name=item.name,
        channel=item.channel,
        priority=str(item.priority),
        expires_at_text=str(item.expires_at),
        retries=str(item.retries),
        version_text=str(item.version),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_pending_incident_estimate_views(items: list[PendingIncidentEstimate]) -> list[PendingIncidentEstimateView]:
    views: list[PendingIncidentEstimateView] = []
    for item in items:
        views.append(to_pending_incident_estimate_view(item))
    return views


def sum_pending_incident_estimate_view(view: PendingIncidentEstimateView) -> float:
    parsed_priority = int(view.priority)
    parsed_expires_at = int(view.expires_at_text)
    parsed_retries = int(view.retries)
    return float(parsed_priority) + float(parsed_expires_at) + float(parsed_retries)


@dataclass
class PendingIncidentEstimateReport:
    """Totals of pending incident estimates by channel."""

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


def build_pending_incident_estimate_report(
    title: str,
    items: list[PendingIncidentEstimate],
    clock: Clock,
) -> PendingIncidentEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingIncidentEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_incident_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-incident-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_incident_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_pending_incident_estimate_code(code: str) -> str:
    """Puts a pending incident estimate code in its canonical PIE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PIE-"):
        return clean
    return f"PIE-{clean.replace(' ', '-')}"


def classify_pending_incident_estimate(score: float) -> str:
    """Names the band a pending incident estimate score falls in."""
    if score < 47.8:
        return "watch"
    if score < 66.7:
        return "medium"
    if score < 82.9:
        return "low"
    return "critical"


def summarize_pending_check_run_forecasts_for_estimate(items: list[PendingCheckRunForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_pending_incident_estimates_from_forecast(
    items: list[PendingCheckRunForecast],
) -> list[PendingIncidentEstimate]:
    out: list[PendingIncidentEstimate] = []
    for item in items:
        derived = new_pending_incident_estimate(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_pending_incident_estimate(item: PendingIncidentEstimate) -> str:
    return normalize_global_check_run_checkpoint_code(item.code)
