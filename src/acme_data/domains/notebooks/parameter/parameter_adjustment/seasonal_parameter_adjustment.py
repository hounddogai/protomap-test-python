"""Seasonal parameter adjustments: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.summary.scheduled_schedule_milestone import (
    normalize_scheduled_schedule_milestone_code,
)
from acme_data.domains.notebooks.schedule.summary.tiered_schedule_summary import TieredScheduleSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalParameterAdjustmentStatus(StrEnum):
    """Where a seasonal parameter adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalParameterAdjustment:
    """A seasonal parameter adjustment as the parameter team keeps it."""

    code: str
    title: str
    duration_minutes: int
    expires_at: int
    capacity: int
    tags: list[str]
    margin: float
    status: SeasonalParameterAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalParameterAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalParameterAdjustmentStatus) -> bool:
        match self.status:
            case SeasonalParameterAdjustmentStatus.REQUESTED:
                match next_:
                    case SeasonalParameterAdjustmentStatus.GRANTED | SeasonalParameterAdjustmentStatus.REVOKED:
                        return True
                return False
            case SeasonalParameterAdjustmentStatus.GRANTED:
                match next_:
                    case SeasonalParameterAdjustmentStatus.REVOKED | SeasonalParameterAdjustmentStatus.EXPIRED:
                        return True
                return False
            case SeasonalParameterAdjustmentStatus.REVOKED:
                return next_ == SeasonalParameterAdjustmentStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalParameterAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal parameter adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.capacity) + float(self.expires_at), 2)

    def copy(self) -> SeasonalParameterAdjustment:
        return SeasonalParameterAdjustment(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            expires_at=self.expires_at,
            capacity=self.capacity,
            tags=self.tags,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_parameter_adjustment(code: str, title: str) -> SeasonalParameterAdjustment:
    """Starts a seasonal parameter adjustment in status requested."""
    return SeasonalParameterAdjustment(
        code=code,
        title=title,
        duration_minutes=0,
        expires_at=0,
        capacity=0,
        tags=[],
        margin=0.0,
        status=SeasonalParameterAdjustmentStatus.REQUESTED,
    )


class SeasonalParameterAdjustmentRule(Protocol):
    """A rule a seasonal parameter adjustment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalParameterAdjustment) -> list[str]: ...


@dataclass
class SeasonalParameterAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: SeasonalParameterAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalParameterAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalParameterAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalParameterAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalParameterAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalParameterAdjustmentValidator:
    """Runs every rule of a seasonal parameter adjustment."""

    rules: list[SeasonalParameterAdjustmentRule]

    def validate(self, item: SeasonalParameterAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalParameterAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalParameterAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_parameter_adjustment_validator() -> SeasonalParameterAdjustmentValidator:
    return SeasonalParameterAdjustmentValidator(
        rules=[SeasonalParameterAdjustmentRequiredTitleRule(message="seasonal parameter adjustment needs this field"), SeasonalParameterAdjustmentCodePrefixRule(prefix="REF"), SeasonalParameterAdjustmentCodeLengthRule(max_length=64)],
    )


class SeasonalParameterAdjustmentStore(Protocol):
    """Keeps seasonal parameter adjustments by code."""

    def find(self, code: str) -> SeasonalParameterAdjustment | None: ...

    def save(self, item: SeasonalParameterAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalParameterAdjustment]: ...


@dataclass
class MemorySeasonalParameterAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalParameterAdjustment]
    order: list[str]

    def find(self, code: str) -> SeasonalParameterAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalParameterAdjustment) -> None:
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

    def list(self) -> list[SeasonalParameterAdjustment]:
        out: list[SeasonalParameterAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_parameter_adjustment_store() -> SeasonalParameterAdjustmentStore:
    return MemorySeasonalParameterAdjustmentStore(items={}, order=[])


@dataclass
class CachedSeasonalParameterAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalParameterAdjustmentStore
    entries: dict[str, SeasonalParameterAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalParameterAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalParameterAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalParameterAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalParameterAdjustment]:
        return self.inner.list()


def new_cached_seasonal_parameter_adjustment_store(
    inner: MemorySeasonalParameterAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> SeasonalParameterAdjustmentStore:
    return CachedSeasonalParameterAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalParameterAdjustmentQuery:
    """Selects seasonal parameter adjustments. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalParameterAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalParameterAdjustment]) -> list[SeasonalParameterAdjustment]:
        matched: list[SeasonalParameterAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_parameter_adjustments(
    store: SeasonalParameterAdjustmentStore,
    query: SeasonalParameterAdjustmentQuery,
) -> list[SeasonalParameterAdjustment]:
    return query.apply(store.list())


class SeasonalParameterAdjustmentFactor(Protocol):
    """One step of the seasonal parameter adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalParameterAdjustment, value: float) -> float: ...


@dataclass
class TieredSeasonalParameterAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalParameterAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalParameterAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalParameterAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalParameterAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalParameterAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalParameterAdjustmentMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: SeasonalParameterAdjustment, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CapSeasonalParameterAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalParameterAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalParameterAdjustmentEngine:
    """Runs the seasonal parameter adjustment steps in order and keeps a trace of each."""

    steps: list[SeasonalParameterAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalParameterAdjustment) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalParameterAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_parameter_adjustment_engine() -> SeasonalParameterAdjustmentEngine:
    return SeasonalParameterAdjustmentEngine(
        steps=[TieredSeasonalParameterAdjustmentAdjuster(bounds=[2970.0, 6645.0, 9212.0, 9900.0], rates=[1.03, 1.05, 1.01, 1.04]), RoundingSeasonalParameterAdjustmentAdjuster(step=5.0), PercentSeasonalParameterAdjustmentAdjuster(percent=-14.5), SeasonalParameterAdjustmentMarginOffsetAdjuster(weight=0.61), CapSeasonalParameterAdjustmentAdjuster(cap=30780.0)],
        trace=[],
        floor=0.8,
        ceiling=6501.8,
    )


@dataclass
class SeasonalParameterAdjustmentView:
    """How screens and exports show a seasonal parameter adjustment."""

    code: str
    title: str
    duration_minutes: str
    expires_at: str
    capacity_text: str
    margin: str
    status_label: str


def to_seasonal_parameter_adjustment_view(item: SeasonalParameterAdjustment) -> SeasonalParameterAdjustmentView:
    return SeasonalParameterAdjustmentView(
        code=truncate(item.code, 80),
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        expires_at=str(item.expires_at),
        capacity_text=str(item.capacity),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_parameter_adjustment_views(
    items: list[SeasonalParameterAdjustment],
) -> list[SeasonalParameterAdjustmentView]:
    views: list[SeasonalParameterAdjustmentView] = []
    for item in items:
        views.append(to_seasonal_parameter_adjustment_view(item))
    return views


def sum_seasonal_parameter_adjustment_view(view: SeasonalParameterAdjustmentView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_expires_at = int(view.expires_at)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_duration_minutes) + float(parsed_expires_at) + float(parsed_capacity)


@dataclass
class SeasonalParameterAdjustmentReport:
    """Totals of seasonal parameter adjustments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_seasonal_parameter_adjustment_report(
    title: str,
    items: list[SeasonalParameterAdjustment],
    clock: Clock,
) -> SeasonalParameterAdjustmentReport:
    groups: dict[str, list[SeasonalParameterAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalParameterAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return SeasonalParameterAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_seasonal_parameter_adjustment(score: float) -> str:
    """Names the band a seasonal parameter adjustment score falls in."""
    if score < 36.8:
        return "low"
    if score < 69.0:
        return "high"
    if score < 91.6:
        return "critical"
    return "watch"


def probe_seasonal_parameter_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-parameter-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_parameter_adjustment_code(code: str) -> str:
    """Puts a seasonal parameter adjustment code in its canonical SPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPA-"):
        return clean
    return f"SPA-{clean.replace(' ', '-')}"


def seasonal_parameter_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_schedule_summaries_for_adjustment(items: list[TieredScheduleSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_seasonal_parameter_adjustments_from_summary(
    items: list[TieredScheduleSummary],
) -> list[SeasonalParameterAdjustment]:
    out: list[SeasonalParameterAdjustment] = []
    for item in items:
        derived = new_seasonal_parameter_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_seasonal_parameter_adjustment(item: SeasonalParameterAdjustment) -> str:
    return normalize_scheduled_schedule_milestone_code(item.code)
