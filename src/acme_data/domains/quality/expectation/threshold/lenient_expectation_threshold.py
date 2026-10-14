"""Lenient expectation thresholds: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.incident_rollup.capped_incident_notice import CappedIncidentNotice
from acme_data.domains.quality.incident.incident_rollup.default_incident_rollup import (
    default_incident_rollup_weight,
)
from acme_data.domains.quality.rule_set.checkpoint.lenient_rule_set_draft import classify_lenient_rule_set_draft
from acme_data.domains.quality.rule_set.checkpoint.rule_set_preference import RuleSetPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientExpectationThresholdStatus(StrEnum):
    """Where a lenient expectation threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientExpectationThreshold:
    """A lenient expectation threshold. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    notes: str
    locale: str
    created_at: int
    reviewer: str
    country: str
    drift: float
    starts_at: int
    status: LenientExpectationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExpectationThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientExpectationThresholdStatus) -> bool:
        match self.status:
            case LenientExpectationThresholdStatus.OPEN:
                match next_:
                    case LenientExpectationThresholdStatus.RESOLVED:
                        return True
                return False
            case LenientExpectationThresholdStatus.IN_REVIEW:
                return next_ == LenientExpectationThresholdStatus.RESOLVED
            case LenientExpectationThresholdStatus.RESOLVED:
                return next_ == LenientExpectationThresholdStatus.REOPENED or next_ == LenientExpectationThresholdStatus.ARCHIVED
            case LenientExpectationThresholdStatus.REOPENED:
                match next_:
                    case LenientExpectationThresholdStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExpectationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient expectation threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.limit) - float(self.created_at), 2)

    def copy(self) -> LenientExpectationThreshold:
        return LenientExpectationThreshold(
            code=self.code,
            title=self.title,
            limit=self.limit,
            notes=self.notes,
            locale=self.locale,
            created_at=self.created_at,
            reviewer=self.reviewer,
            country=self.country,
            drift=self.drift,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_expectation_threshold(code: str, title: str) -> LenientExpectationThreshold:
    """Starts a lenient expectation threshold in status open."""
    return LenientExpectationThreshold(
        code=code,
        title=title,
        limit=0,
        notes="",
        locale="",
        created_at=0,
        reviewer="",
        country="",
        drift=0.0,
        starts_at=0,
        status=LenientExpectationThresholdStatus.OPEN,
    )


class LenientExpectationThresholdStore(Protocol):
    """Keeps lenient expectation thresholds by code."""

    def find(self, code: str) -> LenientExpectationThreshold | None: ...

    def save(self, item: LenientExpectationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExpectationThreshold]: ...


@dataclass
class MemoryLenientExpectationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExpectationThreshold]
    order: list[str]

    def find(self, code: str) -> LenientExpectationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExpectationThreshold) -> None:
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

    def list(self) -> list[LenientExpectationThreshold]:
        out: list[LenientExpectationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_expectation_threshold_store() -> LenientExpectationThresholdStore:
    return MemoryLenientExpectationThresholdStore(items={}, order=[])


@dataclass
class CachedLenientExpectationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExpectationThresholdStore
    entries: dict[str, LenientExpectationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExpectationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExpectationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExpectationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExpectationThreshold]:
        return self.inner.list()


def new_cached_lenient_expectation_threshold_store(
    inner: MemoryLenientExpectationThresholdStore,
    ttl: int,
    clock: Clock,
) -> LenientExpectationThresholdStore:
    return CachedLenientExpectationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExpectationThresholdQuery:
    """Selects lenient expectation thresholds. Empty fields match all."""

    locale: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExpectationThreshold) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExpectationThreshold]) -> list[LenientExpectationThreshold]:
        matched: list[LenientExpectationThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_expectation_thresholds(
    store: LenientExpectationThresholdStore,
    query: LenientExpectationThresholdQuery,
) -> list[LenientExpectationThreshold]:
    return query.apply(store.list())


class LenientExpectationThresholdStep(Protocol):
    """One step of the lenient expectation threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExpectationThreshold, value: float) -> float: ...


@dataclass
class PercentLenientExpectationThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientExpectationThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientExpectationThresholdStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: LenientExpectationThreshold, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class LocaleLenientExpectationThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: LenientExpectationThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientExpectationThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientExpectationThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientExpectationThresholdEngine:
    """Runs the lenient expectation threshold steps in order and keeps a trace of each."""

    steps: list[LenientExpectationThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientExpectationThreshold) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientExpectationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_expectation_threshold_engine() -> LenientExpectationThresholdEngine:
    return LenientExpectationThresholdEngine(
        steps=[PercentLenientExpectationThresholdAdjuster(percent=7.7), LenientExpectationThresholdStartsAtOffsetAdjuster(weight=0.29), LocaleLenientExpectationThresholdAdjuster(factors={"east": 1.13, "south": 1.34}), RoundingLenientExpectationThresholdAdjuster(step=0.1)],
        trace=[],
        floor=2.2,
        ceiling=31649.3,
    )


@dataclass
class LenientExpectationThresholdView:
    """How screens and exports show a lenient expectation threshold."""

    code_text: str
    title_text: str
    limit: str
    notes: str
    locale_text: str
    created_at: str
    reviewer_text: str
    country: str
    drift: str
    starts_at: str
    status_label: str


def to_lenient_expectation_threshold_view(item: LenientExpectationThreshold) -> LenientExpectationThresholdView:
    return LenientExpectationThresholdView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        limit=str(item.limit),
        notes=item.notes,
        locale_text=item.locale,
        created_at=str(item.created_at),
        reviewer_text=item.reviewer,
        country=item.country,
        drift=format(item.drift, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_expectation_threshold_views(
    items: list[LenientExpectationThreshold],
) -> list[LenientExpectationThresholdView]:
    views: list[LenientExpectationThresholdView] = []
    for item in items:
        views.append(to_lenient_expectation_threshold_view(item))
    return views


def sum_lenient_expectation_threshold_view(view: LenientExpectationThresholdView) -> float:
    parsed_limit = int(view.limit)
    parsed_created_at = int(view.created_at)
    parsed_drift = float(view.drift)
    return float(parsed_limit) + float(parsed_created_at) + parsed_drift


@dataclass
class LenientExpectationThresholdReport:
    """Totals of lenient expectation thresholds by locale."""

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


def build_lenient_expectation_threshold_report(
    title: str,
    items: list[LenientExpectationThreshold],
    clock: Clock,
) -> LenientExpectationThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientExpectationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_lenient_expectation_threshold(score: float) -> str:
    """Names the band a lenient expectation threshold score falls in."""
    if score < 49.4:
        return "medium"
    if score < 75.1:
        return "high"
    return "low"


def lenient_expectation_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rule_set_preferences_for_threshold(items: list[RuleSetPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_expectation_thresholds_from_preference(
    items: list[RuleSetPreference],
) -> list[LenientExpectationThreshold]:
    out: list[LenientExpectationThreshold] = []
    for item in items:
        derived = new_lenient_expectation_threshold(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_lenient_expectation_threshold(item: LenientExpectationThreshold) -> str:
    return classify_lenient_rule_set_draft(item.weighted_total())


def summarize_capped_incident_notices_for_threshold(items: list[CappedIncidentNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_lenient_expectation_thresholds_from_notice(
    items: list[CappedIncidentNotice],
) -> list[LenientExpectationThreshold]:
    out: list[LenientExpectationThreshold] = []
    for item in items:
        derived = new_lenient_expectation_threshold(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_lenient_expectation_threshold(item: LenientExpectationThreshold) -> float:
    return default_incident_rollup_weight(9, True)
