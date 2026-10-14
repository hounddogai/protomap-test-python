"""Incident templates: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_notice.adaptive_quarantine_exception import (
    normalize_adaptive_quarantine_exception_code,
)
from acme_data.domains.quality.quarantine.quarantine_notice.scheduled_quarantine_window import (
    ScheduledQuarantineWindow,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentTemplateStatus(StrEnum):
    """Where a incident template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class IncidentTemplate:
    """A incident template as the incident team keeps it."""

    code: str
    label: str
    ratio: float
    bytes_scanned: int
    quantity: int
    checksum: str
    source: str
    status: IncidentTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: IncidentTemplateStatus) -> bool:
        match self.status:
            case IncidentTemplateStatus.PLANNED:
                return next_ == IncidentTemplateStatus.IN_PROGRESS
            case IncidentTemplateStatus.SCHEDULED:
                match next_:
                    case IncidentTemplateStatus.IN_PROGRESS:
                        return True
                return False
            case IncidentTemplateStatus.IN_PROGRESS:
                return next_ == IncidentTemplateStatus.COMPLETED
            case IncidentTemplateStatus.COMPLETED:
                return next_ == IncidentTemplateStatus.CANCELLED
        return False

    def move_to(self, next_: IncidentTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.bytes_scanned) + float(self.quantity), 2)

    def copy(self) -> IncidentTemplate:
        return IncidentTemplate(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            quantity=self.quantity,
            checksum=self.checksum,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_incident_template(code: str, label: str) -> IncidentTemplate:
    """Starts a incident template in status planned."""
    return IncidentTemplate(
        code=code,
        label=label,
        ratio=0.0,
        bytes_scanned=0,
        quantity=0,
        checksum="",
        source="",
        status=IncidentTemplateStatus.PLANNED,
    )


class IncidentTemplateStore(Protocol):
    """Keeps incident templates by code."""

    def find(self, code: str) -> IncidentTemplate | None: ...

    def save(self, item: IncidentTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentTemplate]: ...


@dataclass
class MemoryIncidentTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentTemplate]
    order: list[str]

    def find(self, code: str) -> IncidentTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentTemplate) -> None:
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

    def list(self) -> list[IncidentTemplate]:
        out: list[IncidentTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_template_store() -> IncidentTemplateStore:
    return MemoryIncidentTemplateStore(items={}, order=[])


@dataclass
class CachedIncidentTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentTemplateStore
    entries: dict[str, IncidentTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentTemplate]:
        return self.inner.list()


def new_cached_incident_template_store(
    inner: MemoryIncidentTemplateStore,
    ttl: int,
    clock: Clock,
) -> IncidentTemplateStore:
    return CachedIncidentTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentTemplateQuery:
    """Selects incident templates. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentTemplate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentTemplate]) -> list[IncidentTemplate]:
        matched: list[IncidentTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_templates(store: IncidentTemplateStore, query: IncidentTemplateQuery) -> list[IncidentTemplate]:
    return query.apply(store.list())


class IncidentTemplateModifier(Protocol):
    """One step of the incident template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentTemplate, value: float) -> float: ...


@dataclass
class RoundingIncidentTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedIncidentTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIncidentTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IncidentTemplateEngine:
    """Runs the incident template steps in order and keeps a trace of each."""

    steps: list[IncidentTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentTemplate) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[IncidentTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_template_engine(flags: Registry) -> IncidentTemplateEngine:
    return IncidentTemplateEngine(
        steps=[RoundingIncidentTemplateAdjuster(step=0.1), FlaggedIncidentTemplateAdjuster(flags=flags, flag="incident-template-manual", percent=-6.4), TieredIncidentTemplateAdjuster(bounds=[591.0, 786.0, 6415.0, 7378.0], rates=[0.9, 0.83, 1.17, 0.86])],
        trace=[],
        floor=4.9,
        ceiling=78275.3,
    )


@dataclass
class IncidentTemplateView:
    """How screens and exports show a incident template."""

    code: str
    label_text: str
    ratio_text: str
    bytes_scanned: str
    quantity: str
    checksum_text: str
    source: str
    status_label: str


def to_incident_template_view(item: IncidentTemplate) -> IncidentTemplateView:
    return IncidentTemplateView(
        code=item.code,
        label_text=item.label,
        ratio_text=format(item.ratio, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        quantity=str(item.quantity),
        checksum_text=item.checksum,
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_incident_template_views(items: list[IncidentTemplate]) -> list[IncidentTemplateView]:
    views: list[IncidentTemplateView] = []
    for item in items:
        views.append(to_incident_template_view(item))
    return views


def sum_incident_template_view(view: IncidentTemplateView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_quantity = int(view.quantity)
    return parsed_ratio + float(parsed_bytes_scanned) + float(parsed_quantity)


@dataclass
class IncidentTemplateReport:
    """Totals of incident templates by source."""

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


def build_incident_template_report(
    title: str,
    items: list[IncidentTemplate],
    clock: Clock,
) -> IncidentTemplateReport:
    groups: dict[str, list[IncidentTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return IncidentTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def incident_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60511.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60511.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_quarantine_windows_for_template(items: list[ScheduledQuarantineWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_incident_templates_from_window(items: list[ScheduledQuarantineWindow]) -> list[IncidentTemplate]:
    out: list[IncidentTemplate] = []
    for item in items:
        derived = new_incident_template(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_incident_template(item: IncidentTemplate) -> str:
    return normalize_adaptive_quarantine_exception_code(item.code)
