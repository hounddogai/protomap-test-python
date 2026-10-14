"""Pending check run budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingCheckRunBudgetStatus(StrEnum):
    """Where a pending check run budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingCheckRunBudget:
    """A pending check run budget. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    schema_version: int
    amount: float
    partition: str
    ceiling: float
    currency: str
    status: PendingCheckRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCheckRunBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingCheckRunBudgetStatus) -> bool:
        match self.status:
            case PendingCheckRunBudgetStatus.PROPOSED:
                return next_ == PendingCheckRunBudgetStatus.APPROVED or next_ == PendingCheckRunBudgetStatus.WITHDRAWN
            case PendingCheckRunBudgetStatus.APPROVED:
                return next_ == PendingCheckRunBudgetStatus.WITHDRAWN
            case PendingCheckRunBudgetStatus.REJECTED:
                match next_:
                    case PendingCheckRunBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingCheckRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending check run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'pending check run budget'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.ceiling * self.amount, 2)

    def copy(self) -> PendingCheckRunBudget:
        return PendingCheckRunBudget(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            amount=self.amount,
            partition=self.partition,
            ceiling=self.ceiling,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_check_run_budget(code: str, name: str) -> PendingCheckRunBudget:
    """Starts a pending check run budget in status proposed."""
    return PendingCheckRunBudget(
        code=code,
        name=name,
        updated_at=0,
        schema_version=0,
        amount=0.0,
        partition="",
        ceiling=0.0,
        currency="",
        status=PendingCheckRunBudgetStatus.PROPOSED,
    )


class PendingCheckRunBudgetRule(Protocol):
    """A rule a pending check run budget must pass. Check returns its problems, or none."""

    def check(self, item: PendingCheckRunBudget) -> list[str]: ...


@dataclass
class PendingCheckRunBudgetSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PendingCheckRunBudget) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class PendingCheckRunBudgetRequiredCurrencyRule:
    message: str

    def check(self, item: PendingCheckRunBudget) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCheckRunBudgetCurrencyLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunBudget) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunBudgetUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingCheckRunBudget) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class PendingCheckRunBudgetValidator:
    """Runs every rule of a pending check run budget."""

    rules: list[PendingCheckRunBudgetRule]

    def validate(self, item: PendingCheckRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingCheckRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCheckRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_check_run_budget_validator() -> PendingCheckRunBudgetValidator:
    return PendingCheckRunBudgetValidator(
        rules=[PendingCheckRunBudgetSchemaVersionRangeRule(min=16, max=255), PendingCheckRunBudgetRequiredCurrencyRule(message="pending check run budget needs this field"), PendingCheckRunBudgetCurrencyLengthRule(max_length=32), PendingCheckRunBudgetUpdatedAtRangeRule(min=16, max=86400)],
    )


class PendingCheckRunBudgetStore(Protocol):
    """Keeps pending check run budgets by code."""

    def find(self, code: str) -> PendingCheckRunBudget | None: ...

    def save(self, item: PendingCheckRunBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCheckRunBudget]: ...


@dataclass
class MemoryPendingCheckRunBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCheckRunBudget]
    order: list[str]

    def find(self, code: str) -> PendingCheckRunBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCheckRunBudget) -> None:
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

    def list(self) -> list[PendingCheckRunBudget]:
        out: list[PendingCheckRunBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_check_run_budget_store() -> PendingCheckRunBudgetStore:
    return MemoryPendingCheckRunBudgetStore(items={}, order=[])


@dataclass
class CachedPendingCheckRunBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCheckRunBudgetStore
    entries: dict[str, PendingCheckRunBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCheckRunBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCheckRunBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCheckRunBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCheckRunBudget]:
        return self.inner.list()


def new_cached_pending_check_run_budget_store(
    inner: MemoryPendingCheckRunBudgetStore,
    ttl: int,
    clock: Clock,
) -> PendingCheckRunBudgetStore:
    return CachedPendingCheckRunBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCheckRunBudgetQuery:
    """Selects pending check run budgets. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCheckRunBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCheckRunBudget]) -> list[PendingCheckRunBudget]:
        matched: list[PendingCheckRunBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_check_run_budgets(
    store: PendingCheckRunBudgetStore,
    query: PendingCheckRunBudgetQuery,
) -> list[PendingCheckRunBudget]:
    return query.apply(store.list())


class PendingCheckRunBudgetModifier(Protocol):
    """One step of the pending check run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCheckRunBudget, value: float) -> float: ...


@dataclass
class MinimumPendingCheckRunBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingCheckRunBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NamePendingCheckRunBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingCheckRunBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingCheckRunBudgetAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: PendingCheckRunBudget, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class RoundingPendingCheckRunBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingCheckRunBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingCheckRunBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingCheckRunBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingCheckRunBudgetEngine:
    """Runs the pending check run budget steps in order and keeps a trace of each."""

    steps: list[PendingCheckRunBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingCheckRunBudget) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[PendingCheckRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_check_run_budget_engine(flags: Registry) -> PendingCheckRunBudgetEngine:
    return PendingCheckRunBudgetEngine(
        steps=[MinimumPendingCheckRunBudgetAdjuster(minimum=16.4), NamePendingCheckRunBudgetAdjuster(factors={"central": 1.07, "retail": 1.01}), PendingCheckRunBudgetAmountOffsetAdjuster(weight=0.7), RoundingPendingCheckRunBudgetAdjuster(step=0.1), FlaggedPendingCheckRunBudgetAdjuster(flags=flags, flag="pending-check-run-budget-primary", percent=3.4)],
        trace=[],
        floor=4.3,
        ceiling=54064.7,
    )


@dataclass
class PendingCheckRunBudgetView:
    """How screens and exports show a pending check run budget."""

    code_text: str
    name: str
    updated_at_text: str
    schema_version: str
    amount: str
    partition_text: str
    ceiling: str
    currency_text: str
    status_label: str


def to_pending_check_run_budget_view(item: PendingCheckRunBudget) -> PendingCheckRunBudgetView:
    return PendingCheckRunBudgetView(
        code_text=item.code,
        name=item.name,
        updated_at_text=str(item.updated_at),
        schema_version=str(item.schema_version),
        amount=format(item.amount, ".2f"),
        partition_text=item.partition,
        ceiling=format(item.ceiling, ".2f"),
        currency_text=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_pending_check_run_budget_views(items: list[PendingCheckRunBudget]) -> list[PendingCheckRunBudgetView]:
    views: list[PendingCheckRunBudgetView] = []
    for item in items:
        views.append(to_pending_check_run_budget_view(item))
    return views


def sum_pending_check_run_budget_view(view: PendingCheckRunBudgetView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_schema_version = int(view.schema_version)
    parsed_amount = float(view.amount)
    return float(parsed_updated_at) + float(parsed_schema_version) + parsed_amount


@dataclass
class PendingCheckRunBudgetReport:
    """Totals of pending check run budgets by name."""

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


def build_pending_check_run_budget_report(
    title: str,
    items: list[PendingCheckRunBudget],
    clock: Clock,
) -> PendingCheckRunBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingCheckRunBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingCheckRunBudgetService:
    """Moves pending check run budgets through their life cycle and keeps a journal of what it did."""

    store: PendingCheckRunBudgetStore
    validator: PendingCheckRunBudgetValidator
    clock: Clock
    journal: list[str]
    engine: PendingCheckRunBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCheckRunBudgetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCheckRunBudgetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run budget {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_pending_check_run_budget_service(
    store: PendingCheckRunBudgetStore,
    clock: Clock,
    flags: Registry,
) -> PendingCheckRunBudgetService:
    return PendingCheckRunBudgetService(
        store=store,
        validator=default_pending_check_run_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_check_run_budget_engine(flags),
    )


def pending_check_run_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def pending_check_run_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_check_run_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25985.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25985.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_pending_check_run_budget(score: float) -> str:
    """Names the band a pending check run budget score falls in."""
    if score < 45.4:
        return "watch"
    if score < 87.7:
        return "elevated"
    if score < 99.6:
        return "medium"
    return "ok"
