"""Rolling retention budgets: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingRetentionBudgetStatus(StrEnum):
    """Where a rolling retention budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingRetentionBudget:
    """A rolling retention budget. Its code is unique within a tenant."""

    code: str
    label: str
    ends_at: int
    column: str
    schema_version: int
    notes: str
    partition: str
    tags: list[str]
    margin: float
    sequence: int
    status: RollingRetentionBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingRetentionBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingRetentionBudgetStatus) -> bool:
        match self.status:
            case RollingRetentionBudgetStatus.PLANNED:
                return next_ == RollingRetentionBudgetStatus.COMPLETED or next_ == RollingRetentionBudgetStatus.CANCELLED
            case RollingRetentionBudgetStatus.SCHEDULED:
                return next_ == RollingRetentionBudgetStatus.IN_PROGRESS or next_ == RollingRetentionBudgetStatus.COMPLETED
            case RollingRetentionBudgetStatus.IN_PROGRESS:
                return next_ == RollingRetentionBudgetStatus.COMPLETED or next_ == RollingRetentionBudgetStatus.CANCELLED
            case RollingRetentionBudgetStatus.COMPLETED:
                return next_ == RollingRetentionBudgetStatus.CANCELLED
        return False

    def move_to(self, next_: RollingRetentionBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling retention budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'rolling retention budget'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(float(self.schema_version) * self.margin, 2)

    def copy(self) -> RollingRetentionBudget:
        return RollingRetentionBudget(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            column=self.column,
            schema_version=self.schema_version,
            notes=self.notes,
            partition=self.partition,
            tags=self.tags,
            margin=self.margin,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_retention_budget(code: str, label: str) -> RollingRetentionBudget:
    """Starts a rolling retention budget in status planned."""
    return RollingRetentionBudget(
        code=code,
        label=label,
        ends_at=0,
        column="",
        schema_version=0,
        notes="",
        partition="",
        tags=[],
        margin=0.0,
        sequence=0,
        status=RollingRetentionBudgetStatus.PLANNED,
    )


class RollingRetentionBudgetRule(Protocol):
    """A rule a rolling retention budget must pass. Check returns its problems, or none."""

    def check(self, item: RollingRetentionBudget) -> list[str]: ...


@dataclass
class RollingRetentionBudgetLabelLengthRule:
    max_length: int

    def check(self, item: RollingRetentionBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingRetentionBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingRetentionBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class RollingRetentionBudgetCodePrefixRule:
    prefix: str

    def check(self, item: RollingRetentionBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingRetentionBudgetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingRetentionBudget) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingRetentionBudgetValidator:
    """Runs every rule of a rolling retention budget."""

    rules: list[RollingRetentionBudgetRule]

    def validate(self, item: RollingRetentionBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingRetentionBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingRetentionBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_retention_budget_validator() -> RollingRetentionBudgetValidator:
    return RollingRetentionBudgetValidator(
        rules=[RollingRetentionBudgetLabelLengthRule(max_length=3600), RollingRetentionBudgetAllowedCodeRule(allowed=["rolling"]), RollingRetentionBudgetCodePrefixRule(prefix="Q"), RollingRetentionBudgetEndsAtRangeRule(min=80, max=120)],
    )


class RollingRetentionBudgetStore(Protocol):
    """Keeps rolling retention budgets by code."""

    def find(self, code: str) -> RollingRetentionBudget | None: ...

    def save(self, item: RollingRetentionBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingRetentionBudget]: ...


@dataclass
class MemoryRollingRetentionBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingRetentionBudget]
    order: list[str]

    def find(self, code: str) -> RollingRetentionBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingRetentionBudget) -> None:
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

    def list(self) -> list[RollingRetentionBudget]:
        out: list[RollingRetentionBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_retention_budget_store() -> RollingRetentionBudgetStore:
    return MemoryRollingRetentionBudgetStore(items={}, order=[])


@dataclass
class CachedRollingRetentionBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingRetentionBudgetStore
    entries: dict[str, RollingRetentionBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingRetentionBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingRetentionBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingRetentionBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingRetentionBudget]:
        return self.inner.list()


def new_cached_rolling_retention_budget_store(
    inner: MemoryRollingRetentionBudgetStore,
    ttl: int,
    clock: Clock,
) -> RollingRetentionBudgetStore:
    return CachedRollingRetentionBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingRetentionBudgetQuery:
    """Selects rolling retention budgets. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingRetentionBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingRetentionBudget]) -> list[RollingRetentionBudget]:
        matched: list[RollingRetentionBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_retention_budgets(
    store: RollingRetentionBudgetStore,
    query: RollingRetentionBudgetQuery,
) -> list[RollingRetentionBudget]:
    return query.apply(store.list())


@dataclass
class RollingRetentionBudgetReport:
    """Totals of rolling retention budgets by label."""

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


def build_rolling_retention_budget_report(
    title: str,
    items: list[RollingRetentionBudget],
    clock: Clock,
) -> RollingRetentionBudgetReport:
    groups: dict[str, list[RollingRetentionBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingRetentionBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return RollingRetentionBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_retention_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def rolling_retention_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54567.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54567.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_retention_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
