"""Legacy view rules: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.segment.legacy_dimension_ledger import (
    normalize_legacy_dimension_ledger_code,
)
from acme_data.domains.semantic.dimension.segment.seasonal_dimension_manifest import SeasonalDimensionManifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyViewRuleStatus(StrEnum):
    """Where a legacy view rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyViewRule:
    """A legacy view rule. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    created_at: int
    quantity: int
    segment: str
    null_ratio: float
    status: LegacyViewRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyViewRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyViewRuleStatus) -> bool:
        match self.status:
            case LegacyViewRuleStatus.DRAFT:
                return next_ == LegacyViewRuleStatus.CLOSED
            case LegacyViewRuleStatus.PENDING:
                return next_ == LegacyViewRuleStatus.SUSPENDED
            case LegacyViewRuleStatus.ACTIVE:
                return next_ == LegacyViewRuleStatus.SUSPENDED or next_ == LegacyViewRuleStatus.CLOSED
            case LegacyViewRuleStatus.SUSPENDED:
                return next_ == LegacyViewRuleStatus.CLOSED
        return False

    def move_to(self, next_: LegacyViewRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy view rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(float(self.created_at) - float(self.quantity), 2)

    def copy(self) -> LegacyViewRule:
        return LegacyViewRule(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            created_at=self.created_at,
            quantity=self.quantity,
            segment=self.segment,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_view_rule(code: str, name: str) -> LegacyViewRule:
    """Starts a legacy view rule in status draft."""
    return LegacyViewRule(
        code=code,
        name=name,
        ceiling=0.0,
        created_at=0,
        quantity=0,
        segment="",
        null_ratio=0.0,
        status=LegacyViewRuleStatus.DRAFT,
    )


class LegacyViewRuleRule(Protocol):
    """A rule a legacy view rule must pass. Check returns its problems, or none."""

    def check(self, item: LegacyViewRule) -> list[str]: ...


@dataclass
class LegacyViewRuleRequiredNameRule:
    message: str

    def check(self, item: LegacyViewRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyViewRuleAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: LegacyViewRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is not allowed"]
        return []


@dataclass
class LegacyViewRuleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LegacyViewRule) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyViewRuleValidator:
    """Runs every rule of a legacy view rule."""

    rules: list[LegacyViewRuleRule]

    def validate(self, item: LegacyViewRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyViewRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyViewRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_view_rule_validator() -> LegacyViewRuleValidator:
    return LegacyViewRuleValidator(
        rules=[LegacyViewRuleRequiredNameRule(message="legacy view rule needs an entry"), LegacyViewRuleAllowedSegmentRule(allowed=["batched"]), LegacyViewRuleNullRatioRangeRule(min=1.9, max=1313.8)],
    )


class LegacyViewRuleStore(Protocol):
    """Keeps legacy view rules by code."""

    def find(self, code: str) -> LegacyViewRule | None: ...

    def save(self, item: LegacyViewRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyViewRule]: ...


@dataclass
class MemoryLegacyViewRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyViewRule]
    order: list[str]

    def find(self, code: str) -> LegacyViewRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyViewRule) -> None:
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

    def list(self) -> list[LegacyViewRule]:
        out: list[LegacyViewRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_view_rule_store() -> LegacyViewRuleStore:
    return MemoryLegacyViewRuleStore(items={}, order=[])


@dataclass
class CachedLegacyViewRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyViewRuleStore
    entries: dict[str, LegacyViewRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyViewRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyViewRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyViewRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyViewRule]:
        return self.inner.list()


def new_cached_legacy_view_rule_store(
    inner: MemoryLegacyViewRuleStore,
    ttl: int,
    clock: Clock,
) -> LegacyViewRuleStore:
    return CachedLegacyViewRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyViewRuleQuery:
    """Selects legacy view rules. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyViewRule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyViewRule]) -> list[LegacyViewRule]:
        matched: list[LegacyViewRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_view_rules(store: LegacyViewRuleStore, query: LegacyViewRuleQuery) -> list[LegacyViewRule]:
    return query.apply(store.list())


@dataclass
class LegacyViewRuleView:
    """How screens and exports show a legacy view rule."""

    code: str
    name: str
    ceiling: str
    created_at: str
    quantity: str
    segment: str
    null_ratio_text: str
    status_label: str


def to_legacy_view_rule_view(item: LegacyViewRule) -> LegacyViewRuleView:
    return LegacyViewRuleView(
        code=item.code,
        name=truncate(item.name, 64),
        ceiling=format(item.ceiling, ".2f"),
        created_at=str(item.created_at),
        quantity=str(item.quantity),
        segment=item.segment,
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_view_rule_views(items: list[LegacyViewRule]) -> list[LegacyViewRuleView]:
    views: list[LegacyViewRuleView] = []
    for item in items:
        views.append(to_legacy_view_rule_view(item))
    return views


def sum_legacy_view_rule_view(view: LegacyViewRuleView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_created_at = int(view.created_at)
    parsed_quantity = int(view.quantity)
    return parsed_ceiling + float(parsed_created_at) + float(parsed_quantity)


@dataclass
class LegacyViewRuleReport:
    """Totals of legacy view rules by segment."""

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


def build_legacy_view_rule_report(title: str, items: list[LegacyViewRule], clock: Clock) -> LegacyViewRuleReport:
    groups: dict[str, list[LegacyViewRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyViewRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return LegacyViewRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyViewRuleManager:
    """Moves legacy view rules through their life cycle and keeps a journal of what it did."""

    store: LegacyViewRuleStore
    validator: LegacyViewRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy view rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyViewRuleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy view rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyViewRuleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_view_rule_manager(store: LegacyViewRuleStore, clock: Clock) -> LegacyViewRuleManager:
    return LegacyViewRuleManager(
        store=store,
        validator=default_legacy_view_rule_validator(),
        clock=clock,
        journal=[],
    )


def legacy_view_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_legacy_view_rule_code(code: str) -> str:
    """Puts a legacy view rule code in its canonical LVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LVR-"):
        return clean
    return f"LVR-{clean.replace(' ', '-')}"


def summarize_seasonal_dimension_manifests_for_rule(items: list[SeasonalDimensionManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_legacy_view_rules_from_manifest(items: list[SeasonalDimensionManifest]) -> list[LegacyViewRule]:
    out: list[LegacyViewRule] = []
    for item in items:
        derived = new_legacy_view_rule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_legacy_view_rule(item: LegacyViewRule) -> str:
    return normalize_legacy_dimension_ledger_code(item.code)
