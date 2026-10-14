"""Weighted quarantine segments: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.schedule.fallback_rule_set_forecast import FallbackRuleSetForecast
from acme_data.domains.quality.rule_set.schedule.legacy_rule_set_audit import legacy_rule_set_audit_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedQuarantineSegmentStatus(StrEnum):
    """Where a weighted quarantine segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedQuarantineSegment:
    """A weighted quarantine segment. Its code is unique within a tenant."""

    code: str
    name: str
    drift: float
    category: str
    floor_value: float
    starts_at: int
    status: WeightedQuarantineSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQuarantineSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedQuarantineSegmentStatus) -> bool:
        match self.status:
            case WeightedQuarantineSegmentStatus.REQUESTED:
                match next_:
                    case WeightedQuarantineSegmentStatus.GRANTED | WeightedQuarantineSegmentStatus.EXPIRED:
                        return True
                return False
            case WeightedQuarantineSegmentStatus.GRANTED:
                match next_:
                    case WeightedQuarantineSegmentStatus.REVOKED:
                        return True
                return False
            case WeightedQuarantineSegmentStatus.REVOKED:
                return next_ == WeightedQuarantineSegmentStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedQuarantineSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted quarantine segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(float(self.starts_at) * self.drift, 2)

    def copy(self) -> WeightedQuarantineSegment:
        return WeightedQuarantineSegment(
            code=self.code,
            name=self.name,
            drift=self.drift,
            category=self.category,
            floor_value=self.floor_value,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_quarantine_segment(code: str, name: str) -> WeightedQuarantineSegment:
    """Starts a weighted quarantine segment in status requested."""
    return WeightedQuarantineSegment(
        code=code,
        name=name,
        drift=0.0,
        category="",
        floor_value=0.0,
        starts_at=0,
        status=WeightedQuarantineSegmentStatus.REQUESTED,
    )


class WeightedQuarantineSegmentRule(Protocol):
    """A rule a weighted quarantine segment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedQuarantineSegment) -> list[str]: ...


@dataclass
class WeightedQuarantineSegmentRequiredNameRule:
    message: str

    def check(self, item: WeightedQuarantineSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQuarantineSegmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: WeightedQuarantineSegment) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQuarantineSegmentCategoryLengthRule:
    max_length: int

    def check(self, item: WeightedQuarantineSegment) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQuarantineSegmentStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedQuarantineSegment) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQuarantineSegmentDriftRangeRule:
    min: float
    max: float

    def check(self, item: WeightedQuarantineSegment) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQuarantineSegmentValidator:
    """Runs every rule of a weighted quarantine segment."""

    rules: list[WeightedQuarantineSegmentRule]

    def validate(self, item: WeightedQuarantineSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedQuarantineSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedQuarantineSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_quarantine_segment_validator() -> WeightedQuarantineSegmentValidator:
    return WeightedQuarantineSegmentValidator(
        rules=[WeightedQuarantineSegmentRequiredNameRule(message="weighted quarantine segment needs a value"), WeightedQuarantineSegmentFloorValueRangeRule(min=9.8, max=3604.5), WeightedQuarantineSegmentCategoryLengthRule(max_length=1000), WeightedQuarantineSegmentStartsAtRangeRule(min=32, max=3600), WeightedQuarantineSegmentDriftRangeRule(min=4.1, max=1860.4)],
    )


class WeightedQuarantineSegmentStore(Protocol):
    """Keeps weighted quarantine segments by code."""

    def find(self, code: str) -> WeightedQuarantineSegment | None: ...

    def save(self, item: WeightedQuarantineSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedQuarantineSegment]: ...


@dataclass
class MemoryWeightedQuarantineSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedQuarantineSegment]
    order: list[str]

    def find(self, code: str) -> WeightedQuarantineSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedQuarantineSegment) -> None:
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

    def list(self) -> list[WeightedQuarantineSegment]:
        out: list[WeightedQuarantineSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_quarantine_segment_store() -> WeightedQuarantineSegmentStore:
    return MemoryWeightedQuarantineSegmentStore(items={}, order=[])


@dataclass
class CachedWeightedQuarantineSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedQuarantineSegmentStore
    entries: dict[str, WeightedQuarantineSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedQuarantineSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedQuarantineSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedQuarantineSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedQuarantineSegment]:
        return self.inner.list()


def new_cached_weighted_quarantine_segment_store(
    inner: MemoryWeightedQuarantineSegmentStore,
    ttl: int,
    clock: Clock,
) -> WeightedQuarantineSegmentStore:
    return CachedWeightedQuarantineSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedQuarantineSegmentQuery:
    """Selects weighted quarantine segments. Empty fields match all."""

    category: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedQuarantineSegment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedQuarantineSegment]) -> list[WeightedQuarantineSegment]:
        matched: list[WeightedQuarantineSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_quarantine_segments(
    store: WeightedQuarantineSegmentStore,
    query: WeightedQuarantineSegmentQuery,
) -> list[WeightedQuarantineSegment]:
    return query.apply(store.list())


class WeightedQuarantineSegmentModifier(Protocol):
    """One step of the weighted quarantine segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedQuarantineSegment, value: float) -> float: ...


@dataclass
class PercentWeightedQuarantineSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedQuarantineSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryWeightedQuarantineSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: WeightedQuarantineSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedQuarantineSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedQuarantineSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedQuarantineSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedQuarantineSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedQuarantineSegmentEngine:
    """Runs the weighted quarantine segment steps in order and keeps a trace of each."""

    steps: list[WeightedQuarantineSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedQuarantineSegment) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedQuarantineSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_quarantine_segment_engine() -> WeightedQuarantineSegmentEngine:
    return WeightedQuarantineSegmentEngine(
        steps=[PercentWeightedQuarantineSegmentAdjuster(percent=11.7), CategoryWeightedQuarantineSegmentAdjuster(factors={"central": 0.91, "south": 1.05}), RoundingWeightedQuarantineSegmentAdjuster(step=1.0), CapWeightedQuarantineSegmentAdjuster(cap=7268.0)],
        trace=[],
        floor=1.3,
        ceiling=20398.9,
    )


@dataclass
class WeightedQuarantineSegmentView:
    """How screens and exports show a weighted quarantine segment."""

    code_text: str
    name: str
    drift_text: str
    category: str
    floor_value_text: str
    starts_at: str
    status_label: str


def to_weighted_quarantine_segment_view(item: WeightedQuarantineSegment) -> WeightedQuarantineSegmentView:
    return WeightedQuarantineSegmentView(
        code_text=item.code,
        name=truncate(item.name, 80),
        drift_text=format(item.drift, ".2f"),
        category=truncate(item.category, 40),
        floor_value_text=format(item.floor_value, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_quarantine_segment_views(
    items: list[WeightedQuarantineSegment],
) -> list[WeightedQuarantineSegmentView]:
    views: list[WeightedQuarantineSegmentView] = []
    for item in items:
        views.append(to_weighted_quarantine_segment_view(item))
    return views


def sum_weighted_quarantine_segment_view(view: WeightedQuarantineSegmentView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_floor_value = float(view.floor_value_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_drift + parsed_floor_value + float(parsed_starts_at)


@dataclass
class WeightedQuarantineSegmentReport:
    """Totals of weighted quarantine segments by category."""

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


def build_weighted_quarantine_segment_report(
    title: str,
    items: list[WeightedQuarantineSegment],
    clock: Clock,
) -> WeightedQuarantineSegmentReport:
    groups: dict[str, list[WeightedQuarantineSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedQuarantineSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return WeightedQuarantineSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedQuarantineSegmentCoordinator:
    """Moves weighted quarantine segments through their life cycle and keeps a journal of what it did."""

    store: WeightedQuarantineSegmentStore
    validator: WeightedQuarantineSegmentValidator
    clock: Clock
    journal: list[str]
    engine: WeightedQuarantineSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted quarantine segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedQuarantineSegmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted quarantine segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedQuarantineSegmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted quarantine segment {code} not found")
        result = self.engine.price(item)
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


def new_weighted_quarantine_segment_coordinator(
    store: WeightedQuarantineSegmentStore,
    clock: Clock,
) -> WeightedQuarantineSegmentCoordinator:
    return WeightedQuarantineSegmentCoordinator(
        store=store,
        validator=default_weighted_quarantine_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_quarantine_segment_engine(),
    )


def weighted_quarantine_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39811.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39811.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_quarantine_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_weighted_quarantine_segment(score: float) -> str:
    """Names the band a weighted quarantine segment score falls in."""
    if score < 63.0:
        return "critical"
    if score < 96.7:
        return "minimal"
    return "elevated"


def summarize_fallback_rule_set_forecasts_for_segment(items: list[FallbackRuleSetForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_weighted_quarantine_segments_from_forecast(
    items: list[FallbackRuleSetForecast],
) -> list[WeightedQuarantineSegment]:
    out: list[WeightedQuarantineSegment] = []
    for item in items:
        derived = new_weighted_quarantine_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_weighted_quarantine_segment(item: WeightedQuarantineSegment) -> str:
    return legacy_rule_set_audit_bucket(item.projected_volume())
