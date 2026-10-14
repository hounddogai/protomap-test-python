"""Scheduled backfill budgets: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledBackfillBudgetStatus(StrEnum):
    """Where a scheduled backfill budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledBackfillBudget:
    """The record of a scheduled backfill budget and its current status."""

    code: str
    name: str
    locale: str
    approved: bool
    ends_at: int
    attempts: int
    capacity: int
    status: ScheduledBackfillBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledBackfillBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledBackfillBudgetStatus) -> bool:
        match self.status:
            case ScheduledBackfillBudgetStatus.CREATED:
                return next_ == ScheduledBackfillBudgetStatus.PUBLISHED or next_ == ScheduledBackfillBudgetStatus.RETIRED
            case ScheduledBackfillBudgetStatus.VALIDATED:
                match next_:
                    case ScheduledBackfillBudgetStatus.PUBLISHED:
                        return True
                return False
            case ScheduledBackfillBudgetStatus.PUBLISHED:
                match next_:
                    case ScheduledBackfillBudgetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledBackfillBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled backfill budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.capacity) + float(self.ends_at), 2)

    def copy(self) -> ScheduledBackfillBudget:
        return ScheduledBackfillBudget(
            code=self.code,
            name=self.name,
            locale=self.locale,
            approved=self.approved,
            ends_at=self.ends_at,
            attempts=self.attempts,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_backfill_budget(code: str, name: str) -> ScheduledBackfillBudget:
    """Starts a scheduled backfill budget in status created."""
    return ScheduledBackfillBudget(
        code=code,
        name=name,
        locale="",
        approved=False,
        ends_at=0,
        attempts=0,
        capacity=0,
        status=ScheduledBackfillBudgetStatus.CREATED,
    )


class ScheduledBackfillBudgetRule(Protocol):
    """A rule a scheduled backfill budget must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledBackfillBudget) -> list[str]: ...


@dataclass
class ScheduledBackfillBudgetApprovedGuardRule:
    limit: int

    def check(self, item: ScheduledBackfillBudget) -> list[str]:
        if item.approved and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class ScheduledBackfillBudgetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledBackfillBudget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledBackfillBudgetAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledBackfillBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class ScheduledBackfillBudgetRequiredCodeRule:
    message: str

    def check(self, item: ScheduledBackfillBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBackfillBudgetNameLengthRule:
    max_length: int

    def check(self, item: ScheduledBackfillBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledBackfillBudgetRequiredLocaleRule:
    message: str

    def check(self, item: ScheduledBackfillBudget) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBackfillBudgetValidator:
    """Runs every rule of a scheduled backfill budget."""

    rules: list[ScheduledBackfillBudgetRule]

    def validate(self, item: ScheduledBackfillBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledBackfillBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledBackfillBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_backfill_budget_validator() -> ScheduledBackfillBudgetValidator:
    return ScheduledBackfillBudgetValidator(
        rules=[ScheduledBackfillBudgetApprovedGuardRule(limit=120), ScheduledBackfillBudgetCapacityRangeRule(min=32, max=86400), ScheduledBackfillBudgetAllowedNameRule(allowed=["capped"]), ScheduledBackfillBudgetRequiredCodeRule(message="scheduled backfill budget needs this field"), ScheduledBackfillBudgetNameLengthRule(max_length=86400), ScheduledBackfillBudgetRequiredLocaleRule(message="scheduled backfill budget needs an entry")],
    )


class ScheduledBackfillBudgetStore(Protocol):
    """Keeps scheduled backfill budgets by code."""

    def find(self, code: str) -> ScheduledBackfillBudget | None: ...

    def save(self, item: ScheduledBackfillBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledBackfillBudget]: ...


@dataclass
class MemoryScheduledBackfillBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledBackfillBudget]
    order: list[str]

    def find(self, code: str) -> ScheduledBackfillBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledBackfillBudget) -> None:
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

    def list(self) -> list[ScheduledBackfillBudget]:
        out: list[ScheduledBackfillBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_backfill_budget_store() -> ScheduledBackfillBudgetStore:
    return MemoryScheduledBackfillBudgetStore(items={}, order=[])


@dataclass
class CachedScheduledBackfillBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledBackfillBudgetStore
    entries: dict[str, ScheduledBackfillBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledBackfillBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledBackfillBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledBackfillBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledBackfillBudget]:
        return self.inner.list()


def new_cached_scheduled_backfill_budget_store(
    inner: MemoryScheduledBackfillBudgetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledBackfillBudgetStore:
    return CachedScheduledBackfillBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledBackfillBudgetQuery:
    """Selects scheduled backfill budgets. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledBackfillBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledBackfillBudget]) -> list[ScheduledBackfillBudget]:
        matched: list[ScheduledBackfillBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_backfill_budgets(
    store: ScheduledBackfillBudgetStore,
    query: ScheduledBackfillBudgetQuery,
) -> list[ScheduledBackfillBudget]:
    return query.apply(store.list())


class ScheduledBackfillBudgetModifier(Protocol):
    """One step of the scheduled backfill budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledBackfillBudget, value: float) -> float: ...


@dataclass
class LocaleScheduledBackfillBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ScheduledBackfillBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledBackfillBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledBackfillBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledBackfillBudgetEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ScheduledBackfillBudget, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredScheduledBackfillBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledBackfillBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledBackfillBudgetEngine:
    """Runs the scheduled backfill budget steps in order and keeps a trace of each."""

    steps: list[ScheduledBackfillBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledBackfillBudget) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ScheduledBackfillBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_backfill_budget_engine() -> ScheduledBackfillBudgetEngine:
    return ScheduledBackfillBudgetEngine(
        steps=[LocaleScheduledBackfillBudgetAdjuster(factors={"south": 1.09, "north": 1.08, "online": 0.78}), RoundingScheduledBackfillBudgetAdjuster(step=0.1), ScheduledBackfillBudgetEndsAtOffsetAdjuster(weight=0.27), TieredScheduledBackfillBudgetAdjuster(bounds=[837.0, 5777.0], rates=[1.13, 1.0])],
        trace=[],
        floor=1.6,
        ceiling=4292.1,
    )


@dataclass
class ScheduledBackfillBudgetReport:
    """Totals of scheduled backfill budgets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_scheduled_backfill_budget_report(
    title: str,
    items: list[ScheduledBackfillBudget],
    clock: Clock,
) -> ScheduledBackfillBudgetReport:
    groups: dict[str, list[ScheduledBackfillBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledBackfillBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return ScheduledBackfillBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_backfill_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_backfill_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_backfill_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90355.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90355.0:
            break
        spent += amount
        accepted += 1
    return accepted
