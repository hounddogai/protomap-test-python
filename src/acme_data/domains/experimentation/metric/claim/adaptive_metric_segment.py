"""Adaptive metric segments: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.override_item.capped_metric_override import (
    CappedMetricOverride,
    normalize_capped_metric_override_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveMetricSegmentStatus(StrEnum):
    """Where a adaptive metric segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveMetricSegment:
    """A adaptive metric segment. Its code is unique within a tenant."""

    code: str
    label: str
    rate: float
    category: str
    weight: float
    maximum: float
    model_id: str
    expires_at: int
    status: AdaptiveMetricSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMetricSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMetricSegmentStatus) -> bool:
        match self.status:
            case AdaptiveMetricSegmentStatus.CREATED:
                match next_:
                    case AdaptiveMetricSegmentStatus.VALIDATED | AdaptiveMetricSegmentStatus.RETIRED:
                        return True
                return False
            case AdaptiveMetricSegmentStatus.VALIDATED:
                return next_ == AdaptiveMetricSegmentStatus.PUBLISHED or next_ == AdaptiveMetricSegmentStatus.RETIRED
            case AdaptiveMetricSegmentStatus.PUBLISHED:
                match next_:
                    case AdaptiveMetricSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveMetricSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive metric segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) - self.rate, 2)

    def copy(self) -> AdaptiveMetricSegment:
        return AdaptiveMetricSegment(
            code=self.code,
            label=self.label,
            rate=self.rate,
            category=self.category,
            weight=self.weight,
            maximum=self.maximum,
            model_id=self.model_id,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_metric_segment(code: str, label: str) -> AdaptiveMetricSegment:
    """Starts a adaptive metric segment in status created."""
    return AdaptiveMetricSegment(
        code=code,
        label=label,
        rate=0.0,
        category="",
        weight=0.0,
        maximum=0.0,
        model_id="",
        expires_at=0,
        status=AdaptiveMetricSegmentStatus.CREATED,
    )


class AdaptiveMetricSegmentRule(Protocol):
    """A rule a adaptive metric segment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMetricSegment) -> list[str]: ...


@dataclass
class AdaptiveMetricSegmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveMetricSegment) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveMetricSegmentRequiredCategoryRule:
    message: str

    def check(self, item: AdaptiveMetricSegment) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMetricSegmentCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveMetricSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveMetricSegmentCategoryLengthRule:
    max_length: int

    def check(self, item: AdaptiveMetricSegment) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMetricSegmentValidator:
    """Runs every rule of a adaptive metric segment."""

    rules: list[AdaptiveMetricSegmentRule]

    def validate(self, item: AdaptiveMetricSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveMetricSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMetricSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_metric_segment_validator() -> AdaptiveMetricSegmentValidator:
    return AdaptiveMetricSegmentValidator(
        rules=[AdaptiveMetricSegmentExpiresAtRangeRule(min=80, max=255), AdaptiveMetricSegmentRequiredCategoryRule(message="adaptive metric segment needs a value"), AdaptiveMetricSegmentCodePrefixRule(prefix="OPS"), AdaptiveMetricSegmentCategoryLengthRule(max_length=3600)],
    )


class AdaptiveMetricSegmentStore(Protocol):
    """Keeps adaptive metric segments by code."""

    def find(self, code: str) -> AdaptiveMetricSegment | None: ...

    def save(self, item: AdaptiveMetricSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveMetricSegment]: ...


@dataclass
class MemoryAdaptiveMetricSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveMetricSegment]
    order: list[str]

    def find(self, code: str) -> AdaptiveMetricSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveMetricSegment) -> None:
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

    def list(self) -> list[AdaptiveMetricSegment]:
        out: list[AdaptiveMetricSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_metric_segment_store() -> AdaptiveMetricSegmentStore:
    return MemoryAdaptiveMetricSegmentStore(items={}, order=[])


@dataclass
class CachedAdaptiveMetricSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveMetricSegmentStore
    entries: dict[str, AdaptiveMetricSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveMetricSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveMetricSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveMetricSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveMetricSegment]:
        return self.inner.list()


def new_cached_adaptive_metric_segment_store(
    inner: MemoryAdaptiveMetricSegmentStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveMetricSegmentStore:
    return CachedAdaptiveMetricSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveMetricSegmentQuery:
    """Selects adaptive metric segments. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveMetricSegment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveMetricSegment]) -> list[AdaptiveMetricSegment]:
        matched: list[AdaptiveMetricSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_metric_segments(
    store: AdaptiveMetricSegmentStore,
    query: AdaptiveMetricSegmentQuery,
) -> list[AdaptiveMetricSegment]:
    return query.apply(store.list())


@dataclass
class AdaptiveMetricSegmentView:
    """How screens and exports show a adaptive metric segment."""

    code: str
    label: str
    rate: str
    category: str
    weight: str
    maximum: str
    model_id: str
    expires_at: str
    status_label: str


def to_adaptive_metric_segment_view(item: AdaptiveMetricSegment) -> AdaptiveMetricSegmentView:
    return AdaptiveMetricSegmentView(
        code=item.code,
        label=item.label,
        rate=format(item.rate, ".2f"),
        category=truncate(item.category, 80),
        weight=format(item.weight, ".2f"),
        maximum=format(item.maximum, ".2f"),
        model_id=truncate(item.model_id, 120),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_metric_segment_views(items: list[AdaptiveMetricSegment]) -> list[AdaptiveMetricSegmentView]:
    views: list[AdaptiveMetricSegmentView] = []
    for item in items:
        views.append(to_adaptive_metric_segment_view(item))
    return views


def sum_adaptive_metric_segment_view(view: AdaptiveMetricSegmentView) -> float:
    parsed_rate = float(view.rate)
    parsed_weight = float(view.weight)
    parsed_maximum = float(view.maximum)
    return parsed_rate + parsed_weight + parsed_maximum


@dataclass
class AdaptiveMetricSegmentReport:
    """Totals of adaptive metric segments by category."""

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


def build_adaptive_metric_segment_report(
    title: str,
    items: list[AdaptiveMetricSegment],
    clock: Clock,
) -> AdaptiveMetricSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveMetricSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_metric_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_adaptive_metric_segment_code(code: str) -> str:
    """Puts a adaptive metric segment code in its canonical AMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AMS-"):
        return clean
    return f"AMS-{clean.replace(' ', '-')}"


def probe_adaptive_metric_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-metric-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_metric_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_metric_overrides_for_segment(items: list[CappedMetricOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_metric_segments_from_override(items: list[CappedMetricOverride]) -> list[AdaptiveMetricSegment]:
    out: list[AdaptiveMetricSegment] = []
    for item in items:
        derived = new_adaptive_metric_segment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_adaptive_metric_segment(item: AdaptiveMetricSegment) -> str:
    return normalize_capped_metric_override_code(item.code)
