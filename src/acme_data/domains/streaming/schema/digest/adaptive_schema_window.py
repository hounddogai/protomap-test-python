"""Adaptive schema windows: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.letter_variance.global_dead_letter_forecast import (
    GlobalDeadLetterForecast,
    classify_global_dead_letter_forecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveSchemaWindowStatus(StrEnum):
    """Where a adaptive schema window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveSchemaWindow:
    """The record of a adaptive schema window and its current status."""

    code: str
    title: str
    grace_days: int
    threshold: float
    source: str
    status: AdaptiveSchemaWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSchemaWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSchemaWindowStatus) -> bool:
        match self.status:
            case AdaptiveSchemaWindowStatus.REQUESTED:
                match next_:
                    case AdaptiveSchemaWindowStatus.EXPIRED:
                        return True
                return False
            case AdaptiveSchemaWindowStatus.GRANTED:
                return next_ == AdaptiveSchemaWindowStatus.REVOKED
            case AdaptiveSchemaWindowStatus.REVOKED:
                return next_ == AdaptiveSchemaWindowStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveSchemaWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive schema window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive schema window'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.grace_days) - self.threshold, 2)

    def copy(self) -> AdaptiveSchemaWindow:
        return AdaptiveSchemaWindow(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            threshold=self.threshold,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_schema_window(code: str, title: str) -> AdaptiveSchemaWindow:
    """Starts a adaptive schema window in status requested."""
    return AdaptiveSchemaWindow(
        code=code,
        title=title,
        grace_days=0,
        threshold=0.0,
        source="",
        status=AdaptiveSchemaWindowStatus.REQUESTED,
    )


class AdaptiveSchemaWindowRule(Protocol):
    """A rule a adaptive schema window must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSchemaWindow) -> list[str]: ...


@dataclass
class AdaptiveSchemaWindowTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveSchemaWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSchemaWindowGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveSchemaWindow) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSchemaWindowRequiredSourceRule:
    message: str

    def check(self, item: AdaptiveSchemaWindow) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSchemaWindowAllowedSourceRule:
    allowed: list[str]

    def check(self, item: AdaptiveSchemaWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is out of range"]
        return []


@dataclass
class AdaptiveSchemaWindowThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSchemaWindow) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSchemaWindowRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveSchemaWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSchemaWindowValidator:
    """Runs every rule of a adaptive schema window."""

    rules: list[AdaptiveSchemaWindowRule]

    def validate(self, item: AdaptiveSchemaWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveSchemaWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSchemaWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_schema_window_validator() -> AdaptiveSchemaWindowValidator:
    return AdaptiveSchemaWindowValidator(
        rules=[AdaptiveSchemaWindowTitleLengthRule(max_length=16), AdaptiveSchemaWindowGraceDaysRangeRule(min=255, max=86400), AdaptiveSchemaWindowRequiredSourceRule(message="adaptive schema window needs an entry"), AdaptiveSchemaWindowAllowedSourceRule(allowed=["seasonal", "tiered", "weighted"]), AdaptiveSchemaWindowThresholdRangeRule(min=9.2, max=2025.1), AdaptiveSchemaWindowRequiredTitleRule(message="adaptive schema window needs a value")],
    )


class AdaptiveSchemaWindowStore(Protocol):
    """Keeps adaptive schema windows by code."""

    def find(self, code: str) -> AdaptiveSchemaWindow | None: ...

    def save(self, item: AdaptiveSchemaWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSchemaWindow]: ...


@dataclass
class MemoryAdaptiveSchemaWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSchemaWindow]
    order: list[str]

    def find(self, code: str) -> AdaptiveSchemaWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSchemaWindow) -> None:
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

    def list(self) -> list[AdaptiveSchemaWindow]:
        out: list[AdaptiveSchemaWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_schema_window_store() -> AdaptiveSchemaWindowStore:
    return MemoryAdaptiveSchemaWindowStore(items={}, order=[])


@dataclass
class CachedAdaptiveSchemaWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSchemaWindowStore
    entries: dict[str, AdaptiveSchemaWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSchemaWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSchemaWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSchemaWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSchemaWindow]:
        return self.inner.list()


def new_cached_adaptive_schema_window_store(
    inner: MemoryAdaptiveSchemaWindowStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSchemaWindowStore:
    return CachedAdaptiveSchemaWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSchemaWindowQuery:
    """Selects adaptive schema windows. Empty fields match all."""

    source: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSchemaWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSchemaWindow]) -> list[AdaptiveSchemaWindow]:
        matched: list[AdaptiveSchemaWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_schema_windows(
    store: AdaptiveSchemaWindowStore,
    query: AdaptiveSchemaWindowQuery,
) -> list[AdaptiveSchemaWindow]:
    return query.apply(store.list())


@dataclass
class AdaptiveSchemaWindowView:
    """How screens and exports show a adaptive schema window."""

    code: str
    title: str
    grace_days: str
    threshold: str
    source_text: str
    status_label: str


def to_adaptive_schema_window_view(item: AdaptiveSchemaWindow) -> AdaptiveSchemaWindowView:
    return AdaptiveSchemaWindowView(
        code=item.code,
        title=item.title,
        grace_days=str(item.grace_days),
        threshold=format(item.threshold, ".2f"),
        source_text=truncate(item.source, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_schema_window_views(items: list[AdaptiveSchemaWindow]) -> list[AdaptiveSchemaWindowView]:
    views: list[AdaptiveSchemaWindowView] = []
    for item in items:
        views.append(to_adaptive_schema_window_view(item))
    return views


def sum_adaptive_schema_window_view(view: AdaptiveSchemaWindowView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_threshold = float(view.threshold)
    return float(parsed_grace_days) + parsed_threshold


@dataclass
class AdaptiveSchemaWindowReport:
    """Totals of adaptive schema windows by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_adaptive_schema_window_report(
    title: str,
    items: list[AdaptiveSchemaWindow],
    clock: Clock,
) -> AdaptiveSchemaWindowReport:
    groups: dict[str, list[AdaptiveSchemaWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveSchemaWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return AdaptiveSchemaWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_schema_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def adaptive_schema_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_schema_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_global_dead_letter_forecasts_for_window(items: list[GlobalDeadLetterForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_adaptive_schema_windows_from_forecast(
    items: list[GlobalDeadLetterForecast],
) -> list[AdaptiveSchemaWindow]:
    out: list[AdaptiveSchemaWindow] = []
    for item in items:
        derived = new_adaptive_schema_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_adaptive_schema_window(item: AdaptiveSchemaWindow) -> str:
    return classify_global_dead_letter_forecast(item.projected_load())
