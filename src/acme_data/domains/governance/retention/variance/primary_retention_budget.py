"""Primary retention budgets: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.retention_tier.retention_reservation import (
    RetentionReservation,
    classify_retention_reservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryRetentionBudgetStatus(StrEnum):
    """Where a primary retention budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryRetentionBudget:
    """One primary retention budget, with what the planners need to act on it."""

    code: str
    name: str
    accuracy: float
    ends_at: int
    notes: str
    floor_value: float
    status: PrimaryRetentionBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRetentionBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRetentionBudgetStatus) -> bool:
        match self.status:
            case PrimaryRetentionBudgetStatus.DRAFT:
                return next_ == PrimaryRetentionBudgetStatus.PENDING
            case PrimaryRetentionBudgetStatus.PENDING:
                match next_:
                    case PrimaryRetentionBudgetStatus.ACTIVE | PrimaryRetentionBudgetStatus.SUSPENDED:
                        return True
                return False
            case PrimaryRetentionBudgetStatus.ACTIVE:
                return next_ == PrimaryRetentionBudgetStatus.SUSPENDED or next_ == PrimaryRetentionBudgetStatus.CLOSED
            case PrimaryRetentionBudgetStatus.SUSPENDED:
                match next_:
                    case PrimaryRetentionBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryRetentionBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary retention budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(self.floor_value * self.accuracy, 2)

    def copy(self) -> PrimaryRetentionBudget:
        return PrimaryRetentionBudget(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            ends_at=self.ends_at,
            notes=self.notes,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_retention_budget(code: str, name: str) -> PrimaryRetentionBudget:
    """Starts a primary retention budget in status draft."""
    return PrimaryRetentionBudget(
        code=code,
        name=name,
        accuracy=0.0,
        ends_at=0,
        notes="",
        floor_value=0.0,
        status=PrimaryRetentionBudgetStatus.DRAFT,
    )


class PrimaryRetentionBudgetRule(Protocol):
    """A rule a primary retention budget must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRetentionBudget) -> list[str]: ...


@dataclass
class PrimaryRetentionBudgetRequiredCodeRule:
    message: str

    def check(self, item: PrimaryRetentionBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionBudgetRequiredNameRule:
    message: str

    def check(self, item: PrimaryRetentionBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionBudgetFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRetentionBudget) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRetentionBudgetAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRetentionBudget) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class PrimaryRetentionBudgetNotesLengthRule:
    max_length: int

    def check(self, item: PrimaryRetentionBudget) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRetentionBudgetValidator:
    """Runs every rule of a primary retention budget."""

    rules: list[PrimaryRetentionBudgetRule]

    def validate(self, item: PrimaryRetentionBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryRetentionBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRetentionBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_retention_budget_validator() -> PrimaryRetentionBudgetValidator:
    return PrimaryRetentionBudgetValidator(
        rules=[PrimaryRetentionBudgetRequiredCodeRule(message="primary retention budget needs a value"), PrimaryRetentionBudgetRequiredNameRule(message="primary retention budget needs an entry"), PrimaryRetentionBudgetFloorValueRangeRule(min=5.4, max=2615.3), PrimaryRetentionBudgetAccuracyRangeRule(min=5.0, max=1766.9), PrimaryRetentionBudgetNotesLengthRule(max_length=32)],
    )


class PrimaryRetentionBudgetStore(Protocol):
    """Keeps primary retention budgets by code."""

    def find(self, code: str) -> PrimaryRetentionBudget | None: ...

    def save(self, item: PrimaryRetentionBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRetentionBudget]: ...


@dataclass
class MemoryPrimaryRetentionBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRetentionBudget]
    order: list[str]

    def find(self, code: str) -> PrimaryRetentionBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRetentionBudget) -> None:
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

    def list(self) -> list[PrimaryRetentionBudget]:
        out: list[PrimaryRetentionBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_retention_budget_store() -> PrimaryRetentionBudgetStore:
    return MemoryPrimaryRetentionBudgetStore(items={}, order=[])


@dataclass
class CachedPrimaryRetentionBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRetentionBudgetStore
    entries: dict[str, PrimaryRetentionBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRetentionBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRetentionBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRetentionBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRetentionBudget]:
        return self.inner.list()


def new_cached_primary_retention_budget_store(
    inner: MemoryPrimaryRetentionBudgetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRetentionBudgetStore:
    return CachedPrimaryRetentionBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRetentionBudgetQuery:
    """Selects primary retention budgets. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRetentionBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRetentionBudget]) -> list[PrimaryRetentionBudget]:
        matched: list[PrimaryRetentionBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_retention_budgets(
    store: PrimaryRetentionBudgetStore,
    query: PrimaryRetentionBudgetQuery,
) -> list[PrimaryRetentionBudget]:
    return query.apply(store.list())


@dataclass
class PrimaryRetentionBudgetView:
    """How screens and exports show a primary retention budget."""

    code: str
    name_text: str
    accuracy_text: str
    ends_at: str
    notes: str
    floor_value: str
    status_label: str


def to_primary_retention_budget_view(item: PrimaryRetentionBudget) -> PrimaryRetentionBudgetView:
    return PrimaryRetentionBudgetView(
        code=truncate(item.code, 80),
        name_text=item.name,
        accuracy_text=format(item.accuracy, ".2f"),
        ends_at=str(item.ends_at),
        notes=item.notes,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_retention_budget_views(items: list[PrimaryRetentionBudget]) -> list[PrimaryRetentionBudgetView]:
    views: list[PrimaryRetentionBudgetView] = []
    for item in items:
        views.append(to_primary_retention_budget_view(item))
    return views


def sum_primary_retention_budget_view(view: PrimaryRetentionBudgetView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_ends_at = int(view.ends_at)
    parsed_floor_value = float(view.floor_value)
    return parsed_accuracy + float(parsed_ends_at) + parsed_floor_value


def classify_primary_retention_budget(score: float) -> str:
    """Names the band a primary retention budget score falls in."""
    if score < 17.8:
        return "critical"
    if score < 31.1:
        return "minimal"
    if score < 40.6:
        return "high"
    if score < 47.8:
        return "ok"
    return "medium"


def probe_primary_retention_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-retention-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_retention_budget_code(code: str) -> str:
    """Puts a primary retention budget code in its canonical PRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRB-"):
        return clean
    return f"PRB-{clean.replace(' ', '-')}"


def summarize_retention_reservations_for_budget(items: list[RetentionReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_primary_retention_budgets_from_reservation(
    items: list[RetentionReservation],
) -> list[PrimaryRetentionBudget]:
    out: list[PrimaryRetentionBudget] = []
    for item in items:
        derived = new_primary_retention_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_primary_retention_budget(item: PrimaryRetentionBudget) -> str:
    return classify_retention_reservation(item.projected_total())
