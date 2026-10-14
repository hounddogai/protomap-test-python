"""Fallback schema baselines: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackSchemaBaselineStatus(StrEnum):
    """Where a fallback schema baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackSchemaBaseline:
    """A fallback schema baseline. Its code is unique within a tenant."""

    code: str
    label: str
    expires_at: int
    ratio: float
    description: str
    pinned: bool
    channel: str
    budget: float
    source: str
    model_id: str
    bytes_scanned: int
    status: FallbackSchemaBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackSchemaBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackSchemaBaselineStatus) -> bool:
        match self.status:
            case FallbackSchemaBaselineStatus.OPEN:
                match next_:
                    case FallbackSchemaBaselineStatus.ARCHIVED:
                        return True
                return False
            case FallbackSchemaBaselineStatus.IN_REVIEW:
                match next_:
                    case FallbackSchemaBaselineStatus.RESOLVED | FallbackSchemaBaselineStatus.REOPENED:
                        return True
                return False
            case FallbackSchemaBaselineStatus.RESOLVED:
                return next_ == FallbackSchemaBaselineStatus.REOPENED
            case FallbackSchemaBaselineStatus.REOPENED:
                match next_:
                    case FallbackSchemaBaselineStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackSchemaBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schema baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'fallback schema baseline'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.bytes_scanned), 2)

    def copy(self) -> FallbackSchemaBaseline:
        return FallbackSchemaBaseline(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            ratio=self.ratio,
            description=self.description,
            pinned=self.pinned,
            channel=self.channel,
            budget=self.budget,
            source=self.source,
            model_id=self.model_id,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_schema_baseline(code: str, label: str) -> FallbackSchemaBaseline:
    """Starts a fallback schema baseline in status open."""
    return FallbackSchemaBaseline(
        code=code,
        label=label,
        expires_at=0,
        ratio=0.0,
        description="",
        pinned=False,
        channel="",
        budget=0.0,
        source="",
        model_id="",
        bytes_scanned=0,
        status=FallbackSchemaBaselineStatus.OPEN,
    )


class FallbackSchemaBaselineRule(Protocol):
    """A rule a fallback schema baseline must pass. Check returns its problems, or none."""

    def check(self, item: FallbackSchemaBaseline) -> list[str]: ...


@dataclass
class FallbackSchemaBaselineLabelLengthRule:
    max_length: int

    def check(self, item: FallbackSchemaBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSchemaBaselineRequiredLabelRule:
    message: str

    def check(self, item: FallbackSchemaBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackSchemaBaselineCodeLengthRule:
    max_length: int

    def check(self, item: FallbackSchemaBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSchemaBaselinePinnedGuardRule:
    limit: int

    def check(self, item: FallbackSchemaBaseline) -> list[str]:
        if item.pinned and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class FallbackSchemaBaselineRequiredChannelRule:
    message: str

    def check(self, item: FallbackSchemaBaseline) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackSchemaBaselineValidator:
    """Runs every rule of a fallback schema baseline."""

    rules: list[FallbackSchemaBaselineRule]

    def validate(self, item: FallbackSchemaBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackSchemaBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackSchemaBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schema_baseline_validator() -> FallbackSchemaBaselineValidator:
    return FallbackSchemaBaselineValidator(
        rules=[FallbackSchemaBaselineLabelLengthRule(max_length=255), FallbackSchemaBaselineRequiredLabelRule(message="fallback schema baseline needs this field"), FallbackSchemaBaselineCodeLengthRule(max_length=120), FallbackSchemaBaselinePinnedGuardRule(limit=86400), FallbackSchemaBaselineRequiredChannelRule(message="fallback schema baseline needs a value")],
    )


class FallbackSchemaBaselineStore(Protocol):
    """Keeps fallback schema baselines by code."""

    def find(self, code: str) -> FallbackSchemaBaseline | None: ...

    def save(self, item: FallbackSchemaBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackSchemaBaseline]: ...


@dataclass
class MemoryFallbackSchemaBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackSchemaBaseline]
    order: list[str]

    def find(self, code: str) -> FallbackSchemaBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackSchemaBaseline) -> None:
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

    def list(self) -> list[FallbackSchemaBaseline]:
        out: list[FallbackSchemaBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_schema_baseline_store() -> FallbackSchemaBaselineStore:
    return MemoryFallbackSchemaBaselineStore(items={}, order=[])


@dataclass
class CachedFallbackSchemaBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackSchemaBaselineStore
    entries: dict[str, FallbackSchemaBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackSchemaBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackSchemaBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackSchemaBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackSchemaBaseline]:
        return self.inner.list()


def new_cached_fallback_schema_baseline_store(
    inner: MemoryFallbackSchemaBaselineStore,
    ttl: int,
    clock: Clock,
) -> FallbackSchemaBaselineStore:
    return CachedFallbackSchemaBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackSchemaBaselineQuery:
    """Selects fallback schema baselines. Empty fields match all."""

    channel: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackSchemaBaseline) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackSchemaBaseline]) -> list[FallbackSchemaBaseline]:
        matched: list[FallbackSchemaBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_schema_baselines(
    store: FallbackSchemaBaselineStore,
    query: FallbackSchemaBaselineQuery,
) -> list[FallbackSchemaBaseline]:
    return query.apply(store.list())


@dataclass
class FallbackSchemaBaselineView:
    """How screens and exports show a fallback schema baseline."""

    code_text: str
    label_text: str
    expires_at: str
    ratio: str
    description_text: str
    pinned: str
    channel: str
    budget_text: str
    source_text: str
    model_id: str
    bytes_scanned: str
    status_label: str


def to_fallback_schema_baseline_view(item: FallbackSchemaBaseline) -> FallbackSchemaBaselineView:
    return FallbackSchemaBaselineView(
        code_text=truncate(item.code, 80),
        label_text=truncate(item.label, 64),
        expires_at=str(item.expires_at),
        ratio=format(item.ratio, ".2f"),
        description_text=item.description,
        pinned=f"{item.pinned}",
        channel=item.channel,
        budget_text=format(item.budget, ".2f"),
        source_text=truncate(item.source, 120),
        model_id=item.model_id,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_schema_baseline_views(items: list[FallbackSchemaBaseline]) -> list[FallbackSchemaBaselineView]:
    views: list[FallbackSchemaBaselineView] = []
    for item in items:
        views.append(to_fallback_schema_baseline_view(item))
    return views


def sum_fallback_schema_baseline_view(view: FallbackSchemaBaselineView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_ratio = float(view.ratio)
    parsed_budget = float(view.budget_text)
    return float(parsed_expires_at) + parsed_ratio + parsed_budget


@dataclass
class FallbackSchemaBaselineReport:
    """Totals of fallback schema baselines by channel."""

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


def build_fallback_schema_baseline_report(
    title: str,
    items: list[FallbackSchemaBaseline],
    clock: Clock,
) -> FallbackSchemaBaselineReport:
    groups: dict[str, list[FallbackSchemaBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackSchemaBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return FallbackSchemaBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackSchemaBaselineWorkflow:
    """Moves fallback schema baselines through their life cycle and keeps a journal of what it did."""

    store: FallbackSchemaBaselineStore
    validator: FallbackSchemaBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackSchemaBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackSchemaBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_fallback_schema_baseline_workflow(
    store: FallbackSchemaBaselineStore,
    clock: Clock,
) -> FallbackSchemaBaselineWorkflow:
    return FallbackSchemaBaselineWorkflow(
        store=store,
        validator=default_fallback_schema_baseline_validator(),
        clock=clock,
        journal=[],
    )


def fallback_schema_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def fallback_schema_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_schema_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
