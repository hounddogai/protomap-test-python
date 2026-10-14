"""Primary chargeback plans: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PrimaryChargebackPlanStatus(StrEnum):
    """Where a primary chargeback plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryChargebackPlan:
    """A primary chargeback plan. Its code is unique within a tenant."""

    code: str
    name: str
    cost: float
    approved: bool
    reviewer: str
    minimum: float
    null_ratio: float
    quantity: int
    row_count: int
    ends_at: int
    status: PrimaryChargebackPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryChargebackPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryChargebackPlanStatus) -> bool:
        match self.status:
            case PrimaryChargebackPlanStatus.IDLE:
                match next_:
                    case PrimaryChargebackPlanStatus.READY:
                        return True
                return False
            case PrimaryChargebackPlanStatus.WARMING:
                match next_:
                    case PrimaryChargebackPlanStatus.DRAINING:
                        return True
                return False
            case PrimaryChargebackPlanStatus.READY:
                match next_:
                    case PrimaryChargebackPlanStatus.DRAINING:
                        return True
                return False
            case PrimaryChargebackPlanStatus.DRAINING:
                return next_ == PrimaryChargebackPlanStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryChargebackPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary chargeback plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(self.minimum - self.cost, 2)

    def copy(self) -> PrimaryChargebackPlan:
        return PrimaryChargebackPlan(
            code=self.code,
            name=self.name,
            cost=self.cost,
            approved=self.approved,
            reviewer=self.reviewer,
            minimum=self.minimum,
            null_ratio=self.null_ratio,
            quantity=self.quantity,
            row_count=self.row_count,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_chargeback_plan(code: str, name: str) -> PrimaryChargebackPlan:
    """Starts a primary chargeback plan in status idle."""
    return PrimaryChargebackPlan(
        code=code,
        name=name,
        cost=0.0,
        approved=False,
        reviewer="",
        minimum=0.0,
        null_ratio=0.0,
        quantity=0,
        row_count=0,
        ends_at=0,
        status=PrimaryChargebackPlanStatus.IDLE,
    )


class PrimaryChargebackPlanRule(Protocol):
    """A rule a primary chargeback plan must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryChargebackPlan) -> list[str]: ...


@dataclass
class PrimaryChargebackPlanCostRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryChargebackPlan) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class PrimaryChargebackPlanRequiredReviewerRule:
    message: str

    def check(self, item: PrimaryChargebackPlan) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryChargebackPlanMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryChargebackPlan) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryChargebackPlanApprovedGuardRule:
    limit: float

    def check(self, item: PrimaryChargebackPlan) -> list[str]:
        if item.approved and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryChargebackPlanRequiredCodeRule:
    message: str

    def check(self, item: PrimaryChargebackPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryChargebackPlanQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryChargebackPlan) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryChargebackPlanValidator:
    """Runs every rule of a primary chargeback plan."""

    rules: list[PrimaryChargebackPlanRule]

    def validate(self, item: PrimaryChargebackPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryChargebackPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryChargebackPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_chargeback_plan_validator() -> PrimaryChargebackPlanValidator:
    return PrimaryChargebackPlanValidator(
        rules=[PrimaryChargebackPlanCostRangeRule(min=6.0, max=1612.8), PrimaryChargebackPlanRequiredReviewerRule(message="primary chargeback plan needs this field"), PrimaryChargebackPlanMinimumRangeRule(min=5.6, max=4826.8), PrimaryChargebackPlanApprovedGuardRule(limit=6.4), PrimaryChargebackPlanRequiredCodeRule(message="primary chargeback plan needs this field"), PrimaryChargebackPlanQuantityRangeRule(min=120, max=1000)],
    )


class PrimaryChargebackPlanStore(Protocol):
    """Keeps primary chargeback plans by code."""

    def find(self, code: str) -> PrimaryChargebackPlan | None: ...

    def save(self, item: PrimaryChargebackPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryChargebackPlan]: ...


@dataclass
class MemoryPrimaryChargebackPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryChargebackPlan]
    order: list[str]

    def find(self, code: str) -> PrimaryChargebackPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryChargebackPlan) -> None:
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

    def list(self) -> list[PrimaryChargebackPlan]:
        out: list[PrimaryChargebackPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_chargeback_plan_store() -> PrimaryChargebackPlanStore:
    return MemoryPrimaryChargebackPlanStore(items={}, order=[])


@dataclass
class CachedPrimaryChargebackPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryChargebackPlanStore
    entries: dict[str, PrimaryChargebackPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryChargebackPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryChargebackPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryChargebackPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryChargebackPlan]:
        return self.inner.list()


def new_cached_primary_chargeback_plan_store(
    inner: MemoryPrimaryChargebackPlanStore,
    ttl: int,
    clock: Clock,
) -> PrimaryChargebackPlanStore:
    return CachedPrimaryChargebackPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryChargebackPlanQuery:
    """Selects primary chargeback plans. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryChargebackPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryChargebackPlan]) -> list[PrimaryChargebackPlan]:
        matched: list[PrimaryChargebackPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_chargeback_plans(
    store: PrimaryChargebackPlanStore,
    query: PrimaryChargebackPlanQuery,
) -> list[PrimaryChargebackPlan]:
    return query.apply(store.list())


@dataclass
class PrimaryChargebackPlanDesk:
    """Moves primary chargeback plans through their life cycle and keeps a journal of what it did."""

    store: PrimaryChargebackPlanStore
    validator: PrimaryChargebackPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary chargeback plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryChargebackPlanStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary chargeback plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryChargebackPlanStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_chargeback_plan_desk(store: PrimaryChargebackPlanStore, clock: Clock) -> PrimaryChargebackPlanDesk:
    return PrimaryChargebackPlanDesk(
        store=store,
        validator=default_primary_chargeback_plan_validator(),
        clock=clock,
        journal=[],
    )


def primary_chargeback_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_chargeback_plan_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
