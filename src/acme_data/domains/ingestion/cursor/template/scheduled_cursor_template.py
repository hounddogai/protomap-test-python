"""Scheduled cursor templates: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.allocation.backfill_allocation import (
    BackfillAllocation,
    backfill_allocation_weight,
)
from acme_data.domains.ingestion.connector.summary.tiered_connector_exception import (
    TieredConnectorException,
    classify_tiered_connector_exception,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledCursorTemplateStatus(StrEnum):
    """Where a scheduled cursor template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledCursorTemplate:
    """A scheduled cursor template. Its code is unique within a tenant."""

    code: str
    title: str
    capacity: int
    accuracy: float
    grace_days: int
    watermark: int
    column: str
    expires_at: int
    schema_version: int
    status: ScheduledCursorTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCursorTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledCursorTemplateStatus) -> bool:
        match self.status:
            case ScheduledCursorTemplateStatus.PROPOSED:
                match next_:
                    case ScheduledCursorTemplateStatus.REJECTED:
                        return True
                return False
            case ScheduledCursorTemplateStatus.APPROVED:
                match next_:
                    case ScheduledCursorTemplateStatus.REJECTED | ScheduledCursorTemplateStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledCursorTemplateStatus.REJECTED:
                return next_ == ScheduledCursorTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledCursorTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cursor template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(float(self.schema_version) - float(self.capacity), 2)

    def copy(self) -> ScheduledCursorTemplate:
        return ScheduledCursorTemplate(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            accuracy=self.accuracy,
            grace_days=self.grace_days,
            watermark=self.watermark,
            column=self.column,
            expires_at=self.expires_at,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_cursor_template(code: str, title: str) -> ScheduledCursorTemplate:
    """Starts a scheduled cursor template in status proposed."""
    return ScheduledCursorTemplate(
        code=code,
        title=title,
        capacity=0,
        accuracy=0.0,
        grace_days=0,
        watermark=0,
        column="",
        expires_at=0,
        schema_version=0,
        status=ScheduledCursorTemplateStatus.PROPOSED,
    )


class ScheduledCursorTemplateRule(Protocol):
    """A rule a scheduled cursor template must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCursorTemplate) -> list[str]: ...


@dataclass
class ScheduledCursorTemplateColumnLengthRule:
    max_length: int

    def check(self, item: ScheduledCursorTemplate) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCursorTemplateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCursorTemplate) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledCursorTemplateTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledCursorTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCursorTemplateWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCursorTemplate) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledCursorTemplateValidator:
    """Runs every rule of a scheduled cursor template."""

    rules: list[ScheduledCursorTemplateRule]

    def validate(self, item: ScheduledCursorTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCursorTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCursorTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cursor_template_validator() -> ScheduledCursorTemplateValidator:
    return ScheduledCursorTemplateValidator(
        rules=[ScheduledCursorTemplateColumnLengthRule(max_length=16), ScheduledCursorTemplateAccuracyRangeRule(min=7.7, max=2953.9), ScheduledCursorTemplateTitleLengthRule(max_length=3600), ScheduledCursorTemplateWatermarkRangeRule(min=64, max=255)],
    )


class ScheduledCursorTemplateStore(Protocol):
    """Keeps scheduled cursor templates by code."""

    def find(self, code: str) -> ScheduledCursorTemplate | None: ...

    def save(self, item: ScheduledCursorTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCursorTemplate]: ...


@dataclass
class MemoryScheduledCursorTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCursorTemplate]
    order: list[str]

    def find(self, code: str) -> ScheduledCursorTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCursorTemplate) -> None:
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

    def list(self) -> list[ScheduledCursorTemplate]:
        out: list[ScheduledCursorTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cursor_template_store() -> ScheduledCursorTemplateStore:
    return MemoryScheduledCursorTemplateStore(items={}, order=[])


@dataclass
class CachedScheduledCursorTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCursorTemplateStore
    entries: dict[str, ScheduledCursorTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCursorTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCursorTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCursorTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCursorTemplate]:
        return self.inner.list()


def new_cached_scheduled_cursor_template_store(
    inner: MemoryScheduledCursorTemplateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCursorTemplateStore:
    return CachedScheduledCursorTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCursorTemplateQuery:
    """Selects scheduled cursor templates. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCursorTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCursorTemplate]) -> list[ScheduledCursorTemplate]:
        matched: list[ScheduledCursorTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cursor_templates(
    store: ScheduledCursorTemplateStore,
    query: ScheduledCursorTemplateQuery,
) -> list[ScheduledCursorTemplate]:
    return query.apply(store.list())


@dataclass
class ScheduledCursorTemplateView:
    """How screens and exports show a scheduled cursor template."""

    code: str
    title: str
    capacity_text: str
    accuracy_text: str
    grace_days: str
    watermark: str
    column_text: str
    expires_at: str
    schema_version: str
    status_label: str


def to_scheduled_cursor_template_view(item: ScheduledCursorTemplate) -> ScheduledCursorTemplateView:
    return ScheduledCursorTemplateView(
        code=truncate(item.code, 80),
        title=truncate(item.title, 120),
        capacity_text=str(item.capacity),
        accuracy_text=format(item.accuracy, ".2f"),
        grace_days=str(item.grace_days),
        watermark=str(item.watermark),
        column_text=truncate(item.column, 64),
        expires_at=str(item.expires_at),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cursor_template_views(items: list[ScheduledCursorTemplate]) -> list[ScheduledCursorTemplateView]:
    views: list[ScheduledCursorTemplateView] = []
    for item in items:
        views.append(to_scheduled_cursor_template_view(item))
    return views


def sum_scheduled_cursor_template_view(view: ScheduledCursorTemplateView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_accuracy = float(view.accuracy_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_capacity) + parsed_accuracy + float(parsed_grace_days)


@dataclass
class ScheduledCursorTemplateReport:
    """Totals of scheduled cursor templates by title."""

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


def build_scheduled_cursor_template_report(
    title: str,
    items: list[ScheduledCursorTemplate],
    clock: Clock,
) -> ScheduledCursorTemplateReport:
    groups: dict[str, list[ScheduledCursorTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCursorTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return ScheduledCursorTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledCursorTemplateService:
    """Moves scheduled cursor templates through their life cycle and keeps a journal of what it did."""

    store: ScheduledCursorTemplateStore
    validator: ScheduledCursorTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cursor template {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCursorTemplateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cursor template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCursorTemplateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_scheduled_cursor_template_service(
    store: ScheduledCursorTemplateStore,
    clock: Clock,
) -> ScheduledCursorTemplateService:
    return ScheduledCursorTemplateService(
        store=store,
        validator=default_scheduled_cursor_template_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_cursor_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_cursor_template(score: float) -> str:
    """Names the band a scheduled cursor template score falls in."""
    if score < 2.0:
        return "low"
    if score < 9.6:
        return "ok"
    if score < 16.9:
        return "medium"
    if score < 85.9:
        return "elevated"
    return "watch"


def merge_scheduled_cursor_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_cursor_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_tiered_connector_exceptions_for_template(items: list[TieredConnectorException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_scheduled_cursor_templates_from_exception(
    items: list[TieredConnectorException],
) -> list[ScheduledCursorTemplate]:
    out: list[ScheduledCursorTemplate] = []
    for item in items:
        derived = new_scheduled_cursor_template(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_scheduled_cursor_template(item: ScheduledCursorTemplate) -> str:
    return classify_tiered_connector_exception(item.weighted_load())


def summarize_backfill_allocations_for_template(items: list[BackfillAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_scheduled_cursor_templates_from_allocation(
    items: list[BackfillAllocation],
) -> list[ScheduledCursorTemplate]:
    out: list[ScheduledCursorTemplate] = []
    for item in items:
        derived = new_scheduled_cursor_template(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_scheduled_cursor_template(item: ScheduledCursorTemplate) -> float:
    return backfill_allocation_weight(5, True)
