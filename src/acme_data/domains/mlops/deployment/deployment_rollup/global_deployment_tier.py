"""Global deployment tiers: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalDeploymentTierStatus(StrEnum):
    """Where a global deployment tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalDeploymentTier:
    """A global deployment tier as the deployment team keeps it."""

    code: str
    name: str
    archived: bool
    attempts: int
    currency: str
    quantity: int
    budget: float
    status: GlobalDeploymentTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeploymentTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeploymentTierStatus) -> bool:
        match self.status:
            case GlobalDeploymentTierStatus.PLANNED:
                match next_:
                    case GlobalDeploymentTierStatus.SCHEDULED | GlobalDeploymentTierStatus.IN_PROGRESS:
                        return True
                return False
            case GlobalDeploymentTierStatus.SCHEDULED:
                match next_:
                    case GlobalDeploymentTierStatus.IN_PROGRESS:
                        return True
                return False
            case GlobalDeploymentTierStatus.IN_PROGRESS:
                return next_ == GlobalDeploymentTierStatus.COMPLETED
            case GlobalDeploymentTierStatus.COMPLETED:
                return next_ == GlobalDeploymentTierStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalDeploymentTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global deployment tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(float(self.attempts) - self.budget, 2)

    def copy(self) -> GlobalDeploymentTier:
        return GlobalDeploymentTier(
            code=self.code,
            name=self.name,
            archived=self.archived,
            attempts=self.attempts,
            currency=self.currency,
            quantity=self.quantity,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_deployment_tier(code: str, name: str) -> GlobalDeploymentTier:
    """Starts a global deployment tier in status planned."""
    return GlobalDeploymentTier(
        code=code,
        name=name,
        archived=False,
        attempts=0,
        currency="",
        quantity=0,
        budget=0.0,
        status=GlobalDeploymentTierStatus.PLANNED,
    )


class GlobalDeploymentTierRule(Protocol):
    """A rule a global deployment tier must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeploymentTier) -> list[str]: ...


@dataclass
class GlobalDeploymentTierNameLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentTierCurrencyLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentTier) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentTierCodeLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentTierRequiredNameRule:
    message: str

    def check(self, item: GlobalDeploymentTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeploymentTierValidator:
    """Runs every rule of a global deployment tier."""

    rules: list[GlobalDeploymentTierRule]

    def validate(self, item: GlobalDeploymentTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalDeploymentTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeploymentTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_deployment_tier_validator() -> GlobalDeploymentTierValidator:
    return GlobalDeploymentTierValidator(
        rules=[GlobalDeploymentTierNameLengthRule(max_length=16), GlobalDeploymentTierCurrencyLengthRule(max_length=32), GlobalDeploymentTierCodeLengthRule(max_length=32), GlobalDeploymentTierRequiredNameRule(message="global deployment tier needs this field")],
    )


class GlobalDeploymentTierStore(Protocol):
    """Keeps global deployment tiers by code."""

    def find(self, code: str) -> GlobalDeploymentTier | None: ...

    def save(self, item: GlobalDeploymentTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDeploymentTier]: ...


@dataclass
class MemoryGlobalDeploymentTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDeploymentTier]
    order: list[str]

    def find(self, code: str) -> GlobalDeploymentTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDeploymentTier) -> None:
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

    def list(self) -> list[GlobalDeploymentTier]:
        out: list[GlobalDeploymentTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_deployment_tier_store() -> GlobalDeploymentTierStore:
    return MemoryGlobalDeploymentTierStore(items={}, order=[])


@dataclass
class CachedGlobalDeploymentTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDeploymentTierStore
    entries: dict[str, GlobalDeploymentTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDeploymentTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDeploymentTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDeploymentTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDeploymentTier]:
        return self.inner.list()


def new_cached_global_deployment_tier_store(
    inner: MemoryGlobalDeploymentTierStore,
    ttl: int,
    clock: Clock,
) -> GlobalDeploymentTierStore:
    return CachedGlobalDeploymentTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDeploymentTierQuery:
    """Selects global deployment tiers. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDeploymentTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDeploymentTier]) -> list[GlobalDeploymentTier]:
        matched: list[GlobalDeploymentTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_deployment_tiers(
    store: GlobalDeploymentTierStore,
    query: GlobalDeploymentTierQuery,
) -> list[GlobalDeploymentTier]:
    return query.apply(store.list())


class GlobalDeploymentTierFactor(Protocol):
    """One step of the global deployment tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDeploymentTier, value: float) -> float: ...


@dataclass
class RoundingGlobalDeploymentTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalDeploymentTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalDeploymentTierBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: GlobalDeploymentTier, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CapGlobalDeploymentTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalDeploymentTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalDeploymentTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalDeploymentTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalDeploymentTierEngine:
    """Runs the global deployment tier steps in order and keeps a trace of each."""

    steps: list[GlobalDeploymentTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalDeploymentTier) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalDeploymentTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_deployment_tier_engine(flags: Registry) -> GlobalDeploymentTierEngine:
    return GlobalDeploymentTierEngine(
        steps=[RoundingGlobalDeploymentTierAdjuster(step=0.25), GlobalDeploymentTierBudgetOffsetAdjuster(weight=1.58), CapGlobalDeploymentTierAdjuster(cap=30314.0), FlaggedGlobalDeploymentTierAdjuster(flags=flags, flag="global-deployment-tier-tiered", percent=-2.9)],
        trace=[],
        floor=1.2,
        ceiling=20201.9,
    )


@dataclass
class GlobalDeploymentTierView:
    """How screens and exports show a global deployment tier."""

    code: str
    name: str
    archived: str
    attempts_text: str
    currency: str
    quantity_text: str
    budget: str
    status_label: str


def to_global_deployment_tier_view(item: GlobalDeploymentTier) -> GlobalDeploymentTierView:
    return GlobalDeploymentTierView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 40),
        archived=f"{item.archived}",
        attempts_text=str(item.attempts),
        currency=item.currency,
        quantity_text=str(item.quantity),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_deployment_tier_views(items: list[GlobalDeploymentTier]) -> list[GlobalDeploymentTierView]:
    views: list[GlobalDeploymentTierView] = []
    for item in items:
        views.append(to_global_deployment_tier_view(item))
    return views


def sum_global_deployment_tier_view(view: GlobalDeploymentTierView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_quantity = int(view.quantity_text)
    parsed_budget = float(view.budget)
    return float(parsed_attempts) + float(parsed_quantity) + parsed_budget


@dataclass
class GlobalDeploymentTierReport:
    """Totals of global deployment tiers by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_global_deployment_tier_report(
    title: str,
    items: list[GlobalDeploymentTier],
    clock: Clock,
) -> GlobalDeploymentTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalDeploymentTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalDeploymentTierDesk:
    """Moves global deployment tiers through their life cycle and keeps a journal of what it did."""

    store: GlobalDeploymentTierStore
    validator: GlobalDeploymentTierValidator
    clock: Clock
    journal: list[str]
    engine: GlobalDeploymentTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global deployment tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalDeploymentTierStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global deployment tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalDeploymentTierStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global deployment tier {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_global_deployment_tier_desk(
    store: GlobalDeploymentTierStore,
    clock: Clock,
    flags: Registry,
) -> GlobalDeploymentTierDesk:
    return GlobalDeploymentTierDesk(
        store=store,
        validator=default_global_deployment_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_global_deployment_tier_engine(flags),
    )


def global_deployment_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69778.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69778.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_deployment_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
