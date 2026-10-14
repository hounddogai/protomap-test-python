"""Analysis rules: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisRuleStatus(StrEnum):
    """Where a analysis rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AnalysisRule:
    """A analysis rule as the analysis team keeps it."""

    code: str
    label: str
    budget: float
    segment: str
    reviewer: str
    visible: bool
    threshold: float
    freshness_hours: int
    duration_minutes: int
    region: str
    ratio: float
    status: AnalysisRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AnalysisRuleStatus) -> bool:
        match self.status:
            case AnalysisRuleStatus.NEW:
                return next_ == AnalysisRuleStatus.QUEUED or next_ == AnalysisRuleStatus.DONE
            case AnalysisRuleStatus.QUEUED:
                return next_ == AnalysisRuleStatus.DONE
            case AnalysisRuleStatus.RUNNING:
                match next_:
                    case AnalysisRuleStatus.DONE:
                        return True
                return False
            case AnalysisRuleStatus.DONE:
                match next_:
                    case AnalysisRuleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(self.budget - float(self.duration_minutes), 2)

    def copy(self) -> AnalysisRule:
        return AnalysisRule(
            code=self.code,
            label=self.label,
            budget=self.budget,
            segment=self.segment,
            reviewer=self.reviewer,
            visible=self.visible,
            threshold=self.threshold,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            region=self.region,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_analysis_rule(code: str, label: str) -> AnalysisRule:
    """Starts a analysis rule in status new."""
    return AnalysisRule(
        code=code,
        label=label,
        budget=0.0,
        segment="",
        reviewer="",
        visible=False,
        threshold=0.0,
        freshness_hours=0,
        duration_minutes=0,
        region="",
        ratio=0.0,
        status=AnalysisRuleStatus.NEW,
    )


class AnalysisRuleStore(Protocol):
    """Keeps analysis rules by code."""

    def find(self, code: str) -> AnalysisRule | None: ...

    def save(self, item: AnalysisRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisRule]: ...


@dataclass
class MemoryAnalysisRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisRule]
    order: list[str]

    def find(self, code: str) -> AnalysisRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisRule) -> None:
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

    def list(self) -> list[AnalysisRule]:
        out: list[AnalysisRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_rule_store() -> AnalysisRuleStore:
    return MemoryAnalysisRuleStore(items={}, order=[])


@dataclass
class CachedAnalysisRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisRuleStore
    entries: dict[str, AnalysisRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisRule]:
        return self.inner.list()


def new_cached_analysis_rule_store(inner: MemoryAnalysisRuleStore, ttl: int, clock: Clock) -> AnalysisRuleStore:
    return CachedAnalysisRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisRuleQuery:
    """Selects analysis rules. Empty fields match all."""

    segment: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisRule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisRule]) -> list[AnalysisRule]:
        matched: list[AnalysisRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_rules(store: AnalysisRuleStore, query: AnalysisRuleQuery) -> list[AnalysisRule]:
    return query.apply(store.list())


@dataclass
class AnalysisRuleView:
    """How screens and exports show a analysis rule."""

    code: str
    label: str
    budget: str
    segment: str
    reviewer: str
    visible: str
    threshold: str
    freshness_hours: str
    duration_minutes: str
    region_text: str
    ratio: str
    status_label: str


def to_analysis_rule_view(item: AnalysisRule) -> AnalysisRuleView:
    return AnalysisRuleView(
        code=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        segment=truncate(item.segment, 64),
        reviewer=truncate(item.reviewer, 40),
        visible=f"{item.visible}",
        threshold=format(item.threshold, ".2f"),
        freshness_hours=str(item.freshness_hours),
        duration_minutes=str(item.duration_minutes),
        region_text=item.region,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_rule_views(items: list[AnalysisRule]) -> list[AnalysisRuleView]:
    views: list[AnalysisRuleView] = []
    for item in items:
        views.append(to_analysis_rule_view(item))
    return views


def sum_analysis_rule_view(view: AnalysisRuleView) -> float:
    parsed_budget = float(view.budget)
    parsed_threshold = float(view.threshold)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_budget + parsed_threshold + float(parsed_freshness_hours)


@dataclass
class AnalysisRuleReport:
    """Totals of analysis rules by segment."""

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


def build_analysis_rule_report(title: str, items: list[AnalysisRule], clock: Clock) -> AnalysisRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 3.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_analysis_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
