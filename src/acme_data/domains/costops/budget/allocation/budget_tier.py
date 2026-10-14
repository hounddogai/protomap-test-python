"""Budget tiers: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.override_item.budget_record import BudgetRecord
from acme_data.domains.costops.budget.override_item.seasonal_budget_override import (
    classify_seasonal_budget_override,
)
from acme_data.domains.costops.chargeback.summary.chargeback_notice import chargeback_notice_weight
from acme_data.domains.costops.chargeback.summary.chargeback_summary import ChargebackSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BudgetTierStatus(StrEnum):
    """Where a budget tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BudgetTier:
    """A budget tier as the budget team keeps it."""

    code: str
    title: str
    discount: float
    contact_email: str
    floor_value: float
    status: BudgetTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetTierStatus) -> bool:
        match self.status:
            case BudgetTierStatus.REQUESTED:
                match next_:
                    case BudgetTierStatus.GRANTED | BudgetTierStatus.REVOKED:
                        return True
                return False
            case BudgetTierStatus.GRANTED:
                match next_:
                    case BudgetTierStatus.REVOKED | BudgetTierStatus.EXPIRED:
                        return True
                return False
            case BudgetTierStatus.REVOKED:
                match next_:
                    case BudgetTierStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(self.floor_value - self.discount, 2)

    def copy(self) -> BudgetTier:
        return BudgetTier(
            code=self.code,
            title=self.title,
            discount=self.discount,
            contact_email=self.contact_email,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_budget_tier(code: str, title: str) -> BudgetTier:
    """Starts a budget tier in status requested."""
    return BudgetTier(
        code=code,
        title=title,
        discount=0.0,
        contact_email="",
        floor_value=0.0,
        status=BudgetTierStatus.REQUESTED,
    )


class BudgetTierRule(Protocol):
    """A rule a budget tier must pass. Check returns its problems, or none."""

    def check(self, item: BudgetTier) -> list[str]: ...


@dataclass
class BudgetTierRequiredCodeRule:
    message: str

    def check(self, item: BudgetTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetTierTitleLengthRule:
    max_length: int

    def check(self, item: BudgetTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetTierFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: BudgetTier) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetTierValidator:
    """Runs every rule of a budget tier."""

    rules: list[BudgetTierRule]

    def validate(self, item: BudgetTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_tier_validator() -> BudgetTierValidator:
    return BudgetTierValidator(
        rules=[BudgetTierRequiredCodeRule(message="budget tier needs an entry"), BudgetTierTitleLengthRule(max_length=80), BudgetTierFloorValueRangeRule(min=9.5, max=3013.6)],
    )


class BudgetTierStore(Protocol):
    """Keeps budget tiers by code."""

    def find(self, code: str) -> BudgetTier | None: ...

    def save(self, item: BudgetTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetTier]: ...


@dataclass
class MemoryBudgetTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetTier]
    order: list[str]

    def find(self, code: str) -> BudgetTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetTier) -> None:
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

    def list(self) -> list[BudgetTier]:
        out: list[BudgetTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_tier_store() -> BudgetTierStore:
    return MemoryBudgetTierStore(items={}, order=[])


@dataclass
class CachedBudgetTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetTierStore
    entries: dict[str, BudgetTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetTier]:
        return self.inner.list()


def new_cached_budget_tier_store(inner: MemoryBudgetTierStore, ttl: int, clock: Clock) -> BudgetTierStore:
    return CachedBudgetTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetTierQuery:
    """Selects budget tiers. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetTier]) -> list[BudgetTier]:
        matched: list[BudgetTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_tiers(store: BudgetTierStore, query: BudgetTierQuery) -> list[BudgetTier]:
    return query.apply(store.list())


class BudgetTierModifier(Protocol):
    """One step of the budget tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetTier, value: float) -> float: ...


@dataclass
class TieredBudgetTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedBudgetTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBudgetTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBudgetTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BudgetTierEngine:
    """Runs the budget tier steps in order and keeps a trace of each."""

    steps: list[BudgetTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BudgetTier) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[BudgetTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_budget_tier_engine(flags: Registry) -> BudgetTierEngine:
    return BudgetTierEngine(
        steps=[TieredBudgetTierAdjuster(bounds=[5290.0, 7652.0, 9145.0, 9445.0], rates=[1.05, 0.9, 1.13, 0.86]), FlaggedBudgetTierAdjuster(flags=flags, flag="budget-tier-manual", percent=2.5), MinimumBudgetTierAdjuster(minimum=18.0), RoundingBudgetTierAdjuster(step=0.1)],
        trace=[],
        floor=4.0,
        ceiling=56186.0,
    )


@dataclass
class BudgetTierWorkflow:
    """Moves budget tiers through their life cycle and keeps a journal of what it did."""

    store: BudgetTierStore
    validator: BudgetTierValidator
    clock: Clock
    journal: list[str]
    engine: BudgetTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetTierStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetTierStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget tier {code} not found")
        result = self.engine.price(item)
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


def new_budget_tier_workflow(store: BudgetTierStore, clock: Clock, flags: Registry) -> BudgetTierWorkflow:
    return BudgetTierWorkflow(
        store=store,
        validator=default_budget_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_budget_tier_engine(flags),
    )


def probe_budget_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def budget_tier_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_chargeback_summaries_for_tier(items: list[ChargebackSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_budget_tiers_from_summary(items: list[ChargebackSummary]) -> list[BudgetTier]:
    out: list[BudgetTier] = []
    for item in items:
        derived = new_budget_tier(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_budget_tier(item: BudgetTier) -> float:
    return chargeback_notice_weight(8, True)


def summarize_budget_records_for_tier(items: list[BudgetRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_budget_tiers_from_record(items: list[BudgetRecord]) -> list[BudgetTier]:
    out: list[BudgetTier] = []
    for item in items:
        derived = new_budget_tier(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_budget_tier(item: BudgetTier) -> str:
    return classify_seasonal_budget_override(item.projected_load())
