"""Lenient retention rules: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_proposal.adaptive_access_request_proposal import (
    adaptive_access_request_proposal_weight,
)
from acme_data.domains.governance.access_request.request_proposal.legacy_access_request_preference import (
    LegacyAccessRequestPreference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientRetentionRuleStatus(StrEnum):
    """Where a lenient retention rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientRetentionRule:
    """A lenient retention rule. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    null_ratio: float
    owner_id: str
    grace_days: int
    description: str
    updated_at: int
    ceiling: float
    status: LenientRetentionRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRetentionRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientRetentionRuleStatus) -> bool:
        match self.status:
            case LenientRetentionRuleStatus.IDLE:
                match next_:
                    case LenientRetentionRuleStatus.READY | LenientRetentionRuleStatus.DRAINING:
                        return True
                return False
            case LenientRetentionRuleStatus.WARMING:
                return next_ == LenientRetentionRuleStatus.DRAINING or next_ == LenientRetentionRuleStatus.STOPPED
            case LenientRetentionRuleStatus.READY:
                return next_ == LenientRetentionRuleStatus.DRAINING or next_ == LenientRetentionRuleStatus.STOPPED
            case LenientRetentionRuleStatus.DRAINING:
                return next_ == LenientRetentionRuleStatus.STOPPED
        return False

    def move_to(self, next_: LenientRetentionRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient retention rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(float(self.updated_at) * self.ceiling, 2)

    def copy(self) -> LenientRetentionRule:
        return LenientRetentionRule(
            code=self.code,
            label=self.label,
            budget=self.budget,
            null_ratio=self.null_ratio,
            owner_id=self.owner_id,
            grace_days=self.grace_days,
            description=self.description,
            updated_at=self.updated_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_retention_rule(code: str, label: str) -> LenientRetentionRule:
    """Starts a lenient retention rule in status idle."""
    return LenientRetentionRule(
        code=code,
        label=label,
        budget=0.0,
        null_ratio=0.0,
        owner_id="",
        grace_days=0,
        description="",
        updated_at=0,
        ceiling=0.0,
        status=LenientRetentionRuleStatus.IDLE,
    )


class LenientRetentionRuleRule(Protocol):
    """A rule a lenient retention rule must pass. Check returns its problems, or none."""

    def check(self, item: LenientRetentionRule) -> list[str]: ...


@dataclass
class LenientRetentionRuleDescriptionLengthRule:
    max_length: int

    def check(self, item: LenientRetentionRule) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRetentionRuleOwnerIdLengthRule:
    max_length: int

    def check(self, item: LenientRetentionRule) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRetentionRuleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LenientRetentionRule) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRetentionRuleValidator:
    """Runs every rule of a lenient retention rule."""

    rules: list[LenientRetentionRuleRule]

    def validate(self, item: LenientRetentionRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRetentionRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRetentionRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_retention_rule_validator() -> LenientRetentionRuleValidator:
    return LenientRetentionRuleValidator(
        rules=[LenientRetentionRuleDescriptionLengthRule(max_length=120), LenientRetentionRuleOwnerIdLengthRule(max_length=1000), LenientRetentionRuleBudgetRangeRule(min=3.0, max=1437.6)],
    )


class LenientRetentionRuleStore(Protocol):
    """Keeps lenient retention rules by code."""

    def find(self, code: str) -> LenientRetentionRule | None: ...

    def save(self, item: LenientRetentionRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRetentionRule]: ...


@dataclass
class MemoryLenientRetentionRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRetentionRule]
    order: list[str]

    def find(self, code: str) -> LenientRetentionRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRetentionRule) -> None:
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

    def list(self) -> list[LenientRetentionRule]:
        out: list[LenientRetentionRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_retention_rule_store() -> LenientRetentionRuleStore:
    return MemoryLenientRetentionRuleStore(items={}, order=[])


@dataclass
class CachedLenientRetentionRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRetentionRuleStore
    entries: dict[str, LenientRetentionRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRetentionRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRetentionRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRetentionRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRetentionRule]:
        return self.inner.list()


def new_cached_lenient_retention_rule_store(
    inner: MemoryLenientRetentionRuleStore,
    ttl: int,
    clock: Clock,
) -> LenientRetentionRuleStore:
    return CachedLenientRetentionRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRetentionRuleQuery:
    """Selects lenient retention rules. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRetentionRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRetentionRule]) -> list[LenientRetentionRule]:
        matched: list[LenientRetentionRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_retention_rules(
    store: LenientRetentionRuleStore,
    query: LenientRetentionRuleQuery,
) -> list[LenientRetentionRule]:
    return query.apply(store.list())


@dataclass
class LenientRetentionRuleView:
    """How screens and exports show a lenient retention rule."""

    code: str
    label: str
    budget: str
    null_ratio: str
    owner_id: str
    grace_days: str
    description: str
    updated_at: str
    ceiling_text: str
    status_label: str


def to_lenient_retention_rule_view(item: LenientRetentionRule) -> LenientRetentionRuleView:
    return LenientRetentionRuleView(
        code=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        owner_id=item.owner_id,
        grace_days=str(item.grace_days),
        description=item.description,
        updated_at=str(item.updated_at),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_retention_rule_views(items: list[LenientRetentionRule]) -> list[LenientRetentionRuleView]:
    views: list[LenientRetentionRuleView] = []
    for item in items:
        views.append(to_lenient_retention_rule_view(item))
    return views


def sum_lenient_retention_rule_view(view: LenientRetentionRuleView) -> float:
    parsed_budget = float(view.budget)
    parsed_null_ratio = float(view.null_ratio)
    parsed_grace_days = int(view.grace_days)
    return parsed_budget + parsed_null_ratio + float(parsed_grace_days)


@dataclass
class LenientRetentionRuleReport:
    """Totals of lenient retention rules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_retention_rule_report(
    title: str,
    items: list[LenientRetentionRule],
    clock: Clock,
) -> LenientRetentionRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return LenientRetentionRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientRetentionRuleDesk:
    """Moves lenient retention rules through their life cycle and keeps a journal of what it did."""

    store: LenientRetentionRuleStore
    validator: LenientRetentionRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient retention rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientRetentionRuleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient retention rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientRetentionRuleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_retention_rule_desk(store: LenientRetentionRuleStore, clock: Clock) -> LenientRetentionRuleDesk:
    return LenientRetentionRuleDesk(
        store=store,
        validator=default_lenient_retention_rule_validator(),
        clock=clock,
        journal=[],
    )


def lenient_retention_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_retention_rule(score: float) -> str:
    """Names the band a lenient retention rule score falls in."""
    if score < 7.5:
        return "watch"
    if score < 23.7:
        return "medium"
    return "low"


def summarize_legacy_access_request_preferences_for_rule(
    items: list[LegacyAccessRequestPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_lenient_retention_rules_from_preference(
    items: list[LegacyAccessRequestPreference],
) -> list[LenientRetentionRule]:
    out: list[LenientRetentionRule] = []
    for item in items:
        derived = new_lenient_retention_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_lenient_retention_rule(item: LenientRetentionRule) -> float:
    return adaptive_access_request_proposal_weight(6, True)
