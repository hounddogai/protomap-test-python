"""Fallback measure budgets: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackMeasureBudgetStatus(StrEnum):
    """Where a fallback measure budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackMeasureBudget:
    """One fallback measure budget, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    archived: bool
    window_days: int
    column: str
    active: bool
    timezone: str
    name: str
    model_id: str
    duration_minutes: int
    status: FallbackMeasureBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMeasureBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackMeasureBudgetStatus) -> bool:
        match self.status:
            case FallbackMeasureBudgetStatus.DRAFT:
                return next_ == FallbackMeasureBudgetStatus.PENDING
            case FallbackMeasureBudgetStatus.PENDING:
                return next_ == FallbackMeasureBudgetStatus.SUSPENDED
            case FallbackMeasureBudgetStatus.ACTIVE:
                match next_:
                    case FallbackMeasureBudgetStatus.CLOSED:
                        return True
                return False
            case FallbackMeasureBudgetStatus.SUSPENDED:
                return next_ == FallbackMeasureBudgetStatus.CLOSED
        return False

    def move_to(self, next_: FallbackMeasureBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback measure budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback measure budget'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) + float(self.quantity), 2)

    def copy(self) -> FallbackMeasureBudget:
        return FallbackMeasureBudget(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            archived=self.archived,
            window_days=self.window_days,
            column=self.column,
            active=self.active,
            timezone=self.timezone,
            name=self.name,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_measure_budget(code: str, title: str) -> FallbackMeasureBudget:
    """Starts a fallback measure budget in status draft."""
    return FallbackMeasureBudget(
        code=code,
        title=title,
        quantity=0,
        archived=False,
        window_days=0,
        column="",
        active=False,
        timezone="",
        name="",
        model_id="",
        duration_minutes=0,
        status=FallbackMeasureBudgetStatus.DRAFT,
    )


class FallbackMeasureBudgetRule(Protocol):
    """A rule a fallback measure budget must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMeasureBudget) -> list[str]: ...


@dataclass
class FallbackMeasureBudgetRequiredColumnRule:
    message: str

    def check(self, item: FallbackMeasureBudget) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMeasureBudgetTitleLengthRule:
    max_length: int

    def check(self, item: FallbackMeasureBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMeasureBudgetRequiredTimezoneRule:
    message: str

    def check(self, item: FallbackMeasureBudget) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMeasureBudgetDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMeasureBudget) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackMeasureBudgetValidator:
    """Runs every rule of a fallback measure budget."""

    rules: list[FallbackMeasureBudgetRule]

    def validate(self, item: FallbackMeasureBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackMeasureBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMeasureBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_measure_budget_validator() -> FallbackMeasureBudgetValidator:
    return FallbackMeasureBudgetValidator(
        rules=[FallbackMeasureBudgetRequiredColumnRule(message="fallback measure budget needs this field"), FallbackMeasureBudgetTitleLengthRule(max_length=3600), FallbackMeasureBudgetRequiredTimezoneRule(message="fallback measure budget needs this field"), FallbackMeasureBudgetDurationMinutesRangeRule(min=32, max=120)],
    )


class FallbackMeasureBudgetStore(Protocol):
    """Keeps fallback measure budgets by code."""

    def find(self, code: str) -> FallbackMeasureBudget | None: ...

    def save(self, item: FallbackMeasureBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMeasureBudget]: ...


@dataclass
class MemoryFallbackMeasureBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMeasureBudget]
    order: list[str]

    def find(self, code: str) -> FallbackMeasureBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMeasureBudget) -> None:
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

    def list(self) -> list[FallbackMeasureBudget]:
        out: list[FallbackMeasureBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_measure_budget_store() -> FallbackMeasureBudgetStore:
    return MemoryFallbackMeasureBudgetStore(items={}, order=[])


@dataclass
class CachedFallbackMeasureBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMeasureBudgetStore
    entries: dict[str, FallbackMeasureBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMeasureBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMeasureBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMeasureBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMeasureBudget]:
        return self.inner.list()


def new_cached_fallback_measure_budget_store(
    inner: MemoryFallbackMeasureBudgetStore,
    ttl: int,
    clock: Clock,
) -> FallbackMeasureBudgetStore:
    return CachedFallbackMeasureBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMeasureBudgetQuery:
    """Selects fallback measure budgets. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMeasureBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMeasureBudget]) -> list[FallbackMeasureBudget]:
        matched: list[FallbackMeasureBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_measure_budgets(
    store: FallbackMeasureBudgetStore,
    query: FallbackMeasureBudgetQuery,
) -> list[FallbackMeasureBudget]:
    return query.apply(store.list())


@dataclass
class FallbackMeasureBudgetReport:
    """Totals of fallback measure budgets by title."""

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


def build_fallback_measure_budget_report(
    title: str,
    items: list[FallbackMeasureBudget],
    clock: Clock,
) -> FallbackMeasureBudgetReport:
    groups: dict[str, list[FallbackMeasureBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackMeasureBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return FallbackMeasureBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackMeasureBudgetService:
    """Moves fallback measure budgets through their life cycle and keeps a journal of what it did."""

    store: FallbackMeasureBudgetStore
    validator: FallbackMeasureBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMeasureBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMeasureBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_fallback_measure_budget_service(
    store: FallbackMeasureBudgetStore,
    clock: Clock,
) -> FallbackMeasureBudgetService:
    return FallbackMeasureBudgetService(
        store=store,
        validator=default_fallback_measure_budget_validator(),
        clock=clock,
        journal=[],
    )


def merge_fallback_measure_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_measure_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_fallback_measure_budget_code(code: str) -> str:
    """Puts a fallback measure budget code in its canonical FMB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FMB-"):
        return clean
    return f"FMB-{clean.replace(' ', '-')}"
