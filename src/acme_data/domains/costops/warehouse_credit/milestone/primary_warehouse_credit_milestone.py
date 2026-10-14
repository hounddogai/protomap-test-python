"""Primary warehouse credit milestones: the record, its validation rules, stores, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.credit_budget.adaptive_warehouse_credit_budget import (
    AdaptiveWarehouseCreditBudget,
)
from acme_data.domains.costops.warehouse_credit.credit_budget.fallback_warehouse_credit_group import (
    fallback_warehouse_credit_group_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class PrimaryWarehouseCreditMilestoneStatus(StrEnum):
    """Where a primary warehouse credit milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryWarehouseCreditMilestone:
    """A primary warehouse credit milestone. Its code is unique within a tenant."""

    code: str
    name: str
    segment: str
    version: int
    checksum: str
    label: str
    starts_at: int
    status: PrimaryWarehouseCreditMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryWarehouseCreditMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryWarehouseCreditMilestoneStatus) -> bool:
        match self.status:
            case PrimaryWarehouseCreditMilestoneStatus.IDLE:
                match next_:
                    case PrimaryWarehouseCreditMilestoneStatus.WARMING | PrimaryWarehouseCreditMilestoneStatus.READY:
                        return True
                return False
            case PrimaryWarehouseCreditMilestoneStatus.WARMING:
                match next_:
                    case PrimaryWarehouseCreditMilestoneStatus.READY:
                        return True
                return False
            case PrimaryWarehouseCreditMilestoneStatus.READY:
                return next_ == PrimaryWarehouseCreditMilestoneStatus.DRAINING or next_ == PrimaryWarehouseCreditMilestoneStatus.STOPPED
            case PrimaryWarehouseCreditMilestoneStatus.DRAINING:
                return next_ == PrimaryWarehouseCreditMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryWarehouseCreditMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary warehouse credit milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(float(self.version) * float(self.starts_at), 2)

    def copy(self) -> PrimaryWarehouseCreditMilestone:
        return PrimaryWarehouseCreditMilestone(
            code=self.code,
            name=self.name,
            segment=self.segment,
            version=self.version,
            checksum=self.checksum,
            label=self.label,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_warehouse_credit_milestone(code: str, name: str) -> PrimaryWarehouseCreditMilestone:
    """Starts a primary warehouse credit milestone in status idle."""
    return PrimaryWarehouseCreditMilestone(
        code=code,
        name=name,
        segment="",
        version=0,
        checksum="",
        label="",
        starts_at=0,
        status=PrimaryWarehouseCreditMilestoneStatus.IDLE,
    )


class PrimaryWarehouseCreditMilestoneRule(Protocol):
    """A rule a primary warehouse credit milestone must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryWarehouseCreditMilestone) -> list[str]: ...


@dataclass
class PrimaryWarehouseCreditMilestoneRequiredChecksumRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditMilestone) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditMilestoneRequiredCodeRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditMilestoneRequiredSegmentRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditMilestone) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryWarehouseCreditMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class PrimaryWarehouseCreditMilestoneValidator:
    """Runs every rule of a primary warehouse credit milestone."""

    rules: list[PrimaryWarehouseCreditMilestoneRule]

    def validate(self, item: PrimaryWarehouseCreditMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryWarehouseCreditMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryWarehouseCreditMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_warehouse_credit_milestone_validator() -> PrimaryWarehouseCreditMilestoneValidator:
    return PrimaryWarehouseCreditMilestoneValidator(
        rules=[PrimaryWarehouseCreditMilestoneRequiredChecksumRule(message="primary warehouse credit milestone needs a value"), PrimaryWarehouseCreditMilestoneRequiredCodeRule(message="primary warehouse credit milestone needs this field"), PrimaryWarehouseCreditMilestoneRequiredSegmentRule(message="primary warehouse credit milestone needs a value"), PrimaryWarehouseCreditMilestoneAllowedCodeRule(allowed=["default", "tiered"])],
    )


class PrimaryWarehouseCreditMilestoneStore(Protocol):
    """Keeps primary warehouse credit milestones by code."""

    def find(self, code: str) -> PrimaryWarehouseCreditMilestone | None: ...

    def save(self, item: PrimaryWarehouseCreditMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryWarehouseCreditMilestone]: ...


@dataclass
class MemoryPrimaryWarehouseCreditMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryWarehouseCreditMilestone]
    order: list[str]

    def find(self, code: str) -> PrimaryWarehouseCreditMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryWarehouseCreditMilestone) -> None:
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

    def list(self) -> list[PrimaryWarehouseCreditMilestone]:
        out: list[PrimaryWarehouseCreditMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_warehouse_credit_milestone_store() -> PrimaryWarehouseCreditMilestoneStore:
    return MemoryPrimaryWarehouseCreditMilestoneStore(items={}, order=[])


@dataclass
class CachedPrimaryWarehouseCreditMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryWarehouseCreditMilestoneStore
    entries: dict[str, PrimaryWarehouseCreditMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryWarehouseCreditMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryWarehouseCreditMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryWarehouseCreditMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryWarehouseCreditMilestone]:
        return self.inner.list()


def new_cached_primary_warehouse_credit_milestone_store(
    inner: MemoryPrimaryWarehouseCreditMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PrimaryWarehouseCreditMilestoneStore:
    return CachedPrimaryWarehouseCreditMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryWarehouseCreditMilestoneQuery:
    """Selects primary warehouse credit milestones. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryWarehouseCreditMilestone) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryWarehouseCreditMilestone]) -> list[PrimaryWarehouseCreditMilestone]:
        matched: list[PrimaryWarehouseCreditMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_warehouse_credit_milestones(
    store: PrimaryWarehouseCreditMilestoneStore,
    query: PrimaryWarehouseCreditMilestoneQuery,
) -> list[PrimaryWarehouseCreditMilestone]:
    return query.apply(store.list())


@dataclass
class PrimaryWarehouseCreditMilestoneWorkflow:
    """Moves primary warehouse credit milestones through their life cycle and keeps a journal of what it did."""

    store: PrimaryWarehouseCreditMilestoneStore
    validator: PrimaryWarehouseCreditMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryWarehouseCreditMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryWarehouseCreditMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_warehouse_credit_milestone_workflow(
    store: PrimaryWarehouseCreditMilestoneStore,
    clock: Clock,
) -> PrimaryWarehouseCreditMilestoneWorkflow:
    return PrimaryWarehouseCreditMilestoneWorkflow(
        store=store,
        validator=default_primary_warehouse_credit_milestone_validator(),
        clock=clock,
        journal=[],
    )


def primary_warehouse_credit_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79258.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79258.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_primary_warehouse_credit_milestone(score: float) -> str:
    """Names the band a primary warehouse credit milestone score falls in."""
    if score < 21.4:
        return "minimal"
    if score < 26.1:
        return "high"
    if score < 85.3:
        return "low"
    if score < 87.3:
        return "ok"
    return "watch"


def normalize_primary_warehouse_credit_milestone_code(code: str) -> str:
    """Puts a primary warehouse credit milestone code in its canonical PWCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PWCM-"):
        return clean
    return f"PWCM-{clean.replace(' ', '-')}"


def summarize_adaptive_warehouse_credit_budgets_for_milestone(
    items: list[AdaptiveWarehouseCreditBudget],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_primary_warehouse_credit_milestones_from_budget(
    items: list[AdaptiveWarehouseCreditBudget],
) -> list[PrimaryWarehouseCreditMilestone]:
    out: list[PrimaryWarehouseCreditMilestone] = []
    for item in items:
        derived = new_primary_warehouse_credit_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_primary_warehouse_credit_milestone(item: PrimaryWarehouseCreditMilestone) -> float:
    return fallback_warehouse_credit_group_weight(3, True)
