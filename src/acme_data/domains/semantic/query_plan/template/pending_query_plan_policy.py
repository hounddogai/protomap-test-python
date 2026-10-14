"""Pending query plan policies: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class PendingQueryPlanPolicyStatus(StrEnum):
    """Where a pending query plan policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingQueryPlanPolicy:
    """A pending query plan policy. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    ceiling: float
    attributes: dict[str, str]
    quantity: int
    ends_at: int
    status: PendingQueryPlanPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanPolicyStatus) -> bool:
        match self.status:
            case PendingQueryPlanPolicyStatus.PROPOSED:
                match next_:
                    case PendingQueryPlanPolicyStatus.REJECTED | PendingQueryPlanPolicyStatus.WITHDRAWN:
                        return True
                return False
            case PendingQueryPlanPolicyStatus.APPROVED:
                return next_ == PendingQueryPlanPolicyStatus.REJECTED or next_ == PendingQueryPlanPolicyStatus.WITHDRAWN
            case PendingQueryPlanPolicyStatus.REJECTED:
                return next_ == PendingQueryPlanPolicyStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingQueryPlanPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'pending query plan policy'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.quantity) * float(self.limit), 2)

    def copy(self) -> PendingQueryPlanPolicy:
        return PendingQueryPlanPolicy(
            code=self.code,
            name=self.name,
            limit=self.limit,
            ceiling=self.ceiling,
            attributes=self.attributes,
            quantity=self.quantity,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_query_plan_policy(code: str, name: str) -> PendingQueryPlanPolicy:
    """Starts a pending query plan policy in status proposed."""
    return PendingQueryPlanPolicy(
        code=code,
        name=name,
        limit=0,
        ceiling=0.0,
        attributes={},
        quantity=0,
        ends_at=0,
        status=PendingQueryPlanPolicyStatus.PROPOSED,
    )


class PendingQueryPlanPolicyRule(Protocol):
    """A rule a pending query plan policy must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryPlanPolicy) -> list[str]: ...


@dataclass
class PendingQueryPlanPolicyNameLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanPolicyRequiredCodeRule:
    message: str

    def check(self, item: PendingQueryPlanPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanPolicyRequiredNameRule:
    message: str

    def check(self, item: PendingQueryPlanPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanPolicyCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PendingQueryPlanPolicy) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class PendingQueryPlanPolicyLimitRangeRule:
    min: int
    max: int

    def check(self, item: PendingQueryPlanPolicy) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingQueryPlanPolicyValidator:
    """Runs every rule of a pending query plan policy."""

    rules: list[PendingQueryPlanPolicyRule]

    def validate(self, item: PendingQueryPlanPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingQueryPlanPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryPlanPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_plan_policy_validator() -> PendingQueryPlanPolicyValidator:
    return PendingQueryPlanPolicyValidator(
        rules=[PendingQueryPlanPolicyNameLengthRule(max_length=120), PendingQueryPlanPolicyRequiredCodeRule(message="pending query plan policy needs a value"), PendingQueryPlanPolicyRequiredNameRule(message="pending query plan policy needs an entry"), PendingQueryPlanPolicyCeilingRangeRule(min=8.9, max=2909.8), PendingQueryPlanPolicyLimitRangeRule(min=32, max=80)],
    )


class PendingQueryPlanPolicyStore(Protocol):
    """Keeps pending query plan policies by code."""

    def find(self, code: str) -> PendingQueryPlanPolicy | None: ...

    def save(self, item: PendingQueryPlanPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanPolicy]: ...


@dataclass
class MemoryPendingQueryPlanPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanPolicy]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanPolicy) -> None:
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

    def list(self) -> list[PendingQueryPlanPolicy]:
        out: list[PendingQueryPlanPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_policy_store() -> PendingQueryPlanPolicyStore:
    return MemoryPendingQueryPlanPolicyStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanPolicyStore
    entries: dict[str, PendingQueryPlanPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanPolicy]:
        return self.inner.list()


def new_cached_pending_query_plan_policy_store(
    inner: MemoryPendingQueryPlanPolicyStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanPolicyStore:
    return CachedPendingQueryPlanPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanPolicyQuery:
    """Selects pending query plan policies. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanPolicy]) -> list[PendingQueryPlanPolicy]:
        matched: list[PendingQueryPlanPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_policies(
    store: PendingQueryPlanPolicyStore,
    query: PendingQueryPlanPolicyQuery,
) -> list[PendingQueryPlanPolicy]:
    return query.apply(store.list())


@dataclass
class PendingQueryPlanPolicyView:
    """How screens and exports show a pending query plan policy."""

    code: str
    name: str
    limit: str
    ceiling: str
    quantity: str
    ends_at: str
    status_label: str


def to_pending_query_plan_policy_view(item: PendingQueryPlanPolicy) -> PendingQueryPlanPolicyView:
    return PendingQueryPlanPolicyView(
        code=item.code,
        name=item.name,
        limit=str(item.limit),
        ceiling=format(item.ceiling, ".2f"),
        quantity=str(item.quantity),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_query_plan_policy_views(items: list[PendingQueryPlanPolicy]) -> list[PendingQueryPlanPolicyView]:
    views: list[PendingQueryPlanPolicyView] = []
    for item in items:
        views.append(to_pending_query_plan_policy_view(item))
    return views


def sum_pending_query_plan_policy_view(view: PendingQueryPlanPolicyView) -> float:
    parsed_limit = int(view.limit)
    parsed_ceiling = float(view.ceiling)
    parsed_quantity = int(view.quantity)
    return float(parsed_limit) + parsed_ceiling + float(parsed_quantity)


def pending_query_plan_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def pending_query_plan_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31238.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31238.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_query_plan_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
