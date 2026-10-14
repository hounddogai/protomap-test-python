"""Chargeback plans: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.profile.capped_query_cost_profile import (
    CappedQueryCostProfile,
    normalize_capped_query_cost_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ChargebackPlanStatus(StrEnum):
    """Where a chargeback plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ChargebackPlan:
    """One chargeback plan, with what the planners need to act on it."""

    code: str
    name: str
    rate: float
    updated_at: int
    grace_days: int
    status: ChargebackPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ChargebackPlanStatus) -> bool:
        match self.status:
            case ChargebackPlanStatus.PROPOSED:
                match next_:
                    case ChargebackPlanStatus.APPROVED | ChargebackPlanStatus.REJECTED:
                        return True
                return False
            case ChargebackPlanStatus.APPROVED:
                match next_:
                    case ChargebackPlanStatus.REJECTED:
                        return True
                return False
            case ChargebackPlanStatus.REJECTED:
                return next_ == ChargebackPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: ChargebackPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(self.rate - float(self.updated_at), 2)

    def copy(self) -> ChargebackPlan:
        return ChargebackPlan(
            code=self.code,
            name=self.name,
            rate=self.rate,
            updated_at=self.updated_at,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_chargeback_plan(code: str, name: str) -> ChargebackPlan:
    """Starts a chargeback plan in status proposed."""
    return ChargebackPlan(
        code=code,
        name=name,
        rate=0.0,
        updated_at=0,
        grace_days=0,
        status=ChargebackPlanStatus.PROPOSED,
    )


class ChargebackPlanRule(Protocol):
    """A rule a chargeback plan must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackPlan) -> list[str]: ...


@dataclass
class ChargebackPlanUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackPlan) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackPlanAllowedNameRule:
    allowed: list[str]

    def check(self, item: ChargebackPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class ChargebackPlanCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackPlanCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackPlanValidator:
    """Runs every rule of a chargeback plan."""

    rules: list[ChargebackPlanRule]

    def validate(self, item: ChargebackPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_plan_validator() -> ChargebackPlanValidator:
    return ChargebackPlanValidator(
        rules=[ChargebackPlanUpdatedAtRangeRule(min=16, max=86400), ChargebackPlanAllowedNameRule(allowed=["regional"]), ChargebackPlanCodePrefixRule(prefix="OPS"), ChargebackPlanCodeLengthRule(max_length=86400)],
    )


class ChargebackPlanStore(Protocol):
    """Keeps chargeback plans by code."""

    def find(self, code: str) -> ChargebackPlan | None: ...

    def save(self, item: ChargebackPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackPlan]: ...


@dataclass
class MemoryChargebackPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackPlan]
    order: list[str]

    def find(self, code: str) -> ChargebackPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackPlan) -> None:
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

    def list(self) -> list[ChargebackPlan]:
        out: list[ChargebackPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_plan_store() -> ChargebackPlanStore:
    return MemoryChargebackPlanStore(items={}, order=[])


@dataclass
class CachedChargebackPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackPlanStore
    entries: dict[str, ChargebackPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackPlan]:
        return self.inner.list()


def new_cached_chargeback_plan_store(
    inner: MemoryChargebackPlanStore,
    ttl: int,
    clock: Clock,
) -> ChargebackPlanStore:
    return CachedChargebackPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackPlanQuery:
    """Selects chargeback plans. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackPlan]) -> list[ChargebackPlan]:
        matched: list[ChargebackPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_plans(store: ChargebackPlanStore, query: ChargebackPlanQuery) -> list[ChargebackPlan]:
    return query.apply(store.list())


class ChargebackPlanModifier(Protocol):
    """One step of the chargeback plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackPlan, value: float) -> float: ...


@dataclass
class CapChargebackPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChargebackPlanUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ChargebackPlan, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RoundingChargebackPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumChargebackPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredChargebackPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentChargebackPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChargebackPlanEngine:
    """Runs the chargeback plan steps in order and keeps a trace of each."""

    steps: list[ChargebackPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ChargebackPlan) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ChargebackPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_chargeback_plan_engine() -> ChargebackPlanEngine:
    return ChargebackPlanEngine(
        steps=[CapChargebackPlanAdjuster(cap=25131.0), ChargebackPlanUpdatedAtOffsetAdjuster(weight=0.34), RoundingChargebackPlanAdjuster(step=1.0), MinimumChargebackPlanAdjuster(minimum=9.5), TieredChargebackPlanAdjuster(bounds=[3725.0, 4015.0], rates=[1.2, 0.84]), PercentChargebackPlanAdjuster(percent=20.9)],
        trace=[],
        floor=1.3,
        ceiling=40237.5,
    )


@dataclass
class ChargebackPlanService:
    """Moves chargeback plans through their life cycle and keeps a journal of what it did."""

    store: ChargebackPlanStore
    validator: ChargebackPlanValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackPlanStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackPlanStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback plan {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_chargeback_plan_service(store: ChargebackPlanStore, clock: Clock) -> ChargebackPlanService:
    return ChargebackPlanService(
        store=store,
        validator=default_chargeback_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_plan_engine(),
    )


def chargeback_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45493.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45493.0:
            break
        spent += amount
        accepted += 1
    return accepted


def chargeback_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_capped_query_cost_profiles_for_plan(items: list[CappedQueryCostProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_chargeback_plans_from_profile(items: list[CappedQueryCostProfile]) -> list[ChargebackPlan]:
    out: list[ChargebackPlan] = []
    for item in items:
        derived = new_chargeback_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_chargeback_plan(item: ChargebackPlan) -> str:
    return normalize_capped_query_cost_profile_code(item.code)
