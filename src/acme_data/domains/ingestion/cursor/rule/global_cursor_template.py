"""Global cursor templates: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.backfill_score.legacy_backfill_score import LegacyBackfillScore
from acme_data.domains.ingestion.backfill.backfill_score.regional_backfill_override import (
    regional_backfill_override_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalCursorTemplateStatus(StrEnum):
    """Where a global cursor template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalCursorTemplate:
    """The record of a global cursor template and its current status."""

    code: str
    title: str
    schema_version: int
    bytes_scanned: int
    row_count: int
    updated_at: int
    priority: int
    status: GlobalCursorTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCursorTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalCursorTemplateStatus) -> bool:
        match self.status:
            case GlobalCursorTemplateStatus.DRAFT:
                match next_:
                    case GlobalCursorTemplateStatus.PENDING | GlobalCursorTemplateStatus.SUSPENDED:
                        return True
                return False
            case GlobalCursorTemplateStatus.PENDING:
                match next_:
                    case GlobalCursorTemplateStatus.ACTIVE | GlobalCursorTemplateStatus.SUSPENDED:
                        return True
                return False
            case GlobalCursorTemplateStatus.ACTIVE:
                match next_:
                    case GlobalCursorTemplateStatus.CLOSED:
                        return True
                return False
            case GlobalCursorTemplateStatus.SUSPENDED:
                return next_ == GlobalCursorTemplateStatus.CLOSED
        return False

    def move_to(self, next_: GlobalCursorTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cursor template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(float(self.bytes_scanned) - float(self.row_count), 2)

    def copy(self) -> GlobalCursorTemplate:
        return GlobalCursorTemplate(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            bytes_scanned=self.bytes_scanned,
            row_count=self.row_count,
            updated_at=self.updated_at,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_cursor_template(code: str, title: str) -> GlobalCursorTemplate:
    """Starts a global cursor template in status draft."""
    return GlobalCursorTemplate(
        code=code,
        title=title,
        schema_version=0,
        bytes_scanned=0,
        row_count=0,
        updated_at=0,
        priority=0,
        status=GlobalCursorTemplateStatus.DRAFT,
    )


class GlobalCursorTemplateRule(Protocol):
    """A rule a global cursor template must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCursorTemplate) -> list[str]: ...


@dataclass
class GlobalCursorTemplateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCursorTemplate) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class GlobalCursorTemplateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCursorTemplate) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCursorTemplateRequiredTitleRule:
    message: str

    def check(self, item: GlobalCursorTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCursorTemplateTitleLengthRule:
    max_length: int

    def check(self, item: GlobalCursorTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCursorTemplateValidator:
    """Runs every rule of a global cursor template."""

    rules: list[GlobalCursorTemplateRule]

    def validate(self, item: GlobalCursorTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCursorTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCursorTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cursor_template_validator() -> GlobalCursorTemplateValidator:
    return GlobalCursorTemplateValidator(
        rules=[GlobalCursorTemplateSchemaVersionRangeRule(min=16, max=86400), GlobalCursorTemplateUpdatedAtRangeRule(min=16, max=120), GlobalCursorTemplateRequiredTitleRule(message="global cursor template needs a value"), GlobalCursorTemplateTitleLengthRule(max_length=86400)],
    )


class GlobalCursorTemplateStore(Protocol):
    """Keeps global cursor templates by code."""

    def find(self, code: str) -> GlobalCursorTemplate | None: ...

    def save(self, item: GlobalCursorTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCursorTemplate]: ...


@dataclass
class MemoryGlobalCursorTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCursorTemplate]
    order: list[str]

    def find(self, code: str) -> GlobalCursorTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCursorTemplate) -> None:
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

    def list(self) -> list[GlobalCursorTemplate]:
        out: list[GlobalCursorTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_cursor_template_store() -> GlobalCursorTemplateStore:
    return MemoryGlobalCursorTemplateStore(items={}, order=[])


@dataclass
class CachedGlobalCursorTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCursorTemplateStore
    entries: dict[str, GlobalCursorTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCursorTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCursorTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCursorTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCursorTemplate]:
        return self.inner.list()


def new_cached_global_cursor_template_store(
    inner: MemoryGlobalCursorTemplateStore,
    ttl: int,
    clock: Clock,
) -> GlobalCursorTemplateStore:
    return CachedGlobalCursorTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCursorTemplateQuery:
    """Selects global cursor templates. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCursorTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCursorTemplate]) -> list[GlobalCursorTemplate]:
        matched: list[GlobalCursorTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_cursor_templates(
    store: GlobalCursorTemplateStore,
    query: GlobalCursorTemplateQuery,
) -> list[GlobalCursorTemplate]:
    return query.apply(store.list())


@dataclass
class GlobalCursorTemplateView:
    """How screens and exports show a global cursor template."""

    code: str
    title: str
    schema_version: str
    bytes_scanned_text: str
    row_count_text: str
    updated_at: str
    priority_text: str
    status_label: str


def to_global_cursor_template_view(item: GlobalCursorTemplate) -> GlobalCursorTemplateView:
    return GlobalCursorTemplateView(
        code=truncate(item.code, 40),
        title=item.title,
        schema_version=str(item.schema_version),
        bytes_scanned_text=str(item.bytes_scanned),
        row_count_text=str(item.row_count),
        updated_at=str(item.updated_at),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_global_cursor_template_views(items: list[GlobalCursorTemplate]) -> list[GlobalCursorTemplateView]:
    views: list[GlobalCursorTemplateView] = []
    for item in items:
        views.append(to_global_cursor_template_view(item))
    return views


def sum_global_cursor_template_view(view: GlobalCursorTemplateView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_schema_version) + float(parsed_bytes_scanned) + float(parsed_row_count)


@dataclass
class GlobalCursorTemplateReport:
    """Totals of global cursor templates by title."""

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


def build_global_cursor_template_report(
    title: str,
    items: list[GlobalCursorTemplate],
    clock: Clock,
) -> GlobalCursorTemplateReport:
    groups: dict[str, list[GlobalCursorTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalCursorTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return GlobalCursorTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalCursorTemplateWorkflow:
    """Moves global cursor templates through their life cycle and keeps a journal of what it did."""

    store: GlobalCursorTemplateStore
    validator: GlobalCursorTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor template {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCursorTemplateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCursorTemplateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_cursor_template_workflow(
    store: GlobalCursorTemplateStore,
    clock: Clock,
) -> GlobalCursorTemplateWorkflow:
    return GlobalCursorTemplateWorkflow(
        store=store,
        validator=default_global_cursor_template_validator(),
        clock=clock,
        journal=[],
    )


def global_cursor_template_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def global_cursor_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21946.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21946.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_global_cursor_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_backfill_scores_for_template(items: list[LegacyBackfillScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_cursor_templates_from_score(items: list[LegacyBackfillScore]) -> list[GlobalCursorTemplate]:
    out: list[GlobalCursorTemplate] = []
    for item in items:
        derived = new_global_cursor_template(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_global_cursor_template(item: GlobalCursorTemplate) -> str:
    return regional_backfill_override_bucket(item.net_volume())
