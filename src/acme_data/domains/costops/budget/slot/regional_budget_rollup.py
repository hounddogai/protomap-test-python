"""Regional budget rollups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalBudgetRollupStatus(StrEnum):
    """Where a regional budget rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalBudgetRollup:
    """A regional budget rollup as the budget team keeps it."""

    code: str
    label: str
    owner_id: str
    category: str
    name: str
    region: str
    amount: float
    status: RegionalBudgetRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBudgetRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalBudgetRollupStatus) -> bool:
        match self.status:
            case RegionalBudgetRollupStatus.REQUESTED:
                match next_:
                    case RegionalBudgetRollupStatus.REVOKED | RegionalBudgetRollupStatus.EXPIRED:
                        return True
                return False
            case RegionalBudgetRollupStatus.GRANTED:
                return next_ == RegionalBudgetRollupStatus.REVOKED or next_ == RegionalBudgetRollupStatus.EXPIRED
            case RegionalBudgetRollupStatus.REVOKED:
                return next_ == RegionalBudgetRollupStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalBudgetRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional budget rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> RegionalBudgetRollup:
        return RegionalBudgetRollup(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            category=self.category,
            name=self.name,
            region=self.region,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_regional_budget_rollup(code: str, label: str) -> RegionalBudgetRollup:
    """Starts a regional budget rollup in status requested."""
    return RegionalBudgetRollup(
        code=code,
        label=label,
        owner_id="",
        category="",
        name="",
        region="",
        amount=0.0,
        status=RegionalBudgetRollupStatus.REQUESTED,
    )


class RegionalBudgetRollupRule(Protocol):
    """A rule a regional budget rollup must pass. Check returns its problems, or none."""

    def check(self, item: RegionalBudgetRollup) -> list[str]: ...


@dataclass
class RegionalBudgetRollupRequiredCategoryRule:
    message: str

    def check(self, item: RegionalBudgetRollup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBudgetRollupCodePrefixRule:
    prefix: str

    def check(self, item: RegionalBudgetRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalBudgetRollupCategoryLengthRule:
    max_length: int

    def check(self, item: RegionalBudgetRollup) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBudgetRollupRequiredLabelRule:
    message: str

    def check(self, item: RegionalBudgetRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBudgetRollupCodeLengthRule:
    max_length: int

    def check(self, item: RegionalBudgetRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBudgetRollupOwnerIdLengthRule:
    max_length: int

    def check(self, item: RegionalBudgetRollup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBudgetRollupValidator:
    """Runs every rule of a regional budget rollup."""

    rules: list[RegionalBudgetRollupRule]

    def validate(self, item: RegionalBudgetRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalBudgetRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalBudgetRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_budget_rollup_validator() -> RegionalBudgetRollupValidator:
    return RegionalBudgetRollupValidator(
        rules=[RegionalBudgetRollupRequiredCategoryRule(message="regional budget rollup needs an entry"), RegionalBudgetRollupCodePrefixRule(prefix="Q"), RegionalBudgetRollupCategoryLengthRule(max_length=1000), RegionalBudgetRollupRequiredLabelRule(message="regional budget rollup needs an entry"), RegionalBudgetRollupCodeLengthRule(max_length=3600), RegionalBudgetRollupOwnerIdLengthRule(max_length=3600)],
    )


class RegionalBudgetRollupStore(Protocol):
    """Keeps regional budget rollups by code."""

    def find(self, code: str) -> RegionalBudgetRollup | None: ...

    def save(self, item: RegionalBudgetRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBudgetRollup]: ...


@dataclass
class MemoryRegionalBudgetRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBudgetRollup]
    order: list[str]

    def find(self, code: str) -> RegionalBudgetRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBudgetRollup) -> None:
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

    def list(self) -> list[RegionalBudgetRollup]:
        out: list[RegionalBudgetRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_budget_rollup_store() -> RegionalBudgetRollupStore:
    return MemoryRegionalBudgetRollupStore(items={}, order=[])


@dataclass
class CachedRegionalBudgetRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBudgetRollupStore
    entries: dict[str, RegionalBudgetRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBudgetRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBudgetRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBudgetRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBudgetRollup]:
        return self.inner.list()


def new_cached_regional_budget_rollup_store(
    inner: MemoryRegionalBudgetRollupStore,
    ttl: int,
    clock: Clock,
) -> RegionalBudgetRollupStore:
    return CachedRegionalBudgetRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBudgetRollupQuery:
    """Selects regional budget rollups. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBudgetRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBudgetRollup]) -> list[RegionalBudgetRollup]:
        matched: list[RegionalBudgetRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_budget_rollups(
    store: RegionalBudgetRollupStore,
    query: RegionalBudgetRollupQuery,
) -> list[RegionalBudgetRollup]:
    return query.apply(store.list())


class RegionalBudgetRollupStep(Protocol):
    """One step of the regional budget rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalBudgetRollup, value: float) -> float: ...


@dataclass
class FlaggedRegionalBudgetRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalBudgetRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalBudgetRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalBudgetRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalBudgetRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalBudgetRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalBudgetRollupEngine:
    """Runs the regional budget rollup steps in order and keeps a trace of each."""

    steps: list[RegionalBudgetRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalBudgetRollup) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RegionalBudgetRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_budget_rollup_engine(flags: Registry) -> RegionalBudgetRollupEngine:
    return RegionalBudgetRollupEngine(
        steps=[FlaggedRegionalBudgetRollupAdjuster(flags=flags, flag="regional-budget-rollup-pending", percent=-9.0), RoundingRegionalBudgetRollupAdjuster(step=1.0), PercentRegionalBudgetRollupAdjuster(percent=-4.1)],
        trace=[],
        floor=2.0,
        ceiling=65424.7,
    )


@dataclass
class RegionalBudgetRollupView:
    """How screens and exports show a regional budget rollup."""

    code: str
    label: str
    owner_id: str
    category_text: str
    name: str
    region_text: str
    amount: str
    status_label: str


def to_regional_budget_rollup_view(item: RegionalBudgetRollup) -> RegionalBudgetRollupView:
    return RegionalBudgetRollupView(
        code=truncate(item.code, 40),
        label=item.label,
        owner_id=truncate(item.owner_id, 64),
        category_text=item.category,
        name=item.name,
        region_text=item.region,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_budget_rollup_views(items: list[RegionalBudgetRollup]) -> list[RegionalBudgetRollupView]:
    views: list[RegionalBudgetRollupView] = []
    for item in items:
        views.append(to_regional_budget_rollup_view(item))
    return views


def sum_regional_budget_rollup_view(view: RegionalBudgetRollupView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class RegionalBudgetRollupWorkflow:
    """Moves regional budget rollups through their life cycle and keeps a journal of what it did."""

    store: RegionalBudgetRollupStore
    validator: RegionalBudgetRollupValidator
    clock: Clock
    journal: list[str]
    engine: RegionalBudgetRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional budget rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalBudgetRollupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional budget rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalBudgetRollupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional budget rollup {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_regional_budget_rollup_workflow(
    store: RegionalBudgetRollupStore,
    clock: Clock,
    flags: Registry,
) -> RegionalBudgetRollupWorkflow:
    return RegionalBudgetRollupWorkflow(
        store=store,
        validator=default_regional_budget_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_budget_rollup_engine(flags),
    )


def regional_budget_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def regional_budget_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49329.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49329.0:
            break
        spent += amount
        accepted += 1
    return accepted
