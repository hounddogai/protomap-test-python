"""Batched shadow plans: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.override_item.legacy_feature_view_baseline import (
    LegacyFeatureViewBaseline,
    classify_legacy_feature_view_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedShadowPlanStatus(StrEnum):
    """Where a batched shadow plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedShadowPlan:
    """The record of a batched shadow plan and its current status."""

    code: str
    title: str
    floor_value: float
    owner_id: str
    ends_at: int
    duration_minutes: int
    freshness_hours: int
    created_at: int
    status: BatchedShadowPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedShadowPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedShadowPlanStatus) -> bool:
        match self.status:
            case BatchedShadowPlanStatus.OPEN:
                return next_ == BatchedShadowPlanStatus.IN_REVIEW or next_ == BatchedShadowPlanStatus.ARCHIVED
            case BatchedShadowPlanStatus.IN_REVIEW:
                return next_ == BatchedShadowPlanStatus.REOPENED or next_ == BatchedShadowPlanStatus.ARCHIVED
            case BatchedShadowPlanStatus.RESOLVED:
                return next_ == BatchedShadowPlanStatus.REOPENED or next_ == BatchedShadowPlanStatus.ARCHIVED
            case BatchedShadowPlanStatus.REOPENED:
                return next_ == BatchedShadowPlanStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedShadowPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched shadow plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.created_at) - self.floor_value, 2)

    def copy(self) -> BatchedShadowPlan:
        return BatchedShadowPlan(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            duration_minutes=self.duration_minutes,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_shadow_plan(code: str, title: str) -> BatchedShadowPlan:
    """Starts a batched shadow plan in status open."""
    return BatchedShadowPlan(
        code=code,
        title=title,
        floor_value=0.0,
        owner_id="",
        ends_at=0,
        duration_minutes=0,
        freshness_hours=0,
        created_at=0,
        status=BatchedShadowPlanStatus.OPEN,
    )


class BatchedShadowPlanRule(Protocol):
    """A rule a batched shadow plan must pass. Check returns its problems, or none."""

    def check(self, item: BatchedShadowPlan) -> list[str]: ...


@dataclass
class BatchedShadowPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedShadowPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class BatchedShadowPlanCodeLengthRule:
    max_length: int

    def check(self, item: BatchedShadowPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedShadowPlanRequiredCodeRule:
    message: str

    def check(self, item: BatchedShadowPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedShadowPlanRequiredOwnerIdRule:
    message: str

    def check(self, item: BatchedShadowPlan) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedShadowPlanValidator:
    """Runs every rule of a batched shadow plan."""

    rules: list[BatchedShadowPlanRule]

    def validate(self, item: BatchedShadowPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedShadowPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedShadowPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_shadow_plan_validator() -> BatchedShadowPlanValidator:
    return BatchedShadowPlanValidator(
        rules=[BatchedShadowPlanAllowedCodeRule(allowed=["regional", "default"]), BatchedShadowPlanCodeLengthRule(max_length=255), BatchedShadowPlanRequiredCodeRule(message="batched shadow plan needs a value"), BatchedShadowPlanRequiredOwnerIdRule(message="batched shadow plan needs this field")],
    )


class BatchedShadowPlanStore(Protocol):
    """Keeps batched shadow plans by code."""

    def find(self, code: str) -> BatchedShadowPlan | None: ...

    def save(self, item: BatchedShadowPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedShadowPlan]: ...


@dataclass
class MemoryBatchedShadowPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedShadowPlan]
    order: list[str]

    def find(self, code: str) -> BatchedShadowPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedShadowPlan) -> None:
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

    def list(self) -> list[BatchedShadowPlan]:
        out: list[BatchedShadowPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_shadow_plan_store() -> BatchedShadowPlanStore:
    return MemoryBatchedShadowPlanStore(items={}, order=[])


@dataclass
class CachedBatchedShadowPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedShadowPlanStore
    entries: dict[str, BatchedShadowPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedShadowPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedShadowPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedShadowPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedShadowPlan]:
        return self.inner.list()


def new_cached_batched_shadow_plan_store(
    inner: MemoryBatchedShadowPlanStore,
    ttl: int,
    clock: Clock,
) -> BatchedShadowPlanStore:
    return CachedBatchedShadowPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BatchedShadowPlanQuery:
    """Selects batched shadow plans. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedShadowPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedShadowPlan]) -> list[BatchedShadowPlan]:
        matched: list[BatchedShadowPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_shadow_plans(
    store: BatchedShadowPlanStore,
    query: BatchedShadowPlanQuery,
) -> list[BatchedShadowPlan]:
    return query.apply(store.list())


@dataclass
class BatchedShadowPlanReport:
    """Totals of batched shadow plans by title."""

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


def build_batched_shadow_plan_report(
    title: str,
    items: list[BatchedShadowPlan],
    clock: Clock,
) -> BatchedShadowPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedShadowPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedShadowPlanDesk:
    """Moves batched shadow plans through their life cycle and keeps a journal of what it did."""

    store: BatchedShadowPlanStore
    validator: BatchedShadowPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched shadow plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedShadowPlanStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched shadow plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedShadowPlanStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_shadow_plan_desk(store: BatchedShadowPlanStore, clock: Clock) -> BatchedShadowPlanDesk:
    return BatchedShadowPlanDesk(
        store=store,
        validator=default_batched_shadow_plan_validator(),
        clock=clock,
        journal=[],
    )


def probe_batched_shadow_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-shadow-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_shadow_plan_code(code: str) -> str:
    """Puts a batched shadow plan code in its canonical BSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BSP-"):
        return clean
    return f"BSP-{clean.replace(' ', '-')}"


def batched_shadow_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84910.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84910.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_feature_view_baselines_for_plan(items: list[LegacyFeatureViewBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_shadow_plans_from_baseline(items: list[LegacyFeatureViewBaseline]) -> list[BatchedShadowPlan]:
    out: list[BatchedShadowPlan] = []
    for item in items:
        derived = new_batched_shadow_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_batched_shadow_plan(item: BatchedShadowPlan) -> str:
    return classify_legacy_feature_view_baseline(item.weighted_value())
