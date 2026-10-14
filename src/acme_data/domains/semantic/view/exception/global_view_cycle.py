"""Global view cycles: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.template.weighted_query_plan_summary import (
    WeightedQueryPlanSummary,
    normalize_weighted_query_plan_summary_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GlobalViewCycleStatus(StrEnum):
    """Where a global view cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalViewCycle:
    """A global view cycle. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    contact_email: str
    drift: float
    currency: str
    dataset_id: str
    status: GlobalViewCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalViewCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalViewCycleStatus) -> bool:
        match self.status:
            case GlobalViewCycleStatus.PLANNED:
                match next_:
                    case GlobalViewCycleStatus.IN_PROGRESS:
                        return True
                return False
            case GlobalViewCycleStatus.SCHEDULED:
                match next_:
                    case GlobalViewCycleStatus.CANCELLED:
                        return True
                return False
            case GlobalViewCycleStatus.IN_PROGRESS:
                match next_:
                    case GlobalViewCycleStatus.CANCELLED:
                        return True
                return False
            case GlobalViewCycleStatus.COMPLETED:
                return next_ == GlobalViewCycleStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalViewCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global view cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global view cycle'} {self.code}"

    def net_load(self) -> float:
        return round(self.drift * float(self.limit), 2)

    def copy(self) -> GlobalViewCycle:
        return GlobalViewCycle(
            code=self.code,
            name=self.name,
            limit=self.limit,
            contact_email=self.contact_email,
            drift=self.drift,
            currency=self.currency,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_view_cycle(code: str, name: str) -> GlobalViewCycle:
    """Starts a global view cycle in status planned."""
    return GlobalViewCycle(
        code=code,
        name=name,
        limit=0,
        contact_email="",
        drift=0.0,
        currency="",
        dataset_id="",
        status=GlobalViewCycleStatus.PLANNED,
    )


class GlobalViewCycleRule(Protocol):
    """A rule a global view cycle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalViewCycle) -> list[str]: ...


@dataclass
class GlobalViewCycleCurrencyLengthRule:
    max_length: int

    def check(self, item: GlobalViewCycle) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalViewCycleContactEmailLengthRule:
    max_length: int

    def check(self, item: GlobalViewCycle) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalViewCycleDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalViewCycle) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalViewCycleValidator:
    """Runs every rule of a global view cycle."""

    rules: list[GlobalViewCycleRule]

    def validate(self, item: GlobalViewCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalViewCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalViewCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_view_cycle_validator() -> GlobalViewCycleValidator:
    return GlobalViewCycleValidator(
        rules=[GlobalViewCycleCurrencyLengthRule(max_length=255), GlobalViewCycleContactEmailLengthRule(max_length=32), GlobalViewCycleDriftRangeRule(min=1.1, max=1918.9)],
    )


class GlobalViewCycleStore(Protocol):
    """Keeps global view cycles by code."""

    def find(self, code: str) -> GlobalViewCycle | None: ...

    def save(self, item: GlobalViewCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalViewCycle]: ...


@dataclass
class MemoryGlobalViewCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalViewCycle]
    order: list[str]

    def find(self, code: str) -> GlobalViewCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalViewCycle) -> None:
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

    def list(self) -> list[GlobalViewCycle]:
        out: list[GlobalViewCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_view_cycle_store() -> GlobalViewCycleStore:
    return MemoryGlobalViewCycleStore(items={}, order=[])


@dataclass
class CachedGlobalViewCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalViewCycleStore
    entries: dict[str, GlobalViewCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalViewCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalViewCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalViewCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalViewCycle]:
        return self.inner.list()


def new_cached_global_view_cycle_store(
    inner: MemoryGlobalViewCycleStore,
    ttl: int,
    clock: Clock,
) -> GlobalViewCycleStore:
    return CachedGlobalViewCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalViewCycleQuery:
    """Selects global view cycles. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalViewCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalViewCycle]) -> list[GlobalViewCycle]:
        matched: list[GlobalViewCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_view_cycles(store: GlobalViewCycleStore, query: GlobalViewCycleQuery) -> list[GlobalViewCycle]:
    return query.apply(store.list())


@dataclass
class GlobalViewCycleView:
    """How screens and exports show a global view cycle."""

    code: str
    name: str
    limit: str
    contact_email: str
    drift: str
    currency: str
    dataset_id_text: str
    status_label: str


def to_global_view_cycle_view(item: GlobalViewCycle) -> GlobalViewCycleView:
    return GlobalViewCycleView(
        code=item.code,
        name=item.name,
        limit=str(item.limit),
        contact_email=item.contact_email,
        drift=format(item.drift, ".2f"),
        currency=truncate(item.currency, 80),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_view_cycle_views(items: list[GlobalViewCycle]) -> list[GlobalViewCycleView]:
    views: list[GlobalViewCycleView] = []
    for item in items:
        views.append(to_global_view_cycle_view(item))
    return views


def sum_global_view_cycle_view(view: GlobalViewCycleView) -> float:
    parsed_limit = int(view.limit)
    parsed_drift = float(view.drift)
    return float(parsed_limit) + parsed_drift


def normalize_global_view_cycle_code(code: str) -> str:
    """Puts a global view cycle code in its canonical GVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GVC-"):
        return clean
    return f"GVC-{clean.replace(' ', '-')}"


def global_view_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_global_view_cycle(score: float) -> str:
    """Names the band a global view cycle score falls in."""
    if score < 18.6:
        return "low"
    if score < 38.2:
        return "high"
    if score < 39.3:
        return "critical"
    if score < 52.4:
        return "medium"
    return "watch"


def global_view_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90090.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90090.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_query_plan_summaries_for_cycle(items: list[WeightedQueryPlanSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_global_view_cycles_from_summary(items: list[WeightedQueryPlanSummary]) -> list[GlobalViewCycle]:
    out: list[GlobalViewCycle] = []
    for item in items:
        derived = new_global_view_cycle(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_global_view_cycle(item: GlobalViewCycle) -> str:
    return normalize_weighted_query_plan_summary_code(item.code)
