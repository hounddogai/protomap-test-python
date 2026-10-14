"""Backfill budgets: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.assignment.cursor_assignment import cursor_assignment_weight
from acme_data.domains.ingestion.cursor.assignment.cursor_window import CursorWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillBudgetStatus(StrEnum):
    """Where a backfill budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BackfillBudget:
    """The record of a backfill budget and its current status."""

    code: str
    title: str
    owner_team: str
    model_id: str
    contact_email: str
    budget: float
    grace_days: int
    freshness_hours: int
    schema_version: int
    capacity: int
    drift: float
    status: BackfillBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BackfillBudgetStatus) -> bool:
        match self.status:
            case BackfillBudgetStatus.PLANNED:
                return next_ == BackfillBudgetStatus.SCHEDULED
            case BackfillBudgetStatus.SCHEDULED:
                match next_:
                    case BackfillBudgetStatus.CANCELLED:
                        return True
                return False
            case BackfillBudgetStatus.IN_PROGRESS:
                match next_:
                    case BackfillBudgetStatus.COMPLETED | BackfillBudgetStatus.CANCELLED:
                        return True
                return False
            case BackfillBudgetStatus.COMPLETED:
                return next_ == BackfillBudgetStatus.CANCELLED
        return False

    def move_to(self, next_: BackfillBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(self.budget + float(self.schema_version), 2)

    def copy(self) -> BackfillBudget:
        return BackfillBudget(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            model_id=self.model_id,
            contact_email=self.contact_email,
            budget=self.budget,
            grace_days=self.grace_days,
            freshness_hours=self.freshness_hours,
            schema_version=self.schema_version,
            capacity=self.capacity,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_backfill_budget(code: str, title: str) -> BackfillBudget:
    """Starts a backfill budget in status planned."""
    return BackfillBudget(
        code=code,
        title=title,
        owner_team="",
        model_id="",
        contact_email="",
        budget=0.0,
        grace_days=0,
        freshness_hours=0,
        schema_version=0,
        capacity=0,
        drift=0.0,
        status=BackfillBudgetStatus.PLANNED,
    )


class BackfillBudgetRule(Protocol):
    """A rule a backfill budget must pass. Check returns its problems, or none."""

    def check(self, item: BackfillBudget) -> list[str]: ...


@dataclass
class BackfillBudgetOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BackfillBudget) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillBudgetBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BackfillBudget) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillBudgetCodeLengthRule:
    max_length: int

    def check(self, item: BackfillBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillBudgetValidator:
    """Runs every rule of a backfill budget."""

    rules: list[BackfillBudgetRule]

    def validate(self, item: BackfillBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_budget_validator() -> BackfillBudgetValidator:
    return BackfillBudgetValidator(
        rules=[BackfillBudgetOwnerTeamLengthRule(max_length=64), BackfillBudgetBudgetRangeRule(min=1.4, max=2189.4), BackfillBudgetCodeLengthRule(max_length=3600)],
    )


class BackfillBudgetStore(Protocol):
    """Keeps backfill budgets by code."""

    def find(self, code: str) -> BackfillBudget | None: ...

    def save(self, item: BackfillBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillBudget]: ...


@dataclass
class MemoryBackfillBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillBudget]
    order: list[str]

    def find(self, code: str) -> BackfillBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillBudget) -> None:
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

    def list(self) -> list[BackfillBudget]:
        out: list[BackfillBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_budget_store() -> BackfillBudgetStore:
    return MemoryBackfillBudgetStore(items={}, order=[])


@dataclass
class CachedBackfillBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillBudgetStore
    entries: dict[str, BackfillBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillBudget]:
        return self.inner.list()


def new_cached_backfill_budget_store(
    inner: MemoryBackfillBudgetStore,
    ttl: int,
    clock: Clock,
) -> BackfillBudgetStore:
    return CachedBackfillBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillBudgetQuery:
    """Selects backfill budgets. Empty fields match all."""

    owner_team: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillBudget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillBudget]) -> list[BackfillBudget]:
        matched: list[BackfillBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_budgets(store: BackfillBudgetStore, query: BackfillBudgetQuery) -> list[BackfillBudget]:
    return query.apply(store.list())


class BackfillBudgetAdjuster(Protocol):
    """One step of the backfill budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillBudget, value: float) -> float: ...


@dataclass
class MinimumBackfillBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamBackfillBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BackfillBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBackfillBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBackfillBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBackfillBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBackfillBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillBudgetEngine:
    """Runs the backfill budget steps in order and keeps a trace of each."""

    steps: list[BackfillBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BackfillBudget) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_backfill_budget_engine(flags: Registry) -> BackfillBudgetEngine:
    return BackfillBudgetEngine(
        steps=[MinimumBackfillBudgetAdjuster(minimum=36.1), OwnerTeamBackfillBudgetAdjuster(factors={"south": 1.3, "north": 1.09, "central": 0.91}), RoundingBackfillBudgetAdjuster(step=0.1), FlaggedBackfillBudgetAdjuster(flags=flags, flag="backfill-budget-capped", percent=8.5), PercentBackfillBudgetAdjuster(percent=-4.5), CapBackfillBudgetAdjuster(cap=1595.0)],
        trace=[],
        floor=1.6,
        ceiling=12515.6,
    )


@dataclass
class BackfillBudgetReport:
    """Totals of backfill budgets by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_backfill_budget_report(title: str, items: list[BackfillBudget], clock: Clock) -> BackfillBudgetReport:
    groups: dict[str, list[BackfillBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return BackfillBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillBudgetService:
    """Moves backfill budgets through their life cycle and keeps a journal of what it did."""

    store: BackfillBudgetStore
    validator: BackfillBudgetValidator
    clock: Clock
    journal: list[str]
    engine: BackfillBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillBudgetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillBudgetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill budget {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_backfill_budget_service(store: BackfillBudgetStore, clock: Clock, flags: Registry) -> BackfillBudgetService:
    return BackfillBudgetService(
        store=store,
        validator=default_backfill_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_budget_engine(flags),
    )


def backfill_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37912.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37912.0:
            break
        spent += amount
        accepted += 1
    return accepted


def backfill_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_cursor_windows_for_budget(items: list[CursorWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_backfill_budgets_from_window(items: list[CursorWindow]) -> list[BackfillBudget]:
    out: list[BackfillBudget] = []
    for item in items:
        derived = new_backfill_budget(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_backfill_budget(item: BackfillBudget) -> float:
    return cursor_assignment_weight(7, True)
