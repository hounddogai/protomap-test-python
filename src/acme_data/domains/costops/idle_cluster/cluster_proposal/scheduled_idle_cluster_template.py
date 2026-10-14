"""Scheduled idle cluster templates: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledIdleClusterTemplateStatus(StrEnum):
    """Where a scheduled idle cluster template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledIdleClusterTemplate:
    """The record of a scheduled idle cluster template and its current status."""

    code: str
    label: str
    channel: str
    updated_at: int
    rate: float
    column: str
    starts_at: int
    status: ScheduledIdleClusterTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIdleClusterTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledIdleClusterTemplateStatus) -> bool:
        match self.status:
            case ScheduledIdleClusterTemplateStatus.PROPOSED:
                return next_ == ScheduledIdleClusterTemplateStatus.REJECTED or next_ == ScheduledIdleClusterTemplateStatus.WITHDRAWN
            case ScheduledIdleClusterTemplateStatus.APPROVED:
                return next_ == ScheduledIdleClusterTemplateStatus.REJECTED or next_ == ScheduledIdleClusterTemplateStatus.WITHDRAWN
            case ScheduledIdleClusterTemplateStatus.REJECTED:
                return next_ == ScheduledIdleClusterTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledIdleClusterTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled idle cluster template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(float(self.updated_at) + float(self.starts_at), 2)

    def copy(self) -> ScheduledIdleClusterTemplate:
        return ScheduledIdleClusterTemplate(
            code=self.code,
            label=self.label,
            channel=self.channel,
            updated_at=self.updated_at,
            rate=self.rate,
            column=self.column,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_idle_cluster_template(code: str, label: str) -> ScheduledIdleClusterTemplate:
    """Starts a scheduled idle cluster template in status proposed."""
    return ScheduledIdleClusterTemplate(
        code=code,
        label=label,
        channel="",
        updated_at=0,
        rate=0.0,
        column="",
        starts_at=0,
        status=ScheduledIdleClusterTemplateStatus.PROPOSED,
    )


class ScheduledIdleClusterTemplateRule(Protocol):
    """A rule a scheduled idle cluster template must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIdleClusterTemplate) -> list[str]: ...


@dataclass
class ScheduledIdleClusterTemplateLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterTemplateChannelLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterTemplate) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterTemplateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledIdleClusterTemplate) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledIdleClusterTemplateRequiredCodeRule:
    message: str

    def check(self, item: ScheduledIdleClusterTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIdleClusterTemplateValidator:
    """Runs every rule of a scheduled idle cluster template."""

    rules: list[ScheduledIdleClusterTemplateRule]

    def validate(self, item: ScheduledIdleClusterTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledIdleClusterTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIdleClusterTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_idle_cluster_template_validator() -> ScheduledIdleClusterTemplateValidator:
    return ScheduledIdleClusterTemplateValidator(
        rules=[ScheduledIdleClusterTemplateLabelLengthRule(max_length=80), ScheduledIdleClusterTemplateChannelLengthRule(max_length=255), ScheduledIdleClusterTemplateUpdatedAtRangeRule(min=16, max=64), ScheduledIdleClusterTemplateRequiredCodeRule(message="scheduled idle cluster template needs an entry")],
    )


class ScheduledIdleClusterTemplateStore(Protocol):
    """Keeps scheduled idle cluster templates by code."""

    def find(self, code: str) -> ScheduledIdleClusterTemplate | None: ...

    def save(self, item: ScheduledIdleClusterTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIdleClusterTemplate]: ...


@dataclass
class MemoryScheduledIdleClusterTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIdleClusterTemplate]
    order: list[str]

    def find(self, code: str) -> ScheduledIdleClusterTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIdleClusterTemplate) -> None:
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

    def list(self) -> list[ScheduledIdleClusterTemplate]:
        out: list[ScheduledIdleClusterTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_idle_cluster_template_store() -> ScheduledIdleClusterTemplateStore:
    return MemoryScheduledIdleClusterTemplateStore(items={}, order=[])


@dataclass
class CachedScheduledIdleClusterTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIdleClusterTemplateStore
    entries: dict[str, ScheduledIdleClusterTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIdleClusterTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIdleClusterTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIdleClusterTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIdleClusterTemplate]:
        return self.inner.list()


def new_cached_scheduled_idle_cluster_template_store(
    inner: MemoryScheduledIdleClusterTemplateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIdleClusterTemplateStore:
    return CachedScheduledIdleClusterTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIdleClusterTemplateQuery:
    """Selects scheduled idle cluster templates. Empty fields match all."""

    channel: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIdleClusterTemplate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIdleClusterTemplate]) -> list[ScheduledIdleClusterTemplate]:
        matched: list[ScheduledIdleClusterTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_idle_cluster_templates(
    store: ScheduledIdleClusterTemplateStore,
    query: ScheduledIdleClusterTemplateQuery,
) -> list[ScheduledIdleClusterTemplate]:
    return query.apply(store.list())


@dataclass
class ScheduledIdleClusterTemplateView:
    """How screens and exports show a scheduled idle cluster template."""

    code_text: str
    label: str
    channel_text: str
    updated_at: str
    rate_text: str
    column: str
    starts_at_text: str
    status_label: str


def to_scheduled_idle_cluster_template_view(item: ScheduledIdleClusterTemplate) -> ScheduledIdleClusterTemplateView:
    return ScheduledIdleClusterTemplateView(
        code_text=item.code,
        label=truncate(item.label, 120),
        channel_text=item.channel,
        updated_at=str(item.updated_at),
        rate_text=format(item.rate, ".2f"),
        column=item.column,
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_idle_cluster_template_views(
    items: list[ScheduledIdleClusterTemplate],
) -> list[ScheduledIdleClusterTemplateView]:
    views: list[ScheduledIdleClusterTemplateView] = []
    for item in items:
        views.append(to_scheduled_idle_cluster_template_view(item))
    return views


def sum_scheduled_idle_cluster_template_view(view: ScheduledIdleClusterTemplateView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_rate = float(view.rate_text)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_updated_at) + parsed_rate + float(parsed_starts_at)


@dataclass
class ScheduledIdleClusterTemplateReport:
    """Totals of scheduled idle cluster templates by channel."""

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


def build_scheduled_idle_cluster_template_report(
    title: str,
    items: list[ScheduledIdleClusterTemplate],
    clock: Clock,
) -> ScheduledIdleClusterTemplateReport:
    groups: dict[str, list[ScheduledIdleClusterTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledIdleClusterTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return ScheduledIdleClusterTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledIdleClusterTemplateManager:
    """Moves scheduled idle cluster templates through their life cycle and keeps a journal of what it did."""

    store: ScheduledIdleClusterTemplateStore
    validator: ScheduledIdleClusterTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled idle cluster template {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledIdleClusterTemplateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled idle cluster template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledIdleClusterTemplateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_scheduled_idle_cluster_template_manager(
    store: ScheduledIdleClusterTemplateStore,
    clock: Clock,
) -> ScheduledIdleClusterTemplateManager:
    return ScheduledIdleClusterTemplateManager(
        store=store,
        validator=default_scheduled_idle_cluster_template_validator(),
        clock=clock,
        journal=[],
    )


def classify_scheduled_idle_cluster_template(score: float) -> str:
    """Names the band a scheduled idle cluster template score falls in."""
    if score < 4.8:
        return "elevated"
    if score < 14.8:
        return "ok"
    if score < 35.4:
        return "medium"
    if score < 74.2:
        return "minimal"
    return "low"


def scheduled_idle_cluster_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
