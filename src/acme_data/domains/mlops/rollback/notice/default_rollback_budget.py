"""Default rollback budgets: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_rollup.global_deployment_tier import (
    global_deployment_tier_weight,
)
from acme_data.domains.mlops.deployment.deployment_rollup.strict_deployment_rollup import StrictDeploymentRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultRollbackBudgetStatus(StrEnum):
    """Where a default rollback budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultRollbackBudget:
    """A default rollback budget. Its code is unique within a tenant."""

    code: str
    label: str
    sample_rate: float
    ceiling: float
    contact_email: str
    threshold: float
    batch_size: int
    pinned: bool
    amount: float
    updated_at: int
    description: str
    status: DefaultRollbackBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRollbackBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultRollbackBudgetStatus) -> bool:
        match self.status:
            case DefaultRollbackBudgetStatus.DRAFT:
                match next_:
                    case DefaultRollbackBudgetStatus.ACTIVE | DefaultRollbackBudgetStatus.SUSPENDED:
                        return True
                return False
            case DefaultRollbackBudgetStatus.PENDING:
                match next_:
                    case DefaultRollbackBudgetStatus.SUSPENDED | DefaultRollbackBudgetStatus.CLOSED:
                        return True
                return False
            case DefaultRollbackBudgetStatus.ACTIVE:
                match next_:
                    case DefaultRollbackBudgetStatus.SUSPENDED | DefaultRollbackBudgetStatus.CLOSED:
                        return True
                return False
            case DefaultRollbackBudgetStatus.SUSPENDED:
                match next_:
                    case DefaultRollbackBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultRollbackBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default rollback budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(self.sample_rate - float(self.batch_size), 2)

    def copy(self) -> DefaultRollbackBudget:
        return DefaultRollbackBudget(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            contact_email=self.contact_email,
            threshold=self.threshold,
            batch_size=self.batch_size,
            pinned=self.pinned,
            amount=self.amount,
            updated_at=self.updated_at,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_rollback_budget(code: str, label: str) -> DefaultRollbackBudget:
    """Starts a default rollback budget in status draft."""
    return DefaultRollbackBudget(
        code=code,
        label=label,
        sample_rate=0.0,
        ceiling=0.0,
        contact_email="",
        threshold=0.0,
        batch_size=0,
        pinned=False,
        amount=0.0,
        updated_at=0,
        description="",
        status=DefaultRollbackBudgetStatus.DRAFT,
    )


class DefaultRollbackBudgetRule(Protocol):
    """A rule a default rollback budget must pass. Check returns its problems, or none."""

    def check(self, item: DefaultRollbackBudget) -> list[str]: ...


@dataclass
class DefaultRollbackBudgetCodePrefixRule:
    prefix: str

    def check(self, item: DefaultRollbackBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultRollbackBudgetAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: DefaultRollbackBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is too long"]
        return []


@dataclass
class DefaultRollbackBudgetRequiredDescriptionRule:
    message: str

    def check(self, item: DefaultRollbackBudget) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRollbackBudgetValidator:
    """Runs every rule of a default rollback budget."""

    rules: list[DefaultRollbackBudgetRule]

    def validate(self, item: DefaultRollbackBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultRollbackBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultRollbackBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_rollback_budget_validator() -> DefaultRollbackBudgetValidator:
    return DefaultRollbackBudgetValidator(
        rules=[DefaultRollbackBudgetCodePrefixRule(prefix="X"), DefaultRollbackBudgetAllowedContactEmailRule(allowed=["adaptive", "seasonal"]), DefaultRollbackBudgetRequiredDescriptionRule(message="default rollback budget needs a value")],
    )


class DefaultRollbackBudgetStore(Protocol):
    """Keeps default rollback budgets by code."""

    def find(self, code: str) -> DefaultRollbackBudget | None: ...

    def save(self, item: DefaultRollbackBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRollbackBudget]: ...


@dataclass
class MemoryDefaultRollbackBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRollbackBudget]
    order: list[str]

    def find(self, code: str) -> DefaultRollbackBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRollbackBudget) -> None:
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

    def list(self) -> list[DefaultRollbackBudget]:
        out: list[DefaultRollbackBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_rollback_budget_store() -> DefaultRollbackBudgetStore:
    return MemoryDefaultRollbackBudgetStore(items={}, order=[])


@dataclass
class CachedDefaultRollbackBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRollbackBudgetStore
    entries: dict[str, DefaultRollbackBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRollbackBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRollbackBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRollbackBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRollbackBudget]:
        return self.inner.list()


def new_cached_default_rollback_budget_store(
    inner: MemoryDefaultRollbackBudgetStore,
    ttl: int,
    clock: Clock,
) -> DefaultRollbackBudgetStore:
    return CachedDefaultRollbackBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRollbackBudgetQuery:
    """Selects default rollback budgets. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRollbackBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRollbackBudget]) -> list[DefaultRollbackBudget]:
        matched: list[DefaultRollbackBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_rollback_budgets(
    store: DefaultRollbackBudgetStore,
    query: DefaultRollbackBudgetQuery,
) -> list[DefaultRollbackBudget]:
    return query.apply(store.list())


@dataclass
class DefaultRollbackBudgetWorkflow:
    """Moves default rollback budgets through their life cycle and keeps a journal of what it did."""

    store: DefaultRollbackBudgetStore
    validator: DefaultRollbackBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rollback budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultRollbackBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rollback budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultRollbackBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_default_rollback_budget_workflow(
    store: DefaultRollbackBudgetStore,
    clock: Clock,
) -> DefaultRollbackBudgetWorkflow:
    return DefaultRollbackBudgetWorkflow(
        store=store,
        validator=default_default_rollback_budget_validator(),
        clock=clock,
        journal=[],
    )


def classify_default_rollback_budget(score: float) -> str:
    """Names the band a default rollback budget score falls in."""
    if score < 15.3:
        return "low"
    if score < 45.9:
        return "ok"
    if score < 84.4:
        return "elevated"
    return "high"


def merge_default_rollback_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_rollback_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-rollback-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_deployment_rollups_for_budget(items: list[StrictDeploymentRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_default_rollback_budgets_from_rollup(items: list[StrictDeploymentRollup]) -> list[DefaultRollbackBudget]:
    out: list[DefaultRollbackBudget] = []
    for item in items:
        derived = new_default_rollback_budget(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_default_rollback_budget(item: DefaultRollbackBudget) -> float:
    return global_deployment_tier_weight(8, True)
