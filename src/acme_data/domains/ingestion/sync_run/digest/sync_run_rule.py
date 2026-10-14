"""Sync run rules: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SyncRunRuleStatus(StrEnum):
    """Where a sync run rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SyncRunRule:
    """One sync run rule, with what the planners need to act on it."""

    code: str
    label: str
    model_id: str
    cost: float
    created_at: int
    source: str
    job_id: str
    reviewer: str
    external_ref: str
    grace_days: int
    priority: int
    status: SyncRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SyncRunRuleStatus) -> bool:
        match self.status:
            case SyncRunRuleStatus.CREATED:
                return next_ == SyncRunRuleStatus.VALIDATED or next_ == SyncRunRuleStatus.PUBLISHED
            case SyncRunRuleStatus.VALIDATED:
                match next_:
                    case SyncRunRuleStatus.PUBLISHED | SyncRunRuleStatus.RETIRED:
                        return True
                return False
            case SyncRunRuleStatus.PUBLISHED:
                match next_:
                    case SyncRunRuleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.created_at) - self.cost, 2)

    def copy(self) -> SyncRunRule:
        return SyncRunRule(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            cost=self.cost,
            created_at=self.created_at,
            source=self.source,
            job_id=self.job_id,
            reviewer=self.reviewer,
            external_ref=self.external_ref,
            grace_days=self.grace_days,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_sync_run_rule(code: str, label: str) -> SyncRunRule:
    """Starts a sync run rule in status created."""
    return SyncRunRule(
        code=code,
        label=label,
        model_id="",
        cost=0.0,
        created_at=0,
        source="",
        job_id="",
        reviewer="",
        external_ref="",
        grace_days=0,
        priority=0,
        status=SyncRunRuleStatus.CREATED,
    )


class SyncRunRuleRule(Protocol):
    """A rule a sync run rule must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunRule) -> list[str]: ...


@dataclass
class SyncRunRuleCostRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunRule) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class SyncRunRuleSourceLengthRule:
    max_length: int

    def check(self, item: SyncRunRule) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunRuleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SyncRunRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class SyncRunRuleValidator:
    """Runs every rule of a sync run rule."""

    rules: list[SyncRunRuleRule]

    def validate(self, item: SyncRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_rule_validator() -> SyncRunRuleValidator:
    return SyncRunRuleValidator(
        rules=[SyncRunRuleCostRangeRule(min=0.9, max=4639.4), SyncRunRuleSourceLengthRule(max_length=1000), SyncRunRuleAllowedLabelRule(allowed=["adaptive"])],
    )


class SyncRunRuleStore(Protocol):
    """Keeps sync run rules by code."""

    def find(self, code: str) -> SyncRunRule | None: ...

    def save(self, item: SyncRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunRule]: ...


@dataclass
class MemorySyncRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunRule]
    order: list[str]

    def find(self, code: str) -> SyncRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunRule) -> None:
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

    def list(self) -> list[SyncRunRule]:
        out: list[SyncRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_rule_store() -> SyncRunRuleStore:
    return MemorySyncRunRuleStore(items={}, order=[])


@dataclass
class CachedSyncRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunRuleStore
    entries: dict[str, SyncRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunRule]:
        return self.inner.list()


def new_cached_sync_run_rule_store(inner: MemorySyncRunRuleStore, ttl: int, clock: Clock) -> SyncRunRuleStore:
    return CachedSyncRunRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunRuleQuery:
    """Selects sync run rules. Empty fields match all."""

    source: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunRule]) -> list[SyncRunRule]:
        matched: list[SyncRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_rules(store: SyncRunRuleStore, query: SyncRunRuleQuery) -> list[SyncRunRule]:
    return query.apply(store.list())


@dataclass
class SyncRunRuleView:
    """How screens and exports show a sync run rule."""

    code: str
    label_text: str
    model_id: str
    cost_text: str
    created_at: str
    source: str
    job_id_text: str
    reviewer: str
    external_ref: str
    grace_days_text: str
    priority: str
    status_label: str


def to_sync_run_rule_view(item: SyncRunRule) -> SyncRunRuleView:
    return SyncRunRuleView(
        code=item.code,
        label_text=truncate(item.label, 80),
        model_id=item.model_id,
        cost_text=format(item.cost, ".2f"),
        created_at=str(item.created_at),
        source=item.source,
        job_id_text=item.job_id,
        reviewer=truncate(item.reviewer, 64),
        external_ref=item.external_ref,
        grace_days_text=str(item.grace_days),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_rule_views(items: list[SyncRunRule]) -> list[SyncRunRuleView]:
    views: list[SyncRunRuleView] = []
    for item in items:
        views.append(to_sync_run_rule_view(item))
    return views


def sum_sync_run_rule_view(view: SyncRunRuleView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_created_at = int(view.created_at)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_cost + float(parsed_created_at) + float(parsed_grace_days)


@dataclass
class SyncRunRuleReport:
    """Totals of sync run rules by source."""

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


def build_sync_run_rule_report(title: str, items: list[SyncRunRule], clock: Clock) -> SyncRunRuleReport:
    groups: dict[str, list[SyncRunRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return SyncRunRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_sync_run_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
